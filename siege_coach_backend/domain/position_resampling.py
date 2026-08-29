"""
Fixed-rate resampling of the sparse (t, x, y, z) position traces and sparse (t, deg) yaw
samples r6-rec-parser stores per player per round, for the match replay viewer. Pure
functions only -- no DB/API/LLM calls -- mirroring domain/impact_score.py's pattern.

Input traces are sorted DESCENDING in countdown seconds (the order r6-rec-parser's own
positions.py produces, since a round's clock counts down from duration_s to 0). Output is
sorted ASCENDING in elapsed seconds (0.0 at round start), which is the natural scrub-bar
convention for a replay UI -- the caller never has to reason about a countdown clock.
"""

GAP_HOLD_S = 0.15  # matches r6-rec-parser's own resample_trace() gap-hold threshold


def _to_elapsed_ascending(entries, duration_s):
    """(countdown_s, ...) descending -> (elapsed_s, ...) ascending, elapsed = duration_s - countdown."""
    converted = [(round(duration_s - e[0], 3),) + tuple(e[1:]) for e in entries]
    converted.sort(key=lambda e: e[0])
    return converted


def resample_position_trace(trace, rate_hz, duration_s):
    if not trace or rate_hz <= 0:
        return []
    asc = _to_elapsed_ascending(trace, duration_s)
    step = 1.0 / rate_hz
    out = []
    i = 0
    n = len(asc)
    t = 0.0
    while t <= duration_s + 1e-9:
        while i + 1 < n and asc[i + 1][0] <= t:
            i += 1
        a = asc[i]
        b = asc[i + 1] if i + 1 < n else None
        if b is None or a[0] >= t:
            out.append((round(t, 3), a[1], a[2], a[3]))
        else:
            dt = b[0] - a[0]
            if dt <= 0.0 or dt > GAP_HOLD_S:
                out.append((round(t, 3), a[1], a[2], a[3]))
            else:
                f = (t - a[0]) / dt
                out.append((
                    round(t, 3),
                    round(a[1] + (b[1] - a[1]) * f, 2),
                    round(a[2] + (b[2] - a[2]) * f, 2),
                    round(a[3] + (b[3] - a[3]) * f, 2),
                ))
        t = round(t + step, 3)
    return out


def _lerp_angle_deg(a, b, f):
    """Shortest-path interpolation between two angles in degrees, normalized to [0, 360]
    (360.0 itself is reachable at a floating-point boundary; callers already treat the
    range as circular, so this is not a special case for them)."""
    diff = ((b - a + 180) % 360 + 360) % 360 - 180
    return (a + diff * f) % 360


def resample_yaw(yaw, rate_hz, duration_s):
    if not yaw or rate_hz <= 0:
        return []
    asc = _to_elapsed_ascending(yaw, duration_s)
    step = 1.0 / rate_hz
    out = []
    i = 0
    n = len(asc)
    t = 0.0
    while t <= duration_s + 1e-9:
        while i + 1 < n and asc[i + 1][0] <= t:
            i += 1
        a = asc[i]
        b = asc[i + 1] if i + 1 < n else None
        if b is None or a[0] >= t:
            out.append((round(t, 3), a[1] % 360.0))
        else:
            dt = b[0] - a[0]
            if dt <= 0.0 or dt > GAP_HOLD_S:
                out.append((round(t, 3), a[1] % 360.0))
            else:
                f = (t - a[0]) / dt
                out.append((round(t, 3), round(_lerp_angle_deg(a[1], b[1], f), 2)))
        t = round(t + step, 3)
    return out


def resample_lean(lean, rate_hz, duration_s):
    """Lean direction (-1 left, 0 centered, 1 right) held to the last sample at or before t.

    Categorical, so unlike the trace and yaw resamplers this never interpolates: averaging a
    left and a right lean would invent a centered frame the player never had. The parser
    samples lean densely (~30 Hz) against our 20 Hz grid, so holding loses almost nothing.
    """
    if not lean or rate_hz <= 0:
        return []
    asc = _to_elapsed_ascending(lean, duration_s)
    step = 1.0 / rate_hz
    out = []
    i = 0
    n = len(asc)
    t = 0.0
    while t <= duration_s + 1e-9:
        while i + 1 < n and asc[i + 1][0] <= t:
            i += 1
        out.append((round(t, 3), int(asc[i][1])))
        t = round(t + step, 3)
    return out
