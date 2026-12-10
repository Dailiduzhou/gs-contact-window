import csv
import json
import os
import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path

import pytest
import yaml
from matplotlib.figure import Figure
from sgp4.exporter import export_omm
from typer.testing import CliRunner

from contact_gen import __version__
from contact_gen.cli import app
from contact_gen.models import load_stations_config
from contact_gen.validator import load_satrec

WINDOW_COLUMNS = [
    "window_id",
    "norad_id",
    "station_id",
    "aos_utc",
    "tca_utc",
    "los_utc",
    "aos_epoch",
    "los_epoch",
    "duration_s",
    "effective_tx_s",
    "max_elev_deg",
    "min_slant_range_km",
    "min_elev_threshold_deg",
    "link_profile",
    "capacity_bytes",
    "avg_effective_bps",
    "truncated_start",
    "truncated_end",
    "overlap_group_id",
]
PROFILE_COLUMNS = [
    "time_utc",
    "epoch_s",
    "elev_deg",
    "az_deg",
    "slant_range_km",
    "instant_effective_bps",
]
REPORT_COLUMNS = [
    "window_id",
    "station_id",
    "main_aos_utc",
    "ref_aos_utc",
    "aos_diff_s",
    "main_los_utc",
    "ref_los_utc",
    "los_diff_s",
    "main_max_elev_deg",
    "ref_max_elev_deg",
    "max_elev_diff_deg",
    "passed",
]


def invoke(*args):
    return CliRunner().invoke(app, [str(a) for a in args], catch_exceptions=False)


def csv_rows(path, columns):
    with path.open(newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream)
        assert reader.fieldnames == columns
        return list(reader)


def generate(config, links, out, *flags):
    result = invoke(
        "generate", "--config", config, "--links", links, "--out", out, *flags
    )
    assert result.exit_code == 0, result.output


@pytest.fixture(scope="module")
def run_dir(config_path, tmp_path_factory):
    out = tmp_path_factory.mktemp("tle")
    generate(
        config_path,
        config_path.with_name("link_profiles.yaml"),
        out,
        "--export-profiles",
    )
    return out


def test_generate_with_profiles(run_dir, config_path):
    rows = csv_rows(run_dir / "windows.csv", WINDOW_COLUMNS)
    assert rows
    assert {p.stem for p in (run_dir / "passes").glob("*.csv")} == {
        r["window_id"] for r in rows
    }
    for row in rows:
        assert row["truncated_start"] in {"true", "false"}
        assert row["truncated_end"] in {"true", "false"}
        points = csv_rows(
            run_dir / "passes" / (row["window_id"] + ".csv"), PROFILE_COLUMNS
        )
        assert (points[0]["time_utc"], points[-1]["time_utc"]) == (
            row["aos_utc"],
            row["los_utc"],
        )
        assert all(p["time_utc"].endswith("Z") for p in points)
        assert all(
            datetime.fromisoformat(p["time_utc"]).timestamp() == float(p["epoch_s"])
            for p in points
        )
        assert (
            float(points[0]["instant_effective_bps"])
            == float(points[-1]["instant_effective_bps"])
            == 0
        )
        assert any(float(p["instant_effective_bps"]) > 0 for p in points)

    meta = json.loads((run_dir / "metadata.json").read_text())
    assert set(meta) == {
        "schema_version",
        "generated_at_utc",
        "tool_version",
        "git_commit",
        "geometry_source",
        "orbit_input",
        "simulation_window",
        "capacity_assumptions_snapshot",
        "warnings",
    }
    assert meta["schema_version"] == "1.0" and meta["tool_version"] == __version__
    assert meta["generated_at_utc"].endswith("Z")
    datetime.fromisoformat(meta["generated_at_utc"])
    assert re.fullmatch(r"unknown|[0-9a-f]{4,40}", meta["git_commit"])
    assert meta["geometry_source"] == {
        "propagator": "skyfield (sgp4)",
        "earth_model": "WGS84",
        "timescale": "skyfield builtin UTC",
        "refraction": "none (geometric elevation)",
    }
    config = yaml.safe_load(config_path.read_text())
    assert meta["simulation_window"] == {
        k: config["simulation"][k] for k in ("start_utc", "end_utc")
    }
    assert meta["capacity_assumptions_snapshot"] == yaml.safe_load(
        config_path.with_name("link_profiles.yaml").read_text()
    )
    assert meta["warnings"] == []
    source = meta["orbit_input"]
    assert set(source) == {
        "source_name",
        "file",
        "sha256",
        "norad_id",
        "tle_epoch_utc",
        "tle_age_days_at_mid",
    }
    for key in ("source_name", "norad_id"):
        assert source[key] == config["orbit"][key]
    orbit_path = (config_path.parent / config["orbit"]["file"]).resolve()
    assert not Path(source["file"]).is_absolute()
    assert Path(source["file"]).resolve() == orbit_path
    assert source["sha256"] == sha256(orbit_path.read_bytes()).hexdigest()
    assert source["tle_epoch_utc"].endswith("Z")
    start, end = (
        datetime.fromisoformat(meta["simulation_window"][k])
        for k in ("start_utc", "end_utc")
    )
    age = start + (end - start) / 2 - datetime.fromisoformat(source["tle_epoch_utc"])
    assert source["tle_age_days_at_mid"] == pytest.approx(age.total_seconds() / 86400)


