#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export UV_OFFLINE=1
run=${OUT_DIR:-outputs/run_sample}
config=${CONFIG:-configs/stations_sample.yaml}

uv run --frozen contact-gen generate --config "$config" --links configs/link_profiles.yaml --out "$run" --export-profiles
uv run --frozen contact-gen plot --run-dir "$run" --out "$run/plots/highest_elev.png"
uv run --frozen contact-gen validate --config "$config" --windows "$run/windows.csv" --out "$run/validation_report.csv"
uv run --frozen scripts/plot_spot_checks.py "$run"
uv run --frozen ruff check src tests
uv run --frozen pytest -v
