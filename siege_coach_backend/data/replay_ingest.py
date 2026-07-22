"""
Match replay ingestion (Phase 3.5.5). derive_operator_round_stats()/derive_engagements() are
pure functions (no DB/API/LLM calls, mirrors evaluation.py's pattern) that turn one round's raw
r6data replay analysis into the specific metrics Siege Coach tracks over time (shot accuracy,
engagement first-shooter/winner). scan_match_folders()/plan_ingestion() are also pure. Everything
else in this file (_ingest_one_folder, sync_replays, get_coaching_signals)
does real DB/filesystem/API work.
"""

import logging
import math
import os
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional

import psycopg2
import psycopg2.extras

import siege_coach_backend.clients.rec_parser_client as rec_parser_client
from siege_coach_backend.data.connection import get_conn

logger = logging.getLogger(__name__)

ENGAGEMENT_WINDOW_SECS = 5.0

# Phase 3.5.2: replay-derived coaching signals, an additive enrichment of the existing
# evaluation/coaching explanation step in evaluation_flow.py. Thresholds are a starting point,
# not empirically tuned yet -- easy to adjust once real replay volume is known.
MIN_COACHING_ROUNDS = 10
MIN_TREND_ROUNDS_PER_SIDE = 4
MIN_ENGAGEMENTS_FOR_WIN_RATE = 5
MIN_ROUNDS_PER_MAP = 3
TREND_STABLE_THRESHOLD_PCT = 3.0

# Issue #68: positioning-approach signal. A movement-intensity score (position displacement in
# meters + cumulative absolute yaw rotation in degrees, summed) inside the window before an
# engagement's first shot. Below POSITIONING_HOLD_MAX_SCORE = holding a static angle; at or
# above POSITIONING_SWING_MIN_SCORE = wide-swinging; the gap between is deliberately excluded
# from the signal rather than forced into a bucket (same honesty-over-guessing precedent as
# first_shooter=None engagements). Starting values, not empirically tuned against real matches
# yet -- see the design spec's "Open items to verify during implementation".
MIN_ENGAGEMENTS_FOR_POSITIONING = 5
POSITIONING_HOLD_MAX_SCORE = 3.0
POSITIONING_SWING_MIN_SCORE = 15.0


def derive_clutches(round_data: dict) -> Dict[str, bool]:
    """
    Given one round's raw dict, returns {username: is_clutch} for every player who was ever
    the sole living member of their team during the round -- True only if they were also alive
    at the round's end AND their team won; False if they became the sole survivor but then died,
    or their team lost. A player who never became a lone survivor is absent from the returned
    dict entirely -- callers must treat absence as False.
    """
    analysis = round_data["analysis"]
    players = analysis["players"]
    team_of = {p["username"]: p["teamIndex"] for p in players}
    team_size = Counter(team_of.values())
    winning_team = analysis["outcome"]["winningTeam"]

    deaths_in_order = sorted(analysis["deathTimings"], key=lambda d: d["timeSecs"])
    all_who_die = {d["username"] for d in deaths_in_order}
    dead_so_far: Dict[int, set] = {}
    result: Dict[str, bool] = {}

    for death in deaths_in_order:
        team = team_of[death["username"]]
        dead_so_far.setdefault(team, set()).add(death["username"])
        alive_count = team_size[team] - len(dead_so_far[team])
        if alive_count == 1:
            survivor = next(
                u for u, t in team_of.items() if t == team and u not in dead_so_far[team]
            )
            enemies_alive = any(
                t != team and u not in dead_so_far.get(t, set())
                for u, t in team_of.items()
            )
            if enemies_alive:
                result[survivor] = (survivor not in all_who_die) and (team == winning_team)

    return result


def _parse_kill_events(analysis: dict) -> List[dict]:
    """
    Parses analysis.gameEvents kill entries into structured rows:
    [{"killer", "victim", "time_secs", "headshot"}, ...]. gameEvents is the COMPLETE kill
    record in stored replay responses -- analysis.hits is not (issue #58: hits found only 10
    of 22 kills in the verified fixture, while gameEvents kill counts match deathTimings
    exactly in every round). killer/victim come from the event's "X killed Y" text, validated
    against the round's known usernames; an event that doesn't parse to two known usernames
    is logged and skipped -- never raise, never guess.
    """
    known = {p["username"] for p in analysis["players"]}
    events = []
    for event in analysis.get("gameEvents", []):
        if event.get("type") != "kill":
            continue
        text = event.get("text") or ""
        if " killed " not in text:
            logger.warning("skipping unparseable kill event text=%r", text)
            continue
        killer, victim = text.split(" killed ", 1)
        if killer not in known or victim not in known:
            logger.warning("skipping kill event with unknown players text=%r", text)
            continue
        events.append({
            "killer": killer,
            "victim": victim,
            "time_secs": event.get("timeSecs"),
            "headshot": bool(event.get("headshot", False)),
        })
    return events


def derive_operator_round_stats(round_data: dict) -> List[dict]:
    """
    Given one round's raw dict (round_data["analysis"] must contain "players", "shots",
    "hits", "gameEvents", "deathTimings"; round_data["header"]["players"] must contain
    "username"/"loadout"), returns one row per player: {"username", "operator", "side",
    "shots_fired", "shots_hit", "shot_accuracy_pct", "kills", "deaths", "headshots",
    "headshot_pct", "primary_weapon", "secondary_weapon", "is_clutch"}.

    Kills count from gameEvents kill events and deaths from deathTimings -- the two COMPLETE
    arrays in stored responses. analysis.hits/analysis.shots are incomplete telemetry (issue
    #58): they miss whole kills and sometimes a player's entire shot record. Shots/accuracy
    stats stay hits/shots-based (best available data), with a telemetry guard: a player with
    >=1 kill but zero shots rows provably has missing telemetry, so their whole accuracy
    family (shots_fired, shots_hit, shot_accuracy_pct, headshots, headshot_pct) is None
    ("unknown") rather than a false zero. 0 keeps meaning "genuinely fired nothing".
    primary_weapon/secondary_weapon come from header.players[].loadout joined by username;
    is_clutch comes from derive_clutches() (see that docstring).
    A single bullet can appear twice in "hits" (DBNO + kill-confirmation, identical
    shooterIndex/victimIndex/shotTimeSecs) -- deduplicated before counting shots_hit.
    """
    analysis = round_data["analysis"]
    players = analysis["players"]
    shots_fired = Counter(s["playerIndex"] for s in analysis["shots"])
    header_loadouts = {p["username"]: p.get("loadout", {}) for p in round_data["header"]["players"]}
    clutches = derive_clutches(round_data)

    kills_by_name = Counter(e["killer"] for e in _parse_kill_events(analysis))
    deaths_by_name = Counter(d["username"] for d in analysis.get("deathTimings", []))

    distinct_hits = {
        (h["shooterIndex"], h["victimIndex"], h["shotTimeSecs"]) for h in analysis["hits"]
    }
    shots_hit = Counter(shooter for shooter, _, _ in distinct_hits)

    # A shot's DBNO and kill-confirmation duplicate entries always agree on "headshot"
    # (confirmed against the real fixture), so keying on the deduped shot identity is safe.
    headshot_by_hit = {
        (h["shooterIndex"], h["victimIndex"], h["shotTimeSecs"]): h["headshot"]
        for h in analysis["hits"]
    }
    headshots = Counter(
        shooter for (shooter, _, _), is_hs in headshot_by_hit.items() if is_hs
    )

    rows = []
    for p in players:
        idx = p["playerIndex"]
        name = p["username"]
        fired = shots_fired.get(idx, 0)
        hit = shots_hit.get(idx, 0)
        hs = headshots.get(idx, 0)
        kills = kills_by_name.get(name, 0)
        loadout = header_loadouts.get(name, {})
        # >=1 kill but zero shots rows: this player's shot telemetry is provably missing
        # (issue #58) -- the whole accuracy family is unknown, not zero.
        telemetry_missing = kills > 0 and fired == 0
        rows.append({
            "username": name,
            "operator": p["operator"],
            "side": "Attacker" if p["isAttacker"] else "Defender",
            "shots_fired": None if telemetry_missing else fired,
            "shots_hit": None if telemetry_missing else hit,
            "shot_accuracy_pct": (None if telemetry_missing or fired == 0
                                   else round(hit / fired * 100, 2)),
            "kills": kills,
            "deaths": deaths_by_name.get(name, 0),
            "headshots": None if telemetry_missing else hs,
            "headshot_pct": (None if telemetry_missing or hit == 0
                              else round(hs / hit * 100, 2)),
            "primary_weapon": loadout.get("primaryWeapon"),
            "secondary_weapon": loadout.get("secondaryWeapon"),
            "is_clutch": clutches.get(name, False),
        })
    return rows