def test_generate_without_profiles_retains_short_pass(sample, config_path, tmp_path):
    cfg, _, windows, _ = sample
    config = cfg.model_dump(mode="json")
    start = windows[0].tca_utc
    config["simulation"] = {
        "start_utc": start,
        "end_utc": start + timedelta(seconds=10),
    }
    path = tmp_path / "short.yaml"
    path.write_text(yaml.safe_dump(config))
    generate(path, config_path.with_name("link_profiles.yaml"), tmp_path)
    (row,) = csv_rows(tmp_path / "windows.csv", WINDOW_COLUMNS)
    assert row["truncated_start"] == row["truncated_end"] == "true"
    assert int(row["capacity_bytes"]) == float(row["effective_tx_s"]) == 0
    assert (tmp_path / "metadata.json").is_file()
    assert not list((tmp_path / "passes").glob("*.csv"))
    result = invoke("plot", "--run-dir", tmp_path, "--out", tmp_path / "plot.png")
    assert result.exit_code != 0
    assert "--export-profiles" in result.output and row["window_id"] in result.output


@pytest.mark.parametrize("explicit", [False, True])
def test_plot_selection_and_legend(run_dir, tmp_path, monkeypatch, explicit):
    rows = csv_rows(run_dir / "windows.csv", WINDOW_COLUMNS)
    highest = max(rows, key=lambda r: float(r["max_elev_deg"]))
    row = next(r for r in rows if r != highest) if explicit else highest
    flags = ["--window-id", row["window_id"]] if explicit else []
    out = tmp_path / "plot.png"
    savefig = Figure.savefig

    def inspect_figure(fig, *args, **kwargs):
        (ax,) = fig.axes
        assert row["window_id"] in ax.get_title()
        aos, tca, los = (
            datetime.fromisoformat(row[k]) for k in ("aos_utc", "tca_utc", "los_utc")
        )
        assert [t.get_text() for t in ax.get_legend().get_texts()] == [
            f"Min elev ({row['min_elev_threshold_deg']}°)",
            f"AOS ({aos:%H:%M:%SZ})",
            f"MAX ({tca:%H:%M:%SZ}, {float(row['max_elev_deg']):.2f}°)",
            f"LOS ({los:%H:%M:%SZ})",
        ]
        return savefig(fig, *args, **kwargs)

    monkeypatch.setattr(Figure, "savefig", inspect_figure)
    result = invoke("plot", "--run-dir", run_dir, "--out", out, *flags)
    assert result.exit_code == 0, result.output
    assert out.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")


