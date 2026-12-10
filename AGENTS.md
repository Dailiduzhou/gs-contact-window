# AGENTS.md

Guidelines for AI coding agents working in `gs-contact-window` (Ground Station Contact Window Generator).

## 1. Project Overview & Source of Truth

- **Goal**: Build an offline Python CLI tool (`contact-gen`) that computes satellite-to-ground-station contact windows from public orbital elements (TLE / OMM JSON), estimates downlink byte capacity using independently configured link profiles, plots elevation passes, and cross-validates pass timings with an independent SGP4 + geometry implementation.
- **Specification**: Read `technical_design.md` before making architectural, mathematical, or schema changes. It is the canonical reference for directory layout, formulas, YAML configs, `windows.csv` / `metadata.json` / `validation_report.csv` schemas, CLI flags, and milestones.
- **Repo Layout**: Standard `uv` `src`-layout (`src/contact_gen/`, `configs/`, `data/samples/`, `scripts/`, `tests/`, `outputs/`). If the Python package has not been scaffolded yet, initialize it strictly according to `technical_design.md` Sections 2–3.

## 2. Environment & Toolchain (`uv` Only)

- Manage Python versions, virtual environments, dependencies, and commands exclusively with **`uv`**. Do not use `pip`, `poetry`, `conda`, or bare system `python`.
- Target Python `>=3.11` (pinned in `.python-version`) and keep `pyproject.toml` + `uv.lock` synchronized.
- Common commands:
  ```bash
  uv sync --frozen                       # Reproduce locked environment
  uv add <pkg>                           # Add runtime dependency
  uv add --dev <pkg>                     # Add dev dependency
  uv run contact-gen generate --help     # Run CLI
  uv run pytest -v                       # Run test suite
  uv run ruff check src tests            # Lint
  uv run ruff format --check src tests   # Format check
  ```

## 3. Architecture & Strict Module Boundaries

Keep each module under `src/contact_gen/` focused on a single responsibility:

| Module | Responsibility |
| :--- | :--- |
| `models.py` | Pydantic models for configs (`stations`, `link_profiles`), pass records, metadata, and validation rows |
| `orbit.py` | TLE (2LE/3LE) checksum validation, CelesTrak OMM JSON loading, epoch age warning (>14 days), SGP4 error handling |
| `geometry.py` | Primary Skyfield/WGS84 pass finder, start/end boundary truncation, 1 Hz trajectory sampling, multi-station overlap grouping |
| `capacity.py` | Link capacity calculation (`constant_rate`, `elevation_step_amc`) decoupled from orbital propagation |
| `validator.py` | Independent verification engine (`sgp4.api.Satrec` + explicit TEME → ECEF → ENU math + bisection root finding) |
| `exporter.py` | Deterministic export of `windows.csv`, `passes/*.csv`, `metadata.json`, and `validation_report.csv` |
| `plotter.py` | Non-interactive Matplotlib pass elevation plots (`UTC time` vs `elevation`, threshold line, AOS/MAX/LOS markers) |
| `cli.py` | Typer CLI entrypoint (`contact-gen`) with `generate`, `plot`, and `validate` subcommands |

### Mandatory Decoupling Rules
1. **`capacity.py` must never import `skyfield` or `sgp4`.** It operates strictly on pass time bounds, sampled `(time, elev_deg)` profiles, and link profile models.
2. **`validator.py` must never import `skyfield`.** It must stay mathematically and code-wise independent from the primary `geometry.py` engine.
3. **`plotter.py` must use a headless-safe Matplotlib backend** (e.g., `Agg`) so plotting works in CI and headless Linux environments.

## 4. Non-Negotiable Engineering Invariants

- **100% Offline Determinism**:
  - Always use `skyfield.api.load.timescale(builtin=True)`.
  - Never load `de421.bsp` or allow implicit network fetches (e.g., EOP downloads or live CelesTrak HTTP calls) inside library code or tests. All sample orbital inputs live under `data/samples/`.
- **UTC Everywhere**:
  - Reject or explicitly normalize naive datetimes; all internal timestamps and outputs are UTC.
  - ISO-8601 timestamps in CSV/JSON must end with `Z`.
  - Guarantee `aos_epoch < los_epoch` and sort `windows.csv` ascending by `aos_epoch` (tie-break deterministically by `station_id`).
- **Geometric Elevation Standard**:
  - Compute pure geometric elevation (no optical atmospheric refraction) and record `"refraction": "none (geometric elevation)"` in `metadata.json`.
- **Edge Cases Must Be Explicit**:
  - Simulation boundary truncation (`truncated_start`, `truncated_end`, and full-interval visibility).
  - Short passes where `duration_s <= setup_overhead_s + teardown_overhead_s`: emit `effective_tx_s = 0.0` and `capacity_bytes = 0` without dropping the geometric pass row.
  - Multi-station simultaneous visibility for the same satellite: assign shared `overlap_group_id`.
  - Non-zero SGP4 propagation error codes: capture and surface explicitly in logs/`metadata.json` instead of failing silently.
  - TLE epoch older/newer than simulation midpoint by >14 days: record a structured warning in `metadata.json`.
- **Stable Downstream Contract**:
  - Treat the column names, order, and types of `windows.csv` and provenance keys of `metadata.json` (`schema_version`, `geometry_source`, `orbit_input.sha256`, `capacity_assumptions_snapshot`, `warnings`) as a public contract consumed by downstream simulation/replay tools. Do not break them without updating `technical_design.md` and tests together.

## 5. Testing & Verification Checklist

Before concluding any implementation task:
1. Run `uv run ruff check src tests` and ensure zero warnings/errors.
2. Run `uv run pytest -v` and ensure all tests pass offline.
3. Maintain tests covering all critical invariants:
   - Exact match against hand-calculated byte capacities (`constant_rate` and `elevation_step_amc`).
   - Short-pass zero-capacity edge case.
   - Start/end simulation window truncation.
   - Multi-station overlap grouping.
   - UTC formatting and ascending sort contract.
   - Dual-engine cross-validation on a fixed 24-hour TLE sample: 100% pass pairing, `|aos_diff_s| < 2.0`, `|los_diff_s| < 2.0`, and `|max_elev_diff_deg| < 0.05`.
4. Whenever CLI flags, configs, or outputs change, verify `scripts/run_reproduce.sh` (once present) runs cleanly from scratch and keep `README.md` accurate.

## 6. Code Style & Hygiene

- Use type annotations across `src/contact_gen/` and validate all YAML configs with Pydantic v2 models.
- Keep functions small, pure where possible, and free of hardcoded absolute paths (resolve config/data paths relative to config file or CLI arguments).
- Do not commit temporary virtualenvs (`.venv/`), caches (`__pycache__/`, `.pytest_cache/`, `.ruff_cache/`), or ad-hoc debug files; keep `data/samples/` and intentional reproducible outputs clean and minimal.
