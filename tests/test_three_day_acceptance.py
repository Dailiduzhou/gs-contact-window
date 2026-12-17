"""Exercise the archived ISS pass exports for three consecutive UTC days."""

import csv
import json
import os
import subprocess
from datetime import datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from math import floor
from pathlib import Path

import pytest
import yaml
from matplotlib.image import imread
from typer.testing import CliRunner

from contact_gen.cli import app
from contact_gen.models import load_stations_config

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "configs/stations_iss_bj_3d.yaml"
LINKS = ROOT / "configs/link_profiles.yaml"
TLE = ROOT / "data/samples/sample_leo.tle"
PROFILE = "x_band_const_5mbps"
START = "2023-04-06T00:00:00Z"
END = "2023-04-09T00:00:00Z"
DAYS = ["2023-04-06", "2023-04-07", "2023-04-08"]


def invoke(*args):
    result = CliRunner().invoke(app, list(map(str, args)), catch_exceptions=False)
    assert result.exit_code == 0, result.output


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


@pytest.fixture(scope="module")
def run_dir(tmp_path_factory):
    out = tmp_path_factory.mktemp("iss_bj")
    invoke(
        "generate",
        "--config",
        CONFIG,
        "--links",
        LINKS,
        "--out",
        out,
        "--export-profiles",
    )
    return out


@pytest.fixture(scope="module")
def windows(run_dir):
    return read_csv(run_dir / "windows.csv")


def test_three_day_config():
    cfg = load_stations_config(CONFIG)
    sim = cfg.simulation
    assert sim.start_utc == datetime.fromisoformat(START)
    assert sim.end_utc == datetime.fromisoformat(END)
    assert (sim.end_utc - sim.start_utc).total_seconds() == 259200
    assert sim.sample_step_s == 1
    raw = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    assert not Path(raw["orbit"]["file"]).is_absolute()
    assert cfg.orbit.file == TLE
    assert (cfg.orbit.format, cfg.orbit.norad_id) == ("tle", 25544)
    (station,) = cfg.stations
    assert station.station_id == "BJ_GS"
    assert (station.lat_deg, station.lon_deg, station.alt_m) == (39.9615, 116.3581, 50)
    assert station.min_elevation_deg == 10
    assert station.link_profile == PROFILE


def test_windows_and_capacity(windows):
    assert windows
    assert len(windows[0]) == 19
    assert "scenario_id" not in windows[0]
    assert len({w["window_id"] for w in windows}) == len(windows)
    assert sorted({w["aos_utc"][:10] for w in windows}) == DAYS
    keys = [(float(w["aos_epoch"]), w["station_id"]) for w in windows]
    assert keys == sorted(keys)
    start = datetime.fromisoformat(START)
    end = datetime.fromisoformat(END)
    for w in windows:
        assert w["station_id"] == "BJ_GS"
        assert w["norad_id"] == "25544"
        assert w["link_profile"] == PROFILE
        assert float(w["min_elev_threshold_deg"]) == 10
        assert 10 <= float(w["max_elev_deg"]) <= 90
        times = w["aos_utc"], w["tca_utc"], w["los_utc"]
        assert all(t.endswith("Z") for t in times)
        aos, tca, los = map(datetime.fromisoformat, times)
        assert start <= aos <= tca <= los <= end
        assert float(w["aos_epoch"]) == aos.timestamp()
        assert float(w["los_epoch"]) == los.timestamp()
        assert float(w["aos_epoch"]) < float(w["los_epoch"])

        # Avoid subtracting large binary floats before rounding down to bytes.
        duration = Decimal(w["los_epoch"]) - Decimal(w["aos_epoch"])
        effective = max(Decimal(0), duration - 15 - 5)
        assert float(w["duration_s"]) == pytest.approx(float(duration), abs=1e-6)
        assert float(w["effective_tx_s"]) == float(effective)
        assert int(w["capacity_bytes"]) == floor(
            effective * 5_000_000 / 8 * Decimal("0.90")
        )