@pytest.mark.parametrize("tight", [False, True])
def test_validate_report(run_dir, config_path, tmp_path, tight):
    path = tmp_path / "validation_report.csv"
    windows = run_dir / "windows.csv"
    flags = ["--max-time-diff-s", "0.0001"] if tight else []
    result = invoke(
        "validate", "--config", config_path, "--windows", windows, "--out", path, *flags
    )
    assert (result.exit_code != 0) == tight, result.output
    rows = csv_rows(path, REPORT_COLUMNS)
    main = csv_rows(windows, WINDOW_COLUMNS)
    for r, w in zip(rows, main, strict=True):
        for key in ("window_id", "station_id"):
            assert r[key] == w[key]
        for event in ("aos", "los"):
            assert r[f"main_{event}_utc"] == w[f"{event}_utc"]
            ref = r[f"ref_{event}_utc"]
            assert ref.endswith("Z")
            delta = datetime.fromisoformat(ref).timestamp() - float(w[f"{event}_epoch"])
            assert float(r[f"{event}_diff_s"]) == pytest.approx(delta, abs=1e-6)
        assert float(r["main_max_elev_deg"]) == float(w["max_elev_deg"])
        diff = abs(float(r["ref_max_elev_deg"]) - float(w["max_elev_deg"]))
        assert float(r["max_elev_diff_deg"]) == pytest.approx(diff)
        limit = 0.0001 if tight else 2
        passed = (
            max(abs(float(r["aos_diff_s"])), abs(float(r["los_diff_s"]))) < limit
            and diff < 0.05
        )
        assert r["passed"] == str(passed).lower()
    assert any(r["passed"] == "false" for r in rows) == tight


@pytest.mark.parametrize("defect", ["tampered", "missing"])
def test_validate_incomplete_pairing(run_dir, config_path, tmp_path, defect):
    rows = csv_rows(run_dir / "windows.csv", WINDOW_COLUMNS)
    if defect == "missing":
        rows.pop()
    else:
        rows[-1]["station_id"] = "unknown"
    path = tmp_path / "windows.csv"
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, WINDOW_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    result = invoke(
        "validate",
        "--config",
        config_path,
        "--windows",
        path,
        "--out",
        tmp_path / "report.csv",
    )
    assert result.exit_code != 0
    assert "unmatched reference" in result.output
    paired = csv_rows(tmp_path / "report.csv", REPORT_COLUMNS)
    assert len(paired) == len(csv_rows(run_dir / "windows.csv", WINDOW_COLUMNS)) - 1
    if defect == "tampered":
        assert "unknown station" in result.output


def test_omm_generate_and_validate(config_path, tmp_path, sample):
    cfg = load_stations_config(config_path)
    orbit = tmp_path / "orbit.json"
    orbit.write_text(json.dumps(export_omm(load_satrec(cfg.orbit), "ISS")))
    config = cfg.model_dump(mode="json")
    config["orbit"].update(file=orbit.name, format="omm_json")
    config["simulation"]["end_utc"] = sample[2][0].los_utc + timedelta(minutes=1)
    path = tmp_path / "omm.yaml"
    path.write_text(yaml.safe_dump(config))
    generate(path, config_path.with_name("link_profiles.yaml"), tmp_path)
    source = json.loads((tmp_path / "metadata.json").read_text())["orbit_input"]
    assert not Path(source["file"]).is_absolute()
    assert Path(source["file"]).resolve() == orbit
    assert source["sha256"] == sha256(orbit.read_bytes()).hexdigest()
    windows = tmp_path / "windows.csv"
    report = tmp_path / "validation_report.csv"
    result = invoke("validate", "--config", path, "--windows", windows, "--out", report)
    assert result.exit_code == 0, result.output
    rows = csv_rows(report, REPORT_COLUMNS)
    assert rows and all(r["passed"] == "true" for r in rows)
    assert [r["window_id"] for r in rows] == [
        r["window_id"] for r in csv_rows(windows, WINDOW_COLUMNS)
    ]


