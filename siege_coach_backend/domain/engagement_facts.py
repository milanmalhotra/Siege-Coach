"""
Deterministic facts about one two-player engagement, from the native frames and the
attributed shots the replay viewer draws. Pure functions: no DB, API, or LLM. "In view" is a
facing cone and a range, not line of sight; walls are not in the data.
"""

import bisect
import math
from typing import Dict, List, Optional

SIGHT_HALF_ANGLE_DEG = 45.0   # matches the viewer's facing cone
SIGHT_RANGE_M = 30.0
YAW_TO_BEARING_OFFSET_DEG = 90.0   # the parser's yaw is atan2(dy, dx) - 90, positions and rays alike
EYE_HEIGHT_M = 1.18            # ray-origin height above the parser's trace-root z (same fact the shot-ray
                                # fixtures use); cancels out of in_view's dz, so unused below, but is the
                                # named source of truth siege_coach_frontend/src/utils/firstPerson.js mirrors
FIGHT_WINDOW_S = 10.0         # a fight can start this long before the kill, not earlier
CLIP_LEAD_S = 3.0
CLIP_TAIL_S = 1.0
MOVING_THRESHOLD_M = 0.5
SLOW_REACTION_S = 0.5


def _ground_distance(p: dict, q: dict) -> float:
    return math.hypot(q["x"] - p["x"], q["y"] - p["y"])


def yaw_to_bearing_deg(yaw: float) -> float:
    """The parser's yaw as a math-convention bearing, in [0, 360)."""
    return (float(yaw) + YAW_TO_BEARING_OFFSET_DEG) % 360.0


def in_view(viewer: dict, other: dict) -> bool:
    """True when other is inside viewer's facing cone (both bearing and elevation) and
    within SIGHT_RANGE_M. Range stays a horizontal (ground) distance; the cone itself is
    a 3D solid angle around a level (pitch-0) aim. The first-person panel pitches its camera
    with the recorded per-tick pitch, so on a steep angle the panel can draw a player this cone
    excludes; the two use different camera models until that is reconciled."""
    if viewer.get("yaw") is None:
        return False
    dist = _ground_distance(viewer, other)
    if dist > SIGHT_RANGE_M or dist == 0:
        return False

    bearing_rad = math.radians(yaw_to_bearing_deg(viewer["yaw"]))
    aim = (math.cos(bearing_rad), math.sin(bearing_rad), 0.0)

    # EYE_HEIGHT_M is added to both ends, so it cancels out of dz; kept out of the
    # subtraction below rather than written and canceled.
    dx = other["x"] - viewer["x"]
    dy = other["y"] - viewer["y"]
    dz = other["z"] - viewer["z"]
    norm = math.sqrt(dx * dx + dy * dy + dz * dz)   # nonzero: dist == 0 already returned above
    other_dir = (dx / norm, dy / norm, dz / norm)

    dot = aim[0] * other_dir[0] + aim[1] * other_dir[1] + aim[2] * other_dir[2]
    angle_deg = math.degrees(math.acos(max(-1.0, min(1.0, dot))))
    return angle_deg <= SIGHT_HALF_ANGLE_DEG


def frame_at(frames: List[dict], t: float) -> Optional[dict]:
    """The latest frame whose t is not after t; None before the first frame or with no frames.
    Binary search, not a scan: _first_sight_t calls this once per viewer frame in the fight
    window, so a linear scan here is quadratic in frame count."""
    if not frames:
        return None
    idx = bisect.bisect_right(frames, t + 1e-9, key=lambda f: f["t"]) - 1
    return frames[idx] if idx >= 0 else None


def _first_sight_t(viewer_frames, other_frames, start, end) -> Optional[float]:
    for f in viewer_frames:
        if f["t"] < start or f["t"] > end:
            continue
        o = frame_at(other_frames, f["t"])
        if o is not None and in_view(f, o):
            return round(f["t"], 3)
    return None


