import math

import pytest

from siege_coach_backend.domain.recoil import BURST_GAP_SECS, segment_bursts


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
