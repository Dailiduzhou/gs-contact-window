import csv
from collections import Counter
from datetime import datetime

import pytest

from contact_gen.validator import validate_windows


def test_full_day(sample):
    config, _, windows, _ = sample
    assert (
        config.simulation.end_utc - config.simulation.start_utc
    ).total_seconds() == 86400
    rows = validate_windows(config, windows)
    assert [(r.window_id, r.station_id) for r in rows] == [
        (w.window_id, w.station_id) for w in windows
    ]
    counts = Counter(r.station_id for r in rows)
    assert counts["BJ_GS"] > 1 and counts["KS_GS"] > 1
    assert all(
        r.passed
        and abs(r.aos_diff_s) < 2
        and abs(r.los_diff_s) < 2
        and abs(r.max_elev_diff_deg) < 0.05
        for r in rows
    )


def test_unmatched_main_and_reference_reported(sample):
    config, _, windows, _ = sample
    with pytest.raises(ValueError) as exc:
        validate_windows(config, [windows[0], *windows[:-1]])
    assert f"unmatched main {windows[0].window_id}" in str(exc.value)
    assert f"unmatched reference at {windows[-1].station_id}" in str(exc.value)


def test_external_predict_spot_check(sample):
    config, orbit, windows, _ = sample
    assert (
        orbit.metadata.sha256
        == "6b0acaae84bb01777eea2736636dadd00bd177e773d6885d6c7b2d5ac2febdc7"
    )
    path = config.orbit.file.with_name("pypredict_spot_check.csv")
    with path.open(newline="") as stream:
        refs = list(csv.DictReader(stream))
    assert len(refs) == 4
    matched = set()
    for ref in refs:
        aos = datetime.fromisoformat(ref["aos_utc"])
        (w,) = [
            w
            for w in windows
            if w.station_id == ref["station_id"]
            and abs((w.aos_utc - aos).total_seconds()) < 2
        ]
        for field in ("tca_utc", "los_utc"):
            delta = getattr(w, field) - datetime.fromisoformat(ref[field])
            assert abs(delta.total_seconds()) < 2
        assert abs(w.max_elev_deg - float(ref["max_elev_deg"])) < 0.05
        matched.add(w.window_id)
    assert len(matched) == 4