SIDE_BY_TEAM_ROLE = {"Attack": "Attacker", "Defense": "Defender"}


def _derive_local_clutches(round_json: dict) -> Dict[str, bool]:
    """Local-parser equivalent of derive_clutches(): {username: is_clutch} for every player
    who was ever the sole living member of their team during the round -- True only if they
    were also alive at the round's end AND their team won. Ported from r6data's
    deathTimings/outcome.winningTeam shape to r6-rec-parser's matchFeedback Kill events
    (target=victim, timeInSeconds=death time) and teams[].won (a boolean per team here,
    not an index) -- otherwise identical logic to derive_clutches().

    COUNTDOWN CLOCK: matchFeedback's timeInSeconds decreases as the round progresses, so real
    chronological order is DESCENDING timeInSeconds -- the opposite of derive_clutches()'s
    sort direction against r6data's elapsed clock.

    A Kill event's target can reference a username absent from players[] (e.g. someone who
    disconnected but still appears in the kill feed -- real backfill data hit this in 3/30
    folders). Such a death can't tell us anything about a KNOWN player's clutch status, so it's
    skipped for clutch-tracking purposes rather than guessed at or allowed to crash.
    """
    players = round_json["players"]
    team_of = {p["username"]: p["teamIndex"] for p in players}
    team_size = Counter(team_of.values())
    winning_team = next(i for i, t in enumerate(round_json["teams"]) if t["won"])

    deaths_in_order = sorted(
        (u for u in round_json["matchFeedback"]
         if u["type"]["name"] == "Kill" and u.get("target")),
        key=lambda u: u["timeInSeconds"],
        reverse=True,  # countdown clock: descending value = real chronological order
    )
    all_who_die = {u["target"] for u in deaths_in_order}
    dead_so_far: Dict[int, set] = {}
    result: Dict[str, bool] = {}

    for death in deaths_in_order:
        victim = death["target"]
        if victim not in team_of:
            continue
        team = team_of[victim]
        dead_so_far.setdefault(team, set()).add(victim)
        alive_count = team_size[team] - len(dead_so_far[team])
        if alive_count == 1:
            survivor = next(
                u for u, t in team_of.items() if t == team and u not in dead_so_far[team]
            )
            enemies_alive = any(
                t != team and u not in dead_so_far.get(t, set())
                for u, t in team_of.items()
            )
            if enemies_alive:
                result[survivor] = (survivor not in all_who_die) and (team == winning_team)

    return result


def derive_local_round_stats(round_json: dict) -> List[dict]:
    """
    Issue #66 (r6-rec-parser ingestion). Given one round's r6-rec-parser dict (matchFeedback,
    hits, shots, loadouts, players, teams all required), returns one row per player, the SAME
    shape as derive_operator_round_stats(): {"username", "operator", "side", "shots_fired",
    "shots_hit", "shot_accuracy_pct", "kills", "deaths", "headshots", "headshot_pct",
    "primary_weapon", "secondary_weapon", "is_clutch"}.

    Kills/deaths come from matchFeedback Kill events (r6-rec-parser's 100%-eval-parity kill
    feed, independently decoded and validated against r6-dissect) -- NEVER from hits[]/shots[],
    whose "shooter" field can be None (r6-rec-parser issue #4, no kill anchor that match) or,
    rarely, wrong in a cross-firefight edge case (issue #6). Neither issue touches
    matchFeedback.

    shots_fired/shots_hit/headshots come from shots[]/hits[] by shooter username, with the same
    telemetry-missing-vs-genuinely-zero guard as derive_operator_round_stats: a player with
    >=1 kill (from matchFeedback) but zero shots ever attributed to them by name gets an
    unknown accuracy family (None), not a false zero. Here that's r6-rec-parser's
    no_kill_anchor case surfacing, not literally-missing data -- same NULL convention either
    way, so no consumer-visible difference.

    primary_weapon/secondary_weapon come straight from loadouts[] as-is (no name
    normalization -- see the design spec's weapon-name casing caveat).
    """
    match_feedback = round_json["matchFeedback"]
    kills = [u for u in match_feedback if u["type"]["name"] == "Kill"]
    kills_by_name = Counter(u["username"] for u in kills if u.get("username"))
    deaths_by_name = Counter(u["target"] for u in kills if u.get("target"))

    shots_fired = Counter(s["shooter"] for s in round_json["shots"] if s["shooter"])
    distinct_hits = {
        (h["shooter"], h["victim"], h["timeSecs"]) for h in round_json["hits"] if h["shooter"]
    }
    shots_hit = Counter(shooter for shooter, _, _ in distinct_hits)
    headshot_by_hit = {
        (h["shooter"], h["victim"], h["timeSecs"]): h["headshot"]
        for h in round_json["hits"] if h["shooter"]
    }
    headshots = Counter(shooter for (shooter, _, _), is_hs in headshot_by_hit.items() if is_hs)

    loadout_by_name = {lo["username"]: lo for lo in round_json["loadouts"]}
    teams = round_json["teams"]
    clutches = _derive_local_clutches(round_json)

    rows = []
    for p in round_json["players"]:
        name = p["username"]
        fired = shots_fired.get(name, 0)
        hit = shots_hit.get(name, 0)
        hs = headshots.get(name, 0)
        kills_n = kills_by_name.get(name, 0)
        telemetry_missing = kills_n > 0 and fired == 0
        loadout = loadout_by_name.get(name, {})
        team_role = teams[p["teamIndex"]].get("role", "")
        rows.append({
            "username": name,
            "operator": p["operator"]["name"],
            "side": SIDE_BY_TEAM_ROLE.get(team_role),
            "shots_fired": None if telemetry_missing else fired,
            "shots_hit": None if telemetry_missing else hit,
            "shot_accuracy_pct": (None if telemetry_missing or fired == 0
                                   else round(hit / fired * 100, 2)),
            "kills": kills_n,
            "deaths": deaths_by_name.get(name, 0),
            "headshots": None if telemetry_missing else hs,
            "headshot_pct": (None if telemetry_missing or hit == 0
                              else round(hs / hit * 100, 2)),
            "primary_weapon": loadout.get("primaryWeapon"),
            "secondary_weapon": loadout.get("secondaryWeapon"),
            "is_clutch": clutches.get(name, False),
        })
    return rows


