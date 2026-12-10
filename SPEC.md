# SPEC: Ground Station Contact Window Generator (`contact-gen`)

离线 Python 命令行工具：根据公开卫星轨道要素（TLE / OMM JSON）、地面站配置与独立链路配置，计算星地接触窗口、估算窗口下行字节容量、绘制过站仰角曲线，并用独立传播几何引擎进行交叉验证。

---

## 1. 全局约束与不变式

* **完全离线与确定性**：
  * Skyfield 必须显式使用 `load.timescale(builtin=True)`，禁止加载 `de421.bsp` 或触发任何网络请求（如 EOP 下载、实时抓取 CelesTrak）。
  * 环境与依赖仅通过 `uv` 管理（Python `>=3.11`，锁定 `.python-version`、`pyproject.toml`、`uv.lock`）。
* **时间标准**：内部与输出统一为 **UTC**；拒绝或显式归一化 naive datetime；ISO-8601 字符串必须以 `Z` 结尾；保证 `aos_epoch < los_epoch`。
* **几何标准**：使用 WGS84 椭球计算纯几何仰角，**不加光学大气折射**（元数据记录 `"refraction": "none (geometric elevation)"`）。
* **模块解耦红线**：
  1. `capacity.py` 禁止导入 `skyfield` 或 `sgp4`。
  2. `validator.py` 禁止导入 `skyfield`。
  3. `plotter.py` 必须使用无头安全的 Matplotlib 后端（`Agg`）。
* **路径卫生**：代码内禁止硬编码绝对路径，配置文件中的相对路径按相对配置文件或 CLI 参数解析。

---

## 2. 架构与模块功能规格

包布局为 `src/contact_gen/`，共 8 个单一职责模块：

```text
configs (stations.yaml, link_profiles.yaml) + orbit (TLE / OMM JSON)
  │
  ▼
models.py ──▶ orbit.py ──▶ geometry.py ──▶ capacity.py ──▶ exporter.py / plotter.py
                                │
                                └──(交叉核验)──▶ validator.py
```

### 2.1 `models.py` — 数据与配置模型
使用 Pydantic v2 定义并校验全部配置与核心数据结构：
* **输入配置模型**：
  * `SimulationConfig`：`start_utc`、`end_utc`（必须为有效 UTC 且 `start_utc < end_utc`）、`sample_step_s`（默认 `1.0`，`> 0`）。
  * `OrbitConfig`：`source_name`、`file`、`format`（`"tle"` | `"omm_json"`）、`norad_id`。
  * `StationConfig`：`station_id`（唯一）、`name`、`lat_deg`（`[-90, 90]`）、`lon_deg`（`[-180, 180]`）、`alt_m`、`min_elevation_deg`（`[0, 90)`）、`link_profile`（必须存在于链路配置中）。
  * `LinkProfile`：`model`（`"constant_rate"` | `"elevation_step_amc"`）、`description`、`setup_overhead_s >= 0`、`teardown_overhead_s >= 0`、`protocol_efficiency`（`(0, 1]`）；按 `model` 分别要求 `effective_rate_bps > 0` 或非空 `steps: list[{min_elev_deg, rate_bps}]`。
* **运行产物模型**：单次过境采样点、窗口记录（对应 `windows.csv`）、元数据（对应 `metadata.json`）、交叉验证行（对应 `validation_report.csv`）。

### 2.2 `orbit.py` — 轨道要素加载与校验
* **格式解析**：
  * `tle`：支持 2LE 与 3LE（可选第 0 行名称）；严格校验第 1、2 行长度为 69 字符且行尾模 10 校验和正确；校验失败抛出明确异常。
  * `omm_json`：解析 CelesTrak OMM JSON，通过 `EarthSatellite.from_omm(ts, omm_dict)` 构建卫星对象（若 JSON 包含多星，按 `norad_id` 匹配）。
* **文件指纹**：计算输入轨道文件 SHA256，写入元数据。
* **历元时效检查**：提取轨道历元 `tle_epoch_utc`，计算仿真中点与历元间隔 `tle_age_days_at_mid = (t_mid - t_epoch).total_seconds() / 86400.0`；当 $|t_{\text{mid}} - t_{\text{epoch}}| > 14$ 天时，向 `warnings` 追加结构化告警。
* **SGP4 传播错误处理**：捕获传播过程中的非零 SGP4 错误码（如轨道衰减再入），显式记录到日志与 `metadata.json["warnings"]`，禁止静默忽略。

