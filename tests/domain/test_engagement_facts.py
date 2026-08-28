import pytest

from siege_coach_backend.domain.engagement_facts import (
    CLIP_LEAD_S, CLIP_TAIL_S, EYE_HEIGHT_M, SIGHT_HALF_ANGLE_DEG, SIGHT_RANGE_M,
    engagement_facts, frame_at, in_view,
)


def frames(points):
    """points: [(t, x, y, yaw), ...] at any spacing; z is 0."""
    return [{"t": t, "x": x, "y": y, "z": 0.0, "yaw": yaw} for t, x, y, yaw in points]


def shot(t, yaw=0.0, pitch=0.0, **extra):
    return {"t": t, "x": 0.0, "y": 0.0, "z": EYE_HEIGHT_M, "yaw": yaw, "pitch": pitch,
            "range_m": 10.0, **extra}


def test_in_view_true_inside_cone_and_range():
    viewer = {"t": 0, "x": 0.0, "y": 0.0, "z": 0.0, "yaw": -90.0}     # facing +x
    assert in_view(viewer, {"t": 0, "x": 10.0, "y": 3.0, "z": 0.0, "yaw": 0.0})


def test_in_view_false_outside_cone_or_range_or_without_yaw():
    viewer = {"t": 0, "x": 0.0, "y": 0.0, "z": 0.0, "yaw": -90.0}
    assert not in_view(viewer, {"t": 0, "x": -10.0, "y": 0.0, "z": 0.0, "yaw": 0.0})   # behind
    assert not in_view(viewer, {"t": 0, "x": SIGHT_RANGE_M + 1.0, "y": 0.0, "z": 0.0, "yaw": 0.0})
    assert not in_view({**viewer, "yaw": None}, {"t": 0, "x": 5.0, "y": 0.0, "z": 0.0, "yaw": 0.0})


def test_in_view_uses_the_parser_yaw_convention_not_a_raw_bearing():
    viewer = {"t": 0, "x": 0.0, "y": 0.0, "z": 0.0, "yaw": -90.0}
    assert in_view(viewer, {"t": 0, "x": 10.0, "y": 0.0, "z": 0.0, "yaw": 0.0})
    assert not in_view({**viewer, "yaw": 0.0}, {"t": 0, "x": 10.0, "y": 0.0, "z": 0.0, "yaw": 0.0})


def test_in_view_cone_edge_uses_half_angle_and_wraps_across_360():
    viewer = {"t": 0, "x": 0.0, "y": 0.0, "z": 0.0, "yaw": 260.0}     # bearing 350
    # bearing 10 degrees is 20 degrees off a bearing of 350, inside a 45 degree half angle
    assert in_view(viewer, {"t": 0, "x": 9.85, "y": 1.74, "z": 0.0, "yaw": 0.0})
    # bearing 350 + 46 is just outside
    just_out = 350.0 + SIGHT_HALF_ANGLE_DEG + 1.0
    import math
    r = math.radians(just_out)
    assert not in_view(viewer, {"t": 0, "x": 10 * math.cos(r), "y": 10 * math.sin(r), "z": 0.0, "yaw": 0.0})


def test_in_view_false_when_elevation_exceeds_the_half_angle():
    # dead-on horizontal bearing (yaw -90 faces +x), but 6 m up over 5 m of ground distance
    # is atan2(6, 5) = 50.2 degrees of elevation, well past the 45 degree half angle.
    viewer = {"t": 0, "x": 0.0, "y": 0.0, "z": 0.0, "yaw": -90.0}
    assert not in_view(viewer, {"t": 0, "x": 5.0, "y": 0.0, "z": 6.0, "yaw": 0.0})


def test_in_view_true_same_floor_with_small_z_difference():
    viewer = {"t": 0, "x": 0.0, "y": 0.0, "z": 0.0, "yaw": -90.0}
    assert in_view(viewer, {"t": 0, "x": 5.0, "y": 0.0, "z": 0.2, "yaw": 0.0})


def test_frame_at_returns_latest_frame_not_after_t():
    fs = frames([(0.0, 0, 0, 0), (0.2, 1, 0, 0), (0.4, 2, 0, 0)])
    assert frame_at(fs, 0.3)["x"] == 1
    assert frame_at(fs, 0.0)["x"] == 0
    assert frame_at(fs, 9.0)["x"] == 2
    assert frame_at([], 1.0) is None
    assert frame_at(fs, -0.1) is None


