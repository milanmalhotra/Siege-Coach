"""
Burst segmentation and per-burst recoil metrics over r6-rec-parser's shotRays entries.
Pure functions: no DB, API, or LLM. Times are the parser's countdown clock, so a HIGHER
timeSecs is EARLIER in real time.
"""

import math
from typing import Dict, List, Optional

# Auto fire lands consecutive bullets 60 to 120 ms apart; a quarter second separates re-taps.
BURST_GAP_SECS = 0.25


def segment_bursts(rays: List[dict]) -> List[List[dict]]:
    """Groups one shooter's rays into bursts wherever the gap between consecutive bullets
    exceeds BURST_GAP_SECS. Bursts and the rays inside them come back earliest-first."""
    ordered = sorted(rays, key=lambda r: -float(r["timeSecs"]))
    bursts: List[List[dict]] = []
    for r in ordered:
        if bursts and float(bursts[-1][-1]["timeSecs"]) - float(r["timeSecs"]) <= BURST_GAP_SECS:
            bursts[-1].append(r)
        else:
            bursts.append([r])
    return bursts


def unwrap_deg(delta: float) -> float:
    """Maps a degree difference into (-180, 180]."""
    delta = (delta + 180.0) % 360.0 - 180.0
    return 180.0 if delta == -180.0 else delta


def _unit(v: List[float]) -> Optional[List[float]]:
    n = math.sqrt(sum(c * c for c in v))
    return None if n == 0 else [c / n for c in v]


def _angle_between_deg(a: List[float], b: List[float]) -> float:
    dot = max(-1.0, min(1.0, sum(x * y for x, y in zip(a, b))))
    return math.degrees(math.acos(dot))


def burst_metrics(burst: List[dict]) -> dict:
    """Angular metrics for one burst (earliest ray first), in degrees, plus the per-bullet
    path as [dyaw, dpitch] offsets from the first bullet. Degrees are range-independent; a
    consumer can multiply by rangeM to get meters at the wall."""
    first, last = burst[0], burst[-1]
    first_pitch = float(first["pitchDeg"])
    first_yaw = float(first["yawDeg"])
    path = [
        [round(unwrap_deg(float(r["yawDeg"]) - first_yaw), 2),
         round(float(r["pitchDeg"]) - first_pitch, 2)]
        for r in burst
    ]
    excursions = [float(r["pitchDeg"]) - first_pitch for r in burst]
    peak = max(excursions, key=abs)

    directions = [_unit([float(c) for c in r["direction"]]) for r in burst]
    directions = [d for d in directions if d is not None]
    spread = 0.0
    if len(directions) >= 2:
        mean = _unit([sum(d[i] for d in directions) for i in range(3)])
        if mean is not None:
            devs = [_angle_between_deg(d, mean) for d in directions]
            spread = math.sqrt(sum(x * x for x in devs) / len(devs))

    return {
        "shots": len(burst),
        "started_at_secs": float(first["timeSecs"]),
        "duration_secs": round(float(first["timeSecs"]) - float(last["timeSecs"]), 3),
        "first_pitch_deg": round(first_pitch, 2),
        "vertical_drift_deg": round(float(last["pitchDeg"]) - first_pitch, 2),
        "horizontal_drift_deg": round(
            unwrap_deg(float(last["yawDeg"]) - float(first["yawDeg"])), 2),
        "peak_vertical_deg": round(peak, 2),
        "spread_deg": round(spread, 2),
        "path": path,
    }
