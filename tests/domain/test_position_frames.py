from siege_coach_backend.domain.position_frames import merge_native_channels


def test_position_is_held_at_a_tick_where_only_yaw_fired():
    # origin 2.0. Position at elapsed 0.0 and 0.1; yaw fires at elapsed 0.05 between them.
    # Interpolation would give x = 0.5 here. Nothing may be invented.
    trace = [[2.0, 0.0, 0.0, 0.0], [1.9, 1.0, 0.0, 0.0]]
    yaw = [[2.0, 0.0], [1.95, 90.0]]
    out = merge_native_channels(trace, yaw, [], [], origin=2.0, duration_s=2.0)
    mid = next(f for f in out if abs(f["t"] - 0.05) < 1e-9)
    assert mid["x"] == 0.0
    assert mid["yaw"] == 90.0


def test_yaw_is_held_across_a_long_silence():
    # Yaw fires only while turning, so silence means facing was held. Interpolating across
    # it would invent a slow turn during a held angle.
    trace = [[2.0, 0.0, 0.0, 0.0], [1.5, 1.0, 0.0, 0.0], [1.0, 2.0, 0.0, 0.0]]
    yaw = [[2.0, 0.0], [1.0, 90.0]]
    out = merge_native_channels(trace, yaw, [], [], origin=2.0, duration_s=2.0)
    mid = next(f for f in out if abs(f["t"] - 0.5) < 1e-9)
    assert mid["yaw"] == 0.0


def test_repeated_lean_values_do_not_create_frames():
    trace = [[2.0, 0.0, 0.0, 0.0]]
    lean = [[2.0, 0], [1.99, 0], [1.98, 0], [1.97, 1]]
    out = merge_native_channels(trace, [], lean, [], origin=2.0, duration_s=2.0)
    assert [f["t"] for f in out] == [0.0, 0.03]
    assert [f["lean"] for f in out] == [0, 1]


def test_ticks_before_the_first_trace_sample_are_dropped():
    # A frame with no position is useless to the map and the first-person panel.
    trace = [[1.5, 3.0, 0.0, 0.0]]
    # Both channels are sampled only BEFORE the first trace sample, so each value can
    # reach the output solely by being carried in.
    yaw = [[2.0, 10.0]]
    lean = [[2.0, 1]]
    pitch = [[2.0, -8.25]]
    out = merge_native_channels(trace, yaw, lean, pitch, origin=2.0, duration_s=2.0)
    assert [f["t"] for f in out] == [0.5]
    # A yaw or lean sample earlier than the first trace sample contributes no tick of its
    # own, but its value must still be held into the first emitted frame.
    assert out[0]["yaw"] == 10.0
    assert out[0]["lean"] == 1
    assert out[0]["pitch"] == -8.25


def test_samples_past_duration_are_clipped():
    trace = [[2.0, 0.0, 0.0, 0.0], [0.5, 9.0, 0.0, 0.0]]
    out = merge_native_channels(trace, [], [], [], origin=2.0, duration_s=1.0)
    assert [f["t"] for f in out] == [0.0]


def test_absent_lean_channel_stays_none():
    trace = [[2.0, 0.0, 0.0, 0.0]]
    out = merge_native_channels(trace, [], [], [], origin=2.0, duration_s=2.0)
    assert out[0]["lean"] is None


def test_absent_yaw_channel_stays_none():
    trace = [[2.0, 0.0, 0.0, 0.0]]
    out = merge_native_channels(trace, [], [], [], origin=2.0, duration_s=2.0)
    assert out[0]["yaw"] is None


def test_no_trace_yields_no_frames():
    assert merge_native_channels([], [[2.0, 10.0]], [[2.0, 1]], [], origin=2.0, duration_s=2.0) == []


def test_output_is_ascending_and_deduplicated():
    trace = [[2.0, 0.0, 0.0, 0.0], [1.9, 1.0, 0.0, 0.0]]
    yaw = [[2.0, 5.0], [1.9, 6.0]]
    lean = [[2.0, 0], [1.9, 1]]
    out = merge_native_channels(trace, yaw, lean, [], origin=2.0, duration_s=2.0)
    ts = [f["t"] for f in out]
    assert ts == sorted(ts)
    assert len(ts) == len(set(ts))
    assert ts == [0.0, 0.1]


def test_yaw_is_normalized_into_zero_to_360():
    trace = [[2.0, 0.0, 0.0, 0.0]]
    yaw = [[2.0, -90.0]]
    out = merge_native_channels(trace, yaw, [], [], origin=2.0, duration_s=2.0)
    assert out[0]["yaw"] == 270.0


def test_x_y_and_z_are_each_carried_from_their_own_component():
    trace = [[2.0, 1.0, 2.0, 3.0]]
    out = merge_native_channels(trace, [], [], [], origin=2.0, duration_s=2.0)
    assert (out[0]["x"], out[0]["y"], out[0]["z"]) == (1.0, 2.0, 3.0)


def test_pitch_is_held_between_its_own_samples():
    trace = [[2.0, 0.0, 0.0, 0.0], [1.9, 1.0, 0.0, 0.0]]
    pitch = [[2.0, -12.5]]
    out = merge_native_channels(trace, [], [], pitch, origin=2.0, duration_s=2.0)
    assert [f["pitch"] for f in out] == [-12.5, -12.5]


def test_repeated_pitch_values_do_not_create_frames():
    # Pitch repeats about twice per real change, so keying every sample would fill the
    # output with rows whose other channels are all stale.
    trace = [[2.0, 0.0, 0.0, 0.0]]
    pitch = [[2.0, 5.0], [1.99, 5.0], [1.98, 5.0], [1.97, -3.0]]
    out = merge_native_channels(trace, [], [], pitch, origin=2.0, duration_s=2.0)
    assert [f["t"] for f in out] == [0.0, 0.03]
    assert [f["pitch"] for f in out] == [5.0, -3.0]


def test_absent_pitch_channel_stays_none():
    # Parses older than r6-rec-parser 0.4.3 carry no pitch; it must not read as level.
    trace = [[2.0, 0.0, 0.0, 0.0]]
    out = merge_native_channels(trace, [], [], [], origin=2.0, duration_s=2.0)
    assert out[0]["pitch"] is None