def derive_local_engagements(
    round_json: dict, window_secs: float = ENGAGEMENT_WINDOW_SECS,
) -> List[dict]:
    """
    Issue #66 (r6-rec-parser ingestion). Local-parser equivalent of derive_engagements(). One
    row per kill: {"player_a" (killer), "player_b" (victim), "first_shooter", "winner",
    "outcome", "headshot", "is_trade", "time_in_seconds", "kill_sequence"}.

    Kills enumerate from matchFeedback (r6-rec-parser's 100%-eval-parity kill feed) -- every
    real kill gets a row. "kill_sequence" is the kill's 0-based rank in matchFeedback's own
    list order (feed order).

    COUNTDOWN CLOCK: r6-rec-parser's timeInSeconds/timeSecs DECREASE as the round progresses
    (matches r6-dissect), the opposite of r6data's elapsed-time convention
    derive_engagements() was written against. "Within window_secs BEFORE the kill" therefore
    means a HIGHER countdown value than the kill's own timestamp, not lower -- every
    comparison below is intentionally inverted from derive_engagements()'s, not a
    copy-paste-with-renamed-fields.

    "first_shooter"/"outcome": same derived-heuristic semantics as derive_engagements()
    (comparing shot timestamps in the window before the kill) -- possible for local data now
    that r6-rec-parser decodes real per-shot timing (the original hybrid-replay-ingestion
    design's "no local shot-level parsing" non-goal no longer applies). Same honesty guard: a
    killer with zero shots ever attributed to them in the round (r6-rec-parser issue #4's
    no_kill_anchor case) gets first_shooter/outcome = None rather than a false
    "shooter_won_no_return_fire".

    "is_trade" is always False this pass, matching derive_engagements() (Siege Coach issue
    #23).
    """
    kills = [u for u in round_json["matchFeedback"] if u["type"]["name"] == "Kill"]

    shots_by_name: Dict[str, List[float]] = {}
    for s in round_json["shots"]:
        if s["shooter"]:
            shots_by_name.setdefault(s["shooter"], []).append(s["timeSecs"])

    engagements = []
    for kill_sequence, event in enumerate(kills):
        killer = event.get("username")
        victim = event.get("target")
        if not killer or not victim:
            continue
        kill_time = event["timeInSeconds"]

        if not shots_by_name.get(killer):
            first_shooter = None
            outcome = None
        else:
            # countdown clock: "within window_secs BEFORE the kill" = timeInSeconds in
            # [kill_time, kill_time + window_secs] (higher value = earlier in real time)
            window_end = kill_time + window_secs
            killer_shots = [t for t in shots_by_name[killer] if kill_time <= t <= window_end]
            victim_shots = [t for t in shots_by_name.get(victim, []) if kill_time <= t <= window_end]

            killer_first_shot = max(killer_shots) if killer_shots else kill_time
            victim_first_shot = max(victim_shots) if victim_shots else None

            if victim_first_shot is not None:
                if victim_first_shot > killer_first_shot:
                    first_shooter = victim
                    outcome = "shooter_won_despite_taking_first_shot"
                else:
                    first_shooter = killer
                    outcome = "shooter_won_after_return_fire"
            else:
                first_shooter = killer
                outcome = "shooter_won_no_return_fire"

        engagements.append({
            "player_a": killer,
            "player_b": victim,
            "first_shooter": first_shooter,
            "winner": killer,
            "outcome": outcome,
            "headshot": event.get("headshot", False),
            "is_trade": False,
            "time_in_seconds": kill_time,
            "kill_sequence": kill_sequence,
        })
    return engagements


def derive_engagements(round_data: dict, window_secs: float = ENGAGEMENT_WINDOW_SECS) -> List[dict]:
    """
    Given one round's raw dict, returns one row per kill: {"player_a" (shooter), "player_b"
    (victim), "first_shooter", "winner", "outcome", "headshot", "is_trade"}. Kills enumerate
    from analysis.gameEvents -- the complete kill record (issue #58) -- not analysis.hits.
    "headshot" comes straight off the kill event's flag. "is_trade" is always False this
    pass -- see GitHub issue #23.
    "first_shooter" is a DERIVED HEURISTIC, not a value r6data provides directly: it compares
    both players' shot timestamps in the window_secs before the kill event's timeSecs and
    picks whichever fired first. Honesty guard: a shooter with a kill but ZERO shots rows in
    the round provably has missing shot telemetry (issue #58) -- the heuristic would emit a
    false "shooter_won_no_return_fire", so first_shooter and outcome are None for those kills
    instead. (A victim's missing telemetry is not detectable the same way; the heuristic
    stays approximate, as it always was.)
    "outcome" always describes the winner's (player_a's) side of the engagement, and is one of:
    "shooter_won_no_return_fire" (victim never fired), "shooter_won_after_return_fire" (shooter
    fired first, victim got a shot back before dying), or "shooter_won_despite_taking_first_shot"
    (victim fired first / got the drop, shooter still won the trade).
    """
    analysis = round_data["analysis"]
    idx_to_name = {p["playerIndex"]: p["username"] for p in analysis["players"]}

    shots_by_name = {}
    for s in analysis["shots"]:
        shots_by_name.setdefault(idx_to_name[s["playerIndex"]], []).append(s["timeInSeconds"])

    engagements = []
    for event in _parse_kill_events(analysis):
        killer, victim, kill_time = event["killer"], event["victim"], event["time_secs"]

        if not shots_by_name.get(killer):
            first_shooter = None
            outcome = None
        else:
            window_start = kill_time - window_secs
            killer_shots = [t for t in shots_by_name[killer] if window_start <= t <= kill_time]
            victim_shots = [t for t in shots_by_name.get(victim, []) if window_start <= t <= kill_time]

            killer_first_shot = min(killer_shots) if killer_shots else kill_time
            victim_first_shot = min(victim_shots) if victim_shots else None

            if victim_first_shot is not None:
                if victim_first_shot < killer_first_shot:
                    first_shooter = victim
                    outcome = "shooter_won_despite_taking_first_shot"
                else:
                    first_shooter = killer
                    outcome = "shooter_won_after_return_fire"
            else:
                first_shooter = killer
                outcome = "shooter_won_no_return_fire"

        engagements.append({
            "player_a": killer,
            "player_b": victim,
            "first_shooter": first_shooter,
            "winner": killer,
            "outcome": outcome,
            "headshot": event["headshot"],
            "is_trade": False,
        })
    return engagements


