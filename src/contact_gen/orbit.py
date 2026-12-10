"""Offline orbit loading, provenance, and propagation diagnostics."""

import logging
from dataclasses import dataclass
from hashlib import sha256

from numpy import ndarray
from sgp4.api import SGP4_ERRORS
from skyfield.api import EarthSatellite, load
from skyfield.timelib import Time

from ._elements import select_omm, select_tle
from .models import (
    OrbitConfig,
    OrbitInput,
    SimulationConfig,
    WarningRecord,
    format_utc_iso,
)

logger = logging.getLogger(__name__)
_ERROR_CODES = {message: code for code, message in SGP4_ERRORS.items()}


def record_sgp4_error(
    code: int, norad_id: int, time: Time, warnings: list[WarningRecord]
) -> None:
    """Log the first occurrence of each propagation error for this satellite."""
    if not code:
        return
    if any(
        w.code == "sgp4_error"
        and w.details.get("error_code") == code
        and w.details.get("norad_id") == norad_id
        for w in warnings
    ):
        return
    message = SGP4_ERRORS.get(code, f"Unknown SGP4 error {code}")
    timestamp = format_utc_iso(time.utc_datetime())
    logger.warning(
        "SGP4 error %d for NORAD %d at %s: %s", code, norad_id, timestamp, message
    )
    warnings.append(
        WarningRecord(
            code="sgp4_error",
            message=message,
            details={
                "norad_id": norad_id,
                "time_utc": timestamp,
                "error_code": code,
            },
        )
    )


class _ReportingSatellite(EarthSatellite):
    warnings: list[WarningRecord]

    def _at(
        self, t: Time
    ) -> tuple[ndarray, ndarray, None, str | list[str | None] | None]:
        # find_events discards position.message internally. Capture the original
        # SGP4 diagnostics here for both event-search calls and trajectory calls.
        position, velocity, observer, messages = super()._at(t)
        if isinstance(messages, list):
            for message in dict.fromkeys(messages):
                if message:
                    record_sgp4_error(
                        _ERROR_CODES.get(message, -1),
                        self.model.satnum,
                        t[messages.index(message)],
                        self.warnings,
                    )
        elif messages:
            record_sgp4_error(
                _ERROR_CODES.get(messages, -1), self.model.satnum, t, self.warnings
            )
        return position, velocity, observer, messages


@dataclass
class LoadedOrbit:
    satellite: EarthSatellite
    metadata: OrbitInput
    warnings: list[WarningRecord]


def load_orbit(config: OrbitConfig, simulation: SimulationConfig) -> LoadedOrbit:
    raw = config.file.read_bytes()
    ts = load.timescale(builtin=True)
    if config.format == "tle":
        name, line1, line2 = select_tle(raw, config.norad_id)
        satellite = _ReportingSatellite(line1, line2, name, ts)
    else:
        satellite = _ReportingSatellite.from_omm(ts, select_omm(raw, config.norad_id))

    epoch = satellite.epoch.utc_datetime()
    midpoint = simulation.start_utc + (simulation.end_utc - simulation.start_utc) / 2
    age_days = (midpoint - epoch).total_seconds() / 86400.0
    metadata = OrbitInput(
        source_name=config.source_name,
        file=str(config.file),
        sha256=sha256(raw).hexdigest(),
        norad_id=config.norad_id,
        tle_epoch_utc=epoch,
        tle_age_days_at_mid=age_days,
    )
    warnings = []
    if abs(age_days) > 14.0:
        warnings.append(
            WarningRecord(
                code="orbit_epoch_age",
                message="Simulation midpoint is over 14 days from orbit epoch",
                details={"norad_id": config.norad_id, "tle_age_days_at_mid": age_days},
            )
        )
    satellite.warnings = warnings
    return LoadedOrbit(satellite, metadata, warnings)
