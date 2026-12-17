# Ground station contact windows

`contact-gen` predicts when a satellite rises above each station's minimum geometric elevation and estimates the payload bytes available during each pass. The sample covers Beijing (`BJ_GS`) and Kashi (`KS_GS`) on `2023-04-06` UTC using the archived ISS TLE for NORAD 25544 in `data/samples/sample_leo.tle`, cross-checked against both the built-in independent SGP4/ENU engine and external `pypredict` spot-check records in `data/samples/pypredict_spot_check.csv`.

## Reproduce the sample

From the repository root, install the locked environment and run the offline pipeline.

```bash
uv sync --frozen
./scripts/run_reproduce.sh
```

Initial setup requires the locked dependencies and pinned Python to be installed, cached, or available for download. The script runs generation, plotting, independent validation, Ruff, and pytest offline. It writes the sample run under `outputs/run_sample/`.

To run each command separately:

```bash
run=outputs/run_sample
uv run --frozen contact-gen generate --config configs/stations_sample.yaml \
  --links configs/link_profiles.yaml --out "$run" --export-profiles
uv run --frozen contact-gen plot --run-dir "$run" --out "$run/plots/highest_elev.png"
uv run --frozen contact-gen validate --config configs/stations_sample.yaml \
  --windows "$run/windows.csv" --max-time-diff-s 2.0 --out "$run/validation_report.csv"
uv run --frozen scripts/plot_spot_checks.py "$run"
```

Use `plot --window-id W0001` to select a specific pass. The default is the pass with the highest elevation. Use a separate run directory for each configuration. To supply a different orbit, set the file, NORAD ID, source name and format (`tle` or `omm_json`) in the stations YAML. Relative orbit paths resolve from that YAML's directory.

## Three-day ISS/Beijing acceptance

Run the same offline pipeline from the repository root with the locked environment installed.

```bash
CONFIG=configs/stations_iss_bj_3d.yaml OUT_DIR=outputs/run_iss_bj_3d ./scripts/run_reproduce.sh
```

The [station configuration](configs/stations_iss_bj_3d.yaml) covers `2023-04-06T00:00:00Z` through `2023-04-09T00:00:00Z` (259,200 seconds) with 1-second sampling. It uses the [frozen ISS TLE](data/samples/sample_leo.tle) for NORAD 25544, epoch `2023-04-06T04:31:22.156036Z`. The only station is `BJ_GS` (39.9615° N, 116.3581° E, 50 m altitude), with a 10.0° minimum geometric elevation.

The [window table](outputs/run_iss_bj_3d/windows.csv) contains **17 geometric predictions**. The [independent SGP4/ENU report](outputs/run_iss_bj_3d/validation_report.csv) paired and passed all 17. Maximum absolute differences were **0.198129177 s** at AOS, **0.101184845 s** at LOS and **0.004752313°** at peak elevation. The four external `pypredict` checks still cover the original one-day sample only.

For each UTC date, the script plots the earliest AOS with a matching `passed=true` report row. It breaks ties by lexicographically smallest `window_id`.

| AOS date (UTC) | Windows | Representative plot | AOS (UTC) |
| --- | ---: | --- | --- |
| 2023-04-06 | 6 | [W0001](outputs/run_iss_bj_3d/plots/spot_check_day1.png) | 02:45:02.631476Z |
| 2023-04-07 | 6 | [W0007](outputs/run_iss_bj_3d/plots/spot_check_day2.png) | 01:58:14.812387Z |
| 2023-04-08 | 5 | [W0013](outputs/run_iss_bj_3d/plots/spot_check_day3.png) | 02:45:03.298461Z |

[W0017](outputs/run_iss_bj_3d/plots/highest_elev.png) reached the highest elevation at 83.87°. The [trajectories](outputs/run_iss_bj_3d/passes/) include every window.

### Capacity and A4 field mapping

