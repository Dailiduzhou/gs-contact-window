"""Render a geometric pass profile from a saved run."""

from datetime import UTC
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt

from .exporter import load_pass_profile, load_windows_csv, pass_profile_path


def plot_pass(run_dir: Path, out: Path, window_id: str | None = None) -> None:
    windows = load_windows_csv(run_dir / "windows.csv")
    if not windows:
        raise ValueError("The run contains no windows to plot")
    if window_id is None:
        window = max(windows, key=lambda w: w.max_elev_deg)
    else:
        window = next((w for w in windows if w.window_id == window_id), None)
        if window is None:
            raise ValueError(f"Unknown window ID {window_id!r}")
    path = pass_profile_path(run_dir, window.window_id)
    if not path.is_file():
        raise FileNotFoundError(
            f"Missing {path}. Re-run generate with --export-profiles."
        )
    samples = load_pass_profile(path)
    if not samples:
        raise ValueError(f"Empty trajectory in {path}")
    fig, ax = plt.subplots(figsize=(9, 5), layout="constrained")
    try:
        ax.plot([s.time_utc for s in samples], [s.elev_deg for s in samples])
        ax.axhline(
            window.min_elev_threshold_deg,
            ls="--",
            color="gray",
            label=f"Min elev ({window.min_elev_threshold_deg}°)",
        )
        for time, elev, label in (
            (window.aos_utc, samples[0].elev_deg, f"AOS ({window.aos_utc:%H:%M:%SZ})"),
            (
                window.tca_utc,
                window.max_elev_deg,
                f"MAX ({window.tca_utc:%H:%M:%SZ}, {window.max_elev_deg:.2f}°)",
            ),
            (window.los_utc, samples[-1].elev_deg, f"LOS ({window.los_utc:%H:%M:%SZ})"),
        ):
            ax.scatter(time, elev, label=label, zorder=3)
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M:%S", tz=UTC))
        ax.set(
            xlabel=f"UTC time ({window.aos_utc:%Y-%m-%d})",
            ylabel="Geometric elevation (deg)",
            title=f"NORAD {window.norad_id} · {window.station_id} · {window.window_id}\n"
            f"Maximum {window.max_elev_deg:.2f}° · {window.capacity_bytes:,} bytes "
            f"({window.capacity_bytes / 1e6:.2f} MB)",
        )
        ax.legend()
        out.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(out, format="png")
    finally:
        plt.close(fig)