### 2.3 `geometry.py` — 主几何引擎与窗口求解
基于 `skyfield`（SGP4 + `wgs84.latlon` + `load.timescale(builtin=True)`）对每个地面站独立求解接触窗口：
1. **事件求根**：调用 `sat.find_events(gs, t0, t1, altitude_degrees=min_elev_deg)` 获取 `0 = AOS (rise)`、`1 = MAX (culminate)`、`2 = LOS (set)`。
2. **4 类边界条件处理**：
   * **正常过境**：配对 `0 -> 2`，`truncated_start = False, truncated_end = False`。
   * **起点截断**：`elev(t0) >= min_elev_deg` 且首事件非 `0` 时，以 `t0` 起窗，`truncated_start = True`。
   * **终点截断**：末尾存在未闭合起窗且 `elev(t1) >= min_elev_deg` 时，以 `t1` 闭窗，`truncated_end = True`。
   * **全程可见**：`events` 为空且 `elev(t0) >= min_elev_deg` 时，输出 `[t0, t1]`，`truncated_start = True, truncated_end = True`。
3. **高分辨率轨迹采样**：
   * 对每个窗口 `[aos, los]` 按 `sample_step_s`（默认 `1.0s`）采样，且**精确包含 `aos` 与 `los` 端点**。
   * 记录每个采样点的 UTC 时间、纯几何仰角（deg）、方位角（deg）、斜距（km）。
   * 据采样序列计算 `duration_s = los_epoch - aos_epoch`、`max_elev_deg`、`tca_utc`、`min_slant_range_km`。
4. **全局排序与多站重叠分组**：
   * 合并所有地面站窗口，按 `(aos_epoch, station_id)` 升序排序，顺序分配 `window_id`（`W0001`, `W0002`, ...）。
   * 对同一卫星执行区间扫描：若当前窗口 `aos_epoch` 严格小于此前最大 `los_epoch`（`prev_max_los > cur_aos`），则归入同一重叠连通分量，分配共享 `overlap_group_id`（`OV001`, `OV002`, ...）；无重叠窗口置 `""`。

### 2.4 `capacity.py` — 链路容量计算
仅接收窗口起止时间、采样轨迹 `[(t_i, elev_i)]` 与 `LinkProfile`，与轨道库完全解耦。

* **有效传输时长**：
  $$t_{\text{eff}} = \max\!\big(0,\; (t_{\text{LOS}} - t_{\text{AOS}}) - t_{\text{setup}} - t_{\text{teardown}}\big)$$
* **短过境规则**：若 $t_{\text{eff}} = 0$（即几何时长 $\le t_{\text{setup}} + t_{\text{teardown}}$），输出 `effective_tx_s = 0.0`、`capacity_bytes = 0`、`avg_effective_bps = 0.0`，**保留该几何窗口记录不丢弃**。
* **模型 A：`constant_rate`**
  $$C_{\text{bytes}} = \left\lfloor t_{\text{eff}} \times \frac{R_{\text{bps}}}{8} \times \eta_{\text{proto}} \right\rfloor$$
* **模型 B：`elevation_step_amc`**
  * 仅对有效传输区间 $[t_{\text{AOS}} + t_{\text{setup}},\; t_{\text{LOS}} - t_{\text{teardown}}]$ 积分（需裁剪/插值对齐区间边界）。
  * 对区间内每个子步长 $\Delta t_k$，取中点仰角 $\bar{\theta}_k$，从 `steps` 中匹配满足 `min_elev_deg <= \bar{\theta}_k` 的最高档位速率 $R(\bar{\theta}_k)$（低于最低档位时速率为 `0`）：
    $$C_{\text{bytes}} = \left\lfloor \sum_{k} \Delta t_k \cdot \frac{R(\bar{\theta}_k)}{8} \cdot \eta_{\text{proto}} \right\rfloor$$
