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
