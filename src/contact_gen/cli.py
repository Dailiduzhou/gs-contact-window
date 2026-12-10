"""Command line entry points for generating, plotting and validating passes."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import typer

from . import __version__
from .capacity import compute_capacity
from .exporter import (
    export_metadata_json,
    export_pass_profiles,
    export_validation_report_csv,
    export_windows_csv,
    git_commit,
    load_windows_csv,
)
from .models import (
    MetadataRecord,
    SimulationWindow,
    load_link_profiles_config,
    load_stations_config,
    validate_cross_config,
)

app = typer.Typer(help="Generate and verify offline ground station contact windows.")
InputFile = Annotated[Path, typer.Option(exists=True, dir_okay=False, readable=True)]
OutputPath = Annotated[Path, typer.Option()]


@app.command()
def generate(
    config: InputFile,
    links: InputFile,
    out: OutputPath,
    export_profiles: Annotated[bool, typer.Option("--export-profiles")] = False,
) -> None:
    """Compute geometric windows and downlink payload estimates."""
    from .geometry import generate_windows
    from .orbit import load_orbit

    cfg = load_stations_config(config)
    profiles = load_link_profiles_config(links)
    validate_cross_config(cfg, profiles)
    orbit = load_orbit(cfg.orbit, cfg.simulation)
    windows, trajectories = generate_windows(orbit, cfg.simulation, cfg.stations)
    for window in windows:
        compute_capacity(
            window,
            trajectories[window.window_id],
            profiles.profiles[window.link_profile],
        )
    metadata = MetadataRecord(
        generated_at_utc=datetime.now(UTC),
        tool_version=__version__,
        git_commit=git_commit(),
        orbit_input=orbit.metadata,
        warnings=orbit.warnings,
        simulation_window=SimulationWindow(
            start_utc=cfg.simulation.start_utc, end_utc=cfg.simulation.end_utc
        ),
        capacity_assumptions_snapshot=profiles.model_dump(
            mode="json", exclude_none=True
        ),
    )
    export_windows_csv(out / "windows.csv", windows)
    export_metadata_json(out / "metadata.json", metadata)
    export_pass_profiles(out, trajectories if export_profiles else {})
    typer.echo(f"Wrote {len(windows)} windows to {out}")


@app.command()
def plot(
    run_dir: Annotated[Path, typer.Option(exists=True, file_okay=False)],
    out: OutputPath,
    window_id: Annotated[str | None, typer.Option()] = None,
) -> None:
    """Plot a selected pass, defaulting to the highest elevation."""
    from .plotter import plot_pass

    try:
        plot_pass(run_dir, out, window_id)
    except (FileNotFoundError, ValueError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc


@app.command()
def validate(
    config: InputFile,
    windows: InputFile,
    out: OutputPath,
    max_time_diff_s: Annotated[float, typer.Option(min=0.0)] = 2.0,
) -> None:
    """Compare every window with the independent SGP4/ENU reference."""
    from .validator import IncompletePairing, validate_windows

    try:
        rows = validate_windows(
            load_stations_config(config), load_windows_csv(windows), max_time_diff_s
        )
    except IncompletePairing as exc:
        export_validation_report_csv(out, exc.paired_rows)
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    export_validation_report_csv(out, rows)
    passed = sum(row.passed for row in rows)
    typer.echo(f"{passed}/{len(rows)} windows passed")
    if passed != len(rows):
        raise typer.Exit(1)
