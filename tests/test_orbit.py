import json
from datetime import timedelta
from hashlib import sha256
from pathlib import Path

import pytest
from sgp4.exporter import export_omm
from skyfield.api import EarthSatellite

from contact_gen.geometry import generate_windows
from contact_gen.models import SimulationConfig, load_stations_config
from contact_gen.orbit import load_orbit
from contact_gen.validator import load_satrec

CONFIG = Path(__file__).resolve().parents[1] / "configs/stations_sample.yaml"


def tle_id(line, norad):
    body = line[:2] + str(norad) + line[7:68]
    return body + str((sum(int(c) for c in body if c.isdigit()) + body.count("-")) % 10)


def test_catalog_selection_and_fingerprint(tmp_path):
    config = load_stations_config(CONFIG)
    name, l1, l2 = config.orbit.file.read_text().splitlines()
    other = [tle_id(line, 54321) for line in (l1, l2)]
    raw = "\r\n".join([*other, "0 " + name, l1, l2]).encode()
    config.orbit.file = tmp_path / "catalog.tle"
    config.orbit.file.write_bytes(raw)
    orbit = load_orbit(config.orbit, config.simulation)
    assert orbit.satellite.name == name
    assert orbit.metadata.sha256 == sha256(raw).hexdigest()
    config.orbit.norad_id = 54321
    assert load_satrec(config.orbit).satnum == 54321
    config.orbit.norad_id = 12345
    with pytest.raises(ValueError, match="12345"):
        load_orbit(config.orbit, config.simulation)


@pytest.mark.parametrize("index", [1, 2])
@pytest.mark.parametrize("defect", ["checksum", "length"])
def test_bad_tle(tmp_path, index, defect):
    config = load_stations_config(CONFIG)
    lines = config.orbit.file.read_text().splitlines()
    if defect == "checksum":
        lines[index] = lines[index][:-1] + str((int(lines[index][-1]) + 1) % 10)
    else:
        lines[index] += " "
    config.orbit.file = tmp_path / "invalid.tle"
    config.orbit.file.write_text("\n".join(lines))
    with pytest.raises(ValueError, match="checksum|69-character"):
        load_satrec(config.orbit)


@pytest.mark.parametrize("days", [-14.001, -14, 14, 14.001])
def test_epoch_age(days):
    config = load_stations_config(CONFIG)
    epoch = load_orbit(config.orbit, config.simulation).metadata.tle_epoch_utc
    mid = epoch + timedelta(days=days)
    orbit = load_orbit(
        config.orbit,
        SimulationConfig(
            start_utc=mid - timedelta(seconds=5), end_utc=mid + timedelta(seconds=5)
        ),
    )
    assert orbit.metadata.tle_age_days_at_mid == pytest.approx(days)
    assert bool(orbit.warnings) == (abs(days) > 14)


@pytest.mark.parametrize("multiple", [False, True])
def test_omm_engines(tmp_path, multiple):
    config = load_stations_config(CONFIG)
    original = load_satrec(config.orbit)
    fields = export_omm(original, "ISS")
    data = [dict(fields, NORAD_CAT_ID=98765), fields] if multiple else fields
    config.orbit.file = tmp_path / "omm.json"
    config.orbit.format = "omm_json"
    config.orbit.file.write_text(json.dumps(data))
    orbit = load_orbit(config.orbit, config.simulation)
    reference = load_satrec(config.orbit)
    jd = original.jdsatepoch
    expected = original.sgp4(jd, 0)[1]
    for sat in (orbit.satellite.model, reference):
        assert sat.satnum == original.satnum
        assert sat.sgp4(jd, 0)[1] == pytest.approx(expected, abs=0.00001)


@pytest.mark.parametrize(
    "epoch",
    ["2023-04-06T00:00:00", "2023-04-06T00:00:00Z", "2023-04-06T08:00:00+08:00"],
)
def test_omm_epoch_representations(tmp_path, epoch):
    config = load_stations_config(CONFIG)
    fields = export_omm(load_satrec(config.orbit), "ISS")
    fields["EPOCH"] = epoch
    config.orbit.format = "omm_json"
    config.orbit.file = tmp_path / "orbit.json"
    config.orbit.file.write_text(json.dumps(fields))
    orbit = load_orbit(config.orbit, config.simulation)
    assert orbit.metadata.tle_epoch_utc == config.simulation.start_utc
    reference = load_satrec(config.orbit)
    assert reference.jdsatepoch + reference.jdsatepochF == 2460040.5


def test_propagation_errors_reach_warnings_and_log(tmp_path, caplog):
    config = load_stations_config(CONFIG)
    fields = export_omm(load_satrec(config.orbit), "decayed")
    fields["MEAN_MOTION"] = 20.0  # below the surface of the Earth
    config.orbit.file = tmp_path / "decayed.json"
    config.orbit.file.write_text(json.dumps(fields))
    config.orbit.format = "omm_json"
    orbit = load_orbit(config.orbit, config.simulation)
    windows, _ = generate_windows(orbit, config.simulation, config.stations[:1])
    assert windows == []
    assert any(
        w.code == "sgp4_error" and w.details["error_code"] == 6 for w in orbit.warnings
    )
    assert "SGP4 error 6" in caplog.text


@pytest.mark.parametrize("batch", [False, True])
def test_unknown_propagation_message(batch, monkeypatch):
    config = load_stations_config(CONFIG)
    orbit = load_orbit(config.orbit, config.simulation)
    sat = orbit.satellite
    ts = sat.epoch.ts
    start, end = config.simulation.start_utc, config.simulation.end_utc
    t = ts.from_datetimes([start, end]) if batch else ts.from_datetime(end)
    message = "unrecognized propagation error"
    messages = [None, message] if batch else message
    monkeypatch.setattr(
        EarthSatellite, "_at", lambda self, t: (None, None, None, messages)
    )
    assert sat._at(t)[-1] == messages
    (warning,) = orbit.warnings
    assert warning.code == "sgp4_error"
    assert warning.details == {
        "error_code": -1,
        "norad_id": config.orbit.norad_id,
        "time_utc": end.isoformat().replace("+00:00", "Z"),
    }