def scan_match_folders(replay_dir: Path) -> List[Path]:
    """Returns all match subfolders under replay_dir, sorted by name -- which sorts
    chronologically given the real "Match-<timestamp>-<session-id>" naming convention."""
    if not replay_dir.exists():
        return []
    return sorted(p for p in replay_dir.iterdir() if p.is_dir() and p.name.startswith("Match-"))


def plan_ingestion(
    folders: List[Path], stored_versions: Dict[str, Optional[str]], current_version: str,
) -> List[dict]:
    """
    Issue #66: pure decision logic, no DB/API/filesystem access. Given the folders found and a
    map of {folder_name: stored r6-rec-parser parser_version or None}, returns one
    {"folder": Path, "action": "ingest"} entry per folder that needs (re-)ingestion -- any
    folder whose stored version doesn't exactly match current_version. This single rule covers
    never-ingested folders, r6data-sourced/legacy rows (stored_versions maps them to None),
    and future r6-rec-parser version bumps automatically -- a permanent fix for staleness, not
    a one-time backfill. Replaces the old is_first_run/skip_backlog model entirely: since
    ingestion no longer spends any quota (full replacement of r6data's replay-upload), there's
    no reason to skip anything on a first run.
    """
    plan = []
    for folder in folders:
        if stored_versions.get(folder.name) != current_version:
            plan.append({"folder": folder, "action": "ingest"})
    return plan


def _extract_parser_version(response: dict) -> Optional[str]:
    """Each round in a replay response carries a top-level "parserVersion" (e.g.
    "r6-parser-1.0.0"). Returns the first non-empty one, logging a warning if rounds within
    one match ever disagree (never seen in practice, but worth knowing if it starts)."""
    versions = [r.get("parserVersion") for r in response.get("rounds", [])]
    distinct = {v for v in versions if v}
    if len(distinct) > 1:
        logger.warning("mixed parserVersions within one match: %s", sorted(distinct))
    return next((v for v in versions if v), None)


def _insert_derived_rows(cur, match_id: str, response: dict) -> int:
    """Derives and inserts round stats + engagements for every round in response. Returns the
    number of replay_operator_round_stats rows inserted. Runs inside the caller's transaction
    and raises on failure -- callers own commit/rollback. Used by rederive_stored_matches() for
    legacy r6data-sourced matches (source == 'r6data'); current ingestion via
    _ingest_one_folder() uses _insert_derived_rows_local() instead."""
    inserted = 0
    for round_number, round_data in enumerate(response["rounds"]):
        for row in derive_operator_round_stats(round_data):
            cur.execute(
                """
                INSERT INTO replay_operator_round_stats
                    (match_id, round_number, username, operator, side, shots_fired,
                     shots_hit, shot_accuracy_pct, kills, deaths, headshots, headshot_pct,
                     primary_weapon, secondary_weapon, is_clutch)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (match_id, round_number, row["username"], row["operator"], row["side"],
                 row["shots_fired"], row["shots_hit"], row["shot_accuracy_pct"],
                 row["kills"], row["deaths"], row["headshots"], row["headshot_pct"],
                 row["primary_weapon"], row["secondary_weapon"], row["is_clutch"]),
            )
            inserted += 1
        for eng in derive_engagements(round_data):
            cur.execute(
                """
                INSERT INTO replay_engagements
                    (match_id, round_number, player_a, player_b, first_shooter, winner,
                     outcome, headshot, is_trade)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (match_id, round_number, eng["player_a"], eng["player_b"],
                 eng["first_shooter"], eng["winner"], eng["outcome"], eng["headshot"],
                 eng["is_trade"]),
            )
    return inserted


def _insert_derived_rows_local(cur, match_id: str, match_json: dict) -> int:
    """r6-rec-parser equivalent of _insert_derived_rows(): derives and inserts round stats +
    engagements for every round in match_json (r6-rec-parser's parse_match_local() output),
    using derive_local_round_stats()/derive_local_engagements() instead of the r6data-sourced
    functions. Same transaction/return contract -- runs inside the caller's transaction,
    raises on failure, returns the number of replay_operator_round_stats rows inserted."""
    inserted = 0
    for round_number, round_data in enumerate(match_json["rounds"]):
        for row in derive_local_round_stats(round_data):
            cur.execute(
                """
                INSERT INTO replay_operator_round_stats
                    (match_id, round_number, username, operator, side, shots_fired,
                     shots_hit, shot_accuracy_pct, kills, deaths, headshots, headshot_pct,
                     primary_weapon, secondary_weapon, is_clutch)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (match_id, round_number, row["username"], row["operator"], row["side"],
                 row["shots_fired"], row["shots_hit"], row["shot_accuracy_pct"],
                 row["kills"], row["deaths"], row["headshots"], row["headshot_pct"],
                 row["primary_weapon"], row["secondary_weapon"], row["is_clutch"]),
            )
            inserted += 1
        for eng in derive_local_engagements(round_data):
            cur.execute(
                """
                INSERT INTO replay_engagements
                    (match_id, round_number, player_a, player_b, first_shooter, winner,
                     outcome, headshot, is_trade, time_in_seconds, kill_sequence)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (match_id, round_number, eng["player_a"], eng["player_b"],
                 eng["first_shooter"], eng["winner"], eng["outcome"], eng["headshot"],
                 eng["is_trade"], eng["time_in_seconds"], eng["kill_sequence"]),
            )
    return inserted


