import pytest

from siege_coach_backend.domain.position_resampling import (
    GAP_HOLD_S,
    resample_lean,
    resample_position_trace,
    resample_yaw,
)


def test_resample_position_trace_interpolates_within_a_small_gap():
    # Round lasts 2s (duration_s=2.0). Countdown trace: t=2.0 (round start, pos (0,0,0)),
    # then a keyframe at t=1.9 -> elapsed 0.1s at (1,0,0) (a 0.1s gap, inside GAP_HOLD_S).
    trace = [(2.0, 0.0, 0.0, 0.0), (1.9, 1.0, 0.0, 0.0)]
    # NOTE: rate_hz=20.0 here (not the 10.0 given verbatim in the task-2 brief) -- see
    # task-2-report.md for why. rate_hz=10.0 gives a 0.1s output step, which never lands a
    # sample exactly at elapsed=0.05s (the brief's own comment below requires that landing),
    # so the brief's verbatim test/impl pair cannot pass as written. rate_hz=20.0 (0.05s step)
    # is the minimal fix consistent with the test's own narration.
    out = resample_position_trace(trace, rate_hz=20.0, duration_s=2.0)
    # At elapsed=0.05s (halfway through the 0.1s gap), x should be linearly interpolated to 0.5.
    sample = next(f for f in out if abs(f[0] - 0.05) < 1e-6)
    assert sample[1] == pytest.approx(0.5, abs=0.01)


def test_resample_position_trace_holds_across_a_large_gap():
    # A 1.0s gap between two keyframes -- larger than GAP_HOLD_S -- must NOT interpolate.
    assert GAP_HOLD_S < 1.0
    trace = [(2.0, 0.0, 0.0, 0.0), (1.0, 100.0, 0.0, 0.0)]
    out = resample_position_trace(trace, rate_hz=10.0, duration_s=2.0)
    sample = next(f for f in out if abs(f[0] - 0.5) < 1e-6)
    assert sample[1] == pytest.approx(0.0, abs=0.01)  # held at the pre-gap position


def test_resample_position_trace_holds_last_value_after_final_keyframe():
    trace = [(2.0, 0.0, 0.0, 0.0), (0.5, 5.0, 0.0, 0.0)]
    out = resample_position_trace(trace, rate_hz=10.0, duration_s=2.0)
    assert out[-1] == pytest.approx((2.0, 5.0, 0.0, 0.0))


def test_resample_position_trace_empty_input_returns_empty():
    assert resample_position_trace([], rate_hz=5.0, duration_s=10.0) == []


def test_resample_yaw_interpolates_within_a_small_gap():
    # Round lasts 2s. Countdown trace: t=2.0 (round start, 0deg), then a keyframe at
    # t=1.9 -> elapsed 0.1s at 90deg (a 0.1s gap, inside GAP_HOLD_S).
    yaw = [(2.0, 0.0), (1.9, 90.0)]
    out = resample_yaw(yaw, rate_hz=20.0, duration_s=2.0)
    # At elapsed=0.05s (halfway through the 0.1s gap), yaw should be linearly interpolated to 45.
    sample = next(f for f in out if abs(f[0] - 0.05) < 1e-6)
    assert sample[1] == pytest.approx(45.0, abs=0.01)


def test_resample_yaw_holds_across_a_large_gap():
    # A 1.0s gap between two keyframes, larger than GAP_HOLD_S, must NOT interpolate.
    assert GAP_HOLD_S < 1.0
    yaw = [(2.0, 0.0), (1.0, 90.0)]
    out = resample_yaw(yaw, rate_hz=10.0, duration_s=2.0)
    # Just before the turn (elapsed 0.9s, countdown 1.1s) must still read the OLD value (0deg),
    # not something interpolated between 0 and 90.
    sample = next(f for f in out if abs(f[0] - 0.9) < 1e-6)
    assert sample[1] == pytest.approx(0.0)
    # After the turn (elapsed 1.0s) must read the NEW value.
    sample_after = next(f for f in out if abs(f[0] - 1.0) < 1e-6)
    assert sample_after[1] == pytest.approx(90.0)


def test_resample_yaw_interpolates_the_short_way_across_the_wraparound():
    # Countdown trace: yaw=350deg at round start, turns to 10deg with a 0.1s gap (inside
    # GAP_HOLD_S). The short path crosses 0/360 (a 20deg turn), never through 180.
    yaw = [(2.0, 350.0), (1.9, 10.0)]
    out = resample_yaw(yaw, rate_hz=20.0, duration_s=2.0)
    sample = next(f for f in out if abs(f[0] - 0.05) < 1e-6)
    # Halfway across a 20deg turn from 350deg lands at 0 (equivalently 360), not 180.
    assert sample[1] == pytest.approx(0.0, abs=0.01) or sample[1] == pytest.approx(360.0, abs=0.01)


def test_resample_yaw_empty_input_returns_empty():
    assert resample_yaw([], rate_hz=5.0, duration_s=10.0) == []


def test_resample_lean_never_interpolates_across_a_small_gap():
    # The behavior that separates lean from yaw. This gap is 0.1s, inside GAP_HOLD_S, so
    # resample_yaw would interpolate it. Lean is categorical: averaging -1 and 1 would invent
    # a centered moment the player never had.
    assert GAP_HOLD_S >= 0.1
    lean = [(2.0, -1), (1.9, 1)]
    out = resample_lean(lean, rate_hz=20.0, duration_s=2.0)
    sample = next(f for f in out if abs(f[0] - 0.05) < 1e-6)
    assert sample[1] == -1


def test_resample_lean_switches_on_the_sample_at_or_before_t():
    lean = [(2.0, 0), (1.5, 1)]
    out = resample_lean(lean, rate_hz=10.0, duration_s=2.0)
    before = next(f for f in out if abs(f[0] - 0.4) < 1e-6)
    at = next(f for f in out if abs(f[0] - 0.5) < 1e-6)
    assert before[1] == 0
    assert at[1] == 1


def test_resample_lean_holds_last_value_after_final_keyframe():
    lean = [(2.0, 0), (0.5, -1)]
    out = resample_lean(lean, rate_hz=10.0, duration_s=2.0)
    assert out[-1] == (2.0, -1)


def test_resample_lean_yields_only_the_three_parser_values():
    lean = [(2.0, 0), (1.7, 1), (1.2, -1), (0.4, 0)]
    out = resample_lean(lean, rate_hz=20.0, duration_s=2.0)
    assert len(out) == 41
    assert {v for _, v in out} == {-1, 0, 1}
    assert all(isinstance(v, int) for _, v in out)


def test_resample_lean_empty_input_returns_empty():
    assert resample_lean([], rate_hz=5.0, duration_s=10.0) == []