def test_short_clipped_pass_retained(windows, tmp_path):
    cfg = load_stations_config(CONFIG).model_dump(mode="json")
    peak = datetime.fromisoformat(windows[0]["tca_utc"])
    cfg["simulation"].update(
        start_utc=peak - timedelta(seconds=5), end_utc=peak + timedelta(seconds=5)
    )
    config = tmp_path / "short.yaml"
    config.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    invoke("generate", "--config", config, "--links", LINKS, "--out", tmp_path)
    (row,) = read_csv(tmp_path / "windows.csv")
    assert row["truncated_start"] == row["truncated_end"] == "true"
    assert float(row["duration_s"]) == 10
    assert float(row["effective_tx_s"]) == int(row["capacity_bytes"]) == 0


def test_orbit_and_link_provenance(run_dir):
    meta = json.loads((run_dir / "metadata.json").read_text(encoding="utf-8"))
    assert meta["simulation_window"] == {"start_utc": START, "end_utc": END}
    orbit = meta["orbit_input"]
    assert orbit["norad_id"] == 25544
    assert Path(orbit["file"]).resolve() == TLE
    assert orbit["sha256"] == sha256(TLE.read_bytes()).hexdigest()
    assert orbit["tle_epoch_utc"] == "2023-04-06T04:31:22.156036Z"
    assert meta["warnings"] == []
    assert meta["geometry_source"]["refraction"] == "none (geometric elevation)"
    snapshot = meta["capacity_assumptions_snapshot"]
    assert snapshot == yaml.safe_load(LINKS.read_text(encoding="utf-8"))
    link = snapshot["profiles"][PROFILE]
    assert link["model"] == "constant_rate"
    assert (link["setup_overhead_s"], link["teardown_overhead_s"]) == (15, 5)
    assert (link["effective_rate_bps"], link["protocol_efficiency"]) == (5_000_000, 0.9)


@pytest.fixture(scope="module")
def report(run_dir):
    path = run_dir / "validation_report.csv"
    invoke(
        "validate",
        "--config",
        CONFIG,
        "--windows",
        run_dir / "windows.csv",
        "--out",
        path,
    )
    return read_csv(path)


def test_independent_pairing(windows, report):
    assert report
    for w, row in zip(windows, report, strict=True):
        assert row["window_id"] == w["window_id"]
        assert row["station_id"] == w["station_id"]
        assert row["main_aos_utc"] == w["aos_utc"]
        assert row["main_los_utc"] == w["los_utc"]
        assert row["main_max_elev_deg"] == w["max_elev_deg"]
        assert row["passed"] == "true"
        assert abs(float(row["aos_diff_s"])) < 2
        assert abs(float(row["los_diff_s"])) < 2
        assert abs(float(row["max_elev_diff_deg"])) < 0.05


def test_daily_spot_checks(run_dir, windows, report):
    result = subprocess.run(
        ["uv", "run", "--frozen", "scripts/plot_spot_checks.py", run_dir],
        cwd=ROOT,
        env={**os.environ, "UV_OFFLINE": "1"},
        text=True,
        stdout=subprocess.PIPE,
        check=True,
    )
    passed = {r["window_id"] for r in report if r["passed"] == "true"}
    expected = []
    for i, day in enumerate(DAYS, 1):
        window = min(
            (w for w in windows if w["aos_utc"].startswith(day)),
            key=lambda w: (float(w["aos_epoch"]), w["window_id"]),
        )
        wid = window["window_id"]
        assert wid in passed
        points = read_csv(run_dir / "passes" / f"{wid}.csv")
        assert points[0]["time_utc"] == window["aos_utc"]
        assert points[-1]["time_utc"] == window["los_utc"]
        epochs = [Decimal(p["epoch_s"]) for p in points]
        assert all(t == epochs[0] + j for j, t in enumerate(epochs[:-1]))
        assert 0 < epochs[-1] - epochs[-2] <= 1
        peak = max(points, key=lambda p: float(p["elev_deg"]))
        assert peak["time_utc"] == window["tca_utc"]
        assert peak["elev_deg"] == window["max_elev_deg"]
        filename = f"spot_check_day{i}.png"
        image = imread(run_dir / "plots" / filename)
        assert image.min() < image.max()
        expected.append(f"{day} {wid} {filename}")
    assert result.stdout.splitlines() == expected
