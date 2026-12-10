from pathlib import Path

import pytest

from contact_gen.geometry import generate_windows
from contact_gen.models import load_stations_config
from contact_gen.orbit import load_orbit


@pytest.fixture(scope="session")
def config_path():
    return Path(__file__).resolve().parents[1] / "configs/stations_sample.yaml"


@pytest.fixture(scope="session")
def sample(config_path):
    config = load_stations_config(config_path)
    orbit = load_orbit(config.orbit, config.simulation)
    windows, profiles = generate_windows(orbit, config.simulation, config.stations)
    return config, orbit, windows, profiles