def _fight():
    # a stands at the origin facing +x the whole time and sees b from t=10.
    # b walks toward a along +x, facing -x (toward a) from t=11.
    a = {"username": "Killer", "frames": frames([(t / 5, 0.0, 0.0, -90.0) for t in range(0, 101)]),
         "shots": [shot(12.0), shot(12.1), shot(12.2)]}
    b_frames = []
    for i in range(0, 101):
        t = i / 5
        x = 40.0 - t if t < 20 else 20.0          # 40 m away at t=0, 20 m at t=20
        yaw = 90.0 if t >= 11 else 0.0            # facing -x from t=11, +y before that
        b_frames.append({"t": t, "x": x, "y": 0.0, "z": 0.0, "yaw": yaw})
    b = {"username": "Victim", "frames": b_frames, "shots": [shot(12.5)]}
    return a, b


def test_engagement_facts_sight_shot_reaction_and_counts():
    a, b = _fight()
    f = engagement_facts(a, b, kill_t=14.0, duration_s=100.0)
    # a first sees b when b comes inside 30 m: x = 30 at t = 10.
    assert f["first_sight"]["player"] == "Killer"
    assert f["first_sight"]["t"] == pytest.approx(10.0)
    assert f["first_sight"]["lead_s"] == pytest.approx(1.0)      # b turns to face a at t=11
    assert f["first_shot"] == {"player": "Killer", "t": 12.0, "lead_s": 0.5}
    assert f["reaction_s"] == pytest.approx(2.0)
    assert f["shots"] == {"a": 3, "b": 1}
    assert f["hits"] == {"a": None, "b": None}
    assert f["closest_miss_deg"] == {"a": None, "b": None}
    assert f["distance_m"] == pytest.approx(26.0)                 # b at x = 40 - 14
    assert f["victim_moving"] is True
    assert f["coverage"] == {"a_rays": True, "b_rays": True, "a_trace": True, "b_trace": True}
    assert f["clip"] == {"start_t": pytest.approx(10.0 - CLIP_LEAD_S),
                         "end_t": pytest.approx(14.0 + CLIP_TAIL_S)}


def test_engagement_facts_reaction_s_none_when_own_shot_precedes_own_first_sight():
    a, b = _fight()
    a["shots"].insert(0, shot(9.0))          # before a's first sight of b at t=10
    f = engagement_facts(a, b, kill_t=14.0, duration_s=100.0)
    assert f["reaction_s"] is None
    assert f["first_shot"]["t"] == 9.0


def test_engagement_facts_window_excludes_shots_before_the_fight():
    a, b = _fight()
    a["shots"].insert(0, shot(1.0))                                # 13 s before the kill
    f = engagement_facts(a, b, kill_t=14.0, duration_s=100.0)
    assert f["shots"]["a"] == 3
    assert f["first_shot"]["t"] == 12.0


def test_engagement_facts_hits_and_closest_miss_from_linked_shots():
    a, b = _fight()
    a["shots"] = [shot(12.0, hit=True, target={"player": "Victim", "miss_deg": 0.0, "distance_m": 28.0}),
                  shot(12.1, hit=False, target={"player": "Victim", "miss_deg": 2.5, "distance_m": 27.9}),
                  shot(12.2, hit=False, target={"player": "Someone", "miss_deg": 0.4, "distance_m": 5.0}),
                  shot(12.3, hit=False, target=None)]
    f = engagement_facts(a, b, kill_t=14.0, duration_s=100.0)
    assert f["hits"] == {"a": 1, "b": None}
    assert f["closest_miss_deg"] == {"a": 2.5, "b": None}


def test_engagement_facts_all_null_when_traces_missing():
    a = {"username": "Killer", "frames": [], "shots": []}
    b = {"username": "Victim", "frames": [], "shots": []}
    f = engagement_facts(a, b, kill_t=14.0, duration_s=100.0)
    assert f["first_sight"] == {"player": None, "t": None, "lead_s": None}
    assert f["first_shot"] == {"player": None, "t": None, "lead_s": None}
    assert f["reaction_s"] is None and f["distance_m"] is None and f["victim_moving"] is None
    assert f["shots"] == {"a": 0, "b": 0}
    assert f["coverage"] == {"a_rays": False, "b_rays": False, "a_trace": False, "b_trace": False}
    assert f["clip"] == {"start_t": pytest.approx(14.0 - CLIP_LEAD_S), "end_t": pytest.approx(15.0)}


def test_engagement_facts_clip_is_floored_at_zero_and_capped_at_duration():
    a, b = _fight()
    f = engagement_facts(a, b, kill_t=1.0, duration_s=1.5)
    assert f["clip"]["start_t"] == 0.0
    assert f["clip"]["end_t"] == 1.5
