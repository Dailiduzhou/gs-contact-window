"""Readers and writers for the public contact-gen run directory."""

import csv
import json
import os
import re
import subprocess
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import TypeVar

from .models import (
    ContactWindowRecord,
    MetadataRecord,
    SchemaModel,
    TrajectorySample,
    ValidationRow,
    format_utc_iso,
)

Row = TypeVar("Row", bound=SchemaModel)


def _write_csv(path: Path, schema: type[Row], rows: Iterable[Row]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(
            stream, fieldnames=list(schema.model_fields), lineterminator="\n"
        )
        writer.writeheader()
        for record in rows:
            row = record.model_dump()
            for key, value in row.items():
                if isinstance(value, datetime):
                    row[key] = format_utc_iso(value)
                elif isinstance(value, bool):
                    row[key] = str(value).lower()
            writer.writerow(row)


def _read_csv(path: Path, schema: type[Row]) -> list[Row]:
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != list(schema.model_fields):
            raise ValueError(f"Unexpected column header in {path}")
        return [schema.model_validate(row) for row in reader]


def export_windows_csv(path: Path, windows: Iterable[ContactWindowRecord]) -> None:
    ordered = sorted(windows, key=lambda w: (w.aos_epoch, w.station_id))
    _write_csv(path, ContactWindowRecord, ordered)


def load_windows_csv(path: Path) -> list[ContactWindowRecord]:
    windows = _read_csv(path, ContactWindowRecord)
    if len({w.window_id for w in windows}) != len(windows):
        raise ValueError(f"Duplicate window_id in {path}")
    return windows


def pass_profile_path(run_dir: Path, window_id: str) -> Path:
    if not window_id or Path(window_id).name != window_id:
        raise ValueError(f"Invalid window ID {window_id!r}")
    return run_dir / "passes" / f"{window_id}.csv"


def export_pass_profiles(
    run_dir: Path, profiles: Mapping[str, Sequence[TrajectorySample]]
) -> None:
    for window_id, samples in profiles.items():
        _write_csv(pass_profile_path(run_dir, window_id), TrajectorySample, samples)
    for path in (run_dir / "passes").glob("W*.csv"):
        if re.fullmatch(r"W[0-9]{4,}", path.stem) and path.stem not in profiles:
            path.unlink()


def load_pass_profile(path: Path) -> list[TrajectorySample]:
    return _read_csv(path, TrajectorySample)


def git_commit() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def export_metadata_json(path: Path, metadata: MetadataRecord) -> None:
    data = metadata.model_dump(mode="json")
    orbit_path = Path(metadata.orbit_input.file).resolve()
    data["orbit_input"]["file"] = Path(os.path.relpath(orbit_path)).as_posix()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def export_validation_report_csv(path: Path, rows: Iterable[ValidationRow]) -> None:
    _write_csv(
        path, ValidationRow, sorted(rows, key=lambda r: (r.main_aos_utc, r.station_id))
    )
