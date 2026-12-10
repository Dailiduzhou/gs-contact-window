from datetime import UTC, datetime

import pytest

from contact_gen.capacity import compute_capacity
from contact_gen.models import ContactWindowRecord, LinkProfile, TrajectorySample


def trajectory(points):
    samples = [
        TrajectorySample(
            time_utc=datetime.fromtimestamp(t, UTC),
            epoch_s=t,
            elev_deg=elev,
            az_deg=0,
            slant_range_km=500,
            instant_effective_bps=123,
        )
        for t, elev in points
    ]
    first, last = samples[0], samples[-1]
    peak = max(samples, key=lambda s: s.elev_deg)
    window = ContactWindowRecord(
        window_id="W0001",
        station_id="A",
        norad_id=1,
        aos_utc=first.time_utc,
        tca_utc=peak.time_utc,
        los_utc=last.time_utc,
        aos_epoch=first.epoch_s,
        los_epoch=last.epoch_s,
        duration_s=last.epoch_s - first.epoch_s,
        effective_tx_s=0,
        max_elev_deg=peak.elev_deg,
        min_slant_range_km=500,
        min_elev_threshold_deg=0,
        link_profile="demo",
        capacity_bytes=0,
        avg_effective_bps=0,
        truncated_start=False,
        truncated_end=False,
    )
    return window, samples


def profile(model, setup=15, teardown=5):
    rates = (
        {
            "steps": [
                {"min_elev_deg": 25, "rate_bps": 5e6},
                {"min_elev_deg": 10, "rate_bps": 2e6},
            ]
        }
        if model == "elevation_step_amc"
        else {"effective_rate_bps": 5e6}
    )
    return LinkProfile(
        model=model,
        description="test",
        setup_overhead_s=setup,
        teardown_overhead_s=teardown,
        protocol_efficiency=0.9,
        **rates,
    )


@pytest.mark.parametrize(
    "model,expected,low",
    [("constant_rate", 157500000, 4500000), ("elevation_step_amc", 96750000, 1800000)],
)
def test_hand_calculated_capacity(model, expected, low):
    window, samples = trajectory((t, 30 if 100 <= t <= 200 else 12) for t in range(301))
    compute_capacity(window, samples, profile(model))
    assert window.effective_tx_s == 280
    assert window.capacity_bytes == expected
    assert window.avg_effective_bps == expected * 8 / 300
    assert [samples[i].instant_effective_bps for i in [14, 15, 100, 295, 296]] == [
        0,
        low,
        4500000,
        low,
        0,
    ]


@pytest.mark.parametrize("model", ["constant_rate", "elevation_step_amc"])
@pytest.mark.parametrize("duration", [10, 20])
def test_setup_consumes_pass(model, duration):
    window, samples = trajectory([(0, 30), (duration, 30)])
    compute_capacity(window, samples, profile(model))
    assert (window.effective_tx_s, window.capacity_bytes, window.avg_effective_bps) == (
        0,
        0,
        0,
    )
    assert all(s.instant_effective_bps == 0 for s in samples)


def test_clipped_midpoints():
    window, samples = trajectory([(0, 0), (10, 30), (20, 0)])
    compute_capacity(window, samples, profile("elevation_step_amc", 8, 1))
    # Clipped midpoints are 27 and 16.5 degrees, for 2 and 9 seconds.
    assert window.capacity_bytes == 3150000


def test_fractional_steps_exact_byte():
    window, samples = trajectory((t / 10, 10) for t in range(11))
    link = profile("elevation_step_amc", 0, 0)
    link.steps[-1].rate_bps = 80
    compute_capacity(window, samples, link)
    assert window.capacity_bytes == 9


@pytest.mark.parametrize(
    "last,expected_bytes", [(24.999999999999996, 112500), (25.0, 281250)]
)
def test_midpoint_at_amc_boundary(last, expected_bytes):
    window, samples = trajectory([(0, 25), (1, last)])
    # The clipped midpoint is one quarter of the way along the segment.
    # In the lower-rate case it is 24.999999999999999 degrees.
    compute_capacity(window, samples, profile("elevation_step_amc", 0, 0.5))
    assert window.capacity_bytes == expected_bytes