def _first_shot_t(shots, start, end) -> Optional[float]:
    ts = [s["t"] for s in shots if start <= s["t"] <= end]
    return round(min(ts), 3) if ts else None


def _first_of(a_name, b_name, a_t, b_t) -> dict:
    if a_t is None and b_t is None:
        return {"player": None, "t": None, "lead_s": None}
    if b_t is None or (a_t is not None and a_t <= b_t):
        return {"player": a_name, "t": a_t, "lead_s": None if b_t is None else round(b_t - a_t, 3)}
    return {"player": b_name, "t": b_t, "lead_s": None if a_t is None else round(a_t - b_t, 3)}


def _hits(shots, start, end) -> Optional[int]:
    flagged = [s for s in shots if start <= s["t"] <= end and isinstance(s.get("hit"), bool)]
    return sum(1 for s in flagged if s["hit"]) if flagged else None


def _closest_miss(shots, other_name, start, end) -> Optional[float]:
    misses = [
        s["target"]["miss_deg"] for s in shots
        if start <= s["t"] <= end and s.get("hit") is not True and s.get("target")
        and str(s["target"].get("player", "")).lower() == other_name.lower()
        and s["target"].get("miss_deg") is not None
    ]
    return round(min(misses), 2) if misses else None


def engagement_facts(a: dict, b: dict, kill_t: float, duration_s: float) -> Dict:
    """Facts for the engagement in which a killed b at elapsed kill_t. a and b carry
    "username", "frames" (one per recorded tick, elapsed ascending, roughly 28.6 Hz) and
    "shots" (elapsed, ascending)."""
    start = max(0.0, kill_t - FIGHT_WINDOW_S)
    end = kill_t
    a_frames, b_frames = a.get("frames") or [], b.get("frames") or []
    a_shots, b_shots = a.get("shots") or [], b.get("shots") or []

    a_sight = _first_sight_t(a_frames, b_frames, start, end)
    b_sight = _first_sight_t(b_frames, a_frames, start, end)
    first_sight = _first_of(a["username"], b["username"], a_sight, b_sight)

    a_shot = _first_shot_t(a_shots, start, end)
    b_shot = _first_shot_t(b_shots, start, end)
    first_shot = _first_of(a["username"], b["username"], a_shot, b_shot)

    reaction = None
    if first_sight["player"] is not None:
        own_shot = a_shot if first_sight["player"] == a["username"] else b_shot
        if own_shot is not None and own_shot >= first_sight["t"]:
            reaction = round(own_shot - first_sight["t"], 3)

    a_at_kill, b_at_kill = frame_at(a_frames, kill_t), frame_at(b_frames, kill_t)
    distance = (round(_ground_distance(a_at_kill, b_at_kill), 3)
                if a_at_kill and b_at_kill else None)

    b_before = frame_at(b_frames, kill_t - 1.0)
    moving = (_ground_distance(b_before, b_at_kill) > MOVING_THRESHOLD_M
              if b_before and b_at_kill else None)

    candidates = [t for t in (first_sight["t"], first_shot["t"], kill_t) if t is not None]
    clip = {"start_t": round(max(0.0, min(candidates) - CLIP_LEAD_S), 3),
            "end_t": round(min(duration_s, kill_t + CLIP_TAIL_S), 3)}

    return {
        "clip": clip,
        "first_sight": first_sight,
        "first_shot": first_shot,
        "reaction_s": reaction,
        "shots": {"a": sum(1 for s in a_shots if start <= s["t"] <= end),
                  "b": sum(1 for s in b_shots if start <= s["t"] <= end)},
        "hits": {"a": _hits(a_shots, start, end), "b": _hits(b_shots, start, end)},
        "closest_miss_deg": {"a": _closest_miss(a_shots, b["username"], start, end),
                             "b": _closest_miss(b_shots, a["username"], start, end)},
        "distance_m": distance,
        "victim_moving": moving,
        "coverage": {"a_rays": bool(a_shots), "b_rays": bool(b_shots),
                     "a_trace": bool(a_frames), "b_trace": bool(b_frames)},
    }
