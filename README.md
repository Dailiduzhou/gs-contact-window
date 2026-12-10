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
```

Use `plot --window-id W0001` to select a specific pass. The default is the pass with the highest elevation. Use a separate run directory for each configuration. To supply a different orbit, set the file, NORAD ID, source name and format (`tle` or `omm_json`) in the stations YAML. Relative orbit paths resolve from that YAML's directory.

## Outputs

| File | Contents |
| --- | --- |
| `windows.csv` | One row per geometric pass, ordered by AOS epoch then station ID. The 19 columns cover IDs, UTC acquisition/peak/loss times, Unix time bounds, duration, effective transmission time, elevation and range, link profile, payload bytes, average bps, truncation flags, and overlap group. |
| `passes/<window_id>.csv` | Optional trajectory with `time_utc,epoch_s,elev_deg,az_deg,slant_range_km,instant_effective_bps`. Samples include both pass endpoints and use the configured step (default 1 s). |
| `metadata.json` | Schema and tool versions, generation UTC, Git revision, geometry assumptions, orbit source/hash/epoch/age, simulation bounds, link profile snapshot, and structured warnings. |
| `validation_report.csv` | Window and station IDs, main/reference AOS and LOS times and signed differences (reference minus main, seconds), both peak elevations, absolute peak difference in degrees, and `passed`. |
| `plots/highest_elev.png` | UTC elevation curve with the station threshold and AOS, TCA, and LOS markers. |

The orbit file path in `metadata.json` is relative to the working directory where you ran `generate`. UTC timestamps end in `Z`. CSV booleans are `true` or `false`. Short passes stay in the window table with zero capacity when setup and teardown consume the available time. Average bitrate uses the entire geometric duration. The complete field order and types appear in [SPEC.md](SPEC.md#4-输出契约).

## Offline limitations

Predictions use the supplied orbital elements and Skyfield's built-in timescale. They exclude atmospheric refraction. Metadata records a warning when the simulation midpoint is more than 14 days from the element epoch. Both engines use SGP4. The independent geometry calculation approximates UT1 with UTC, and the primary engine measures peak elevation on the configured sampling grid.

Capacity is a link-profile estimate. Constant-rate and midpoint elevation-step models account for setup, teardown, and protocol efficiency. They omit weather, interference, and competition between overlapping stations. Validation exits nonzero on incomplete pairing, a timing difference reaching the configured tolerance, or a peak elevation difference reaching 0.05°.
