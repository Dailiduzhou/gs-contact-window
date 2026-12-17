"""Plot the earliest independently validated pass on each UTC acquisition date."""

import argparse
import csv
import subprocess
from datetime import date
from pathlib import Path

from contact_gen.exporter import load_windows_csv
from contact_gen.models import ValidationRow


def representatives(run_dir: Path) -> dict[date, str]:
    with (run_dir / "validation_report.csv").open(encoding="utf-8", newline="") as f:
        rows = (ValidationRow.model_validate(row) for row in csv.DictReader(f))
        passed = {
            (r.window_id, r.station_id, r.main_aos_utc, r.main_los_utc)
            for r in rows
            if r.passed
        }

    windows = load_windows_csv(run_dir / "windows.csv")
    selected: dict[date, str] = {}
    for w in sorted(windows, key=lambda w: (w.aos_utc, w.window_id)):
        if (w.window_id, w.station_id, w.aos_utc, w.los_utc) in passed:
            selected.setdefault(w.aos_utc.date(), w.window_id)
    missing = {w.aos_utc.date() for w in windows} - selected.keys()
    if missing:
        raise ValueError(f"No passing window for {min(missing)} UTC")
    return selected


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path)
    run_dir = parser.parse_args().run_dir
    for day, (when, window_id) in enumerate(representatives(run_dir).items(), 1):
        out = run_dir / "plots" / f"spot_check_day{day}.png"
        subprocess.run(
            [
                "contact-gen",
                "plot",
                "--run-dir",
                run_dir,
                "--window-id",
                window_id,
                "--out",
                out,
            ],
            check=True,
        )
        print(when, window_id, out.name, flush=True)


if __name__ == "__main__":
    main()