@pytest.mark.parametrize("defect", ["aos_utc", "los_utc", "window_id"])
def test_validate_rejects_inconsistent_window(run_dir, config_path, tmp_path, defect):
    rows = csv_rows(run_dir / "windows.csv", WINDOW_COLUMNS)
    if defect == "window_id":
        rows[0][defect] = rows[1][defect]
    else:
        # Both UTC and epoch intervals still contain TCA.
        t = datetime.fromisoformat(rows[0][defect]) + timedelta(seconds=5)
        rows[0][defect] = t.isoformat().replace("+00:00", "Z")
    path = tmp_path / "windows.csv"
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, WINDOW_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    result = invoke(
        "validate",
        "--config",
        config_path,
        "--windows",
        path,
        "--out",
        tmp_path / "report.csv",
    )
    assert result.exit_code != 0
    assert defect in result.output


def test_offline_cli_from_cold_import(config_path, tmp_path):
    # A Python audit hook also catches socket construction through cached aliases.
    script = """
import sys
attempts = []
def offline(event, args):
    if event.startswith('socket.'):
        attempts.append(event)
        raise AssertionError(event)
sys.addaudithook(offline)
from contact_gen.cli import app
from typer.testing import CliRunner
from pathlib import Path
config, run = map(Path, sys.argv[1:])
for args in [
    ['generate', '--config', config, '--links', config.with_name('link_profiles.yaml'),
     '--out', run, '--export-profiles'],
    ['plot', '--run-dir', run, '--out', run / 'pass.png'],
    ['validate', '--config', config, '--windows', run / 'windows.csv',
     '--out', run / 'report.csv'],
]:
    result = CliRunner().invoke(app, list(map(str, args)), catch_exceptions=False)
    assert result.exit_code == 0, result.output
assert not attempts, attempts
"""
    subprocess.run(
        [sys.executable, "-c", script, config_path, tmp_path],
        check=True,
        cwd=tmp_path,
        env={**os.environ, "MPLCONFIGDIR": str(tmp_path / "mpl")},
    )


def test_rerun_without_profiles_does_not_plot_previous_run(
    config_path, tmp_path, sample
):
    cfg, _, windows, _ = sample
    data = cfg.model_dump(mode="json")
    t = windows[0].tca_utc
    data["simulation"] = {"start_utc": t, "end_utc": t + timedelta(seconds=3)}
    path = tmp_path / "short.yaml"
    path.write_text(yaml.safe_dump(data))
    links = config_path.with_name("link_profiles.yaml")
    generate(path, links, tmp_path, "--export-profiles")
    unrelated = tmp_path / "passes" / "notes.csv"
    unrelated.write_text("keep")
    generate(path, links, tmp_path)
    result = invoke("plot", "--run-dir", tmp_path, "--out", tmp_path / "plot.png")
    assert result.exit_code != 0 and "--export-profiles" in result.output
    assert unrelated.read_text() == "keep"


def test_utc_offset_and_naive_inputs(config_path):
    from contact_gen.models import SimulationConfig

    simulation = SimulationConfig(
        start_utc="2023-04-06T08:00:00+08:00", end_utc="2023-04-06T01:00:00Z"
    )
    assert simulation.start_utc == datetime(2023, 4, 6, tzinfo=UTC)
    assert simulation.start_utc.tzinfo == UTC
    with pytest.raises(ValueError, match="UTC offset"):
        SimulationConfig(start_utc="2023-04-06T00:00:00", end_utc=simulation.end_utc)


@pytest.mark.parametrize(
    "module,forbidden",
    [("capacity", {"skyfield", "sgp4"}), ("validator", {"skyfield"})],
)
def test_import_independence(module, forbidden):
    subprocess.run(
        [
            sys.executable,
            "-c",
            (
                f"import sys, contact_gen.{module}\n"
                f"assert {forbidden!r}.isdisjoint(m.split('.')[0] for m in sys.modules)"
            ),
        ],
        check=True,
    )


def test_plotter_selects_agg():
    subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import contact_gen.plotter, matplotlib\n"
                "assert matplotlib.get_backend().lower() == 'agg'"
            ),
        ],
        env={**os.environ, "MPLBACKEND": "svg"},
        check=True,
    )
