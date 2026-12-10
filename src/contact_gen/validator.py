"""Independent SGP4, WGS84 and ENU cross-validation of contact windows."""

from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from math import atan2, cos, degrees, hypot, radians, sin, sqrt

from sgp4 import omm
from sgp4.api import SGP4_ERRORS, Satrec, jday

from ._elements import select_omm, select_tle
from .models import (
    ContactWindowRecord,
    OrbitConfig,
    SimulationWindow,
    StationConfig,
    StationsFileConfig,
    ValidationRow,
    format_utc_iso,
)


def load_satrec(config: OrbitConfig) -> Satrec:
    raw = config.file.read_bytes()
    if config.format == "tle":
        _, line1, line2 = select_tle(raw, config.norad_id)
        return Satrec.twoline2rv(line1, line2)
    sat = Satrec()
    omm.initialize(sat, select_omm(raw, config.norad_id))
    return sat


def _gmst(jd: float, fraction: float) -> float:
    """Vallado GMST in radians, using UTC as the offline approximation to UT1."""
    centuries = ((jd - 2451545.0) + fraction) / 36525.0
    seconds = 67310.54841 + centuries * (
        876600 * 3600 + 8640184.812866 + centuries * (0.093104 - 6.2e-6 * centuries)
    )
    return radians((seconds % 86400) / 240.0)


def _station_elevation(sat: Satrec, station: StationConfig) -> Callable[[float], float]:
    lat, lon = radians(station.lat_deg), radians(station.lon_deg)
    slat, clat, slon, clon = sin(lat), cos(lat), sin(lon), cos(lon)
    height = station.alt_m / 1000
    flattening = 1 / 298.257223563
    e2 = flattening * (2 - flattening)
    radius = 6378.137 / sqrt(1 - e2 * slat**2)
    sx = (radius + height) * clat * clon
    sy = (radius + height) * clat * slon
    sz = (radius * (1 - e2) + height) * slat

    def elevation(epoch: float) -> float:
        dt = datetime.fromtimestamp(epoch, UTC)
        jd, fraction = jday(
            dt.year,
            dt.month,
            dt.day,
            dt.hour,
            dt.minute,
            dt.second + dt.microsecond * 1e-6,
        )
        error, (x, y, z), _ = sat.sgp4(jd, fraction)
        if error:
            raise ValueError(
                f"SGP4 error {error} for NORAD {sat.satnum} at {format_utc_iso(dt)}: "
                f"{SGP4_ERRORS.get(error, 'unknown error')}"
            )
        theta = _gmst(jd, fraction)
        c, s = cos(theta), sin(theta)
        dx, dy, dz = c * x + s * y - sx, -s * x + c * y - sy, z - sz
        east = -slon * dx + clon * dy
        radial = clon * dx + slon * dy
        north = -slat * radial + clat * dz
        up = clat * radial + slat * dz
        return degrees(atan2(up, hypot(east, north)))

    return elevation


def _crossing(
    elevation: Callable[[float], float],
    threshold: float,
    left: float,
    right: float,
    rising: bool,
) -> float:
    if elevation(left) == threshold:
        return left
    if elevation(right) == threshold:
        return right
    while right - left >= 0.01:
        mid = (left + right) / 2
        if (elevation(mid) >= threshold) == rising:
            right = mid
        else:
            left = mid
    return (left + right) / 2


def _peak(
    elevation: Callable[[float], float], left: float, right: float
) -> tuple[float, float]:
    """Refine a locally bracketed elevation maximum."""
    while right - left >= 0.001:
        third = (right - left) / 3
        a, b = left + third, right - third
        if elevation(a) < elevation(b):
            left = a
        else:
            right = b
    t = (left + right) / 2
    return t, elevation(t)


@dataclass(frozen=True)
class ReferencePass:
    aos_epoch: float
    los_epoch: float
    max_elev_deg: float
    truncated_start: bool
    truncated_end: bool


