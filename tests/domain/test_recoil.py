import math

import pytest

from siege_coach_backend.domain.recoil import BURST_GAP_SECS, burst_metrics, segment_bursts, unwrap_deg


def ray(t, pitch=0.0, yaw=0.0):
    """A shotRays entry with a direction derived from yaw/pitch. Countdown clock: t decreases
    as the round progresses."""
    p = math.radians(pitch)
    y = math.radians(yaw)
    return {
        "timeSecs": t, "shooter": "alice", "shooterUnknownReason": None,
        "attribution": "geometric", "origin": [0.0, 0.0, 1.18],
        "direction": [math.cos(p) * math.cos(y), math.cos(p) * math.sin(y), math.sin(p)],
        "yawDeg": yaw, "pitchDeg": pitch, "rangeM": 10.0, "shotIndex": None,
    }


def test_segment_bursts_splits_on_gap_larger_than_threshold():
    # Two bullets 0.1 s apart, then a 1 s pause, then one more bullet.
    rays = [ray(150.0), ray(149.9), ray(148.9)]
    bursts = segment_bursts(rays)
    assert [len(b) for b in bursts] == [2, 1]


def test_segment_bursts_orders_earliest_real_time_first():
    # Input is shuffled; output must be descending timeSecs within and across bursts.
    rays = [ray(148.9), ray(150.0), ray(149.9)]
    bursts = segment_bursts(rays)
    assert [[r["timeSecs"] for r in b] for b in bursts] == [[150.0, 149.9], [148.9]]


def test_segment_bursts_gap_exactly_at_threshold_stays_in_burst():
    rays = [ray(150.0), ray(150.0 - BURST_GAP_SECS)]
    assert len(segment_bursts(rays)) == 1


def test_segment_bursts_gap_just_over_threshold_splits():
    rays = [ray(150.0), ray(150.0 - BURST_GAP_SECS - 0.001)]
    assert len(segment_bursts(rays)) == 2


def test_segment_bursts_empty_input():
    assert segment_bursts([]) == []


def test_unwrap_deg():
    assert unwrap_deg(350.0) == -10.0
    assert unwrap_deg(-350.0) == 10.0
    assert unwrap_deg(180.0) == 180.0
    assert unwrap_deg(0.0) == 0.0


def test_burst_metrics_vertical_drift_is_last_minus_first_pitch():
    burst = [ray(150.0, pitch=0.0), ray(149.9, pitch=2.0), ray(149.8, pitch=4.5)]
    m = burst_metrics(burst)
    assert m["shots"] == 3
    assert m["started_at_secs"] == 150.0
    assert m["duration_secs"] == pytest.approx(0.2)
    assert m["first_pitch_deg"] == 0.0
    assert m["vertical_drift_deg"] == pytest.approx(4.5)


def test_burst_metrics_horizontal_drift_unwraps_across_360():
    burst = [ray(150.0, yaw=359.0), ray(149.9, yaw=2.0)]
    assert burst_metrics(burst)["horizontal_drift_deg"] == pytest.approx(3.0)


def test_burst_metrics_peak_vertical_is_largest_excursion_from_first_bullet():
    # Climbs to +6 then the player pulls down past the start to -1; the peak is +6.
    burst = [ray(150.0, pitch=0.0), ray(149.9, pitch=6.0), ray(149.8, pitch=-1.0)]
    assert burst_metrics(burst)["peak_vertical_deg"] == pytest.approx(6.0)


def test_burst_metrics_peak_vertical_keeps_sign_of_largest_excursion():
    burst = [ray(150.0, pitch=0.0), ray(149.9, pitch=-3.0), ray(149.8, pitch=1.0)]
    assert burst_metrics(burst)["peak_vertical_deg"] == pytest.approx(-3.0)


def test_burst_metrics_spread_zero_when_every_bullet_shares_a_direction():
    burst = [ray(150.0, pitch=1.0, yaw=45.0)] * 4
    assert burst_metrics(burst)["spread_deg"] == 0.0


def test_burst_metrics_spread_symmetric_two_bullets():
    # Two bullets 4 degrees apart in pitch sit 2 degrees either side of their mean.
    burst = [ray(150.0, pitch=-2.0), ray(149.9, pitch=2.0)]
    assert burst_metrics(burst)["spread_deg"] == pytest.approx(2.0, abs=0.01)


def test_burst_metrics_single_bullet_tap():
    m = burst_metrics([ray(150.0, pitch=-12.0)])
    assert m["shots"] == 1
    assert m["duration_secs"] == 0.0
    assert m["vertical_drift_deg"] == 0.0
    assert m["horizontal_drift_deg"] == 0.0
    assert m["peak_vertical_deg"] == 0.0
    assert m["spread_deg"] == 0.0
    assert m["first_pitch_deg"] == -12.0


def test_burst_metrics_path_is_per_bullet_offset_from_first():
    rays = [ray(150.0, pitch=0.0, yaw=10.0), ray(149.9, pitch=1.5, yaw=10.4),
            ray(149.8, pitch=3.25, yaw=9.9)]
    m = burst_metrics(rays)
    assert m["path"] == [[0.0, 0.0], [0.4, 1.5], [-0.1, 3.25]]
    assert len(m["path"]) == m["shots"]


def test_burst_metrics_path_unwraps_yaw_across_360():
    rays = [ray(150.0, yaw=359.5), ray(149.9, yaw=0.5)]
    assert burst_metrics(rays)["path"] == [[0.0, 0.0], [1.0, 0.0]]


def test_burst_metrics_tap_path_is_single_origin():
    assert burst_metrics([ray(150.0, pitch=-4.0, yaw=45.0)])["path"] == [[0.0, 0.0]]