def _ingest_one_folder(conn, folder: Path) -> int:
    """
    Parses one match folder locally with r6-rec-parser, derives, and persists it. Issue #66:
    replaces the previous r6data-upload-based implementation entirely (full replacement, not
    hybrid -- see the design spec). The entire body after the empty-folder check is wrapped
    in one try/except -- not just the parse call -- so a malformed match dict or a DB error
    partway through inserting rows also gets caught, rolled back, and recorded as 'failed' (so
    it's retried next launch), rather than propagating out and silently aborting every other
    folder still queued in this run.
    Returns the number of replay_operator_round_stats rows inserted (0 on the empty-folder
    and exception paths), so callers can report cumulative "rounds ingested" progress.
    """
    cur = conn.cursor()
    round_files = sorted(folder.glob("*.rec"))
    if not round_files:
        cur.execute(
            """
            INSERT INTO ingested_replays (folder_name, status)
            VALUES (%s, 'failed')
            ON CONFLICT (folder_name) DO UPDATE
                SET status = EXCLUDED.status, match_id = NULL, processed_at = now()
            """,
            (folder.name,),
        )
        conn.commit()
        return 0

    inserted = 0
    match_id = None
    try:
        match_json = rec_parser_client.parse_match_local(folder)

        match_id = match_json["matchID"]
        rounds = match_json["rounds"]
        first_round = rounds[0] if rounds else {}
        cur.execute(
            """
            INSERT INTO replay_matches
                (match_id, played_at, map, mode, rounds_count, raw_response, parser_version,
                 source)
            VALUES (%s, %s, %s, %s, %s, %s, %s, 'rec-parser')
            ON CONFLICT (match_id) DO UPDATE SET
                map = EXCLUDED.map, mode = EXCLUDED.mode, rounds_count = EXCLUDED.rounds_count,
                raw_response = EXCLUDED.raw_response, parser_version = EXCLUDED.parser_version,
                source = EXCLUDED.source
            """,
            (match_id, first_round.get("timestamp") or None,
             first_round.get("map", {}).get("name"), first_round.get("gamemode", {}).get("name"),
             len(rounds), psycopg2.extras.Json(match_json), match_json.get("parserVersion")),
        )

        cur.execute("DELETE FROM replay_operator_round_stats WHERE match_id = %s", (match_id,))
        cur.execute("DELETE FROM replay_engagements WHERE match_id = %s", (match_id,))
        inserted = _insert_derived_rows_local(cur, match_id, match_json)

        cur.execute(
            """
            INSERT INTO ingested_replays (folder_name, status, match_id)
            VALUES (%s, 'success', %s)
            ON CONFLICT (folder_name) DO UPDATE
                SET status = EXCLUDED.status, match_id = EXCLUDED.match_id, processed_at = now()
            """,
            (folder.name, match_id),
        )
        conn.commit()
        return inserted
    except Exception:
        logger.exception("_ingest_one_folder failed for folder=%s match_id=%s",
                          folder.name, match_id)
        conn.rollback()
        cur.execute(
            """
            INSERT INTO ingested_replays (folder_name, status)
            VALUES (%s, 'failed')
            ON CONFLICT (folder_name) DO UPDATE
                SET status = EXCLUDED.status, match_id = NULL, processed_at = now()
            """,
            (folder.name,),
        )
        conn.commit()
        return 0


def sync_replays_with_progress(replay_dir_str: Optional[str], progress_cb) -> None:
    """
    Same behavior as sync_replays() but reports cumulative progress through progress_cb,
    which receives {"matches_done", "matches_total", "rounds_ingested"} once after planning
    and once per ingested folder. matches_total counts every folder needing (re-)ingestion --
    there is no more backlog-skip concept now that ingestion has no quota cost (issue #66).
    Never raises: ingestion failures AND callback failures are both swallowed, so a broken
    progress consumer can't abort ingestion.
    """
    if not replay_dir_str:
        return

    def _report(done, total, rounds):
        try:
            progress_cb({"matches_done": done, "matches_total": total,
                         "rounds_ingested": rounds})
        except Exception as e:
            logger.warning("sync_replays_with_progress: progress_cb raised (%s), continuing", e)

    try:
        folders = scan_match_folders(Path(replay_dir_str))
        if not folders:
            _report(0, 0, 0)
            return

        conn = get_conn()
        try:
            cur = conn.cursor()
            # Deliberately excludes status='failed' -- a failed folder must be retried on a
            # future launch (network blip, transient error), not treated as "has a version".
            cur.execute(
                """
                SELECT ir.folder_name, rm.parser_version
                FROM ingested_replays ir
                LEFT JOIN replay_matches rm ON rm.match_id = ir.match_id
                WHERE ir.status != 'failed'
                """
            )
            stored_versions = {row[0]: row[1] for row in cur.fetchall()}

            plan = plan_ingestion(
                folders, stored_versions, rec_parser_client.current_parser_version(),
            )
            total = len(plan)
            done = 0
            rounds = 0
            _report(done, total, rounds)

            for item in plan:
                rounds += _ingest_one_folder(conn, item["folder"])
                done += 1
                _report(done, total, rounds)
        finally:
            conn.close()
    except Exception:
        logger.exception("sync_replays_with_progress failed for replay_dir=%s", replay_dir_str)


def rederive_stored_matches(match_ids: Optional[List[str]] = None) -> dict:
    """
    Issue #58 backfill -- one-time in intent, safely re-runnable in practice: for every
    replay_matches row with a stored raw_response (optionally restricted to match_ids),
    deletes that match's replay_operator_round_stats and replay_engagements rows, re-derives
    both from the stored JSON with the CURRENT derivation functions, and stamps
    parser_version. One transaction per match: a failing match rolls back atomically, is
    logged, and never blocks the rest. Matches with NULL raw_response (pre-v3.18 ingestions)
    cannot be re-derived locally and are only counted.

    Issue #66: raw_response's shape depends on source ('r6data' or 'rec-parser') -- dispatches
    to _insert_derived_rows/_extract_parser_version (r6data) or _insert_derived_rows_local /
    raw_response["parserVersion"] (rec-parser, whose top-level parserVersion has no per-round
    equivalent) accordingly, mirroring _ingest_one_folder()'s own source dispatch.

    Returns {"rederived": int, "skipped_no_raw": int, "failed": int}. Never raises past a
    connection failure; per-match errors are folded into the "failed" count.
    """
    summary = {"rederived": 0, "skipped_no_raw": 0, "failed": 0}
    conn = get_conn()
    try:
        cur = conn.cursor()
        id_filter = " AND match_id = ANY(%s)" if match_ids is not None else ""
        params = (match_ids,) if match_ids is not None else ()

        cur.execute(
            "SELECT count(*) FROM replay_matches WHERE raw_response IS NULL" + id_filter, params
        )
        summary["skipped_no_raw"] = cur.fetchone()[0]

        cur.execute(
            "SELECT match_id, source FROM replay_matches WHERE raw_response IS NOT NULL"
            + id_filter + " ORDER BY match_id",
            params,
        )
        todo = [(r[0], r[1]) for r in cur.fetchall()]

        for match_id, source in todo:
            try:
                cur.execute(
                    "SELECT raw_response FROM replay_matches WHERE match_id = %s", (match_id,)
                )
                raw_response = cur.fetchone()[0]
                cur.execute(
                    "DELETE FROM replay_operator_round_stats WHERE match_id = %s", (match_id,)
                )
                cur.execute("DELETE FROM replay_engagements WHERE match_id = %s", (match_id,))
                if source == "rec-parser":
                    _insert_derived_rows_local(cur, match_id, raw_response)
                    parser_version = raw_response.get("parserVersion")
                else:
                    _insert_derived_rows(cur, match_id, raw_response)
                    parser_version = _extract_parser_version(raw_response)
                cur.execute(
                    "UPDATE replay_matches SET parser_version = %s WHERE match_id = %s",
                    (parser_version, match_id),
                )
                conn.commit()
                summary["rederived"] += 1
                logger.info("re-derived match %s", match_id)
            except Exception:
                logger.exception("re-derivation failed for match_id=%s -- rolled back", match_id)
                conn.rollback()
                summary["failed"] += 1
        return summary
    finally:
        conn.close()