def find_reference_passes(
    sat: Satrec, station: StationConfig, simulation: SimulationWindow
) -> list[ReferencePass]:
    threshold = station.min_elevation_deg
    elevation = _station_elevation(sat, station)
    start, end = simulation.start_utc.timestamp(), simulation.end_utc.timestamp()
    t = start
    coarse = [(t, elevation(t))]
    while t < end:
        t = min(t + 10.0, end)
        coarse.append((t, elevation(t)))

    # Add refined peaks before testing crossings so even a grazing contact
    # whose peak falls between two below-threshold samples can be found.
    peaks = []
    for i, (_, alt) in enumerate(coarse):
        left, left_alt = coarse[max(0, i - 1)]
        right, right_alt = coarse[min(i + 1, len(coarse) - 1)]
        if alt >= max(left_alt, right_alt) and (
            alt > min(left_alt, right_alt) or i == 0
        ):
            peaks.append(_peak(elevation, left, right))
    knots = sorted(coarse + peaks)
    prev_t, prev_alt = knots[0]
    aos = start if prev_alt >= threshold else None
    maximum = prev_alt
    truncated_start = aos is not None
    passes = []
    for t, alt in knots[1:]:
        if aos is None and alt >= threshold:
            aos = _crossing(elevation, threshold, prev_t, t, rising=True)
            maximum = alt
            truncated_start = False
        elif aos is not None and alt < threshold:
            los = _crossing(elevation, threshold, prev_t, t, rising=False)
            if aos < los:
                passes.append(ReferencePass(aos, los, maximum, truncated_start, False))
            aos = None
        elif aos is not None:
            maximum = max(maximum, alt)
        prev_t = t
    if aos is not None and aos < end:
        passes.append(ReferencePass(aos, end, maximum, truncated_start, True))
    return passes


def _compare(
    main: ContactWindowRecord, ref: ReferencePass, tolerance: float
) -> ValidationRow:
    aos_diff = ref.aos_epoch - main.aos_epoch
    los_diff = ref.los_epoch - main.los_epoch
    max_diff = abs(ref.max_elev_deg - main.max_elev_deg)
    return ValidationRow(
        window_id=main.window_id,
        station_id=main.station_id,
        main_aos_utc=main.aos_utc,
        ref_aos_utc=datetime.fromtimestamp(ref.aos_epoch, UTC),
        main_los_utc=main.los_utc,
        ref_los_utc=datetime.fromtimestamp(ref.los_epoch, UTC),
        aos_diff_s=aos_diff,
        los_diff_s=los_diff,
        main_max_elev_deg=main.max_elev_deg,
        ref_max_elev_deg=ref.max_elev_deg,
        max_elev_diff_deg=max_diff,
        passed=abs(aos_diff) < tolerance
        and abs(los_diff) < tolerance
        and max_diff < 0.05,
    )


class IncompletePairing(ValueError):
    def __init__(self, issues: Sequence[str], paired_rows: list[ValidationRow]) -> None:
        super().__init__("Incomplete pass pairing: " + "; ".join(issues))
        self.paired_rows = paired_rows


def validate_windows(
    config: StationsFileConfig,
    windows: Sequence[ContactWindowRecord],
    max_time_diff_s: float = 2.0,
) -> list[ValidationRow]:
    """Pair overlapping passes in time order. Raise ValueError for incomplete pairing."""
    sat = load_satrec(config.orbit)
    by_station: dict[str, list[ContactWindowRecord]] = defaultdict(list)
    issues = []
    for window in windows:
        if window.norad_id != config.orbit.norad_id:
            issues.append(
                f"{window.window_id} has unexpected NORAD ID {window.norad_id}"
            )
        else:
            by_station[window.station_id].append(window)

    rows = []
    for station in config.stations:
        main = sorted(by_station.pop(station.station_id, []), key=lambda w: w.aos_epoch)
        refs = find_reference_passes(sat, station, config.simulation)
        i = j = 0
        while i < len(main) or j < len(refs):
            if j == len(refs) or (
                i < len(main) and main[i].los_epoch <= refs[j].aos_epoch
            ):
                issues.append(
                    f"unmatched main {main[i].window_id} at {station.station_id}"
                )
                i += 1
            elif i == len(main) or refs[j].los_epoch <= main[i].aos_epoch:
                date = datetime.fromtimestamp(refs[j].aos_epoch, UTC)
                issues.append(
                    f"unmatched reference at {station.station_id} {format_utc_iso(date)}"
                )
                j += 1
            else:
                rows.append(_compare(main[i], refs[j], max_time_diff_s))
                i += 1
                j += 1
    for unknown, extras in by_station.items():
        issues.extend(
            f"unmatched main {w.window_id} at unknown station {unknown}" for w in extras
        )
    if issues:
        raise IncompletePairing(issues, rows)
    return sorted(rows, key=lambda row: (row.main_aos_utc, row.station_id))
