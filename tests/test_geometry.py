import csv
import json
from datetime import datetime, timedelta
from itertools import pairwise

import pytest
import yaml
from typer.testing import CliRunner

from contact_gen.cli import app
from contact_gen.exporter import export_windows_csv
from contact_gen.geometry import _assign_ids, generate_windows
from contact_gen.models import SimulationConfig
from contact_gen.validator import find_reference_passes, load_satrec


def test_window_order_and_utc_export(sample, tmp_path):
    _, _, windows, profiles = sample
    path = tmp_path / "windows.csv"
    export_windows_csv(path, reversed(windows))
    with path.open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    order = [(float(r["aos_epoch"]), r["station_id"]) for r in rows]
    assert order == sorted(order)
    assert len(rows) == len(profiles) == len(windows) > 1
    for i, (row, w) in enumerate(zip(rows, windows, strict=True), 1):
        assert row["window_id"] == w.window_id == f"W{i:04d}"
        assert float(row["aos_epoch"]) < float(row["los_epoch"])
        for key in ("aos_utc", "tca_utc", "los_utc"):
            assert row[key].endswith("Z")
            assert datetime.fromisoformat(row[key]) == getattr(w, key)
        points = profiles[w.window_id]
        assert (points[0].time_utc, points[-1].time_utc) == (w.aos_utc, w.los_utc)
        assert max(p.elev_deg for p in points) == w.max_elev_deg
        assert min(p.slant_range_km for p in points) == w.min_slant_range_km
        assert all(p.instant_effective_bps == 0 for p in points)
        gaps = [(b.time_utc - a.time_utc).total_seconds() for a, b in pairwise(points)]
        assert all(dt == 1 for dt in gaps[:-1]) and 0 < gaps[-1] <= 1


@pytest.mark.parametrize(
    "start_inside,end_inside",
    [(False, False), (True, False), (False, True), (True, True)],
)
def test_clipped_passes_and_adjacent_stations(sample, start_inside, end_inside):
    config, orbit, windows, _ = sample
    w = next(w for w in windows if not w.truncated_start and not w.truncated_end)
    station = next(s for s in config.stations if s.station_id == w.station_id)
    adjacent = station.model_copy(
        update={"station_id": "nearby", "lon_deg": station.lon_deg + 0.01}
    )
    delta = timedelta(seconds=15.25)
    sim = SimulationConfig(
        start_utc=w.aos_utc + (delta if start_inside else -delta),
        end_utc=w.los_utc + (-delta if end_inside else delta),
        sample_step_s=2.5,
    )
    main, profiles = generate_windows(orbit, sim, [adjacent, station])
    assert [m.overlap_group_id for m in main] == ["OV001", "OV001"]
    if start_inside:
        assert [m.station_id for m in main] == [station.station_id, adjacent.station_id]
        assert [m.window_id for m in main] == ["W0001", "W0002"]
    refs = find_reference_passes(load_satrec(config.orbit), station, sim)
    assert len(refs) == 1
    for p in [*main, *refs]:
        assert (p.truncated_start, p.truncated_end) == (start_inside, end_inside)
        if start_inside:
            assert p.aos_epoch == sim.start_utc.timestamp()
        else:
            assert p.aos_epoch > sim.start_utc.timestamp()
        if end_inside:
            assert p.los_epoch == sim.end_utc.timestamp()
        else:
            assert p.los_epoch < sim.end_utc.timestamp()
    for window in main:
        points = profiles[window.window_id]
        assert (points[0].time_utc, points[-1].time_utc) == (
            window.aos_utc,
            window.los_utc,
        )


@pytest.mark.parametrize("stray_rise", [False, True])
def test_visible_interval_with_fractional_last_step(sample, monkeypatch, stray_rise):
    config, orbit, windows, _ = sample
    w = windows[0]
    station = next(s for s in config.stations if s.station_id == w.station_id)
    start = w.aos_utc + timedelta(seconds=5)
    sim = SimulationConfig(
        start_utc=start,
        end_utc=start + timedelta(milliseconds=125),
        sample_step_s=0.0624999,
    )
    if stray_rise:
        ts = orbit.satellite.epoch.ts
        times = ts.from_datetimes([start + timedelta(milliseconds=1)])
        monkeypatch.setattr(
            orbit.satellite, "find_events", lambda *a, **kw: (times, [0])
        )
    (w,), profiles = generate_windows(orbit, sim, [station])
    assert w.truncated_start and w.truncated_end
    assert [s.time_utc for s in profiles[w.window_id]] == [
        start,
        start + timedelta(seconds=0.0625),
        sim.end_utc,
    ]
    (ref,) = find_reference_passes(load_satrec(config.orbit), station, sim)
    assert ref.truncated_start and ref.truncated_end
    assert (ref.aos_epoch, ref.los_epoch) == (
        start.timestamp(),
        sim.end_utc.timestamp(),
    )


def test_overlap_chain_and_touching_endpoints(sample):
    template = sample[2][0]
    # The third window overlaps the first but not the second, then extends
    # the group to a fourth window that does not overlap the first.
    intervals = [(0, 8), (1, 3), (5, 10), (9, 11), (11, 12), (14, 22), (17, 25)]
    windows = [
        template.model_copy(
            update={"aos_epoch": a, "los_epoch": b, "overlap_group_id": ""}
        )
        for a, b in intervals
    ]
    _assign_ids(windows)
    assert [w.overlap_group_id for w in windows] == ["OV001"] * 4 + [
        "",
        "OV002",
        "OV002",
    ]


def test_stale_epoch_written_to_metadata(sample, config_path, tmp_path):
    cfg, orbit, _, _ = sample
    data = cfg.model_dump(mode="json")
    start = orbit.metadata.tle_epoch_utc + timedelta(days=15)
    data["simulation"] = {"start_utc": start, "end_utc": start + timedelta(seconds=10)}
    path = tmp_path / "stale.yaml"
    path.write_text(yaml.safe_dump(data))
    result = CliRunner().invoke(
        app,
        [
            "generate",
            "--config",
            str(path),
            "--links",
            str(config_path.with_name("link_profiles.yaml")),
            "--out",
            str(tmp_path),
        ],
    )
    assert result.exit_code == 0, result.output
    metadata = json.loads((tmp_path / "metadata.json").read_text())
    (warning,) = [w for w in metadata["warnings"] if w["code"] == "orbit_epoch_age"]
    age = metadata["orbit_input"]["tle_age_days_at_mid"]
    assert age == pytest.approx(15 + 5 / 86400)
    assert warning["message"]
    assert warning["details"] == {
        "norad_id": cfg.orbit.norad_id,
        "tle_age_days_at_mid": age,
    }