The independent [link configuration](configs/link_profiles.yaml) sets `x_band_const_5mbps` to 5 Mbps with 15 s setup, 5 s teardown and 90% protocol efficiency. The estimated payload totals **2,681,632,650 bytes**. Actual throughput was not measured.

```text
duration_s = decimal(los_epoch) - decimal(aos_epoch)
effective_tx_s = max(0, duration_s - 15 - 5)
capacity_bytes = floor(effective_tx_s * 5_000_000 / 8 * 0.90)
```

For byte-exact checks, parse the epoch fields as decimals before subtraction. For `W0002`, using the CSV's floating-point `duration_s` gives 204,214,076 bytes. The decimal bounds give the exported 204,214,077 bytes.

A4 injects `scenario_id` once at the scenario level. The [19-column CSV](outputs/run_iss_bj_3d/windows.csv) stays unchanged. The [metadata](outputs/run_iss_bj_3d/metadata.json) records the TLE SHA256, epoch, geometry and complete link assumptions.

| A4 field | Source and interpretation |
| --- | --- |
| Scenario ID | Set `scenario_id` to `iss_25544_bj_20230406_20230409` for the entire run. |
| Window ID | `window_id` uniquely identifies a pass in this scenario and links its trajectory and report row. |
| Station | `station_id` is `BJ_GS`. |
| UTC start and end | `aos_utc` and `los_utc` are ISO-8601 strings ending in `Z`. Use `aos_epoch` and `los_epoch` for Unix seconds. |
| Payload bytes | `capacity_bytes` is the configured estimate for this window. |
| Capacity assumptions | Look up `link_profile` in `metadata.json` under `capacity_assumptions_snapshot.profiles` for rate, overheads and efficiency. |
| Geometry | Read `max_elev_deg` and `min_elev_threshold_deg` alongside `geometry_source` in `metadata.json`. Elevation excludes refraction. |

The A4 import is pending because the real loader is unavailable.

## Outputs

| File | Contents |
| --- | --- |
| `windows.csv` | One row per geometric pass, ordered by AOS epoch then station ID. The 19 columns cover IDs, UTC acquisition/peak/loss times, Unix time bounds, duration, effective transmission time, elevation and range, link profile, payload bytes, average bps, truncation flags, and overlap group. |
| `passes/<window_id>.csv` | Optional trajectory with `time_utc,epoch_s,elev_deg,az_deg,slant_range_km,instant_effective_bps`. Samples include both pass endpoints and use the configured step (default 1 s). |
| `metadata.json` | Schema and tool versions, generation UTC, Git revision, geometry assumptions, orbit source/hash/epoch/age, simulation bounds, link profile snapshot, and structured warnings. |
| `validation_report.csv` | Window and station IDs, main/reference AOS and LOS times and signed differences (reference minus main, seconds), both peak elevations, absolute peak difference in degrees, and `passed`. |
| `plots/highest_elev.png` | UTC elevation curve with the station threshold and AOS, TCA, and LOS markers. |
| `plots/spot_check_day<N>.png` | One validated pass per UTC acquisition date, numbered chronologically from 1. |

The orbit file path in `metadata.json` is relative to the working directory where you ran `generate`. UTC timestamps end in `Z`. CSV booleans are `true` or `false`. Short passes stay in the window table with zero capacity when setup and teardown consume the available time. Average bitrate uses the entire geometric duration. The complete field order and types appear in [SPEC.md](SPEC.md#4-输出契约).

## Offline limitations

Predictions use the supplied orbital elements and Skyfield's built-in timescale. They exclude atmospheric refraction. Metadata records a warning when the simulation midpoint is more than 14 days from the element epoch. Both engines use SGP4. The independent geometry calculation approximates UT1 with UTC, and the primary engine measures peak elevation on the configured sampling grid.

Capacity is a link-profile estimate. Constant-rate and midpoint elevation-step models account for setup, teardown, and protocol efficiency. They omit weather, interference, and competition between overlapping stations. Validation exits nonzero on incomplete pairing, a timing difference reaching the configured tolerance, or a peak elevation difference reaching 0.05°.
