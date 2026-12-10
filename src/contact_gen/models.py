"""Validated configuration and output schemas for contact-gen."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal, Self

import yaml
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    NonNegativeFloat,
    NonNegativeInt,
    PositiveFloat,
    model_validator,
)


def ensure_utc(value: datetime) -> datetime:
    if value.utcoffset() is None:
        raise ValueError("timestamp requires a UTC offset")
    return value.astimezone(UTC)


def format_utc_iso(value: datetime) -> str:
    return ensure_utc(value).isoformat().removesuffix("+00:00") + "Z"


UtcDatetime = Annotated[datetime, AfterValidator(ensure_utc)]


class SchemaModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class SimulationWindow(SchemaModel):
    start_utc: UtcDatetime
    end_utc: UtcDatetime

    @model_validator(mode="after")
    def validate_interval(self) -> Self:
        if self.start_utc >= self.end_utc:
            raise ValueError("start_utc must precede end_utc")
        return self


class SimulationConfig(SimulationWindow):
    sample_step_s: PositiveFloat = 1.0


class OrbitConfig(SchemaModel):
    source_name: str
    file: Path
    format: Literal["tle", "omm_json"]
    norad_id: int


class StationConfig(SchemaModel):
    station_id: str
    name: str
    lat_deg: float = Field(ge=-90, le=90)
    lon_deg: float = Field(ge=-180, le=180)
    alt_m: float
    min_elevation_deg: float = Field(ge=0, lt=90)
    link_profile: str


class StationsFileConfig(SchemaModel):
    simulation: SimulationConfig
    orbit: OrbitConfig
    stations: list[StationConfig] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_station_ids(self) -> Self:
        ids = {station.station_id for station in self.stations}
        if len(ids) != len(self.stations):
            raise ValueError("station_id must be unique")
        return self


class ElevationStep(SchemaModel):
    min_elev_deg: float = Field(ge=0, le=90)
    rate_bps: NonNegativeFloat


class LinkProfile(SchemaModel):
    model: Literal["constant_rate", "elevation_step_amc"]
    description: str
    setup_overhead_s: NonNegativeFloat
    teardown_overhead_s: NonNegativeFloat
    protocol_efficiency: float = Field(gt=0, le=1)
    effective_rate_bps: PositiveFloat | None = None
    steps: list[ElevationStep] | None = None

    @model_validator(mode="after")
    def validate_rate_model(self) -> Self:
        if self.model == "constant_rate":
            if self.effective_rate_bps is None or self.steps is not None:
                raise ValueError(
                    "constant_rate requires effective_rate_bps and omits steps"
                )
        elif not self.steps or self.effective_rate_bps is not None:
            raise ValueError(
                "elevation_step_amc requires nonempty steps and omits effective_rate_bps"
            )
        return self


class LinkProfilesFileConfig(SchemaModel):
    profiles: dict[str, LinkProfile]


def validate_cross_config(
    stations: StationsFileConfig, links: LinkProfilesFileConfig
) -> None:
    for station in stations.stations:
        if station.link_profile not in links.profiles:
            raise ValueError(
                f"station {station.station_id!r} references unknown link_profile "
                f"{station.link_profile!r}"
            )


def load_stations_config(path: Path | str) -> StationsFileConfig:
    path = Path(path)
    with path.open(encoding="utf-8") as stream:
        config = StationsFileConfig.model_validate(yaml.safe_load(stream))
    config.orbit.file = (path.parent / config.orbit.file).resolve()
    return config


def load_link_profiles_config(path: Path | str) -> LinkProfilesFileConfig:
    with Path(path).open(encoding="utf-8") as stream:
        return LinkProfilesFileConfig.model_validate(yaml.safe_load(stream))


class TrajectorySample(SchemaModel):
    time_utc: UtcDatetime
    epoch_s: float
    elev_deg: float
    az_deg: float
    slant_range_km: NonNegativeFloat
    instant_effective_bps: NonNegativeFloat = 0.0


class ContactWindowRecord(SchemaModel):
    window_id: str
    norad_id: int
    station_id: str
    aos_utc: UtcDatetime
    tca_utc: UtcDatetime
    los_utc: UtcDatetime
    aos_epoch: float
    los_epoch: float
    duration_s: PositiveFloat
    effective_tx_s: NonNegativeFloat
    max_elev_deg: float
    min_slant_range_km: NonNegativeFloat
    min_elev_threshold_deg: float
    link_profile: str
    capacity_bytes: NonNegativeInt
    avg_effective_bps: NonNegativeFloat
    truncated_start: bool
    truncated_end: bool
    overlap_group_id: str = ""

    @model_validator(mode="after")
    def validate_pass_times(self) -> Self:
        if self.aos_epoch >= self.los_epoch or self.aos_utc >= self.los_utc:
            raise ValueError("AOS must precede LOS")
        if self.aos_utc.timestamp() != self.aos_epoch:
            raise ValueError("aos_utc and aos_epoch must identify the same instant")
        if self.los_utc.timestamp() != self.los_epoch:
            raise ValueError("los_utc and los_epoch must identify the same instant")
        if not self.aos_utc <= self.tca_utc <= self.los_utc:
            raise ValueError("TCA must fall within the contact window")
        return self


class GeometrySource(SchemaModel):
    propagator: Literal["skyfield (sgp4)"] = "skyfield (sgp4)"
    earth_model: Literal["WGS84"] = "WGS84"
    timescale: Literal["skyfield builtin UTC"] = "skyfield builtin UTC"
    refraction: Literal["none (geometric elevation)"] = "none (geometric elevation)"


class OrbitInput(SchemaModel):
    source_name: str
    file: str
    sha256: str = Field(pattern=r"^[0-9a-fA-F]{64}$")
    norad_id: int
    tle_epoch_utc: UtcDatetime
    tle_age_days_at_mid: float


class WarningRecord(SchemaModel):
    code: str
    message: str
    details: dict[str, JsonValue] = Field(default_factory=dict)


class MetadataRecord(SchemaModel):
    schema_version: Literal["1.0"] = "1.0"
    generated_at_utc: UtcDatetime
    tool_version: str
    git_commit: str
    geometry_source: GeometrySource = Field(default_factory=GeometrySource)
    orbit_input: OrbitInput
    simulation_window: SimulationWindow
    capacity_assumptions_snapshot: dict[str, JsonValue]
    warnings: list[WarningRecord] = Field(default_factory=list)


class ValidationRow(SchemaModel):
    window_id: str
    station_id: str
    main_aos_utc: UtcDatetime
    ref_aos_utc: UtcDatetime
    aos_diff_s: float
    main_los_utc: UtcDatetime
    ref_los_utc: UtcDatetime
    los_diff_s: float
    main_max_elev_deg: float
    ref_max_elev_deg: float
    max_elev_diff_deg: NonNegativeFloat
    passed: bool