def sync_replays(replay_dir_str: Optional[str]) -> None:
    """
    Runs on every CLI launch before answer(). Never raises -- any failure is logged and does
    not prevent the caller from proceeding to answer the user's question.
    """
    sync_replays_with_progress(replay_dir_str, lambda p: None)


def reingest_local_matches(replay_dir_str: str) -> dict:
    """
    Issue #66: standalone, one-shot entrypoint for the same reingest-trigger logic
    sync_replays_with_progress() already runs on every launch -- exists only to make backfill
    scriptable without a running server (mirrors rederive_stored_matches() +
    scripts/rederive_replays.py's precedent). Never raises past a connection failure; folder
    failures are folded into the "failed" count via _ingest_one_folder()'s own never-raise
    contract. Returns {"ingested": int, "failed": int}.
    """
    summary = {"ingested": 0, "failed": 0}
    conn = get_conn()
    try:
        folders = scan_match_folders(Path(replay_dir_str))
        cur = conn.cursor()
        cur.execute(
            """
            SELECT ir.folder_name, rm.parser_version
            FROM ingested_replays ir
            LEFT JOIN replay_matches rm ON rm.match_id = ir.match_id
            WHERE ir.status != 'failed'
            """
        )
        stored_versions = {row[0]: row[1] for row in cur.fetchall()}
        plan = plan_ingestion(folders, stored_versions, rec_parser_client.current_parser_version())

        for item in plan:
            _ingest_one_folder(conn, item["folder"])
            cur.execute(
                "SELECT status FROM ingested_replays WHERE folder_name = %s",
                (item["folder"].name,),
            )
            status = cur.fetchone()[0]
            if status == "success":
                summary["ingested"] += 1
                logger.info("reingested %s", item["folder"].name)
            else:
                summary["failed"] += 1
                logger.warning("reingest failed for %s", item["folder"].name)
        return summary
    finally:
        conn.close()


def _accuracy_trend(values: List[float]) -> Optional[str]:
    """
    values must be in chronological order. Compares the average of the first half of rounds to
    the second half; a difference smaller than TREND_STABLE_THRESHOLD_PCT is reported as
    "stable" rather than a false-positive trend on a noisy small sample. Returns None if there
    aren't enough rounds (MIN_TREND_ROUNDS_PER_SIDE) to say anything about direction at all.
    """
    if len(values) < MIN_TREND_ROUNDS_PER_SIDE:
        return None
    midpoint = len(values) // 2
    first_half_avg = sum(values[:midpoint]) / midpoint
    second_half_avg = sum(values[midpoint:]) / (len(values) - midpoint)
    diff = second_half_avg - first_half_avg
    if abs(diff) < TREND_STABLE_THRESHOLD_PCT:
        return "stable"
    return "improving" if diff > 0 else "declining"


def _classify_positioning_approach(
    trace: List, yaw: List, window_start: float, window_end: float,
) -> Optional[str]:
    """
    Classifies a player's movement inside [window_start, window_end] (countdown seconds) as
    "holding" (static, low movement/rotation) or "swinging" (high movement/rotation), or None
    if the score falls between the two thresholds (ambiguous -- excluded from the signal, not
    forced into a bucket) or `trace` is empty (no position data for this player in this round
    at all -- a pawn-attribution failure, distinct from a genuinely stationary player, whose
    trace/yaw simply go quiet per r6-rec-parser's own documented keyframe semantics).

    `trace` is a list of (t, x, y, z)-shaped sequences (countdown seconds, meters); `yaw` is a
    list of (t, deg)-shaped sequences. Both may be plain Python lists (as read back from JSONB)
    rather than tuples -- indexing only, never tuple-specific unpacking assumptions.

    Score = total position displacement (meters) + total absolute yaw rotation (degrees) among
    only the points whose timestamp falls inside the window. Deliberately geometry-free (no
    map/wall-corner detection) -- see the design spec's "Explicitly out of scope".
    """
    if not trace:
        return None

    trace_in_window = [p for p in trace if window_start <= p[0] <= window_end]
    yaw_in_window = [p for p in yaw if window_start <= p[0] <= window_end]

    displacement = 0.0
    for a, b in zip(trace_in_window, trace_in_window[1:]):
        displacement += math.dist((a[1], a[2], a[3]), (b[1], b[2], b[3]))

    yaw_delta = 0.0
    for a, b in zip(yaw_in_window, yaw_in_window[1:]):
        diff = (b[1] - a[1] + 180.0) % 360.0 - 180.0
        yaw_delta += abs(diff)

    score = displacement + yaw_delta
    if score <= POSITIONING_HOLD_MAX_SCORE:
        return "holding"
    if score >= POSITIONING_SWING_MIN_SCORE:
        return "swinging"
    return None