* **窗口平均有效速率**：
  $$\text{avg\_effective\_bps} = \begin{cases} \dfrac{C_{\text{bytes}} \times 8}{\text{duration\_s}}, & \text{duration\_s} > 0 \\ 0.0, & \text{otherwise} \end{cases}$$
* 若需要导出过境轨迹，同时提供各采样点在有效传输窗口内的瞬时有效速率（bps，建链/断链开销时段为 `0.0`）。

### 2.5 `validator.py` — 独立交叉验证引擎
零依赖 Skyfield，独立复算全部地面站过境窗口并与主引擎 `windows.csv` 逐一核对：
1. **轨道传播**：直接调用 `sgp4.api.Satrec`（TLE 使用 `Satrec.twoline2rv`，OMM JSON 使用 `sgp4.omm.initialize`）获取任意 UTC 时刻的 TEME 位置 $\mathbf{r}_{\text{TEME}}$（km）。
2. **坐标变换（手写实现）**：
   * 按 Vallado 公式由儒略日计算格林尼治恒星时 $\theta_{\text{GMST}}$，绕 $Z$ 轴旋转至 ECEF：
     $$\mathbf{r}_{\text{ECEF}} = \begin{bmatrix} \cos\theta_{\text{GMST}} & \sin\theta_{\text{GMST}} & 0 \\ -\sin\theta_{\text{GMST}} & \cos\theta_{\text{GMST}} & 0 \\ 0 & 0 & 1 \end{bmatrix} \mathbf{r}_{\text{TEME}}$$
   * 用 WGS84 参数（$a = 6378.137\text{ km},\; f = 1/298.257223563,\; e^2 = 2f - f^2$）将地面站 $(\phi, \lambda, h)$ 转为 $\mathbf{r}_{s,\text{ECEF}}$。
   * 将相对向量 $\Delta\mathbf{r} = \mathbf{r}_{\text{ECEF}} - \mathbf{r}_{s,\text{ECEF}}$ 投影至站心 ENU，计算纯几何仰角 $\text{el} = \operatorname{atan2}(U, \sqrt{E^2 + N^2})$。
3. **过境求根**：
   * 以 `10s` 粗步长扫描仿真区间，识别仰角穿越 `min_elevation_deg` 的区间并用二分法求根至 `< 0.01s` 精度；应用与主引擎一致的 4 类边界截断逻辑。
   * 在窗口内细化搜索最高仰角 `ref_max_elev_deg`。
4. **窗口配对与判定**：
   * 按 `station_id` 与主引擎 `windows.csv` 逐窗口配对（要求 100% 配对；存在漏检或多余窗口直接判失败）。
   * 计算 `aos_diff_s = ref_aos_epoch - main_aos_epoch`、`los_diff_s = ref_los_epoch - main_los_epoch`、`max_elev_diff_deg = |main_max_elev_deg - ref_max_elev_deg|`。
   * 判定条件：`passed = (|aos_diff_s| < max_time_diff_s) and (|los_diff_s| < max_time_diff_s) and (|max_elev_diff_deg| < 0.05)`（默认 `max_time_diff_s = 2.0`）。

### 2.6 `exporter.py` — 确定性文件导出
负责将结果按稳定契约落盘（自动创建输出目录）：
* `windows.csv`：严格按第 4.1 节列顺序与格式写出，布尔值统一为小写 `true`/`false`。
* `metadata.json`：格式化 JSON，包含完整溯源字段、链路配置快照（`capacity_assumptions_snapshot`）与 `warnings`。
* `passes/<window_id>.csv`（当启用 `--export-profiles` 时）：导出每个窗口的 1 Hz 过境轨迹。
* `validation_report.csv`：写出交叉验证对照表。

### 2.7 `plotter.py` — 过站仰角曲线绘制
强制使用 `matplotlib.use("Agg")`：
* 读取运行目录下的 `windows.csv` 与 `passes/<window_id>.csv`（轨迹文件缺失时明确报错，提示在 `generate` 时启用 `--export-profiles`）。
* 未指定 `window_id` 时，默认选取 `max_elev_deg` 最高的窗口。
* 绘制 **UTC 时间（横轴） vs 仰角 deg（纵轴）** 曲线，包含：
  * 最低仰角阈值水平参考线（`min_elev_threshold_deg`）；
  * AOS、MAX（TCA）、LOS 关键点标注；
  * 标题/信息框展示卫星 NORAD ID、地面站 ID、最大仰角与估算容量（`capacity_bytes` / MB）。

