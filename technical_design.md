# 地面站接触窗口生成器：完整技术方案

本文档为**地面站接触窗口生成器（Ground Station Contact Window Generator）**的自包含工程设计与实施规范。文档完整说明项目背景、所要实现的功能、系统架构、`uv` 环境管理、核心数学与算法原理、输入输出契约、独立验证方法及验收标准，无需依赖任何外部说明文档即可直接指导开发与验收。

---

## 一、项目背景与所要实现的功能

### 1.1 应用背景与定位
在民用遥感卫星场景中，卫星在轨运行并非随时都能与地面通信——只有当卫星飞越某个地面站上空，且相对地面站的仰角高于最低通信仰角阈值（用于避开地形遮挡与低仰角大气衰减）时，才能建立星地下行链路，将星上采集或处理后的数据下传回地面。

本项目构建一个在普通电脑上离线运行的 Python 命令行工具，用于**根据公开卫星轨道数据与地面站信息，精确计算星地接触窗口，并在独立配置的通信速率假设下估算每个窗口的最大可下传字节容量**。其输出结果既可单独用于卫星过境分析与可视化，也作为标准数据源直接提供给下游的星上计算与下传调度仿真/回放系统使用。

### 1.2 项目所要实现的核心功能

1. **公开轨道要素解析与有效性校验**
   * 读取公开卫星轨道数据（如来自 [CelesTrak NORAD Elements](https://celestrak.org/NORAD/elements/) 的标准两行/三行轨道根数 TLE，以及现代 OMM JSON 格式）。
   * 自动校验 TLE 格式与行尾校验和，提取轨道历元时间；当仿真时间与轨道历元间隔过长（如超过 14 天）或卫星轨道衰减导致传播器报错时，输出明确的精度告警或错误记录。

2. **多地面站过境几何计算与接触窗口求解**
   * 输入目标卫星轨道、一个或多个地面站的大地坐标（纬度、经度、海拔）、各站最低仰角阈值以及仿真起止时间区间（UTC）。
   * 基于 SGP4 轨道传播模型与 WGS84 地球椭球模型，计算每个地面站可见的所有接触窗口，精确给出：
     * **AOS（Acquisition of Signal）**：仰角上穿最低阈值的进站时刻；
     * **TCA / MAX**：过境最高仰角时刻与最大仰角；
     * **LOS（Loss of Signal）**：仰角下穿最低阈值的出站时刻；
     * 几何持续时长、最近斜距以及 1 Hz 高分辨率过境轨迹（时间、仰角、方位角、斜距）。
   * 正确处理**仿真起止边界截断**（仿真开始或结束时卫星恰好正处于过境途中），并标注同一卫星被多个地面站同时可见的**时间重叠窗口组**。

3. **独立配置的链路速率与窗口容量估算**
   * 将“轨道可见几何”与“星地通信速率假设”完全解耦：通过独立配置文件描述不同地面站或频段的链路参数，修改链路假设时无需改动几何逻辑。
   * 支持两类透明可核查的容量模型：
     * **恒定有效速率模型**：扣除建链捕获与断链保护时间，按恒定有效速率与协议效率计算可下传字节数；
     * **仰角分段自适应速率模型（AMC）**：按过境过程中的仰角变化分段匹配不同下行速率档位，对有效传输时段数值积分得到窗口总字节容量。

4. **过站仰角曲线可视化**
   * 针对指定接触窗口（或当天最高仰角窗口）绘制清晰的**「UTC 时间 - 仰角」过站曲线图**，在图中标出最低仰角阈值线、AOS/MAX/LOS 关键时刻、最大仰角及估算窗口容量。

5. **标准化、自描述、可追溯的数据导出**
   * 输出全量采用 **UTC 时间**（ISO-8601 字符串 + Unix epoch 秒）。
   * 导出结构化主表 `windows.csv`（供下游仿真/回放器零适配直接读取）、单次过境轨迹 `passes/*.csv` 以及元数据追溯文件 `metadata.json`（完整记录工具版本、输入文件 SHA256、轨道数据来源、传播器与地球模型、链路容量假设快照及告警信息）。

6. **独立交叉验证能力**
   * 内置一套**完全不依赖主计算引擎的独立验证实现**（直接调用底层 `sgp4` 并手写坐标旋转与站心几何变换），对生成的全部窗口起止时间与最大仰角进行自动化交叉核对并输出偏差报告。
   * 支持与外部公开轨道预报工具（如 GMAT 或在线过境预报平台）进行固定历元抽查比对。

7. **命令行工具与一键复现交付包**
   * 提供简洁的 CLI 子命令（`generate`、`plot`、`validate`），基于 `uv` 锁定 Python 版本与全部依赖，配套固定输入样例、自动化单元测试与一键复现脚本，保证任意开发机离线复现完全一致的结果。

### 1.3 验收目标与交付清单
* **第一周演示目标**：使用一份固定公开轨道数据，生成单个地面站一天（24 小时）的接触窗口表，并画出其中一段过站的仰角曲线图。
* **最终交付包**：
  1. 可运行的源码与 `uv` 锁文件（`pyproject.toml`、`uv.lock`、`.python-version`）；
  2. 固定输入样例（固定 TLE/OMM 文件、地面站配置、独立链路配置）；
  3. 正式运行产出（`windows.csv`、`metadata.json`、仰角曲线图、独立交叉验证报告及外部预报抽查记录）；
  4. 自动化测试套件与一键复现脚本；
  5. 简短清晰的 `README.md`（写清环境安装、数据来源、复现命令、输出字段含义与已知限制）。
* **核心验收准则**：
  * 全程可脱离外网复现，他人按 README 可一键跑出一致结果；
  * 输出时间统一为 UTC，明确标注几何计算来源与容量假设；
  * 独立交叉验证与外部抽查结果吻合（起止时间误差在秒级以内）；
  * `windows.csv` 字段规范、单调有序、类型稳定，下游调度/回放器可直接读取。

---

## 二、系统架构与项目结构

### 2.1 分层架构

```text
[输入配置层]
  ├── 公开轨道要素文件 (TLE / OMM JSON)
  ├── 地面站与仿真区间配置 (stations.yaml)
  └── 独立链路速率与容量配置 (link_profiles.yaml)
           │
           ▼
[1. 轨道加载与校验层] (orbit.py) ── 解析 TLE/OMM、校验校验和与历元时效
           │
           ▼
[2. 几何传播与窗口求解层] (geometry.py) ── Skyfield(SGP4) 精确求根 AOS/MAX/LOS、边界截断、1 Hz 轨迹采样
           │
           ├──▶ [5. 独立交叉验证模块] (validator.py) ── 原生 sgp4 + 手写 TEME→ECEF→ENU 独立核验
           ▼
[3. 链路容量计算层] (capacity.py) ── 恒定有效速率 / 仰角分段 AMC 速率积分
           │
           ▼
[4. 导出与可视化层] (exporter.py, plotter.py)
  ├── windows.csv          (下游调度/回放器直接读取的主表)
  ├── metadata.json        (版本、输入 SHA256、几何来源与容量假设快照)
  ├── passes/*.csv         (单次过境 1 Hz 仰角/方位角/斜距/瞬时速率序列)
  ├── plots/*.png          (过站仰角曲线图)
  └── validation_report.csv (双引擎起止时间与最大仰角误差对照表)
```

### 2.2 推荐目录结构（`uv` src-layout）

```text
gs-contact-window/
├── .python-version                # 锁定 Python 版本（3.11）
├── pyproject.toml                 # 项目元数据、依赖声明与 CLI 入口
├── uv.lock                        # uv 生成的跨平台精确锁文件
├── README.md                      # 环境、数据源、复现步骤与已知限制
├── configs/
│   ├── stations_sample.yaml       # 固定地面站与仿真时间区间配置
│   └── link_profiles.yaml         # 独立链路速率与容量假设配置
├── data/
│   └── samples/
│       └── sample_leo.tle         # 固定下载的公开轨道要素样例
├── src/
│   └── contact_gen/
│       ├── __init__.py
│       ├── models.py              # Pydantic 配置与数据结构模型
│       ├── orbit.py               # TLE & CelesTrak OMM JSON 加载器
│       ├── geometry.py            # Skyfield 主传播、窗口求根、边界截断与重叠标记
│       ├── capacity.py            # 恒定速率与仰角分段 AMC 容量模型
│       ├── validator.py           # 独立实现（原生 sgp4 + 手写坐标变换）交叉校验
│       ├── exporter.py            # CSV / JSON / Metadata 导出
│       ├── plotter.py             # 过站仰角曲线绘制
│       └── cli.py                 # Typer 命令行工具 (generate / plot / validate)
├── scripts/
│   └── run_reproduce.sh           # 一键复现演示与正式验收产物
├── tests/
│   ├── test_geometry.py           # 边界截断、UTC 格式、重叠分组、历元告警测试
│   ├── test_capacity.py           # 手算字节容量核对测试
│   └── test_cross_validate.py     # 双引擎误差阈值断言测试
└── outputs/                       # 每次正式运行的固定输出快照
```

---

## 三、`uv` 环境管理与离线复现配置

### 3.1 项目初始化与常用命令

```bash
# 1. 初始化基于 src 布局的可安装 Python 包项目
uv init --package gs-contact-window
cd gs-contact-window

# 2. 锁定 Python 版本（生成 .python-version）
uv python pin 3.11

# 3. 安装运行期依赖
uv add skyfield sgp4 numpy matplotlib pyyaml pydantic typer

# 4. 安装开发与测试依赖
uv add --dev pytest ruff

# 5. 他人复现时严格按 uv.lock 还原环境
uv sync --frozen
```

### 3.2 `pyproject.toml` 规范示例

```toml
[project]
name = "gs-contact-window"
version = "0.1.0"
description = "Ground station contact window and downlink capacity generator"
readme = "README.md"
requires-python = ">=3.11"
dependencies = [
    "matplotlib>=3.8",
    "numpy>=1.26",
    "pydantic>=2.7",
    "pyyaml>=6.0",
    "sgp4>=2.23",
    "skyfield>=1.49",
    "typer>=0.12",
]

[dependency-groups]
dev = [
    "pytest>=8.0",
    "ruff>=0.6",
]

[project.scripts]
contact-gen = "contact_gen.cli:app"

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/contact_gen"]

[tool.pytest.ini_options]
testpaths = ["tests"]
```

### 3.3 离线确定性保障
* **精确依赖锁定**：提交 `pyproject.toml`、`.python-version` 和 `uv.lock`，杜绝因第三方库升级导致的数值或接口漂移。
* **禁止隐式联网**：`skyfield` 默认的 `load.timescale()` 可能会尝试在线下载地球定向参数文件；代码中**必须显式调用 `load.timescale(builtin=True)`**，且**不加载 `de421.bsp` 行星星历**（纯 SGP4 + `wgs84.latlon` 仅使用内置时间尺度，可 100% 离线运行）。

---

## 四、核心数学与算法设计

### 4.1 轨道加载与校验（`orbit.py`）
* **支持格式**：
  * **3LE / 2LE 文本**：自动识别可选第 0 行卫星名称，按标准规则校验第 1、2 行长度（69 字符）与末尾模 10 校验和。
  * **OMM JSON**：CelesTrak 现代通用轨道要素格式，调用 `EarthSatellite.from_omm(ts, omm_dict)` 加载。
* **历元时效与异常检查**：
  * 提取轨道历元 `tle_epoch_utc`，计算仿真窗口中点与历元之差 `tle_age_days`。若 $|t_{\text{mid}} - t_{\text{epoch}}| > 14$ 天，记录外推精度告警至 `metadata.json`。
  * 若 SGP4 传播出现非零错误码（如轨道已衰减再入），捕获并显式写入错误原因，不静默丢弃。

### 4.2 主引擎几何计算与边界处理（`geometry.py`）
使用 `skyfield` 计算纯几何仰角（不加光学大气折射，元数据注明 `refraction: none (geometric)`）：

1. 构造 WGS84 地面站：`gs = wgs84.latlon(lat_deg, lon_deg, elevation_m=alt_m)`。
2. 求解过境事件：`times, events = sat.find_events(gs, t0, t1, altitude_degrees=min_elev_deg)`，其中事件码 `0 = AOS (rise)`、`1 = MAX (culminate)`、`2 = LOS (set)`。
3. **4 类边界条件处理**：
   * **起点已在窗口内**（`elev(t0) >= min_elev_deg` 且首事件非 `0`）：以 `t0` 作为截断起点，标记 `truncated_start = True`。
   * **终点仍在窗口内**（末尾存在未闭合的 `0` 且 `elev(t1) >= min_elev_deg`）：以 `t1` 作为截断终点，标记 `truncated_end = True`。
   * **整段仿真持续可见**（`events` 为空但 `elev(t0) >= min_elev_deg`）：输出 `[t0, t1]` 单窗口，两端均标记截断。
   * **高分辨率轨迹采样**：对每个配对窗口 `[aos, los]` 按 `sample_step_s`（默认 `1.0s`，精确包含起止端点）采样，获取全过程仰角、方位角、斜距序列，并据此精确计算 `max_elev_deg`、`tca_utc`、`min_slant_range_km`。
4. **多站重叠窗口标注**：
   * 汇总所有地面站窗口并按 `aos_epoch` 升序排序；通过区间扫描识别与同一卫星存在时间交集（`prev_max_los > cur_aos`）的窗口集合，为其分配相同的 `overlap_group_id`（如 `OV001`），供下游仿真器处理单星多站并发或互斥约束。

### 4.3 独立链路速率与容量模型（`capacity.py`）
容量模块只接收窗口时间范围 `[aos, los]` 与仰角采样轨迹 `[(t_i, elev_i)]`，与轨道传播代码零耦合：

1. **模型 A：恒定有效速率（`constant_rate`）**
   $$t_{\text{eff}} = \max\!\Big(0,\; (t_{\text{LOS}} - t_{\text{AOS}}) - t_{\text{setup}} - t_{\text{teardown}}\Big)$$
   $$C_{\text{bytes}} = \left\lfloor t_{\text{eff}} \times \frac{R_{\text{bps}}}{8} \times \eta_{\text{proto}} \right\rfloor$$
   * $t_{\text{setup}}$ / $t_{\text{teardown}}$：建链捕获与断链保护时间（秒）；
   * $\eta_{\text{proto}} \in (0, 1]$：协议层有效载荷占比。

2. **模型 B：仰角分段自适应速率（`elevation_step_amc`）**
   * 仅对有效传输时段 $[t_{\text{AOS}} + t_{\text{setup}},\; t_{\text{LOS}} - t_{\text{teardown}}]$ 进行积分；
   * 对该区间内的每个子步长 $\Delta t_k$，取区间中点仰角 $\bar{\theta}_k$ 查分段阶梯表，匹配满足 `min_elev_deg <= \bar{\theta}_k` 的最高档位速率 $R(\bar{\theta}_k)$：
     $$C_{\text{bytes}} = \left\lfloor \sum_{k} \Delta t_k \cdot \frac{R(\bar{\theta}_k)}{8} \cdot \eta_{\text{proto}} \right\rfloor$$
   * 当几何持续时间 $\le t_{\text{setup}} + t_{\text{teardown}}$ 时，显式输出 `effective_tx_s = 0.0` 且 `capacity_bytes = 0`，同时保留该几何窗口记录以便分析短过境损耗。

### 4.4 独立交叉验证引擎（`validator.py`）
采用**双轨验证**确保过境起止时间准确可信：

1. **自动化独立实现（零依赖 Skyfield，原生 `sgp4` + 手写几何变换）**
   * 调用 `sgp4.api.Satrec.twoline2rv(line1, line2)` 获取任意时刻卫星在 TEME 惯性系中的位置向量 $\mathbf{r}_{\text{TEME}}$（km）。
   * 按 Vallado 公式由儒略日（JD UT1/UTC）计算格林尼治恒星时 $\theta_{\text{GMST}}$，绕 $Z$ 轴旋转至地心地固系 ECEF：
     $$\mathbf{r}_{\text{ECEF}} = \begin{bmatrix} \cos\theta_{\text{GMST}} & \sin\theta_{\text{GMST}} & 0 \\ -\sin\theta_{\text{GMST}} & \cos\theta_{\text{GMST}} & 0 \\ 0 & 0 & 1 \end{bmatrix} \mathbf{r}_{\text{TEME}}$$
   * 按 WGS84 椭球参数（$a = 6378.137\text{ km},\; f = 1/298.257223563,\; e^2 = 2f - f^2$）将地面站大地坐标 $(\phi, \lambda, h)$ 转为 ECEF 坐标 $\mathbf{r}_{s,\text{ECEF}}$：
     $$N(\phi) = \frac{a}{\sqrt{1 - e^2\sin^2\phi}},\quad \mathbf{r}_{s,\text{ECEF}} = \begin{bmatrix} (N+h)\cos\phi\cos\lambda \\ (N+h)\cos\phi\sin\lambda \\ (N(1-e^2)+h)\sin\phi \end{bmatrix}$$
   * 计算相对向量 $\Delta\mathbf{r} = \mathbf{r}_{\text{ECEF}} - \mathbf{r}_{s,\text{ECEF}}$，投影至站心局部坐标系 ENU（东-北-天）：
     $$\begin{bmatrix} E \\ N \\ U \end{bmatrix} = \begin{bmatrix} -\sin\lambda & \cos\lambda & 0 \\ -\sin\phi\cos\lambda & -\sin\phi\sin\lambda & \cos\phi \\ \cos\phi\cos\lambda & \cos\phi\sin\lambda & \sin\phi \end{bmatrix} \Delta\mathbf{r}$$
   * 计算几何仰角 $\text{el} = \operatorname{atan2}\!\left(U,\; \sqrt{E^2 + N^2}\right)$。
   * 以 `10s` 粗步长扫描仰角穿越点，再对每个穿越区间用二分法求根至 `< 0.01s` 精度，与主引擎（Skyfield）逐窗口比对，输出 `validation_report.csv`（正常预期偏差：AOS/LOS 时间差 `< 2.0s`，最大仰角差 `< 0.05°`）。

2. **外部公开预报工具人工抽查**
   * 将同一份固定 TLE 导入 GMAT 或在线过境预报平台，抽查 3–5 个接触窗口的 AOS/MAX/LOS 并保存核对记录（**注意**：外部在线平台默认使用最新 TLE，核对时务必确保使用与本地相同历元的 TLE，避免因历元不同引入数秒漂移）。

---

## 五、输入配置与输出数据契约

### 5.1 地面站与仿真配置：`configs/stations_sample.yaml`

```yaml
simulation:
  start_utc: "2026-12-10T00:00:00Z"
  end_utc: "2026-12-11T00:00:00Z"
  sample_step_s: 1.0

orbit:
  source_name: "CelesTrak GP Snapshot"
  file: "data/samples/sample_leo.tle"
  format: "tle"                      # 可选: "tle" | "omm_json"
  norad_id: 25544

stations:
  - station_id: "BJ_GS"
    name: "Beijing Ground Station"
    lat_deg: 39.9615
    lon_deg: 116.3581
    alt_m: 50.0
    min_elevation_deg: 10.0
    link_profile: "x_band_amc_v1"

  - station_id: "KS_GS"
    name: "Kashi Ground Station"
    lat_deg: 39.4677
    lon_deg: 75.9897
    alt_m: 1290.0
    min_elevation_deg: 10.0
    link_profile: "x_band_const_5mbps"
```

### 5.2 独立链路速率配置：`configs/link_profiles.yaml`

```yaml
profiles:
  x_band_const_5mbps:
    model: "constant_rate"
    description: "恒定 5 Mbps X 频段下行，含 15s 建链与 5s 断链开销，协议效率 90%"
    effective_rate_bps: 5000000
    setup_overhead_s: 15.0
    teardown_overhead_s: 5.0
    protocol_efficiency: 0.90

  x_band_amc_v1:
    model: "elevation_step_amc"
    description: "按仰角分三档自适应速率，含 15s 建链与 5s 断链开销，协议效率 90%"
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

### 5.3 主输出接触窗口表：`outputs/windows.csv`

按 `aos_epoch` 升序排列，全部时间统一为 UTC，下游调度/回放器可直接解析：

| 字段 | 类型 | 说明 |
| :--- | :--- | :--- |
| `window_id` | string | 全局唯一窗口编号（如 `W0001`） |
| `norad_id` | int | 卫星 NORAD 编号 |
| `station_id` | string | 地面站 ID |
| `aos_utc` | string | 进站时间（ISO-8601 UTC，如 `2026-12-10T01:12:05.320Z`） |
| `tca_utc` | string | 最高仰角时刻（ISO-8601 UTC） |
| `los_utc` | string | 出站时间（ISO-8601 UTC） |
| `aos_epoch` | float | 进站 Unix UTC 秒（便于下游仿真时钟直接数值运算） |
| `los_epoch` | float | 出站 Unix UTC 秒 |
| `duration_s` | float | 几何可见持续时长（秒） |
| `effective_tx_s` | float | 扣除建链/断链开销后的有效传输时长（秒） |
| `max_elev_deg` | float | 过境最高仰角（度） |
| `min_slant_range_km` | float | 过境最近斜距（千米） |
| `min_elev_threshold_deg` | float | 判定该窗口使用的最低仰角阈值（度） |
| `link_profile` | string | 关联的链路配置名称 |
| `capacity_bytes` | int | 该窗口理论最大可下传有效负载（字节） |
| `avg_effective_bps` | float | 折合窗口几何时长内的平均有效速率（bps） |
| `truncated_start` | bool | 是否在仿真起点处被截断 |
| `truncated_end` | bool | 是否在仿真终点处被截断 |
| `overlap_group_id` | string | 多站同时可见重叠组 ID（无重叠时为空字符串） |

示例输出行：
```csv
window_id,norad_id,station_id,aos_utc,tca_utc,los_utc,aos_epoch,los_epoch,duration_s,effective_tx_s,max_elev_deg,min_slant_range_km,min_elev_threshold_deg,link_profile,capacity_bytes,avg_effective_bps,truncated_start,truncated_end,overlap_group_id
W0001,25544,BJ_GS,2026-12-10T01:12:05.320Z,2026-12-10T01:16:54.100Z,2026-12-10T01:21:43.480Z,1796865125.32,1796865703.48,578.16,558.16,42.63,618.42,10.0,x_band_amc_v1,247820000,3429085.37,false,false,
```

### 5.4 元数据与假设追溯：`outputs/metadata.json`

```json
{
  "schema_version": "1.0",
  "generated_at_utc": "2026-12-10T09:40:00Z",
  "tool_version": "0.1.0",
  "git_commit": "a1b2c3d",
  "geometry_source": {
    "propagator": "skyfield (sgp4)",
    "earth_model": "WGS84",
    "timescale": "skyfield builtin UTC",
    "refraction": "none (geometric elevation)"
  },
  "orbit_input": {
    "source_name": "CelesTrak GP Snapshot",
    "file": "data/samples/sample_leo.tle",
    "sha256": "...",
    "norad_id": 25544,
    "tle_epoch_utc": "2026-12-09T18:12:34Z",
    "tle_age_days_at_mid": 0.74
  },
  "simulation_window": {
    "start_utc": "2026-12-10T00:00:00Z",
    "end_utc": "2026-12-11T00:00:00Z"
  },
  "capacity_assumptions_snapshot": {},
  "warnings": []
}
```

### 5.5 交叉验证输出：`outputs/validation_report.csv`

```csv
window_id,station_id,main_aos_utc,ref_aos_utc,aos_diff_s,main_los_utc,ref_los_utc,los_diff_s,main_max_elev_deg,ref_max_elev_deg,max_elev_diff_deg,passed
W0001,BJ_GS,2026-12-10T01:12:05.320Z,2026-12-10T01:12:05.840Z,0.52,2026-12-10T01:21:43.480Z,2026-12-10T01:21:43.010Z,-0.47,42.63,42.61,0.02,true
```

---

## 六、CLI 用法与核心代码骨架

### 6.1 通过 `uv run` 执行的命令行接口

```bash
# 1. 生成接触窗口表、溯源元数据与 1 Hz 过境轨迹
uv run contact-gen generate \
  --config configs/stations_sample.yaml \
  --links configs/link_profiles.yaml \
  --out outputs/run_sample \
  --export-profiles

# 2. 绘制指定过境窗口的仰角曲线图（标出最低仰角线与 AOS/MAX/LOS）
uv run contact-gen plot \
  --run-dir outputs/run_sample \
  --window-id W0001 \
  --out outputs/run_sample/plots/W0001_elev.png

# 3. 用独立 sgp4 + 手写 ENU 引擎交叉验证所有窗口起止时间
uv run contact-gen validate \
  --config configs/stations_sample.yaml \
  --windows outputs/run_sample/windows.csv \
  --max-time-diff-s 2.0 \
  --out outputs/run_sample/validation_report.csv

# 4. 运行自动化测试与静态检查
uv run pytest -v
uv run ruff check src tests
```

### 6.2 主引擎边界截断与窗口提取骨架（`src/contact_gen/geometry.py`）

```python
from datetime import datetime, timezone
from skyfield.api import EarthSatellite, load, wgs84


def compute_raw_passes(
    sat: EarthSatellite,
    lat_deg: float,
    lon_deg: float,
    alt_m: float,
    min_elev_deg: float,
    start_dt: datetime,
    end_dt: datetime,
):
    ts = load.timescale(builtin=True)
    t0 = ts.from_datetime(start_dt.astimezone(timezone.utc))
    t1 = ts.from_datetime(end_dt.astimezone(timezone.utc))
    gs = wgs84.latlon(lat_deg, lon_deg, elevation_m=alt_m)

    def elev_at(t) -> float:
        alt, _, _ = (sat - gs).at(t).altaz()
        return float(alt.degrees)

    times, events = sat.find_events(gs, t0, t1, altitude_degrees=min_elev_deg)

    passes = []
    cur_start, trunc_start = None, False

    if elev_at(t0) >= min_elev_deg:
        cur_start, trunc_start = t0, True

    for t, ev in zip(times, events):
        if ev == 0:  # rise (AOS)
            cur_start, trunc_start = t, False
        elif ev == 2 and cur_start is not None:  # set (LOS)
            passes.append((cur_start, t, trunc_start, False))
            cur_start, trunc_start = None, False

    if cur_start is not None and elev_at(t1) >= min_elev_deg:
        passes.append((cur_start, t1, trunc_start, True))

    return passes, gs, ts
```

---

## 七、测试矩阵与四周开发计划

### 7.1 自动化测试矩阵（`uv run pytest`）
1. **容量手算核对测试**：构造固定 300s 虚拟过境轨迹（12°/30°/12° 分段，15s 建链、5s 断链，效率 0.9），断言 `constant_rate` 与 `elevation_step_amc` 字节数与手算值完全一致。
2. **极短过境测试**：窗口时长 10s 但 `setup_overhead_s = 15s`，断言 `effective_tx_s == 0.0` 且 `capacity_bytes == 0`。
3. **仿真边界截断测试**：故意将 `start_utc` 或 `end_utc` 设在已知过境内部，断言 `truncated_start` / `truncated_end` 标记为 `True` 且起止时刻精确对齐边界。
4. **多站重叠标注测试**：构造两个地理邻近地面站，断言对同一过境的交叉窗口被归入同一 `overlap_group_id`。
5. **UTC 与排序契约测试**：断言所有 UTC 字段以 `Z` 结尾、`aos_epoch < los_epoch`、整表按 `aos_epoch` 升序排列。
6. **双引擎交叉验证测试**：在固定 TLE 的 24 小时全量窗口上对比 `Skyfield` 与 `原生 sgp4 + 手写 ENU`，断言窗口配对率 100%、AOS/LOS 时间差均 `< 2.0s`、最大仰角差 `< 0.05°`。

### 7.2 四周里程碑规划

| 周次 | 实施重点 | 阶段交付物 |
| :--- | :--- | :--- |
| **第 1 周** | 用 `uv` 初始化项目，固定 1 份公开 TLE 样例，打通单站 24 小时窗口计算与仰角曲线绘图 | 可现场演示的单站 1 天接触窗口表 + 1 张过站仰角曲线图 |
| **第 2 周** | 完成 `generate` CLI、多地面站配置、独立 `link_profiles.yaml`（恒定 + AMC 阶梯模型）、边界截断与多站重叠标注 | 完整接触窗口生成工具 + 独立链路配置样例 |
| **第 3 周** | 实现独立 `sgp4 + 手写 ENU` 验证引擎与 `validate` CLI，辅以 3–5 个窗口的外部公开预报抽查核对 | `validation_report.csv` + 外部预报抽查对比记录 |
| **第 4 周** | 补齐 `metadata.json` 溯源体系、`pytest` 测试矩阵、`scripts/run_reproduce.sh`、下游读取示例与 `README.md`，锁定 `uv.lock` | 完整自包含提交包（他人 `uv sync --frozen` 可一键离线复现） |