def get_coaching_signals(username: str) -> Optional[dict]:
    """
    Computes replay-derived coaching signals for `username` (Phase 3.5.2). Returns None if
    there isn't at least MIN_COACHING_ROUNDS of replay data for this username yet -- the caller
    should treat that as "no enrichment available", not an error. Never raises: any DB error
    also folds into None, matching every other live-data function's contract in this codebase.

    Otherwise returns:
    {"total_rounds": int,
     "shot_accuracy": {side: {"average": float, "trend": "improving"|"declining"|"stable"|None,
                               "rounds": int}, ...} -- only sides with >=1 round present,
     "first_shooter_win_rate": {"first_shooter": {"win_rate": float, "engagements": int},
                                 "not_first_shooter": {"win_rate": float, "engagements": int}}
                                | None if either bucket has fewer than
                                MIN_ENGAGEMENTS_FOR_WIN_RATE engagements,
     "weakest_map": {"map": str, "accuracy": float, "rounds": int} | None if no map has at
                     least MIN_ROUNDS_PER_MAP rounds,
     "positioning_approach": {"holding": {"win_rate": float, "engagements": int},
                               "swinging": {"win_rate": float, "engagements": int}}
                              | None if either bucket has fewer than
                              MIN_ENGAGEMENTS_FOR_POSITIONING engagements, or no
                              rec-parser-sourced engagement data exists yet (issue #68)}
    """
    try:
        conn = get_conn()
        try:
            cur = conn.cursor()
            cur.execute(
                "SELECT COUNT(*) FROM replay_operator_round_stats WHERE LOWER(username) = LOWER(%s)",
                (username,),
            )
            total_rounds = cur.fetchone()[0]
            if total_rounds < MIN_COACHING_ROUNDS:
                return None

            cur.execute(
                """
                SELECT ror.side, ror.shot_accuracy_pct
                FROM replay_operator_round_stats ror
                JOIN replay_matches rm ON rm.match_id = ror.match_id
                WHERE LOWER(ror.username) = LOWER(%s) AND ror.shot_accuracy_pct IS NOT NULL
                ORDER BY rm.played_at NULLS LAST, ror.round_number
                """,
                (username,),
            )
            by_side: Dict[str, List[float]] = {}
            for side, accuracy in cur.fetchall():
                if side:
                    by_side.setdefault(side, []).append(float(accuracy))

            shot_accuracy = {
                side: {
                    "average": round(sum(values) / len(values), 2),
                    "trend": _accuracy_trend(values),
                    "rounds": len(values),
                }
                for side, values in by_side.items()
            }

            cur.execute(
                """
                SELECT player_a, player_b, first_shooter, winner
                FROM replay_engagements
                WHERE LOWER(player_a) = LOWER(%s) OR LOWER(player_b) = LOWER(%s)
                """,
                (username, username),
            )
            first_shooter_wins = first_shooter_total = 0
            not_first_shooter_wins = not_first_shooter_total = 0
            for player_a, player_b, first_shooter, winner in cur.fetchall():
                if first_shooter is None:
                    # Unknown -- shot telemetry provably missing for the killer (honesty guard,
                    # issue #58). Must land in NEITHER bucket, not be treated as "not first".
                    continue
                won = winner is not None and winner.lower() == username.lower()
                was_first = first_shooter.lower() == username.lower()
                if was_first:
                    first_shooter_total += 1
                    if won:
                        first_shooter_wins += 1
                else:
                    not_first_shooter_total += 1
                    if won:
                        not_first_shooter_wins += 1

            first_shooter_win_rate = None
            if (first_shooter_total >= MIN_ENGAGEMENTS_FOR_WIN_RATE
                    and not_first_shooter_total >= MIN_ENGAGEMENTS_FOR_WIN_RATE):
                first_shooter_win_rate = {
                    "first_shooter": {
                        "win_rate": round(first_shooter_wins / first_shooter_total * 100, 2),
                        "engagements": first_shooter_total,
                    },
                    "not_first_shooter": {
                        "win_rate": round(not_first_shooter_wins / not_first_shooter_total * 100, 2),
                        "engagements": not_first_shooter_total,
                    },
                }

            cur.execute(
                """
                SELECT rm.map, AVG(ror.shot_accuracy_pct), COUNT(*)
                FROM replay_operator_round_stats ror
                JOIN replay_matches rm ON rm.match_id = ror.match_id
                WHERE LOWER(ror.username) = LOWER(%s)
                    AND ror.shot_accuracy_pct IS NOT NULL AND rm.map IS NOT NULL
                GROUP BY rm.map
                HAVING COUNT(*) >= %s
                ORDER BY AVG(ror.shot_accuracy_pct) ASC
                LIMIT 1
                """,
                (username, MIN_ROUNDS_PER_MAP),
            )
            map_row = cur.fetchone()
            weakest_map = (
                {"map": map_row[0], "accuracy": round(float(map_row[1]), 2), "rounds": map_row[2]}
                if map_row else None
            )

            cur.execute(
                """
                SELECT re.match_id, re.round_number, re.winner, re.time_in_seconds
                FROM replay_engagements re
                JOIN replay_matches rm ON rm.match_id = re.match_id
                WHERE (LOWER(re.player_a) = LOWER(%s) OR LOWER(re.player_b) = LOWER(%s))
                    AND rm.source = 'rec-parser'
                    AND rm.raw_response IS NOT NULL
                    AND re.time_in_seconds IS NOT NULL
                """,
                (username, username),
            )
            positioning_rows = cur.fetchall()

            raw_response_by_match: Dict[str, dict] = {}
            match_ids = {row[0] for row in positioning_rows}
            if match_ids:
                cur.execute(
                    "SELECT match_id, raw_response FROM replay_matches WHERE match_id = ANY(%s)",
                    (list(match_ids),),
                )
                raw_response_by_match = dict(cur.fetchall())

            holding_wins = holding_total = swinging_wins = swinging_total = 0
            for match_id, round_number, winner, kill_time in positioning_rows:
                try:
                    raw_response = raw_response_by_match.get(match_id)
                    if not raw_response:
                        continue
                    rounds = raw_response.get("rounds") or []
                    if round_number >= len(rounds):
                        continue
                    players = (rounds[round_number].get("positions") or {}).get("players") or []
                    player_positions = next(
                        (p for p in players
                         if (p.get("username") or "").lower() == username.lower()),
                        None,
                    )
                    if player_positions is None:
                        continue

                    kill_time = float(kill_time)
                    approach = _classify_positioning_approach(
                        player_positions.get("trace") or [],
                        player_positions.get("yaw") or [],
                        kill_time - ENGAGEMENT_WINDOW_SECS, kill_time,
                    )
                    if approach is None:
                        continue

                    won = winner is not None and winner.lower() == username.lower()
                    if approach == "holding":
                        holding_total += 1
                        if won:
                            holding_wins += 1
                    else:
                        swinging_total += 1
                        if won:
                            swinging_wins += 1
                except Exception:
                    # A single malformed raw_response/round must not break the whole signal --
                    # skip this engagement only, matching get_coaching_signals()'s never-raise
                    # contract for every other computed signal.
                    logger.warning(
                        "positioning_approach: skipping engagement match_id=%s round=%s",
                        match_id, round_number, exc_info=True,
                    )
                    continue

            positioning_approach = None
            if (holding_total >= MIN_ENGAGEMENTS_FOR_POSITIONING
                    and swinging_total >= MIN_ENGAGEMENTS_FOR_POSITIONING):
                positioning_approach = {
                    "holding": {
                        "win_rate": round(holding_wins / holding_total * 100, 2),
                        "engagements": holding_total,
                    },
                    "swinging": {
                        "win_rate": round(swinging_wins / swinging_total * 100, 2),
                        "engagements": swinging_total,
                    },
                }

            return {
                "total_rounds": total_rounds,
                "shot_accuracy": shot_accuracy,
                "first_shooter_win_rate": first_shooter_win_rate,
                "weakest_map": weakest_map,
                "positioning_approach": positioning_approach,
            }
        finally:
            conn.close()
    except Exception:
        logger.exception("get_coaching_signals failed for username=%s", username)
        return None