### 2.8 `cli.py` — 命令行接口 (`contact-gen`)
使用 Typer 实现，入口注册为 `contact-gen = "contact_gen.cli:app"`，提供 3 个子命令：

| 子命令 | 参数 | 功能 |
| :--- | :--- | :--- |
| `generate` | `--config PATH`（地面站与仿真 YAML）<br>`--links PATH`（链路配置 YAML）<br>`--out DIR`（输出目录）<br>`--export-profiles`（可选 flag，导出 `passes/*.csv`） | 执行轨道加载 → 窗口求解 → 容量计算 → 导出 `windows.csv`、`metadata.json`（及可选 `passes/*.csv`） |
| `plot` | `--run-dir DIR`（`generate` 输出目录）<br>`--window-id STR`（可选，默认最高仰角窗口）<br>`--out PATH`（输出 PNG 路径） | 绘制指定过境窗口的仰角曲线图 |
| `validate` | `--config PATH`（地面站与仿真 YAML）<br>`--windows PATH`（待校验 `windows.csv`）<br>`--max-time-diff-s FLOAT`（默认 `2.0`）<br>`--out PATH`（输出 `validation_report.csv`） | 运行独立 SGP4+ENU 引擎核验全部窗口并输出误差报告；存在未通过窗口或配对失败时返回非零退出码 |

---

## 3. 输入契约

### 3.1 地面站与仿真配置（`stations.yaml`）
```yaml
simulation:
  start_utc: "2026-12-10T00:00:00Z"   # ISO-8601 UTC
  end_utc: "2026-12-11T00:00:00Z"     # ISO-8601 UTC, > start_utc
  sample_step_s: 1.0                  # > 0, 默认 1.0

orbit:
  source_name: "CelesTrak GP Snapshot"
  file: "data/samples/sample_leo.tle"
  format: "tle"                       # "tle" | "omm_json"
  norad_id: 25544

stations:
  - station_id: "BJ_GS"
    name: "Beijing Ground Station"
    lat_deg: 39.9615
    lon_deg: 116.3581
    alt_m: 50.0
    min_elevation_deg: 10.0
    link_profile: "x_band_amc_v1"
```

### 3.2 独立链路配置（`link_profiles.yaml`）
```yaml
profiles:
  x_band_const_5mbps:
    model: "constant_rate"
    description: "..."
    effective_rate_bps: 5000000
    setup_overhead_s: 15.0
    teardown_overhead_s: 5.0
    protocol_efficiency: 0.90

  x_band_amc_v1:
    model: "elevation_step_amc"
    description: "..."
    setup_overhead_s: 15.0
    teardown_overhead_s: 5.0
    protocol_efficiency: 0.90
    steps:
      - min_elev_deg: 10.0
        rate_bps: 2000000
      - min_elev_deg: 25.0
        rate_bps: 5000000
      - min_elev_deg: 45.0
        rate_bps: 10000000
```

---

## 4. 输出契约

### 4.1 `windows.csv`（下游公开契约）
按 `(aos_epoch, station_id)` 升序排列，列顺序与类型固定：

| # | 字段 | 类型 | 说明 |
| :-: | :--- | :--- | :--- |
| 1 | `window_id` | string | 全局唯一编号（`W0001` 起） |
| 2 | `norad_id` | int | 卫星 NORAD ID |
| 3 | `station_id` | string | 地面站 ID |
| 4 | `aos_utc` | string | 进站时间（ISO-8601 UTC，`Z` 结尾） |
| 5 | `tca_utc` | string | 最高仰角时刻（ISO-8601 UTC，`Z` 结尾） |
| 6 | `los_utc` | string | 出站时间（ISO-8601 UTC，`Z` 结尾） |
| 7 | `aos_epoch` | float | 进站 Unix UTC 秒 |
| 8 | `los_epoch` | float | 出站 Unix UTC 秒 |
| 9 | `duration_s` | float | 几何持续时长（秒） |
| 10 | `effective_tx_s` | float | 有效传输时长（秒） |
| 11 | `max_elev_deg` | float | 最高仰角（度） |
| 12 | `min_slant_range_km` | float | 最近斜距（千米） |
| 13 | `min_elev_threshold_deg` | float | 最低仰角阈值（度） |
| 14 | `link_profile` | string | 关联链路配置名 |
| 15 | `capacity_bytes` | int | 估算最大可下传有效负载（字节） |
| 16 | `avg_effective_bps` | float | 折合几何时长的平均有效速率（bps） |
| 17 | `truncated_start` | bool | 仿真起点截断标记（`true`/`false`） |
| 18 | `truncated_end` | bool | 仿真终点截断标记（`true`/`false`） |
| 19 | `overlap_group_id` | string | 多站同时可见重叠组 ID（如 `OV001`，无则为空） |

