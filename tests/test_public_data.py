import csv
from collections import Counter
from hashlib import sha256
from pathlib import Path

import pytest

from contact_gen.capacity import compute_capacity
from contact_gen.exporter import load_pass_profile, load_windows_csv
from contact_gen.geometry import generate_windows
from contact_gen.models import (
    MetadataRecord,
    ValidationRow,
    load_link_profiles_config,
    load_stations_config,
    validate_cross_config,
)
from contact_gen.orbit import load_orbit
from contact_gen.validator import validate_windows

ROOT = Path(__file__).resolve().parents[1]
LINKS_PATH = ROOT / "configs/link_profiles.yaml"

PUBLIC_SATELLITES = [
    ("iss", 25544, 12),
    ("landsat9", 49260, 8),
]

PUBLIC_CASES = [
    ("iss_tle", "configs/public/iss_tle.yaml", "outputs/public_iss_tle"),
    ("iss_omm", "configs/public/iss_omm.yaml", "outputs/public_iss_omm"),
    (
        "landsat9_tle",
        "configs/public/landsat9_tle.yaml",
        "outputs/public_landsat9_tle",
    ),
    (
        "landsat9_omm",
        "configs/public/landsat9_omm.yaml",
        "outputs/public_landsat9_omm",
    ),
]


def _run_case(config_path: Path):
    cfg = load_stations_config(config_path)
    links = load_link_profiles_config(LINKS_PATH)
    validate_cross_config(cfg, links)
    orbit = load_orbit(cfg.orbit, cfg.simulation)
    windows, trajectories = generate_windows(orbit, cfg.simulation, cfg.stations)
    for window in windows:
        compute_capacity(
            window,
            trajectories[window.window_id],
            links.profiles[window.link_profile],
        )
    validation_rows = validate_windows(cfg, windows)
    return cfg, orbit, windows, trajectories, validation_rows


@pytest.mark.parametrize("sat_key,norad_id,expected_count", PUBLIC_SATELLITES)
def test_public_tle_and_omm_consistency(sat_key, norad_id, expected_count):
    tle_cfg, tle_orbit, tle_windows, tle_traj, tle_val = _run_case(
        ROOT / f"configs/public/{sat_key}_tle.yaml"
    )
    omm_cfg, omm_orbit, omm_windows, omm_traj, omm_val = _run_case(
        ROOT / f"configs/public/{sat_key}_omm.yaml"
    )

    assert tle_orbit.warnings == [] and omm_orbit.warnings == []
    assert tle_orbit.metadata.norad_id == omm_orbit.metadata.norad_id == norad_id
    epoch_delta_s = abs(
        (
            tle_orbit.metadata.tle_epoch_utc - omm_orbit.metadata.tle_epoch_utc
        ).total_seconds()
    )
    assert epoch_delta_s < 1e-3

    assert len(tle_windows) == len(omm_windows) == expected_count
    counts = Counter(w.station_id for w in tle_windows)
    assert counts["BJ_GS"] > 1 and counts["KS_GS"] > 1

    # TLE and OMM JSON from the same CelesTrak GP snapshot must yield identical windows.
    assert [w.model_dump() for w in tle_windows] == [
        w.model_dump() for w in omm_windows
    ]
    assert list(tle_traj) == list(omm_traj)
    for wid in tle_traj:
        assert [s.model_dump() for s in tle_traj[wid]] == [
            s.model_dump() for s in omm_traj[wid]
        ]

    # Independent SGP4/ENU cross-validation must pair and pass 100% for both formats.
    for rows, windows in ((tle_val, tle_windows), (omm_val, omm_windows)):
        assert [(r.window_id, r.station_id) for r in rows] == [
            (w.window_id, w.station_id) for w in windows
        ]
        assert all(
            r.passed
            and abs(r.aos_diff_s) < 2.0
            and abs(r.los_diff_s) < 2.0
            and r.max_elev_diff_deg < 0.05
            for r in rows
        )
    assert [r.model_dump() for r in tle_val] == [r.model_dump() for r in omm_val]
    assert tle_cfg.simulation == omm_cfg.simulation


@pytest.mark.parametrize("case_id,cfg_rel,out_rel", PUBLIC_CASES)
def test_public_committed_outputs_match_recomputation(case_id, cfg_rel, out_rel):
    _, orbit, expected_windows, expected_traj, expected_val = _run_case(ROOT / cfg_rel)
    out_dir = ROOT / out_rel

    committed_windows = load_windows_csv(out_dir / "windows.csv")
    assert [w.model_dump() for w in committed_windows] == [
        w.model_dump() for w in expected_windows
    ]

    metadata = MetadataRecord.model_validate_json(
        (out_dir / "metadata.json").read_text(encoding="utf-8")
    )
    orbit_file = ROOT / metadata.orbit_input.file
    assert orbit_file.is_file()
    assert metadata.orbit_input.sha256 == sha256(orbit_file.read_bytes()).hexdigest()
    assert metadata.orbit_input.sha256 == orbit.metadata.sha256
    assert metadata.warnings == []

    with (out_dir / "validation_report.csv").open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        assert reader.fieldnames == list(ValidationRow.model_fields)
        committed_val = [ValidationRow.model_validate(row) for row in reader]
    assert [r.model_dump() for r in committed_val] == [
        r.model_dump() for r in expected_val
    ]

    for window in expected_windows:
        profile_path = out_dir / "passes" / f"{window.window_id}.csv"
        committed_samples = load_pass_profile(profile_path)
        assert [s.model_dump() for s in committed_samples] == [
            s.model_dump() for s in expected_traj[window.window_id]
        ]

    png_bytes = (out_dir / "plots/highest_elev.png").read_bytes()
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
