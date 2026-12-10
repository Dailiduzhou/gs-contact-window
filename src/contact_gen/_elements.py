"""Select validated orbital elements without importing either geometry engine."""

import json
from datetime import UTC, datetime
from typing import Any

from sgp4.alpha5 import from_alpha5


def _check_line(line: str, number: int) -> None:
    if not line.startswith(f"{number} ") or len(line) != 69 or not line.isascii():
        raise ValueError(f"Expected a 69-character ASCII TLE line {number}: {line!r}")
    checksum = sum(int(c) for c in line[:68] if c.isdigit()) + line[:68].count("-")
    if line[-1] != str(checksum % 10):
        raise ValueError(f"Bad checksum on TLE line {number} for catalog {line[2:7]}")


def select_tle(raw: bytes, norad_id: int) -> tuple[str | None, str, str]:
    lines = iter(line for line in raw.decode("utf-8-sig").splitlines() if line.strip())
    selected = None
    for line in lines:
        name = None
        if not line.startswith(("1 ", "2 ")):
            name = line.removeprefix("0 ").strip()
            line = next(lines, "")
        _check_line(line, 1)
        second = next(lines, "")
        _check_line(second, 2)
        if line[2:7] != second[2:7]:
            raise ValueError(
                f"TLE lines have different NORAD IDs: {line[2:7]} / {second[2:7]}"
            )
        if from_alpha5(line[2:7]) == norad_id and selected is None:
            selected = name, line, second
    if selected is None:
        raise ValueError(f"No TLE for NORAD ID {norad_id}")
    return selected


def select_omm(raw: bytes, norad_id: int) -> dict[str, Any]:
    data = json.loads(raw)
    for fields in data if isinstance(data, list) else [data]:
        if not isinstance(fields, dict) or "NORAD_CAT_ID" not in fields:
            raise ValueError("Each OMM object must contain NORAD_CAT_ID")
        if int(str(fields["NORAD_CAT_ID"])) == norad_id:
            if fields.get("TIME_SYSTEM", "UTC") != "UTC":
                raise ValueError("OMM TIME_SYSTEM must be UTC")
            # CelesTrak's offset-free epochs denote UTC. sgp4 expects a
            # zone-free timestamp with fractional seconds even at whole seconds.
            epoch = datetime.fromisoformat(fields["EPOCH"])
            if epoch.tzinfo is not None:
                epoch = epoch.astimezone(UTC).replace(tzinfo=None)
            fields["EPOCH"] = epoch.isoformat(timespec="microseconds")
            return fields
    raise ValueError(f"No OMM for NORAD ID {norad_id}")
