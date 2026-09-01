"""
Per-player replay frames built on the recording's own tick timestamps.

r6-rec-parser stores four independent channels per player per round: position (`trace`),
`yaw`, `lean` and `pitch`, each sorted descending in countdown seconds. This module unions them onto
their real timestamps and holds each channel between its own samples. Nothing is
interpolated: every value is a recorded sample or a hold of one. Pure functions only, no
DB/API/LLM calls, mirroring domain/impact_score.py's pattern.

Output is ascending in elapsed seconds (0.0 at round start), the natural scrub-bar
convention for a replay UI, so the caller never reasons about a countdown clock.
"""


def _to_elapsed_ascending(entries, origin):
    """(countdown_s, ...) descending -> (elapsed_s, ...) ascending, elapsed = origin - countdown."""
    converted = [(round(origin - e[0], 3),) + tuple(e[1:]) for e in entries]
    converted.sort(key=lambda e: e[0])
    return converted


def _transitions(entries):
    """Drop samples whose value repeats the previous kept one.

    Lossless, because a hold reproduces the dropped value exactly. Lean and pitch are both
    dense enough to dominate the union otherwise: lean repeats about 100x per real change and
    pitch about 2x, so keying every sample fills the output with rows whose other channels are
    all stale. Repeats are only repeats at the precision the parser emits.
    """
    out = []
    last = object()
    for e in entries:
        if e[1] != last:
            out.append(e)
            last = e[1]
    return out


def merge_native_channels(trace, yaw, lean, pitch, origin, duration_s):
    """Frames at every real tick in [first trace sample, duration_s], each channel held
    between its own samples. `lean` stays None on parses older than r6-rec-parser 0.4.2 and
    `pitch` on parses older than 0.4.3, so consumers degrade rather than read a missing lean
    as centered or a missing pitch as level."""
    positions = _to_elapsed_ascending(trace or [], origin)
    if not positions:
        return []
    yaws = _to_elapsed_ascending(yaw or [], origin)
    leans = _transitions(_to_elapsed_ascending(lean or [], origin))
    pitches = _transitions(_to_elapsed_ascending(pitch or [], origin))

    start = positions[0][0]
    ticks = sorted({
        e[0]
        for e in (positions + yaws + leans + pitches)
        if start <= e[0] <= duration_s + 1e-9
    })

    out = []
    pi = yi = li = ti = 0
    pos = None
    cur_yaw = None
    cur_lean = None
    cur_pitch = None
    for t in ticks:
        while pi < len(positions) and positions[pi][0] <= t:
            pos = positions[pi]
            pi += 1
        while yi < len(yaws) and yaws[yi][0] <= t:
            cur_yaw = yaws[yi][1]
            yi += 1
        while li < len(leans) and leans[li][0] <= t:
            cur_lean = int(leans[li][1])
            li += 1
        while ti < len(pitches) and pitches[ti][0] <= t:
            cur_pitch = pitches[ti][1]
            ti += 1
        if pos is None:
            continue
        out.append({
            "t": t,
            "x": pos[1],
            "y": pos[2],
            "z": pos[3],
            "yaw": None if cur_yaw is None else cur_yaw % 360.0,
            "lean": cur_lean,
            "pitch": cur_pitch,
        })
    return out
