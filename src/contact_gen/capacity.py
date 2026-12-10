"""Estimate payload capacity from geometric pass samples and link assumptions."""

from collections.abc import Sequence
from decimal import Decimal
from itertools import pairwise

from .models import ContactWindowRecord, LinkProfile, TrajectorySample


def _decimal(value: float) -> Decimal:
    return Decimal(str(value))


def compute_capacity(
    window: ContactWindowRecord,
    samples: Sequence[TrajectorySample],
    profile: LinkProfile,
) -> None:
    """Update the window totals and the original samples' instantaneous rates."""
    start = _decimal(window.aos_epoch) + _decimal(profile.setup_overhead_s)
    end = _decimal(window.los_epoch) - _decimal(profile.teardown_overhead_s)
    duration = max(Decimal(0), end - start)
    efficiency = _decimal(profile.protocol_efficiency)
    steps = sorted(
        profile.steps or [], key=lambda step: step.min_elev_deg, reverse=True
    )

    def effective_rate(elevation: Decimal) -> Decimal:
        if profile.effective_rate_bps is not None:
            return _decimal(profile.effective_rate_bps) * efficiency
        for step in steps:
            if elevation >= _decimal(step.min_elev_deg):
                return _decimal(step.rate_bps) * efficiency
        return Decimal(0)

    bits = Decimal(0)
    times = [_decimal(s.epoch_s) for s in samples]
    if duration and profile.model == "constant_rate":
        bits = duration * effective_rate(Decimal(0))
    elif duration:
        if not times or times[0] > start or times[-1] < end:
            raise ValueError(
                "AMC trajectory must cover the effective transmit interval"
            )
        for (t0, t1), (s0, s1) in zip(pairwise(times), pairwise(samples), strict=True):
            if t0 >= t1:
                raise ValueError("AMC sample times must increase")
            left, right = max(start, t0), min(end, t1)
            if left >= right:
                continue
            # For a linear segment the mean of its clipped endpoint elevations
            # equals its interpolated elevation at the clipped time midpoint.
            fraction = ((left - t0) + (right - t0)) / (2 * (t1 - t0))
            e0, e1 = _decimal(s0.elev_deg), _decimal(s1.elev_deg)
            midpoint = e0 + fraction * (e1 - e0)
            bits += (right - left) * effective_rate(midpoint)

    for t, sample in zip(times, samples, strict=True):
        sample.instant_effective_bps = (
            float(effective_rate(_decimal(sample.elev_deg)))
            if duration and start <= t <= end
            else 0.0
        )
    window.effective_tx_s = float(duration)
    window.capacity_bytes = int(bits / 8)
    window.avg_effective_bps = (
        window.capacity_bytes * 8.0 / window.duration_s if window.duration_s else 0.0
    )
