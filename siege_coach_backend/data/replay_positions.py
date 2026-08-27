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
            # so the largest first-trace-entry value across all players is the round's nominal
            # timer at round start (`origin`), used below as the countdown->elapsed conversion
            # basis for resampling and death-time conversion.
            trace_starts = [pp["trace"][0][0] for pp in players_positions if pp.get("trace")]
            origin = max(trace_starts) if trace_starts else None
            if origin is None:
                return {"available": False, "reason": "no positions captured for this round"}

            # `origin` is the FULL nominal round timer, but rounds routinely end early
            # (objective/elimination) well before that timer hits zero -- reporting `origin`
            # as the playback length leaves most replays with a long tail of every player
            # frozen at their last real position. duration_s is instead the latest elapsed
            # moment ANY player has real trace data for: whichever player's tracking ran
            # latest into the round (the smallest last-trace-entry countdown value, converted
            # to elapsed via the same origin).
            trace_ends = [pp["trace"][-1][0] for pp in players_positions if pp.get("trace")]
            content_end = origin - min(trace_ends) if trace_ends else None

            # A player's recorded death time is often slightly LATER than their trace's last
            # sample (the trace stops a moment before the death event itself is logged).
            # duration_s must cover whichever is later -- the last real trace data, or the
            # latest recorded death -- or a round-deciding final kill (frequently the latest
            # event in the round) becomes unreachable once playback is clamped to duration_s.
            death_ends = [
                origin - pp["death"]["timeSecs"]
                for pp in players_positions
                if pp.get("death") and pp["death"].get("timeSecs") is not None
            ]

            candidates = [v for v in [content_end, *death_ends] if v is not None]
            duration_s = round(max(candidates), 3) if candidates else None
            if duration_s is None or duration_s <= 0:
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

            # raw_response.rounds[i].teams always has exactly 2 entries, named literally "YOUR
            # TEAM"/"ENEMY TEAM" (r6-rec-parser reads these straight from the replay header --
            # the recording player's own team's perspective, not a real clan/lobby name) --
            # verified stable across 15 real ingested matches. `startingScore` is the score
            # entering THIS round (what the in-game HUD shows throughout it), unlike `score`
            # (the score AFTER this round's result is applied).
            ROLE_LABELS = {"Attack": "attack", "Defense": "defense"}
            teams_raw = round_data.get("teams") or []
            teams_by_name = {t.get("name"): t for t in teams_raw}

            def _team_summary(name):
                team = teams_by_name.get(name)
                if not team:
                    return None
                return {"role": ROLE_LABELS.get(team.get("role")), "score": team.get("startingScore")}

            teams_out = {
                "your_team": _team_summary("YOUR TEAM"),
                "enemy_team": _team_summary("ENEMY TEAM"),
            }

            # Individual trigger-pull events (raw_response.rounds[i].shots), grouped by shooter
            # username -- the same length-prefixed name string r6-rec-parser also attributes
            # kill-feed entries to, confirmed against real ingested matches to match
            # positions.players[].username exactly. Converted to elapsed via the same `origin`
            # basis as frames/death, so the UI can compare directly against `elapsed`.
            shot_times_by_shooter: dict[str, list[float]] = {}
            for shot in round_data.get("shots") or []:
                shooter = shot.get("shooter")
                time_secs = shot.get("timeSecs")
                if not shooter or time_secs is None:
                    continue
                elapsed_t = round(origin - time_secs, 3)
                if 0 <= elapsed_t <= duration_s:
                    shot_times_by_shooter.setdefault(shooter, []).append(elapsed_t)

            # One entry per attributed ray, the bullet's own origin and aim; unattributed rays
            # are counted, never guessed onto a player. hit and target are None until the
            # parser links rays to hits.
            shots_by_shooter: dict[str, list[dict]] = {}
            unattributed_shots = 0
            for ray in round_data.get("shotRays") or []:
                shooter = ray.get("shooter")
                if not shooter:
                    unattributed_shots += 1
                    continue
                time_secs = ray.get("timeSecs")
                if time_secs is None:
                    continue
                elapsed_t = round(origin - time_secs, 3)
                if not (0 <= elapsed_t <= duration_s):
                    continue
                ray_origin = ray.get("origin")
                if not (isinstance(ray_origin, (list, tuple)) and len(ray_origin) >= 3):
                    logger.debug("shot ray has a malformed origin, skipping: %r", ray_origin)
                    continue
                ox, oy, oz = ray_origin[:3]
                target = ray.get("target")
                shots_by_shooter.setdefault(shooter, []).append({
                    "t": elapsed_t, "x": ox, "y": oy, "z": oz,
                    "yaw": ray.get("yawDeg"), "pitch": ray.get("pitchDeg"),
                    "range_m": ray.get("rangeM"),
                    "hit": (ray["hitIndex"] is not None) if "hitIndex" in ray else None,
                    "target": ({"player": target.get("player"), "miss_deg": target.get("missDeg"),
                                "distance_m": target.get("distanceM")} if target else None),
                })

            players = []
            for pp in players_positions:
                username = pp.get("username")
                if not username:
                    continue
                meta = meta_by_username.get(username.lower())

                position_frames = resample_position_trace(
                    pp.get("trace") or [], RESAMPLE_HZ, origin)
                yaw_frames = resample_yaw(pp.get("yaw") or [], RESAMPLE_HZ, origin)
                yaw_by_t = dict(yaw_frames)

                frames = [
                    {"t": t, "x": x, "y": y, "z": z, "yaw": yaw_by_t.get(t)}
                    for t, x, y, z in position_frames
                    if t <= duration_s + 1e-9
                ]

                death = pp.get("death")
                death_out = None
                if death and death.get("timeSecs") is not None:
                    death_out = {
                        "t": round(origin - death["timeSecs"], 3),
                        "x": death["x"], "y": death["y"], "z": death["z"],
                    }

                players.append({
                    "username": username,
                    "side": meta["side"] if meta else None,
                    "operator": meta["operator"] if meta else None,
                    "frames": frames,
                    "death": death_out,
                    "shot_times": sorted(shot_times_by_shooter.get(username, [])),
                    "shots": sorted(shots_by_shooter.get(username, []), key=lambda s: s["t"]),
                })

            # `origin` is the round's nominal timer at round start (see above) -- exposed so the
            # UI can show the real in-game countdown clock (origin - elapsed), the same basis
            # match_detail's kill_feed uses, distinct from the 0-based playback/scrub clock.
            return {
                "available": True,
                "duration_s": duration_s,
                "origin": round(origin, 3),
                "teams": teams_out,
                "players": players,
                "unattributed_shots": unattributed_shots,
            }
        finally:
            conn.close()
    except Exception:
        logger.exception(
            "get_match_replay failed for match_id=%s round_number=%s", match_id, round_number)
        return {"available": False, "reason": "internal error"}
