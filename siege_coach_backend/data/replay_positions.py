"""
Per-round position/yaw extraction for the match replay viewer (fetched on-demand by the UI,
outside dispatch.answer()'s NL pipeline -- this is a REST fetch by match_id/round_number, not
a question). Reads raw_response, already stored by replay_ingest.py for every rec-parser-sourced
match -- no new ingestion. Never raises (ADR-0005): every failure mode folds into
{"available": False, "reason": ...}.
"""

import logging

from dotenv import load_dotenv

from siege_coach_backend.data.connection import get_conn
from siege_coach_backend.domain.position_resampling import resample_position_trace, resample_yaw

load_dotenv()  # matches data/live_stats.py's convention -- each DB-touching module loads its
                # own env rather than relying on an accidental transitive import elsewhere

logger = logging.getLogger(__name__)

RESAMPLE_HZ = 5.0


def get_match_replay(match_id: str, round_number: int) -> dict:
    try:
        conn = get_conn()
        try:
            cur = conn.cursor()
            cur.execute(
                "SELECT raw_response, source FROM replay_matches WHERE match_id = %s",
                (match_id,),
            )
            row = cur.fetchone()
            if not row or not row[0]:
                return {"available": False, "reason": "no stored replay data for this match"}
            raw_response, source = row
            if source != "rec-parser":
                return {"available": False,
                        "reason": "positions are only captured for rec-parser-sourced matches"}

            rounds = raw_response.get("rounds") or []
            if not (0 <= round_number < len(rounds)):
                return {"available": False, "reason": "round_number out of range"}

            round_data = rounds[round_number]
            players_positions = ((round_data.get("positions") or {}).get("players")) or []
            if not players_positions:
                return {"available": False, "reason": "no positions captured for this round"}

            # r6-rec-parser's round dict has no authoritative "round duration" field --
            # traces are stored countdown-descending (round start = highest countdown value),
            # so the largest first-trace-entry value across all players IS the round's
            # duration, derived from the same data the frames themselves come from.
            trace_starts = [pp["trace"][0][0] for pp in players_positions if pp.get("trace")]
            duration_s = max(trace_starts) if trace_starts else None
            if not duration_s:
                return {"available": False, "reason": "no positions captured for this round"}

            cur.execute(
                """
                SELECT username, side, operator FROM replay_operator_round_stats
                WHERE match_id = %s AND round_number = %s
                """,
                (match_id, round_number),
            )
            SIDE_LABELS = {"Attacker": "attack", "Defender": "defense"}
            meta_by_username = {
                username.lower(): {
                    "side": SIDE_LABELS.get(side),
                    "operator": operator,
                }
                for username, side, operator in cur.fetchall()
            }

            players = []
            for pp in players_positions:
                username = pp.get("username")
                if not username:
                    continue
                meta = meta_by_username.get(username.lower())

                position_frames = resample_position_trace(
                    pp.get("trace") or [], RESAMPLE_HZ, duration_s)
                yaw_frames = resample_yaw(pp.get("yaw") or [], RESAMPLE_HZ, duration_s)
                yaw_by_t = dict(yaw_frames)

                frames = [
                    {"t": t, "x": x, "y": y, "z": z, "yaw": yaw_by_t.get(t)}
                    for t, x, y, z in position_frames
                ]

                death = pp.get("death")
                death_out = None
                if death and death.get("timeSecs") is not None:
                    death_out = {
                        "t": round(duration_s - death["timeSecs"], 3),
                        "x": death["x"], "y": death["y"], "z": death["z"],
                    }

                players.append({
                    "username": username,
                    "side": meta["side"] if meta else None,
                    "operator": meta["operator"] if meta else None,
                    "frames": frames,
                    "death": death_out,
                })

            return {"available": True, "duration_s": duration_s, "players": players}
        finally:
            conn.close()
    except Exception:
        logger.exception(
            "get_match_replay failed for match_id=%s round_number=%s", match_id, round_number)
        return {"available": False, "reason": "internal error"}
