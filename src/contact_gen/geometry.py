"""Skyfield geometric visibility and sampled station trajectories."""

from collections.abc import Iterator, Sequence
from datetime import datetime, timedelta
from math import ceil

from skyfield.api import EarthSatellite, wgs84
from skyfield.timelib import Timescale
from skyfield.toposlib import GeographicPosition
from skyfield.vectorlib import VectorFunction

from .models import (
    ContactWindowRecord,
    SimulationConfig,
    StationConfig,
    TrajectorySample,
)
from .orbit import LoadedOrbit


def _intervals(
    sat: EarthSatellite,
    site: GeographicPosition,
    simulation: SimulationConfig,
    threshold: float,
) -> Iterator[tuple[datetime, datetime, bool, bool]]:
    start, end = simulation.start_utc, simulation.end_utc
    ts = sat.epoch.ts  # Built-in timescale from load_orbit.
    t0, t1 = ts.from_datetime(start), ts.from_datetime(end)
    endpoints = (sat - site).at(ts.from_datetimes([start, end]))
    elevations = endpoints.altaz()[0].degrees
    visible_start, visible_end = elevations >= threshold
    aos = start if visible_start else None
    truncated_start = bool(visible_start)

    # Skyfield searches in whole Julian date floats, which can round very
    # short intervals to a single instant.
    if t0.tt < t1.tt:
        times, events = sat.find_events(site, t0, t1, altitude_degrees=threshold)
        for time, event in zip(times.utc_datetime(), events, strict=True):
            time = min(end, max(start, time))
            if event == 0 and aos is None:
                aos, truncated_start = time, False
            elif event == 2 and aos is not None:
                if time > aos:
                    yield aos, time, truncated_start, False
                aos = None

    if aos is not None and visible_end and aos < end:
        yield aos, end, truncated_start, True


def _sample_pass(
    relative: VectorFunction, ts: Timescale, aos: datetime, los: datetime, step: float
) -> list[TrajectorySample]:
    if step < 1e-6:
        raise ValueError(
            "sample_step_s is smaller than the UTC datetime resolution (1 µs)"
        )
    span = los - aos
    count = ceil(span.total_seconds() / step)
    dates = [aos]
    for i in range(1, count):
        offset = timedelta(seconds=i * step)
        if offset >= span:
            break
        dates.append(aos + offset)
    if dates[-1] < los:
        dates.append(los)
    samples = []
    # Bound the size of Skyfield's intermediate rotation and nutation arrays.
    for offset in range(0, len(dates), 1024):
        batch = dates[offset : offset + 1024]
        position = relative.at(ts.from_datetimes(batch))
        if any(position.message):
            # The satellite has already recorded the error. An incomplete
            # trajectory cannot supply meaningful extrema or link capacity.
            return []
        alt, az, distance = position.altaz()
        samples.extend(
            TrajectorySample(
                time_utc=date,
                epoch_s=date.timestamp(),
                elev_deg=elevation,
                az_deg=azimuth,
                slant_range_km=km,
                instant_effective_bps=0.0,
            )
            for date, elevation, azimuth, km in zip(
                batch, alt.degrees, az.degrees, distance.km, strict=True
            )
        )
    return samples


def _assign_ids(windows: list[ContactWindowRecord]) -> None:
    """Number one satellite's sorted windows and their overlap components."""
    first = 0
    group_number = 0
    max_los = float("-inf")
    for i, window in enumerate(windows):
        window.window_id = f"W{i + 1:04d}"
        if window.aos_epoch >= max_los:
            first = i
        else:
            if first == i - 1:
                group_number += 1
                windows[first].overlap_group_id = f"OV{group_number:03d}"
            window.overlap_group_id = windows[first].overlap_group_id
        max_los = max(max_los, window.los_epoch)


def generate_windows(
    orbit: LoadedOrbit, simulation: SimulationConfig, stations: Sequence[StationConfig]
) -> tuple[list[ContactWindowRecord], dict[str, list[TrajectorySample]]]:
    """Return globally ordered windows and their trajectories keyed by window ID."""
    sat = orbit.satellite
    passes = []
    for station in stations:
        site = wgs84.latlon(station.lat_deg, station.lon_deg, elevation_m=station.alt_m)
        relative = sat - site
        for aos, los, trunc_start, trunc_end in _intervals(
            sat, site, simulation, station.min_elevation_deg
        ):
            samples = _sample_pass(
                relative, sat.epoch.ts, aos, los, simulation.sample_step_s
            )
            if not samples:
                continue
            peak = max(samples, key=lambda s: s.elev_deg)
            window = ContactWindowRecord(
                window_id="",
                norad_id=sat.model.satnum,
                station_id=station.station_id,
                aos_utc=aos,
                tca_utc=peak.time_utc,
                los_utc=los,
                aos_epoch=aos.timestamp(),
                los_epoch=los.timestamp(),
                duration_s=los.timestamp() - aos.timestamp(),
                max_elev_deg=peak.elev_deg,
                min_slant_range_km=min(s.slant_range_km for s in samples),
                min_elev_threshold_deg=station.min_elevation_deg,
                link_profile=station.link_profile,
                effective_tx_s=0.0,
                capacity_bytes=0,
                avg_effective_bps=0.0,
                truncated_start=trunc_start,
                truncated_end=trunc_end,
            )
            passes.append((window, samples))
    passes.sort(key=lambda pair: (pair[0].aos_epoch, pair[0].station_id))
    windows = [window for window, _ in passes]
    _assign_ids(windows)
    return windows, {window.window_id: samples for window, samples in passes}
