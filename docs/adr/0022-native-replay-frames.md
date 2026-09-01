# ADR-0022: Replay frames land on the recording's own ticks, not a fixed grid

**Status:** Accepted (2026-08-31)

## Context

r6-rec-parser stores four independent channels per player per round: position (`trace`), `yaw`,
`lean` and `pitch`. They are sorted descending on a countdown clock and they do not share a
sampling pattern. Position, lean and pitch sample densely at a median interval of 0.035s, about
28.6 Hz. Yaw is event driven: it fires only while the player is turning, so silence on that
channel means facing was held.

The replay endpoint flattened all of them onto a fixed 20 Hz grid, linearly interpolating
position and yaw between bracketing samples inside a 0.15s gap threshold and holding beyond it.
v3.78 had raised that grid from 5 Hz and added the yaw interpolation, both intended as fidelity
improvements.

Measured across 67 player-facing rounds, the grid was coarser than the source it was built from:

| yaw interval bucket | share | behavior on the grid |
|---|---|---|
| at or under 0.05s | 74.4% | interpolated, real samples discarded |
| 0.05s to 0.15s | 15.7% | interpolated across an angle the player was holding |
| over 0.15s | 9.9% | held |

The middle band contradicts r6-rec-parser's own stated convention for the channel
(`recparser/positions.py`): "fires only while turning ... hold last value across a gap, never
interpolate one." Interpolating there invents a slow turn during exactly the held pre-fire angles
a fight investigation exists to examine.

## Decision

Build frames on the union of the channels' real tick timestamps and hold every channel between
its own samples. Interpolate nothing server-side: each served value is a recorded sample or an
explicit hold of one.

Lean and pitch contribute a timestamp only where their value changes. Both are dense enough to
dominate the union otherwise, and dropping a repeat is lossless because the hold reproduces it
exactly. Lean repeats about 100x per real change and pitch about 2x.

Frames start at a player's first position sample; a frame without a position is useless to both
the map view and the first-person panel.

The served shape is unchanged apart from the added `pitch` key, so consumers read the same
`{t, x, y, z, yaw, lean, pitch}` rows. What changed is that `t` lands on real ticks rather than a
50ms step.

## Consequences

Fidelity rises to the native rate and no served value is invented. Measured over 60 rounds the
payload also shrinks, to 0.75x the previous frame count, because a fixed grid keeps emitting held
frames for players who are dead or producing no data while a native track simply stops. Keying
the union on every pitch tick instead of its transitions was measured at 1.52x and rejected.

Frames are no longer evenly spaced, so any consumer that located one by dividing elapsed time
through a fixed step had to change. `frameAtElapsed()` in the frontend now binary-searches for the
bracketing pair. Display-time interpolation is kept there deliberately, since smoothing to 60fps
is a rendering concern rather than a claim about the recording, but it is bounded by an explicit
0.15s gap-hold rather than by an assumption that ticks stay dense. They do not: measured over 67
rounds the median union gap is 0.035s while 1.6 percent exceed 0.15s and the largest is 86s, so
interpolating across an unbounded gap would glide a player along a path they never walked. Beyond
the threshold the earlier frame is held.

**The accepted downside:** `in_view()` and `first_sight` in `domain/engagement_facts.py` read
these frames, so computed facts move. Measured on a real engagement the shift is about 0.014s,
inside a single 0.035s tick, but it is a shift in stated coaching output rather than only in a
picture. This change is therefore gated by the live smoke and narration eval suites rather than
merely confirmed by them, and a future change to the sampling model has to be gated the same way.

A per-tick channel added later joins the union additively, which is how `pitch` was folded in
after r6-rec-parser 0.4.3 shipped it without reworking the merge.