### 4.2 `passes/<window_id>.csv`
单次过境高分辨率采样表，包含以下列：
`time_utc`, `epoch_s`, `elev_deg`, `az_deg`, `slant_range_km`, `instant_effective_bps`

### 4.3 `metadata.json`（溯源契约）
必需顶层字段：
* `schema_version`: `"1.0"`
* `generated_at_utc`: ISO-8601 UTC 字符串（`Z` 结尾）
* `tool_version`: 包版本号
* `git_commit`: 当前短 commit hash（无 git 仓库时为 `"unknown"`）
* `geometry_source`:
  * `propagator`: `"skyfield (sgp4)"`
  * `earth_model`: `"WGS84"`
  * `timescale`: `"skyfield builtin UTC"`
  * `refraction`: `"none (geometric elevation)"`
* `orbit_input`: `source_name`, `file`, `sha256`, `norad_id`, `tle_epoch_utc`, `tle_age_days_at_mid`
* `simulation_window`: `start_utc`, `end_utc`
* `capacity_assumptions_snapshot`: 本次运行使用的链路配置完整快照（dict）
* `warnings`: 结构化告警列表（如历元超 14 天告警、SGP4 传播错误）

### 4.4 `validation_report.csv`
固定 12 列：
`window_id`, `station_id`, `main_aos_utc`, `ref_aos_utc`, `aos_diff_s`, `main_los_utc`, `ref_los_utc`, `los_diff_s`, `main_max_elev_deg`, `ref_max_elev_deg`, `max_elev_diff_deg`, `passed`

---

## 5. 测试与验收标准

所有测试与复现脚本必须完全离线通过（`uv sync --frozen` + `uv run pytest -v` + `uv run ruff check src tests`）：

1. **容量手算核对**（`tests/test_capacity.py`）：300s 虚拟过境（12°/30°/12° 分段，15s 建链、5s 断链，效率 0.9），`constant_rate` 与 `elevation_step_amc` 结果精确匹配手算字节数。
2. **短过境零容量**（`tests/test_capacity.py`）：10s 过境且 `setup_overhead_s = 15s`，断言 `effective_tx_s == 0.0`、`capacity_bytes == 0`，且窗口行保留。
3. **边界截断**（`tests/test_geometry.py`）：`start_utc` / `end_utc` 落入过境内部（含全程可见情形），断言 `truncated_start` / `truncated_end` 准确且起止时刻对齐边界。
4. **多站重叠标注**（`tests/test_geometry.py`）：相邻两站对同一过境的交叉窗口获得相同 `overlap_group_id`，非重叠窗口为空。
5. **UTC、排序与历元告警**（`tests/test_geometry.py`）：所有 UTC 字符串以 `Z` 结尾、`aos_epoch < los_epoch`、按 `(aos_epoch, station_id)` 升序；历元差 > 14 天时 `metadata.json["warnings"]` 存在对应告警。
6. **双引擎交叉验证**（`tests/test_cross_validate.py`）：固定 24h TLE 样例上，主引擎与独立引擎窗口配对率 **100%**，全部满足 `|aos_diff_s| < 2.0`、`|los_diff_s| < 2.0`、`|max_elev_diff_deg| < 0.05`。
7. **一键复现**：`scripts/run_reproduce.sh` 在离线环境下可执行完整 `generate` → `plot` → `validate` 流水线并生成一致结果。