MODE_PATTERNS = {
    "ranked": "%ranked%",
    "quick-match": "%quick%",
    "standard": "%standard%",
    "event": "%event%",
    "arcade": "%arcade%",
    "dual-front": "%dual%",
}


def get_match_history(username: str, n: Optional[int], mode: Optional[str]) -> List[dict]:
    """
    Returns one row per ingested match involving `username` (case-insensitive), most recent
    first: {"match_id", "played_at", "map", "mode", "blue_score", "orange_score",
    "rounds_played", "kills", "deaths", "shots_fired", "shots_hit", "shot_accuracy_pct"}.
    `n` limits to the most recent N matches when a positive int, otherwise returns all ingested
    matches for this player. `mode` filters via MODE_PATTERNS when it's a recognized key; an
    unrecognized or None mode applies no filter at all -- a typo or an unmapped mode string
    should never silently zero-out the answer. Never raises: returns [] on no matches or any DB
    error, matching every other live-data function's contract in this codebase.
    """
    try:
        conn = get_conn()
        try:
            cur = conn.cursor()
            query = """
                SELECT match_id, played_at, map, mode, blue_score, orange_score,
                       rounds_played, kills, deaths, shots_fired, shots_hit, shot_accuracy_pct
                FROM replay_match_player_summary
                WHERE LOWER(username) = LOWER(%s)
            """
            params = [username]

            pattern = MODE_PATTERNS.get(mode) if mode else None
            if pattern:
                query += " AND mode ILIKE %s"
                params.append(pattern)

            query += " ORDER BY played_at DESC"

            if isinstance(n, int) and n > 0:
                query += " LIMIT %s"
                params.append(n)

            cur.execute(query, params)
            columns = ["match_id", "played_at", "map", "mode", "blue_score", "orange_score",
                       "rounds_played", "kills", "deaths", "shots_fired", "shots_hit",
                       "shot_accuracy_pct"]
            rows = []
            for row in cur.fetchall():
                d = dict(zip(columns, row))
                if d["shot_accuracy_pct"] is not None:
                    d["shot_accuracy_pct"] = float(d["shot_accuracy_pct"])
                rows.append(d)
            return rows
        finally:
            conn.close()
    except Exception:
        logger.exception("get_match_history failed for username=%s n=%r mode=%r",
                          username, n, mode)
        return []


def get_match_detail(username: str, match_id: Optional[str] = None) -> Optional[dict]:
    """
    Rich round-by-round detail for one match: the given match_id, or username's most recent
    ingested match if match_id is None. Returns None if no matching match exists.
    {"match_id", "played_at", "map", "mode", "blue_score", "orange_score",
     "rounds": [{"round_number", "side", "operator", "primary_weapon", "secondary_weapon",
                 "kills", "deaths", "shots_fired", "shots_hit", "shot_accuracy_pct",
                 "headshots", "headshot_pct", "is_clutch"}, ...],
     "engagements": [{"round_number", "player_a", "player_b", "first_shooter", "winner",
                       "outcome", "is_trade"}, ...],
     "play_by_play": [str, ...]}
    play_by_play is parsed from raw_response at answer time (empty for matches ingested before
    this feature shipped, since raw_response is NULL for those). Never raises: any DB error or
    missing match folds into None, matching get_coaching_signals()'s existing contract.
    """
    try:
        conn = get_conn()
        try:
            cur = conn.cursor()

            if match_id is None:
                cur.execute(
                    """
                    SELECT match_id FROM replay_match_player_summary
                    WHERE LOWER(username) = LOWER(%s)
                    ORDER BY played_at DESC LIMIT 1
                    """,
                    (username,),
                )
                row = cur.fetchone()
                if not row:
                    return None
                match_id = row[0]

            cur.execute(
                """
                SELECT match_id, played_at, map, mode, blue_score, orange_score, raw_response,
                       source
                FROM replay_matches WHERE match_id = %s
                """,
                (match_id,),
            )
            match_row = cur.fetchone()
            if not match_row:
                return None
            (m_id, played_at, map_name, mode, blue_score, orange_score, raw_response,
             source) = match_row

            cur.execute(
                """
                SELECT round_number, side, operator, primary_weapon, secondary_weapon,
                       kills, deaths, shots_fired, shots_hit, shot_accuracy_pct,
                       headshots, headshot_pct, is_clutch
                FROM replay_operator_round_stats
                WHERE match_id = %s AND LOWER(username) = LOWER(%s)
                ORDER BY round_number
                """,
                (match_id, username),
            )
            round_columns = ["round_number", "side", "operator", "primary_weapon",
                              "secondary_weapon", "kills", "deaths", "shots_fired", "shots_hit",
                              "shot_accuracy_pct", "headshots", "headshot_pct", "is_clutch"]
            rounds = []
            for r in cur.fetchall():
                d = dict(zip(round_columns, r))
                if d["shot_accuracy_pct"] is not None:
                    d["shot_accuracy_pct"] = float(d["shot_accuracy_pct"])
                if d["headshot_pct"] is not None:
                    d["headshot_pct"] = float(d["headshot_pct"])
                rounds.append(d)

            cur.execute(
                """
                SELECT round_number, player_a, player_b, first_shooter, winner, outcome, is_trade
                FROM replay_engagements
                WHERE match_id = %s AND (LOWER(player_a) = LOWER(%s) OR LOWER(player_b) = LOWER(%s))
                ORDER BY round_number
                """,
                (match_id, username, username),
            )
            eng_columns = ["round_number", "player_a", "player_b", "first_shooter", "winner",
                           "outcome", "is_trade"]
            engagements = [dict(zip(eng_columns, r)) for r in cur.fetchall()]

            play_by_play = []
            if raw_response and source == "rec-parser":
                # rec-parser's raw_response has a different shape than r6data's: no "analysis"
                # key at all, kill events live in each round's "matchFeedback" list instead of
                # "analysis.gameEvents", and there's no pre-composed "text" field to read --
                # build "shooter killed victim" text ourselves, matching the r6data branch's
                # spirit below.
                for round_data in raw_response.get("rounds", []):
                    for event in round_data.get("matchFeedback", []):
                        if event.get("type", {}).get("name") != "Kill":
                            continue
                        killer = event.get("username")
                        target = event.get("target")
                        if killer and target:
                            play_by_play.append(f"{killer} killed {target}")
            elif raw_response:
                for round_data in raw_response.get("rounds", []):
                    for event in round_data.get("analysis", {}).get("gameEvents", []):
                        if event.get("type") == "kill" and event.get("text"):
                            play_by_play.append(event["text"])

            return {
                "match_id": m_id, "played_at": played_at, "map": map_name, "mode": mode,
                "blue_score": blue_score, "orange_score": orange_score,
                "rounds": rounds, "engagements": engagements, "play_by_play": play_by_play,
            }
        finally:
            conn.close()
    except Exception:
        logger.exception("get_match_detail failed for username=%s match_id=%r", username, match_id)
        return None
