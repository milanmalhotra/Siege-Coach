"""
Match replay ingestion (Phase 3.5.5). derive_local_round_stats()/derive_local_engagements() are
pure functions (no DB/API/LLM calls, mirrors evaluation.py's pattern) that turn one round's raw
r6-rec-parser output into the specific metrics Siege Coach tracks over time (shot accuracy,
engagement first-shooter/winner). scan_match_folders()/plan_ingestion() are also pure. Everything
else in this file (_ingest_one_folder, sync_replays, get_coaching_signals)
does real DB/filesystem/API work.
"""

import os
import logging
import math
import re
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import psycopg2
import psycopg2.extras

import siege_coach_backend.clients.rec_parser_client as rec_parser_client
import siege_coach_backend.domain.map_weakness as map_weakness
import siege_coach_backend.domain.recoil as recoil
import siege_coach_backend.data.rank_enrichment as rank_enrichment
from siege_coach_backend.data.connection import get_conn

logger = logging.getLogger(__name__)

ENGAGEMENT_WINDOW_SECS = 5.0

# A hits[] kill this close (countdown seconds) to a burst's window is credited to that burst.
KILL_IN_BURST_TOLERANCE_SECS = 0.5

# Phase 3.5.2: replay-derived coaching signals, an additive enrichment of the existing
# evaluation/coaching explanation step in evaluation_flow.py. Thresholds are a starting point,
# not empirically tuned yet -- easy to adjust once real replay volume is known.
MIN_COACHING_ROUNDS = 10
MIN_TREND_ROUNDS_PER_SIDE = 4
MIN_ENGAGEMENTS_FOR_WIN_RATE = 5
MIN_ROUNDS_PER_MAP = 3
TREND_STABLE_THRESHOLD_PCT = 3.0

# Recoil drift is in degrees per burst, a much smaller scale than accuracy percentages.
RECOIL_TREND_STABLE_DEG = 0.5
RECOIL_RECENT_MATCHES = 3

SPRAY_MIN_SHOTS = 3        # a 2-bullet burst is a line, not a spray
SPRAY_MIN_BURSTS = 5
SPRAY_MAX_WEAPONS = 3
SPRAY_MAX_PATHS = 40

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


SIDE_BY_TEAM_ROLE = {"Attack": "Attacker", "Defense": "Defender"}


# Issue #169: r6-rec-parser reports a map as its own internal code, not a map name --
# "BorderY10", "ClubHouseY10", "ConsulateY7" -- and falls back to a literal "Map(<numeric id>)"
# string for ids missing from its hand-maintained recparser.ids.MAPS table. Both forms were being
# stored verbatim in replay_matches.map and read straight back out by the weakest_map coaching
# signal, which is how a user could be told their weakest map was "BorderY10" or
# "Map(419965653950)". Resolution is intentionally done at ingestion (and backfilled) rather than
# at read time so every consumer of the column benefits, including LLM-visible rows.
#
# NOTE recparser.ids.MAPS grows by hand (MANUAL_MAP_SUPPLEMENT) WITHOUT a PARSER_VERSION bump, so
# a stored "Map(<id>)" is not evidence the id is unknowable today -- all 11 such rows found in
# 2026-07 resolved cleanly against a later table. parser_version cannot be used to detect this.
_MAP_PLACEHOLDER_RE = re.compile(r"Map\((\d+)\)")
_MAP_SEASON_SUFFIX_RE = re.compile(r"(y\d+|20\d\d)$")


def _rec_parser_map_names() -> Dict[int, str]:
    """recparser's {numeric id: map code} table, or {} when the optional dep isn't installed.

    Unlike rec_parser_client's lazy imports this never raises: failing to name a map should
    degrade the map to NULL, not break ingestion or the backfill (ADR-0005).
    """
    try:
        from recparser.ids import MAPS
    except ImportError:
        logger.debug("recparser not importable -- numeric map placeholders cannot be resolved")
        return {}
    return MAPS


def _map_lookup_key(raw: Optional[str]) -> str:
    """Fold a map name/code to maps.safename's alphanumeric-lowercase form."""
    return re.sub(r"[^a-z0-9]", "", (raw or "").lower())


def _prettify_map_code(code: str) -> str:
    """'Stadium2020' -> 'Stadium 2020'. Only for codes with no `maps` row, so the user sees
    something readable instead of a parser identifier."""
    return re.sub(r"(?<=[a-z])(?=[A-Z0-9])", " ", code).strip()


def load_map_lookup(cur) -> Dict[str, Tuple[int, str]]:
    """{maps.safename: (maps.id, maps.name)} -- the lookup resolve_replay_map() matches against."""
    cur.execute("SELECT safename, id, name FROM maps")
    return {safename: (map_id, name) for safename, map_id, name in cur.fetchall()}


def resolve_replay_map(
    raw_name: Optional[str],
    raw_map_id: Optional[int],
    map_by_safe: Dict[str, Tuple[int, str]],
) -> Tuple[Optional[int], Optional[str]]:
    """Turn one r6-rec-parser map value into (maps.id, display name).

    Accepts either form the parser emits -- a code ("BorderY10") or a placeholder
    ("Map(419965653950)"), with raw_map_id as the authoritative numeric id when present -- and
    resolves it by stripping the season/year suffix and matching maps.safename.

    Three outcomes, all non-raising:
      (id, name)      resolved -- name is maps.name, so casing follows the encyclopedia
      (None, pretty)  a real map the `maps` catalog doesn't list (e.g. the retired Stadium 2020).
                      Deliberately NOT aliased onto a similarly-named map: guessing 'Stadium
                      Alpha' here would reintroduce exactly the wrong-map-name bug this fixes.
      (None, None)    unnameable -- callers store NULL so it's filtered out rather than shown
    """
    code = raw_name or None
    placeholder = _MAP_PLACEHOLDER_RE.search(raw_name or "")
    if placeholder or raw_map_id is not None:
        numeric_id = int(placeholder.group(1)) if placeholder else int(raw_map_id)
        code = _rec_parser_map_names().get(numeric_id) or (None if placeholder else code)
    if not code:
        return None, None

    key = _map_lookup_key(code)
    hit = map_by_safe.get(key) or map_by_safe.get(_MAP_SEASON_SUFFIX_RE.sub("", key))
    if hit:
        return hit
    return None, _prettify_map_code(code)


def _round_winner(teams: List[dict], prev_scores: Tuple) -> Optional[int]:
    """Index of the team that won one round, or None when it can't be resolved honestly.

    The winner is the team whose cumulative teams[].score increased against the score it
    entered the round with. That baseline is teams[].startingScore, falling back to the
    caller's previous-round scores when startingScore is missing. Both were compared over
    all 148 live rounds: they never disagree, and startingScore additionally resolves a
    recording that opens mid-match, where the previous-round baseline of 0-0 is wrong.

    teams[].won is deliberately not used: it is unreliable, with both teams reporting
    won=true on 20 of the 148 live rounds (see _final_score). A real round moves the total
    by exactly 1, so anything else -- missing scores, a double increment -- resolves to
    None rather than a guess.
    """
    scores = [t.get("score") for t in teams]
    if len(scores) != 2 or not all(isinstance(s, int) for s in scores):
        return None
    baseline = [t.get("startingScore") for t in teams]
    if not all(isinstance(s, int) for s in baseline):
        baseline = list(prev_scores)
    if len(baseline) != 2 or not all(isinstance(s, int) for s in baseline):
        return None
    deltas = [scores[i] - baseline[i] for i in range(2)]
    winners = [i for i, d in enumerate(deltas) if d > 0]
    if sum(deltas) == 1 and len(winners) == 1:
        return winners[0]
    return None


def _derive_local_clutches(round_json: dict, prev_scores: Tuple = (0, 0)) -> Dict[str, bool]:
    """Local-parser equivalent of derive_clutches(): {username: is_clutch} for every player
    who was ever the sole living member of their team during the round -- True only if they
    were also alive at the round's end AND their team won. Ported from r6data's
    deathTimings/outcome.winningTeam shape to r6-rec-parser's matchFeedback Kill events
    (target=victim, timeInSeconds=death time) -- otherwise identical logic to
    derive_clutches().

    prev_scores is the cumulative teams[].score at the END of the previous round, which is
    what _round_winner needs to name this round's winner. It defaults to the round 0
    baseline, so a single-round call still resolves.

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
    # A truncated/corrupt .rec or abandoned match can leave the winner unresolvable (issue
    # #116). A clutch requires the survivor's team to have won, so no winner means every
    # candidate resolves False below (team == None is never true) -- not a failed match.
    winning_team = _round_winner(round_json["teams"], prev_scores)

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


_YOUR_TEAM_NAME = "YOUR TEAM"
_ENEMY_TEAM_NAME = "ENEMY TEAM"


def _final_score(match_json: dict) -> tuple:
    """
    Returns (blue_score, orange_score) for a match, or (None, None) when it can't be read.

    Issue #177. `blue_score`/`orange_score` were added to the schema in v3.18 with a comment
    promising they would be "populated for future ingestions", but the insert never carried
    them -- so every match had NULL scores and the match-detail FINAL tile rendered as a dash.
    The data was in the stored raw_response the whole time.

    Three things verified against all 35 live matches before writing this:

    - `teams[].score` is the score AFTER that round (Chalet round 0 is 0-1 from 0-0 and round 8
      is 5-4 from 4-4), so only the LAST round carries the final score.
    - Teams are matched by NAME, never by array position: the order is not stable across
      matches (Chalet lists YOUR TEAM first, Consulate and Calypso list ENEMY TEAM first), so
      indexing would silently swap the scoreboard on over half of them. Both names are present
      and spelled identically in 35/35 matches, with exactly 2 teams each.
    - `teams[].won` is NOT used and must not be: it is unreliable, with both teams reporting
      won=true on some rounds (Chalet rounds 1 and 8). `score` is monotonic and coherent
      everywhere.

    Deliberately NOT asserted: that the two scores sum to the round count. That holds only for
    complete recordings -- 12 of 35 live matches are single-round captures where it doesn't
    (a custom game sitting at 0-0, or one round pulled from the middle of a real match). For
    those, this returns the score as of the end of what was actually recorded, which is the
    honest available answer and still strictly better than NULL.
    """
    rounds = match_json.get("rounds") or []
    if not rounds:
        return (None, None)
    by_name = {
        t.get("name"): t.get("score")
        for t in (rounds[-1].get("teams") or [])
    }
    blue, orange = by_name.get(_YOUR_TEAM_NAME), by_name.get(_ENEMY_TEAM_NAME)
    if blue is None or orange is None:
        return (None, None)
    return (blue, orange)


def _match_duration_minutes(match_json: dict) -> Optional[float]:
    """Approximate match duration in minutes, or None when it can't be determined (a
    single-round recording -- nothing to measure a gap against -- or missing/unparseable
    round timestamps). Never guessed from partial data.

    Each round's raw `timestamp` marks when that round started recording. The gap between
    round N and round N+1's timestamps already covers round N's own play plus the
    buy-phase/prep time before round N+1 -- but there's no timestamp for "the round after
    the last one" to measure the LAST round's own length against. This adds the average
    gap between consecutive rounds as a stand-in for the last round's length, rather than
    silently undercounting the match by omitting it.
    """
    rounds = match_json.get("rounds") or []
    if len(rounds) < 2:
        return None
    timestamps = []
    for r in rounds:
        raw_ts = r.get("timestamp")
        if not raw_ts:
            return None
        try:
            timestamps.append(datetime.fromisoformat(raw_ts))
        except ValueError:
            return None
    span_s = (timestamps[-1] - timestamps[0]).total_seconds()
    if span_s <= 0:
        return None
    avg_gap_s = span_s / (len(timestamps) - 1)
    return round((span_s + avg_gap_s) / 60, 1)


def _was_last_alive(round_data: dict, username: str) -> bool:
    """Whether `username` ever became the sole living member of their team during this
    round while at least one enemy was still alive -- the clutch SITUATION, independent of
    whether they survived or their team won (unlike the stricter is_clutch, which requires
    both). Same matchFeedback-derived sole-survivor detection as _derive_local_clutches,
    minus the survive-and-win filter, and re-implemented defensively (round_data here is
    raw_response read back at answer time, not the already-validated ingestion-time shape
    _derive_local_clutches assumes) -- False on any malformed/missing data, never raised.
    """
    players = round_data.get("players") or []
    team_of = {p.get("username"): p.get("teamIndex") for p in players}
    if username not in team_of:
        return False
    team_size = Counter(team_of.values())
    deaths_in_order = sorted(
        (u for u in (round_data.get("matchFeedback") or [])
         if (u.get("type") or {}).get("name") == "Kill" and u.get("target")),
        key=lambda u: u.get("timeInSeconds") or 0,
        reverse=True,  # countdown clock: descending value = real chronological order
    )
    dead_so_far: Dict[int, set] = {}
    for death in deaths_in_order:
        victim = death.get("target")
        if victim not in team_of:
            continue
        team = team_of[victim]
        dead_so_far.setdefault(team, set()).add(victim)
        alive_count = team_size[team] - len(dead_so_far[team])
        if alive_count != 1:
            continue
        survivor = next(
            (u for u, t in team_of.items() if t == team and u not in dead_so_far[team]), None,
        )
        if survivor != username:
            continue
        enemies_alive = any(
            t != team and u not in dead_so_far.get(t, set()) for u, t in team_of.items()
        )
        if enemies_alive:
            return True
    return False


def _player_won(match_json: dict, username: str) -> Optional[bool]:
    """Whether `username` was on the winning team for this match, or None when it can't be
    determined (an untracked player, a tie, or missing team data) -- same honesty convention
    as _final_score: never guess.

    blue_score/orange_score are keyed to "YOUR TEAM"/"ENEMY TEAM" (the RECORDING client's
    team), not to whichever username get_match_detail was asked about -- in a multi-player
    recording the asked player can be any captured player, not necessarily the recorder. So
    this resolves the asked player's own team independently: team identity is fixed for the
    whole match (only the attack/defense role flips per round), so the LAST round's
    players[]/teamIndex, cross-referenced with that same round's teams[].score (never
    teams[].won -- unreliable, see _final_score), gives the asked player's own win/loss
    regardless of which team they were actually on.
    """
    rounds = match_json.get("rounds") or []
    if not rounds:
        return None
    last_round = rounds[-1]
    teams = last_round.get("teams") or []
    if len(teams) != 2:
        return None
    # Case-insensitive, matching every other username comparison in this module -- the asked
    # name comes from user-typed classification and may not match the replay's casing.
    player = next(
        (p for p in (last_round.get("players") or [])
         if str(p.get("username") or "").lower() == username.lower()),
        None,
    )
    if player is None:
        return None
    team_index = player.get("teamIndex")
    if not isinstance(team_index, int) or not (0 <= team_index < len(teams)):
        return None
    scores = [t.get("score") for t in teams]
    if any(s is None for s in scores):
        return None
    my_score, other_score = scores[team_index], scores[1 - team_index]
    if my_score == other_score:
        return None
    return my_score > other_score


def _round_results(match_json: dict, username: str) -> dict:
    """Per-round win/loss for `username`'s OWN team, keyed by round index (issue #143), or
    None for any round it can't honestly resolve -- same never-guess convention as
    _player_won. The round winner comes from _round_winner, so teams[].won is never read."""
    results = {}
    prev = (0, 0)
    for idx, rnd in enumerate(match_json.get("rounds") or []):
        teams = rnd.get("teams") or []
        winner = _round_winner(teams, prev)
        result = None
        if winner is not None:
            player = next(
                (p for p in (rnd.get("players") or [])
                 if str(p.get("username") or "").lower() == username.lower()),
                None,
            )
            team_index = player.get("teamIndex") if player else None
            if isinstance(team_index, int) and 0 <= team_index < 2:
                result = winner == team_index
        scores = tuple(t.get("score") for t in teams)
        if len(scores) == 2 and all(isinstance(s, int) for s in scores):
            prev = scores
        results[idx] = result
    return results


def _same_team_predicate(round_json: dict):
    """
    Returns is_teamkill(killer, victim) -> bool for one round (issue #165).

    r6-rec-parser's matchFeedback Kill events don't distinguish a teamkill from a real kill, so
    a teamkill was being credited to the killer and recorded as a won engagement -- inflating
    kills, first-shooter win rate and positioning win rate. `players[].teamIndex` is already in
    the parser output, so no parser-side change is needed.

    Only PROVABLE same-team kills are reported. If either name is absent from players[] its
    team is unknowable, and the kill is kept: dropping a real kill on a guess is the worse
    error, and the honesty convention throughout this module is to prefer None/keep over a
    fabricated verdict.
    """
    team_by_name = {
        p["username"]: p.get("teamIndex")
        for p in (round_json.get("players") or [])
        if p.get("username")
    }

    def is_teamkill(killer, victim) -> bool:
        killer_team = team_by_name.get(killer)
        victim_team = team_by_name.get(victim)
        return (killer_team is not None and victim_team is not None
                and killer_team == victim_team)

    return is_teamkill


def derive_local_round_stats(round_json: dict, prev_scores: Tuple = (0, 0)) -> List[dict]:
    """
    Issue #66 (r6-rec-parser ingestion). Given one round's r6-rec-parser dict (matchFeedback,
    hits, shots, loadouts, players, teams all required), returns one row per player, the SAME
    shape as derive_operator_round_stats(): {"username", "operator", "side", "shots_fired",
    "shots_hit", "shot_accuracy_pct", "kills", "deaths", "headshots", "headshot_pct",
    "primary_weapon", "secondary_weapon", "is_clutch"}.

    Kills/deaths/headshots come from matchFeedback Kill events (r6-rec-parser's
    100%-eval-parity kill feed, independently decoded and validated against r6-dissect) --
    NEVER from hits[]/shots[], whose "shooter" field can be None (r6-rec-parser issue #4, no
    kill anchor that match) or, rarely, wrong in a cross-firefight edge case (issue #6).
    Neither issue touches matchFeedback.

    headshots counts the SAME teamkill-filtered kill list as kills, so headshots <= kills
    always holds -- the bound that makes headshots/kills safe to display as HS%.

    shots_fired/shots_hit come from shots[]/hits[] by shooter username, with a
    telemetry-missing-vs-genuinely-zero guard: a player with >=1 kill (from matchFeedback)
    but zero shots ever attributed to them by name gets an unknown accuracy family (None),
    not a false zero. Here that's r6-rec-parser's no_kill_anchor case surfacing, not
    literally-missing data -- same NULL convention either way, so no consumer-visible
    difference. headshots is outside that guard: it reads the kill feed, which is present
    whenever kills is.

    headshot_pct stays headshots per shot HIT, so its kill-feed numerator and its hits[]
    denominator come from different sources and it can exceed 100. It has no read consumers
    and is not the scoreboard's HS%, which is headshots/kills.

    primary_weapon/secondary_weapon come straight from loadouts[] as-is (no name
    normalization -- see the design spec's weapon-name casing caveat).

    prev_scores is the cumulative teams[].score at the end of the previous round; only
    is_clutch reads it, via _derive_local_clutches. It defaults to the round 0 baseline.
    """
    match_feedback = round_json["matchFeedback"]
    kills = [u for u in match_feedback if u["type"]["name"] == "Kill"]
    # Teamkills earn the killer no credit (issue #165), but a teamkill DEATH is still a real
    # death -- the victim did die -- so deaths_by_name and _derive_local_clutches' aliveness
    # tracking both stay over the unfiltered kill list.
    is_teamkill = _same_team_predicate(round_json)
    credited_kills = [
        u for u in kills
        if u.get("username") and not is_teamkill(u.get("username"), u.get("target"))
    ]
    kills_by_name = Counter(u["username"] for u in credited_kills)
    # Counted off the same list as kills, which is what keeps headshots <= kills.
    headshots = Counter(u["username"] for u in credited_kills if u.get("headshot"))
    deaths_by_name = Counter(u["target"] for u in kills if u.get("target"))

    shots_fired = Counter(s["shooter"] for s in round_json["shots"] if s["shooter"])
    distinct_hits = {
        (h["shooter"], h["victim"], h["timeSecs"]) for h in round_json["hits"] if h["shooter"]
    }
    shots_hit = Counter(shooter for shooter, _, _ in distinct_hits)

    loadout_by_name = {lo["username"]: lo for lo in round_json["loadouts"]}
    teams = round_json["teams"]
    clutches = _derive_local_clutches(round_json, prev_scores)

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
            "headshots": hs,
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
    "outcome", "headshot", "is_trade", "time_in_seconds", "kill_sequence", "kill_cause",
    "kill_cause_confirmed"}.

    "kill_cause" is what the kill was made with -- weapon, gadget, ability or melee -- from
    _resolve_kill_cause, so it is real per-kill attribution rather than the round's loadout
    (issue #308). Roughly half of kills carry a decodable cause; the rest fall back to the
    killer's primary weapon with "kill_cause_confirmed" False. Anything counting weapon kills
    must filter on that flag: presenting the fallback as fact is the misattribution issue #302
    is about, reproduced with better data.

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

    loadout_by_name = {lo.get("username"): lo for lo in round_json.get("loadouts") or []}

    shots_by_name: Dict[str, List[float]] = {}
    for s in round_json["shots"]:
        if s["shooter"]:
            shots_by_name.setdefault(s["shooter"], []).append(s["timeSecs"])

    # A teamkill is not a gunfight won -- emitting a row for one inflates first-shooter and
    # positioning win rates, the two signals these rows exist to produce (issue #165).
    # kill_sequence still enumerates the full feed so it stays the kill's true feed position.
    is_teamkill = _same_team_predicate(round_json)

    engagements = []
    for kill_sequence, event in enumerate(kills):
        killer = event.get("username")
        victim = event.get("target")
        if not killer or not victim:
            continue
        if is_teamkill(killer, victim):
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

        kill_cause, kill_cause_confirmed = _resolve_kill_cause(
            event, loadout_by_name.get(killer) or {}
        )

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
            "kill_cause": kill_cause,
            "kill_cause_confirmed": kill_cause_confirmed,
        })
    return engagements


def _median(values: List[float]) -> Optional[float]:
    if not values:
        return None
    s = sorted(values)
    mid = len(s) // 2
    return s[mid] if len(s) % 2 else (s[mid - 1] + s[mid]) / 2


def _assign_kills_to_bursts(kill_times: List[float], bursts: List[dict]) -> List[int]:
    """Credits each kill to exactly one burst: the one whose [end, start] countdown window is
    closest (0 when the kill falls inside it), provided that distance is within
    KILL_IN_BURST_TOLERANCE_SECS. Ties go to the burst with the higher started_at_secs (earlier
    in real time). A kill farther than the tolerance from every burst is credited to none."""
    counts = [0] * len(bursts)
    for t in kill_times:
        best_i, best_dist = None, None
        for i, m in enumerate(bursts):
            start = m["started_at_secs"]
            end = start - m["duration_secs"]
            dist = 0.0 if end <= t <= start else min(abs(t - start), abs(t - end))
            if best_dist is None or dist < best_dist or (
                dist == best_dist and start > bursts[best_i]["started_at_secs"]
            ):
                best_dist, best_i = dist, i
        if best_i is not None and best_dist <= KILL_IN_BURST_TOLERANCE_SECS:
            counts[best_i] += 1
    return counts


def derive_local_bursts(round_json: dict) -> Tuple[List[dict], Dict[str, dict]]:
    """
    One burst row per run of bullets from one shooter (domain/recoil.py), plus per-player
    aggregates for replay_operator_round_stats. A round without shotRays yields ([], {}):
    matches parsed before the parser emitted rays are not an error, they have no data.

    Rays with shooter None count toward ray_coverage_pct only. Rays naming a player absent
    from players[] are dropped and warned about once per name, since a drop there is a join
    gap rather than the attribution gap ray_coverage_pct otherwise reports. A shotRays that
    is not a list of dicts is malformed: it yields ([], {}) with a warning rather than raising
    through ingest, which would version-stamp the match and make it un-retryable.
    Averages are over bursts with at least two bullets; a player
    whose bursts are all taps gets None averages, never 0. A shooter whose rays raise partway
    through segmentation or metrics (a malformed ray) is skipped entirely -- logged, not
    fatal -- while the round's other shooters and this shooter's ray_coverage_pct contribution
    are unaffected.
    """
    rays = round_json.get("shotRays") or []
    if not rays:
        return [], {}
    if not isinstance(rays, list) or not all(isinstance(r, dict) for r in rays):
        raw_map = round_json.get("map")
        logger.warning("round on %s has malformed shotRays; no bursts derived",
                       raw_map.get("name") if isinstance(raw_map, dict) else None)
        return [], {}

    known = {p["username"]: p for p in round_json.get("players") or []}
    loadout_by_name = {lo["username"]: lo for lo in round_json.get("loadouts") or []}
    teams = round_json.get("teams") or []

    by_shooter: Dict[str, List[dict]] = {}
    unknown_shooters = set()
    for r in rays:
        shooter = r.get("shooter")
        if shooter and shooter in known:
            by_shooter.setdefault(shooter, []).append(r)
        elif shooter and shooter not in unknown_shooters:
            unknown_shooters.add(shooter)
            logger.warning("shot ray names unknown player %s; dropped", shooter)
    attributed = sum(len(v) for v in by_shooter.values())
    coverage = round(attributed / len(rays) * 100, 2)

    kills_by_shooter: Dict[str, List[float]] = {}
    for h in round_json.get("hits") or []:
        if h.get("isKill") and h.get("shooter") and h.get("timeSecs") is not None:
            kills_by_shooter.setdefault(h["shooter"], []).append(float(h["timeSecs"]))

    rows: List[dict] = []
    aggregates: Dict[str, dict] = {}
    for name, shooter_rays in by_shooter.items():
        try:
            player = known[name]
            team_index = player.get("teamIndex")
            team_role = teams[team_index].get("role", "") if isinstance(team_index, int) and team_index < len(teams) else ""
            side = SIDE_BY_TEAM_ROLE.get(team_role)
            operator = (player.get("operator") or {}).get("name")
            weapon = loadout_by_name.get(name, {}).get("primaryWeapon")

            metrics = [recoil.burst_metrics(b) for b in recoil.segment_bursts(shooter_rays)]
            kill_counts = _assign_kills_to_bursts(kills_by_shooter.get(name, []), metrics)
            player_rows = [
                {"username": name, "side": side, "operator": operator, "weapon": weapon,
                 "kills_in_burst": kills, **m}
                for m, kills in zip(metrics, kill_counts)
            ]
        except Exception:
            logger.warning("skipping malformed shot rays for shooter %s", name, exc_info=True)
            continue
        rows.extend(player_rows)

        multi = [r for r in player_rows if r["shots"] >= 2]
        aggregates[name] = {
            "bursts": len(player_rows),
            "avg_vertical_drift_deg": (
                round(sum(r["vertical_drift_deg"] for r in multi) / len(multi), 2) if multi else None),
            "avg_abs_vertical_drift_deg": (
                round(sum(abs(r["vertical_drift_deg"]) for r in multi) / len(multi), 2)
                if multi else None),
            "avg_spread_deg": (
                round(sum(r["spread_deg"] for r in multi) / len(multi), 2) if multi else None),
            "median_first_pitch_deg": round(_median([r["first_pitch_deg"] for r in player_rows]), 2),
            "tap_ratio": round((len(player_rows) - len(multi)) / len(player_rows), 4),
            "ray_coverage_pct": coverage,
        }
    return rows, aggregates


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
    never-ingested folders and future r6-rec-parser version bumps automatically -- a permanent
    fix for staleness, not a one-time backfill. Replaces the old is_first_run/skip_backlog model
    entirely: since ingestion no longer spends any quota, there's no reason to skip anything on
    a first run.
    """
    plan = []
    for folder in folders:
        if stored_versions.get(folder.name) != current_version:
            plan.append({"folder": folder, "action": "ingest"})
    return plan


def _insert_derived_rows_local(cur, match_id: str, match_json: dict) -> int:
    """Derives and inserts round stats, engagements and shot bursts for every round in
    match_json (r6-rec-parser's parse_match_local() output), using derive_local_round_stats()/
    derive_local_engagements()/derive_local_bursts(). Runs inside the caller's transaction and
    raises on failure -- callers own commit/rollback. Returns the number of
    replay_operator_round_stats rows inserted."""
    inserted = 0
    prev_scores = (0, 0)
    for round_number, round_data in enumerate(match_json["rounds"]):
        burst_rows, burst_aggs = derive_local_bursts(round_data)
        for row in derive_local_round_stats(round_data, prev_scores):
            agg = burst_aggs.get(row["username"], {})
            cur.execute(
                """
                INSERT INTO replay_operator_round_stats
                    (match_id, round_number, username, operator, side, shots_fired,
                     shots_hit, shot_accuracy_pct, kills, deaths, headshots, headshot_pct,
                     primary_weapon, secondary_weapon, is_clutch,
                     bursts, avg_vertical_drift_deg, avg_abs_vertical_drift_deg, avg_spread_deg,
                     median_first_pitch_deg, tap_ratio, ray_coverage_pct)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s, %s, %s)
                """,
                (match_id, round_number, row["username"], row["operator"], row["side"],
                 row["shots_fired"], row["shots_hit"], row["shot_accuracy_pct"],
                 row["kills"], row["deaths"], row["headshots"], row["headshot_pct"],
                 row["primary_weapon"], row["secondary_weapon"], row["is_clutch"],
                 agg.get("bursts"), agg.get("avg_vertical_drift_deg"),
                 agg.get("avg_abs_vertical_drift_deg"), agg.get("avg_spread_deg"),
                 agg.get("median_first_pitch_deg"), agg.get("tap_ratio"),
                 agg.get("ray_coverage_pct")),
            )
            inserted += 1
        for eng in derive_local_engagements(round_data):
            cur.execute(
                """
                INSERT INTO replay_engagements
                    (match_id, round_number, player_a, player_b, first_shooter, winner,
                     outcome, headshot, is_trade, time_in_seconds, kill_sequence,
                     kill_cause, kill_cause_confirmed)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (match_id, round_number, eng["player_a"], eng["player_b"],
                 eng["first_shooter"], eng["winner"], eng["outcome"], eng["headshot"],
                 eng["is_trade"], eng["time_in_seconds"], eng["kill_sequence"],
                 eng["kill_cause"], eng["kill_cause_confirmed"]),
            )
        for b in burst_rows:
            cur.execute(
                """
                INSERT INTO replay_shot_bursts
                    (match_id, round_number, username, side, operator, weapon, started_at_secs,
                     shots, duration_secs, first_pitch_deg, vertical_drift_deg,
                     horizontal_drift_deg, peak_vertical_deg, spread_deg, kills_in_burst, path)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (match_id, round_number, b["username"], b["side"], b["operator"], b["weapon"],
                 b["started_at_secs"], b["shots"], b["duration_secs"], b["first_pitch_deg"],
                 b["vertical_drift_deg"], b["horizontal_drift_deg"], b["peak_vertical_deg"],
                 b["spread_deg"], b["kills_in_burst"], psycopg2.extras.Json(b["path"])),
            )
        prev_scores = tuple(t.get("score") for t in (round_data.get("teams") or []))
    return inserted


def _stored_versions(cur) -> Dict[str, Optional[str]]:
    """The {folder_name: stored parser_version} map plan_ingestion() plans against. Success
    rows report the version their match was derived with (via replay_matches); failed rows
    report the version they failed under (failed_parser_version, issue #116) -- so a folder
    that keeps failing under the CURRENT parser is skipped instead of re-parsed-and-re-failed
    on every launch, while a parser upgrade mismatches the stamp and retries it. Unstamped
    failures (empty folders, recording-died cases, pre-#116 rows) surface as None: always
    re-planned."""
    cur.execute(
        """
        SELECT ir.folder_name, COALESCE(rm.parser_version, ir.failed_parser_version)
        FROM ingested_replays ir
        LEFT JOIN replay_matches rm ON rm.match_id = ir.match_id
        """
    )
    return {row[0]: row[1] for row in cur.fetchall()}


def _record_failure(conn, cur, folder_name: str, stamp_version: bool) -> None:
    """Rolls back and records folder_name as status='failed'. stamp_version=True stamps
    failed_parser_version with the current r6-rec-parser version, so planning skips the
    folder until a parser upgrade gives a reason to retry (issue #116); False (empty
    folders, whose .rec files may simply not exist YET) leaves it NULL, keeping the folder
    retried on every launch.

    Never raises (issue #117): if the original ingest failure was connection-level, every
    DB call here raises again on the same dead connection -- swallowed, because escaping
    would abort every folder still queued in this sync run. Safe to swallow: with no
    'failed' row written, the folder is simply re-planned next launch."""
    try:
        conn.rollback()
        failed_version = rec_parser_client.current_parser_version() if stamp_version else None
        cur.execute(
            """
            INSERT INTO ingested_replays (folder_name, status, failed_parser_version)
            VALUES (%s, 'failed', %s)
            ON CONFLICT (folder_name) DO UPDATE
                SET status = EXCLUDED.status, match_id = NULL,
                    failed_parser_version = EXCLUDED.failed_parser_version,
                    processed_at = now()
            """,
            (folder_name, failed_version),
        )
        conn.commit()
    except Exception:
        logger.exception(
            "_record_failure could not record failure for folder=%s -- connection likely "
            "dead; folder will be re-planned next launch", folder_name,
        )


def _ingest_one_folder(conn, folder: Path) -> int:
    """
    Parses one match folder locally with r6-rec-parser, derives, and persists it. Issue #66:
    replaces the previous r6data-upload-based implementation entirely (full replacement, not
    hybrid -- see the design spec). The entire body after the empty-folder check is wrapped
    in one try/except -- not just the parse call -- so a malformed match dict or a DB error
    partway through inserting rows also gets caught, rolled back, and recorded as 'failed'
    (version-stamped, so it's retried on a parser upgrade rather than every launch -- see
    _record_failure), rather than propagating out and silently aborting every other folder
    still queued in this run.
    Returns the number of replay_operator_round_stats rows inserted (0 on the empty-folder
    and exception paths), so callers can report cumulative "rounds ingested" progress.
    """
    cur = conn.cursor()
    round_files = sorted(folder.glob("*.rec"))
    if not round_files:
        _record_failure(conn, cur, folder.name, stamp_version=False)
        return 0

    inserted = 0
    match_id = None
    try:
        match_json = rec_parser_client.parse_match_local(folder)

        match_id = match_json["matchID"]
        rounds = match_json["rounds"]
        first_round = rounds[0] if rounds else {}
        raw_map = first_round.get("map", {})
        map_id, map_name = resolve_replay_map(
            raw_map.get("name"), raw_map.get("id"), load_map_lookup(cur)
        )
        cur.execute(
            """
            INSERT INTO replay_matches
                (match_id, played_at, map, map_id, mode, match_type, rounds_count, raw_response,
                 parser_version, blue_score, orange_score, source)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'rec-parser')
            ON CONFLICT (match_id) DO UPDATE SET
                map = EXCLUDED.map, map_id = EXCLUDED.map_id, mode = EXCLUDED.mode,
                match_type = EXCLUDED.match_type,
                rounds_count = EXCLUDED.rounds_count, raw_response = EXCLUDED.raw_response,
                parser_version = EXCLUDED.parser_version,
                -- COALESCE, not a plain overwrite: a derived score always wins, but when this
                -- parse can't produce one (_final_score returns NULLs) an existing score must
                -- survive rather than being clobbered to NULL. Preserves the protective intent
                -- of the pre-#177 code, which omitted these columns entirely because the local
                -- parser was believed to be scoreless.
                blue_score = COALESCE(EXCLUDED.blue_score, replay_matches.blue_score),
                orange_score = COALESCE(EXCLUDED.orange_score, replay_matches.orange_score),
                source = EXCLUDED.source
            """,
            (match_id, first_round.get("timestamp") or None,
             map_name, map_id, first_round.get("gamemode", {}).get("name"),
             first_round.get("matchType", {}).get("name"),
             len(rounds), psycopg2.extras.Json(match_json), match_json.get("parserVersion"),
             *_final_score(match_json)),
        )

        cur.execute("DELETE FROM replay_operator_round_stats WHERE match_id = %s", (match_id,))
        cur.execute("DELETE FROM replay_engagements WHERE match_id = %s", (match_id,))
        cur.execute("DELETE FROM replay_shot_bursts WHERE match_id = %s", (match_id,))
        inserted = _insert_derived_rows_local(cur, match_id, match_json)

        cur.execute(
            """
            INSERT INTO ingested_replays (folder_name, status, match_id)
            VALUES (%s, 'success', %s)
            ON CONFLICT (folder_name) DO UPDATE
                SET status = EXCLUDED.status, match_id = EXCLUDED.match_id,
                    failed_parser_version = NULL, processed_at = now()
            """,
            (folder.name, match_id),
        )
        conn.commit()
        return inserted
    except Exception:
        logger.exception("_ingest_one_folder failed for folder=%s match_id=%s",
                          folder.name, match_id)
        _record_failure(conn, cur, folder.name, stamp_version=True)
        return 0


def sync_replays_with_progress(replay_dir_str: Optional[str], progress_cb) -> None:
    """
    Same behavior as sync_replays() but reports cumulative progress through progress_cb,
    which receives {"matches_done", "matches_total", "rounds_ingested"} once after planning
    and once per ingested folder. matches_total counts every folder needing (re-)ingestion --
    there is no more backlog-skip concept now that ingestion has no quota cost (issue #66).
    Once the ingestion loop finishes, progress_cb also receives one {"phase": "enriching"}
    report before rank_enrichment.enrich_ranks() runs (issue #187) -- so a consumer polling
    matches_done/matches_total sees a signal that a different, potentially slow phase has
    started instead of the progress bar looking hung at 100%.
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
            stored_versions = _stored_versions(cur)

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

        try:
            progress_cb({"phase": "enriching"})
        except Exception as e:
            logger.warning("sync_replays_with_progress: progress_cb raised (%s) reporting "
                           "enrichment phase, continuing", e)

        try:
            rank_enrichment.enrich_ranks()
        except Exception:
            logger.exception(
                "sync_replays_with_progress: rank enrichment failed -- ingested matches "
                "already committed and are unaffected"
            )
    except Exception:
        logger.exception("sync_replays_with_progress failed for replay_dir=%s", replay_dir_str)


def rederive_stored_matches(match_ids: Optional[List[str]] = None) -> dict:
    """
    Issue #58 backfill -- one-time in intent, safely re-runnable in practice: for every
    replay_matches row with a stored raw_response (optionally restricted to match_ids),
    deletes that match's replay_operator_round_stats, replay_engagements, and replay_shot_bursts
    rows, re-derives all from the stored JSON with the CURRENT derivation functions, and stamps
    parser_version. One transaction per match: a failing match rolls back atomically, is
    logged, and never blocks the rest. Matches with NULL raw_response (pre-v3.18 ingestions)
    cannot be re-derived locally and are only counted.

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
            "SELECT match_id FROM replay_matches WHERE raw_response IS NOT NULL"
            + id_filter + " ORDER BY match_id",
            params,
        )
        todo = [r[0] for r in cur.fetchall()]

        for match_id in todo:
            try:
                cur.execute(
                    "SELECT raw_response FROM replay_matches WHERE match_id = %s", (match_id,)
                )
                raw_response = cur.fetchone()[0]
                cur.execute(
                    "DELETE FROM replay_operator_round_stats WHERE match_id = %s", (match_id,)
                )
                cur.execute("DELETE FROM replay_engagements WHERE match_id = %s", (match_id,))
                cur.execute("DELETE FROM replay_shot_bursts WHERE match_id = %s", (match_id,))
                _insert_derived_rows_local(cur, match_id, raw_response)
                parser_version = raw_response.get("parserVersion")
                # blue_score/orange_score are re-read here too (issue #177): they are derived
                # from the same stored raw_response, so a re-derivation that refreshed the
                # round stats but left a stale (or NULL) scoreboard would be half a backfill.
                blue_score, orange_score = _final_score(raw_response)
                cur.execute(
                    "UPDATE replay_matches SET parser_version = %s, blue_score = %s, "
                    "orange_score = %s WHERE match_id = %s",
                    (parser_version, blue_score, orange_score, match_id),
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


def backfill_match_type(match_ids: Optional[List[str]] = None) -> dict:
    """
    One-time (safely re-runnable) backfill for matches ingested before match_type existed as a
    column: for every replay_matches row with match_type IS NULL and a stored raw_response
    (optionally restricted to match_ids), extracts the first round's matchType.name
    (r6-rec-parser's matchmaking-playlist field -- Ranked/QuickMatch/Standard/Unranked/
    CustomGameLocal/CustomGameOnline, distinct from `mode`, which is the objective type) and
    stores it. Matches with no stored raw_response (pre-v3.18 ingestions) cannot be backfilled
    locally and are only counted.

    Returns {"updated": int, "skipped_no_raw": int}. Never raises past a connection failure.
    """
    summary = {"updated": 0, "skipped_no_raw": 0}
    conn = get_conn()
    try:
        cur = conn.cursor()
        id_filter = " AND match_id = ANY(%s)" if match_ids is not None else ""
        params = (match_ids,) if match_ids is not None else ()

        cur.execute(
            "SELECT count(*) FROM replay_matches WHERE match_type IS NULL "
            "AND raw_response IS NULL" + id_filter,
            params,
        )
        summary["skipped_no_raw"] = cur.fetchone()[0]

        cur.execute(
            "SELECT match_id, raw_response FROM replay_matches "
            "WHERE match_type IS NULL AND raw_response IS NOT NULL" + id_filter
            + " ORDER BY match_id",
            params,
        )
        todo = cur.fetchall()

        for match_id, raw_response in todo:
            rounds = raw_response.get("rounds") or []
            first_round = rounds[0] if rounds else {}
            match_type = first_round.get("matchType", {}).get("name")
            cur.execute(
                "UPDATE replay_matches SET match_type = %s WHERE match_id = %s",
                (match_type, match_id),
            )
            summary["updated"] += 1
        conn.commit()
        return summary
    finally:
        conn.close()


def backfill_replay_map(match_ids: Optional[List[str]] = None) -> dict:
    """
    One-time (safely re-runnable) backfill for issue #169: re-resolves replay_matches.map for
    every row, replacing r6-rec-parser's raw output -- an internal code ("BorderY10") or a
    "Map(<numeric id>)" placeholder -- with the real map name, and populating map_id.

    Unlike backfill_match_type() this cannot use an `IS NULL` predicate to find its work: the
    bad values are present and wrong, not absent. Every row is re-resolved and only written when
    the result actually differs, so a second run reports updated=0. It also does not require a
    stored raw_response -- a placeholder string embeds its own numeric id, so rows predating
    raw_response are still recoverable; raw_response's id is merely preferred when present.

    Returns {"updated": int, "unchanged": int, "unresolved": int}, where unresolved counts rows
    left NULL because no name could be determined. Never raises past a connection failure.
    """
    summary = {"updated": 0, "unchanged": 0, "unresolved": 0}
    conn = get_conn()
    try:
        cur = conn.cursor()
        map_by_safe = load_map_lookup(cur)
        id_filter = " WHERE match_id = ANY(%s)" if match_ids is not None else ""
        params = (match_ids,) if match_ids is not None else ()

        cur.execute(
            "SELECT match_id, map, map_id, raw_response->'rounds'->0->'map'->>'id' "
            "FROM replay_matches" + id_filter + " ORDER BY match_id",
            params,
        )

        for match_id, stored_map, stored_map_id, raw_map_id in cur.fetchall():
            resolved_id, resolved_name = resolve_replay_map(
                stored_map, int(raw_map_id) if raw_map_id else None, map_by_safe
            )
            if resolved_name is None:
                summary["unresolved"] += 1
                logger.warning(
                    "backfill_replay_map: could not name map %r for match %s", stored_map, match_id
                )
            if (resolved_name, resolved_id) == (stored_map, stored_map_id):
                summary["unchanged"] += 1
                continue
            cur.execute(
                "UPDATE replay_matches SET map = %s, map_id = %s WHERE match_id = %s",
                (resolved_name, resolved_id, match_id),
            )
            summary["updated"] += 1
        conn.commit()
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
        stored_versions = _stored_versions(cur)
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


def _accuracy_trend(values: List[float],
                    stable_threshold: float = TREND_STABLE_THRESHOLD_PCT) -> Optional[str]:
    """
    values must be in chronological order. Compares the average of the first half of rounds to
    the second half; a difference smaller than stable_threshold is reported as "stable" rather
    than a false-positive trend on a noisy small sample. Returns None if there aren't enough
    rounds (MIN_TREND_ROUNDS_PER_SIDE) to say anything about direction at all.
    """
    if len(values) < MIN_TREND_ROUNDS_PER_SIDE:
        return None
    midpoint = len(values) // 2
    first_half_avg = sum(values[:midpoint]) / midpoint
    second_half_avg = sum(values[midpoint:]) / (len(values) - midpoint)
    diff = second_half_avg - first_half_avg
    if abs(diff) < stable_threshold:
        return "stable"
    return "improving" if diff > 0 else "declining"


def _recoil_spray(cur, username: str) -> Optional[dict]:
    """Per-weapon burst paths for the spray overlay: the top SPRAY_MAX_WEAPONS weapons by
    qualifying burst count, each with its most recent SPRAY_MAX_PATHS paths in chronological
    order. None when no weapon has SPRAY_MIN_BURSTS qualifying bursts."""
    cur.execute(
        """
        SELECT rsb.weapon, rsb.vertical_drift_deg, rsb.spread_deg, rsb.kills_in_burst, rsb.path
        FROM replay_shot_bursts rsb
        JOIN replay_matches rm ON rm.match_id = rsb.match_id
        WHERE LOWER(rsb.username) = LOWER(%s) AND rsb.shots >= %s
          AND rsb.path IS NOT NULL AND rsb.vertical_drift_deg IS NOT NULL
          AND rsb.spread_deg IS NOT NULL AND rsb.weapon IS NOT NULL
        """ + _exclude_custom_sql("rm.match_type") + """
        ORDER BY rm.played_at NULLS LAST, rsb.match_id, rsb.round_number,
                 rsb.started_at_secs DESC
        """,
        (username, SPRAY_MIN_SHOTS),
    )
    by_weapon: Dict[str, List[tuple]] = {}
    for weapon, drift, spread, kills, path in cur.fetchall():
        by_weapon.setdefault(weapon, []).append((float(drift), float(spread), int(kills), path))

    ranked = sorted(by_weapon.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    weapons = []
    for weapon, bursts in ranked[:SPRAY_MAX_WEAPONS]:
        if len(bursts) < SPRAY_MIN_BURSTS:
            continue
        shown = bursts[-SPRAY_MAX_PATHS:]
        kills = [1 if b[2] > 0 else 0 for b in shown]
        weapons.append({
            "weapon": weapon,
            "bursts": len(bursts),
            "shown": len(shown),
            "avg_abs_vertical_drift_deg": round(sum(abs(b[0]) for b in shown) / len(shown), 2),
            "avg_spread_deg": round(sum(b[1] for b in shown) / len(shown), 2),
            "kill_bursts": sum(kills),
            "paths": [b[3] for b in shown],
            "kills": kills,
        })
    if not weapons:
        return None
    return {"min_shots": SPRAY_MIN_SHOTS, "weapons": weapons}


def _recoil_control_signal(cur, username: str) -> Optional[dict]:
    """The recoil_control block of get_coaching_signals(). Reads the per-round aggregates
    derive_local_bursts() stored; None below MIN_COACHING_ROUNDS rounds with burst data.
    Trend and the recent_vs_baseline delta run on avg_abs_vertical_drift_deg, the per-round mean
    of each burst's drift magnitude, so improving means the aim ends a burst closer to where it
    started, whichever direction it wandered. The signed mean cannot serve: a round with a +3 and
    a -3 burst stores 0 there and would read as flawless.
    Failures here must not null out every other signal, so they are caught locally rather than
    left to get_coaching_signals()'s outer handler."""
    try:
        cur.execute(
            """
            SELECT ror.match_id, ror.side, ror.bursts, ror.avg_vertical_drift_deg,
                   ror.avg_spread_deg, ror.median_first_pitch_deg, ror.tap_ratio,
                   ror.ray_coverage_pct, ror.avg_abs_vertical_drift_deg
            FROM replay_operator_round_stats ror
            JOIN replay_matches rm ON rm.match_id = ror.match_id
            WHERE LOWER(ror.username) = LOWER(%s) AND ror.bursts IS NOT NULL
            """ + _exclude_custom_sql("rm.match_type") + """
            ORDER BY rm.played_at NULLS LAST, ror.match_id, ror.round_number
            """,
            (username,),
        )
        rows = cur.fetchall()
        if len(rows) < MIN_COACHING_ROUNDS:
            return None

        def f(x):
            return None if x is None else float(x)

        by_side: Dict[str, List[tuple]] = {}
        match_order: List[str] = []
        for match_id, side, bursts, drift, spread, pitch, tap, coverage, abs_drift in rows:
            if match_id not in match_order:
                match_order.append(match_id)
            if side:
                by_side.setdefault(side, []).append(
                    (match_id, bursts, f(drift), f(spread), f(pitch), f(tap), f(abs_drift)))

        def avg(values):
            values = [v for v in values if v is not None]
            return round(sum(values) / len(values), 2) if values else None

        side_blocks = {}
        for side, entries in by_side.items():
            magnitudes = [e[6] for e in entries if e[6] is not None]
            median_pitch = _median([e[4] for e in entries if e[4] is not None])
            side_blocks[side] = {
                "avg_vertical_drift_deg": avg(e[2] for e in entries),
                "avg_abs_vertical_drift_deg": avg(magnitudes),
                "avg_spread_deg": avg(e[3] for e in entries),
                "median_first_pitch_deg": None if median_pitch is None else round(median_pitch, 2),
                "tap_ratio": avg(e[5] for e in entries),
                "rounds": len(entries),
                "trend": _accuracy_trend([-m for m in magnitudes],
                                         stable_threshold=RECOIL_TREND_STABLE_DEG),
            }

        recent_ids = set(match_order[-RECOIL_RECENT_MATCHES:])
        earlier_ids = set(match_order) - recent_ids
        recent = [f(r[8]) for r in rows if r[0] in recent_ids and r[8] is not None]
        earlier = [f(r[8]) for r in rows if r[0] in earlier_ids and r[8] is not None]
        recent_vs_baseline = None
        if recent and earlier:
            recent_vs_baseline = {
                "vertical_drift_delta_deg": round(
                    sum(recent) / len(recent) - sum(earlier) / len(earlier), 2),
                "matches_recent": len(recent_ids),
            }

        try:
            spray = _recoil_spray(cur, username)
        except Exception:
            logger.exception("recoil spray failed for username=%s", username)
            spray = None

        return {
            "rounds": len(rows),
            "bursts": sum(r[2] for r in rows),
            "ray_coverage_pct": avg(f(r[7]) for r in rows),
            "by_side": side_blocks,
            "recent_vs_baseline": recent_vs_baseline,
            "spray": spray,
        }
    except Exception:
        logger.exception("recoil_control failed for username=%s", username)
        return None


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


# Custom and local lobbies are practice, not results. In the current set they are 14 of 39
# ingested matches but 10 of the 13 aborted single-round recordings, and a player asking how
# they did "last match" does not mean a custom game. Excluded from every player-facing read.
#
# SIEGE_COACH_INCLUDE_CUSTOM_GAMES=1 brings them back everywhere, for development. Fetching a
# specific match by id is never filtered -- if you have the id, you asked for that match.
CUSTOM_MATCH_TYPE_PREFIX = "CustomGame"


def include_custom_games() -> bool:
    return os.getenv("SIEGE_COACH_INCLUDE_CUSTOM_GAMES", "").strip().lower() in ("1", "true", "yes")


def _exclude_custom_sql(column: str = "match_type") -> str:
    """SQL to AND onto a WHERE clause, or empty when custom games are included. NULL
    match_type is kept: unbackfilled rows are real matches, not custom ones."""
    if include_custom_games():
        return ""
    return (f" AND ({column} IS NULL OR {column} NOT LIKE"
            f" '{CUSTOM_MATCH_TYPE_PREFIX}%%')")


def _per_map_results(cur, username: str) -> Dict[str, dict]:
    """Win/loss per map for this player. A match's result lives in the last round of its stored
    raw_response, the same source get_match_history() uses; matches it cannot resolve are left
    out of both numerator and denominator rather than counted as losses."""
    cur.execute(
        "SELECT rm.map, rm.match_id, rm.raw_response->'rounds'->-1"
        " FROM replay_matches rm"
        " JOIN replay_operator_round_stats ror ON ror.match_id = rm.match_id"
        " WHERE LOWER(ror.username) = LOWER(%s) AND rm.map IS NOT NULL"
        " AND rm.raw_response IS NOT NULL" + _exclude_custom_sql("rm.match_type") +
        " GROUP BY rm.map, rm.match_id, rm.raw_response",
        (username,),
    )
    results: Dict[str, dict] = {}
    for map_name, _match_id, last_round in cur.fetchall():
        won = _player_won({"rounds": [last_round]}, username) if last_round else None
        if won is None:
            continue
        entry = results.setdefault(map_name, {"played": 0, "won": 0})
        entry["played"] += 1
        entry["won"] += int(won)
    for entry in results.values():
        entry["win_rate"] = round(100.0 * entry["won"] / entry["played"], 2)
    return results


def _player_baselines(cur, username: str):
    """The player's own overall win rate and shot accuracy -- what each map is shrunk toward."""
    cur.execute(
        "SELECT AVG(ror.shot_accuracy_pct)::float8"
        " FROM replay_operator_round_stats ror"
        " JOIN replay_matches rm ON rm.match_id = ror.match_id"
        " WHERE LOWER(ror.username) = LOWER(%s) AND ror.shot_accuracy_pct IS NOT NULL"
        + _exclude_custom_sql("rm.match_type"),
        (username,),
    )
    row = cur.fetchone()
    baseline_accuracy = float(row[0]) if row and row[0] is not None else 0.0

    per_map = _per_map_results(cur, username)
    played = sum(e["played"] for e in per_map.values())
    won = sum(e["won"] for e in per_map.values())
    baseline_win_rate = (100.0 * won / played) if played else 50.0
    return baseline_win_rate, baseline_accuracy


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
                     least MIN_ROUNDS_PER_MAP rounds -- kept for narration/backward compat,
                     always equal to map_accuracy[0] when non-empty,
     "map_accuracy": [{"map", "accuracy", "rounds", "win_rate", "matches", "score"}, ...],
                      every map with at least MIN_ROUNDS_PER_MAP rounds, WEAKEST FIRST by
                      "score" -- domain/map_weakness.py's blend of win rate and accuracy, each
                      shrunk toward the player's own baseline by how much data backs it.
                      Ordering was accuracy alone until issue #282; win_rate is None for a map
                      whose results could not be resolved. [] when no map qualifies.
     "clear_weakest_map": bool -- whether the bottom map sits far enough below the runner-up to
                      be called the worst outright, rather than one of several close together,
     "positioning_approach": {"holding": {"win_rate": float, "engagements": int},
                               "swinging": {"win_rate": float, "engagements": int}}
                              | None if either bucket has fewer than
                              MIN_ENGAGEMENTS_FOR_POSITIONING engagements, or no
                              rec-parser-sourced engagement data exists yet (issue #68),
     "recoil_control": {"rounds": int, "bursts": int, "ray_coverage_pct": float,
                         "by_side": {side: {"avg_vertical_drift_deg": float,
                                             "avg_abs_vertical_drift_deg": float,
                                             "avg_spread_deg": float,
                                             "median_first_pitch_deg": float,
                                             "tap_ratio": float, "rounds": int,
                                             "trend": "improving"|"declining"|"stable"|None},
                                     ...},
                         "recent_vs_baseline": {"vertical_drift_delta_deg": float,
                                                 "matches_recent": int} | None,
                         "spray": {"min_shots": 3,
                                   "weapons": [{"weapon": str, "bursts": int, "shown": int,
                                                "avg_abs_vertical_drift_deg": float,
                                                "avg_spread_deg": float, "kill_bursts": int,
                                                "paths": [[[dyaw, dpitch], ...], ...],
                                                "kills": [0|1, ...]}, ...]} | None}
                        | None when fewer than MIN_COACHING_ROUNDS rounds carry burst data.
                        rounds counts every row with burst data; by_side counts only rows whose
                        side is known, so the two need not reconcile. avg_vertical_drift_deg is
                        signed (which way the muzzle tends to go); avg_abs_vertical_drift_deg is
                        the size of the drift, and trend and vertical_drift_delta_deg run on it:
                        improving means the aim ends a burst closer to where it started, whichever
                        direction it wandered, and a negative delta means less drift recently.
                        spray carries the top three weapons by qualifying burst count (3+
                        bullets, at least 5 bursts), each with its most recent 40 paths in
                        chronological order; None when no weapon qualifies.}
    """
    try:
        conn = get_conn()
        try:
            cur = conn.cursor()
            cur.execute(
                "SELECT COUNT(*) FROM replay_operator_round_stats ror"
                " JOIN replay_matches rm ON rm.match_id = ror.match_id"
                " WHERE LOWER(ror.username) = LOWER(%s)" + _exclude_custom_sql("rm.match_type"),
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
                """ + _exclude_custom_sql("rm.match_type") + """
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
                SELECT re.player_a, re.player_b, re.first_shooter, re.winner
                FROM replay_engagements re
                JOIN replay_matches rm ON rm.match_id = re.match_id
                WHERE (LOWER(re.player_a) = LOWER(%s) OR LOWER(re.player_b) = LOWER(%s))
                """ + _exclude_custom_sql("rm.match_type") + """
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
                """ + _exclude_custom_sql("rm.match_type") + """
                GROUP BY rm.map
                HAVING COUNT(*) >= %s
                ORDER BY AVG(ror.shot_accuracy_pct) ASC
                """,
                (username, MIN_ROUNDS_PER_MAP),
            )
            # Issue #206: every qualifying map, not just the single worst one -- "Chalet, 10%
            # accuracy" is unactionable without knowing how much weaker that is than the
            # player's other maps.
            map_rows = [
                {"map": row[0], "accuracy": round(float(row[1]), 2), "rounds": row[2]}
                for row in cur.fetchall()
            ]
            # Accuracy alone is not what a player means by their worst map, and it misleads:
            # the lowest-accuracy map here is one the player wins two thirds of. Win rate joins
            # it, shrunk toward the player's own baseline so a single-match map cannot top or
            # bottom the list on one result.
            per_map_results = _per_map_results(cur, username)
            baseline_win_rate, baseline_accuracy = _player_baselines(cur, username)
            for entry in map_rows:
                result = per_map_results.get(entry["map"])
                entry["matches"] = result["played"] if result else 0
                entry["win_rate"] = result["win_rate"] if result else None
            map_accuracy = map_weakness.rank_maps(
                map_rows, baseline_win_rate, baseline_accuracy)
            weakest_map = map_accuracy[0] if map_accuracy else None
            clear_weakest = map_weakness.has_clear_weakest(map_accuracy)

            cur.execute(
                """
                SELECT re.match_id, re.round_number, re.winner, re.time_in_seconds
                FROM replay_engagements re
                JOIN replay_matches rm ON rm.match_id = re.match_id
                WHERE (LOWER(re.player_a) = LOWER(%s) OR LOWER(re.player_b) = LOWER(%s))
                    AND rm.source = 'rec-parser'
                    AND rm.raw_response IS NOT NULL
                    """ + _exclude_custom_sql("rm.match_type") + """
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
                        kill_time, kill_time + ENGAGEMENT_WINDOW_SECS,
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

            recoil_control = _recoil_control_signal(cur, username)

            return {
                "total_rounds": total_rounds,
                "shot_accuracy": shot_accuracy,
                "first_shooter_win_rate": first_shooter_win_rate,
                "weakest_map": weakest_map,
                "map_accuracy": map_accuracy,
                "clear_weakest_map": clear_weakest,
                "positioning_approach": positioning_approach,
                "recoil_control": recoil_control,
            }
        finally:
            conn.close()
    except Exception:
        logger.exception("get_coaching_signals failed for username=%s", username)
        return None


# classify_intent()'s "mode" values (router.py) are canonical playlist names -- ranked,
# quick-match, standard, event, arcade, dual-front. These filter against replay_matches.
# match_type (r6-rec-parser's matchType.name, the matchmaking playlist -- see
# recparser/ids.py's MATCH_TYPES: QuickMatch, Ranked, CustomGameLocal, CustomGameOnline,
# Standard, Unranked), NOT `mode` (that column is gamemode.name, the objective type -- Bomb,
# SecureArea, Hostage -- and never encodes a playlist; a prior version of this filter matched
# against `mode` and could never find a "ranked" match no matter how many were ingested).
# event/arcade/dual-front have no known match_type mapping yet -- local replays haven't
# surfaced one -- so those filters are no-ops until real data proves out an id for them.
MODE_PATTERNS = {
    "ranked": "%ranked%",
    "quick-match": "%quick%",
    "standard": "%standard%",
    "event": "%event%",
    "arcade": "%arcade%",
    "dual-front": "%dual%",
}


def _resolve_map_filter(cur, map_name: Optional[str]) -> Optional[str]:
    """The value to ILIKE replay_match_player_summary.map/replay_matches.map against for a
    named map, or None if map_name is falsy (no filter requested).

    Resolves map_name through the same maps.safename fold resolve_replay_map() uses at
    ingestion time, so any casing/spacing variant of a real map name ("border", "Border")
    matches the canonical value actually stored in the map column. An unrecognized map_name
    (typo, or a map the `maps` catalog doesn't list) still returns the raw text rather than
    None -- issue #204: once a map is named, the filter must always be applied, even if that
    means a graceful zero-match miss. Silently dropping an unrecognized map name is exactly the
    bug this fixes (falling through to the most recent match on a DIFFERENT map with no sign
    the requested map was ignored).
    """
    if not map_name:
        return None
    resolved = load_map_lookup(cur).get(_map_lookup_key(map_name))
    return resolved[1] if resolved else map_name


def get_match_history(username: str, n: Optional[int], mode: Optional[str],
                       map: Optional[str] = None,
                       date_range: Optional[Tuple[object, object]] = None) -> List[dict]:
    """
    Returns one row per ingested match involving `username` (case-insensitive), most recent
    first: {"match_id", "played_at", "map", "mode", "blue_score", "orange_score",
    "rounds_played", "kills", "deaths", "shots_fired", "shots_hit", "shot_accuracy_pct",
    "rounds_with_shot_data", "won"} -- accuracy covers only rounds_with_shot_data rounds while
    kills covers all of rounds_played, so the two disagree whenever they differ.
    `won` is the asked player's own result (bool, or None when the stored
    raw_response can't resolve it; issue #140).
    `n` limits to the most recent N matches when a positive int, otherwise returns all ingested
    matches for this player. `mode` filters via MODE_PATTERNS against match_type when it's a
    recognized key; an unrecognized or None mode applies no filter at all. `map` filters against
    the map column via _resolve_map_filter(); unlike mode, a named map ALWAYS filters (issue
    #204). `date_range` is an optional (start, end) tuple filtering played_at to
    [start, end) when given -- resolution of a raw date phrase into this tuple happens in
    agents/match_detail.py (domain/date_phrases.py), not here; this function only applies
    whatever range it's given. Never raises: returns [] on no matches or any DB error, matching
    every other live-data function's contract in this codebase.
    """
    try:
        conn = get_conn()
        try:
            cur = conn.cursor()
            query = """
                SELECT match_id, played_at, map, mode, blue_score, orange_score,
                       rounds_played, kills, deaths, shots_fired, shots_hit, shot_accuracy_pct,
                       rounds_with_shot_data
                FROM replay_match_player_summary
                WHERE LOWER(username) = LOWER(%s)
            """
            params = [username]

            pattern = MODE_PATTERNS.get(mode) if mode else None
            if pattern:
                query += " AND match_type ILIKE %s"
                params.append(pattern)

            map_filter = _resolve_map_filter(cur, map)
            if map_filter:
                query += " AND map ILIKE %s"
                params.append(map_filter)

            if date_range:
                query += " AND played_at >= %s AND played_at < %s"
                params.extend([date_range[0], date_range[1]])

            query += _exclude_custom_sql()
            query += " ORDER BY played_at DESC"

            if isinstance(n, int) and n > 0:
                query += " LIMIT %s"
                params.append(n)

            cur.execute(query, params)
            columns = ["match_id", "played_at", "map", "mode", "blue_score", "orange_score",
                       "rounds_played", "kills", "deaths", "shots_fired", "shots_hit",
                       "shot_accuracy_pct", "rounds_with_shot_data"]
            rows = []
            for row in cur.fetchall():
                d = dict(zip(columns, row))
                if d["shot_accuracy_pct"] is not None:
                    d["shot_accuracy_pct"] = float(d["shot_accuracy_pct"])
                rows.append(d)

            # Issue #140: each row carries the player's OWN win/loss, derived at query time
            # from the stored raw_response's last round (the only round _player_won reads),
            # same semantics as get_match_detail. blue/orange scores can't answer this --
            # they're keyed to the recording client's team, not the asked player's. Matches
            # without a stored raw_response (pre-v3.18) stay None: unknown, never guessed.
            if rows:
                cur.execute(
                    "SELECT match_id, raw_response->'rounds'->-1 FROM replay_matches"
                    " WHERE match_id = ANY(%s) AND raw_response IS NOT NULL",
                    ([d["match_id"] for d in rows],),
                )
                last_rounds = dict(cur.fetchall())
                for d in rows:
                    last = last_rounds.get(d["match_id"])
                    d["won"] = _player_won({"rounds": [last]}, username) if last else None
            return rows
        finally:
            conn.close()
    except Exception:
        logger.exception("get_match_history failed for username=%s n=%r mode=%r map=%r "
                          "date_range=%r", username, n, mode, map, date_range)
        return []


# matchFeedback event type name -> the kill_feed "type" we expose. Anything not listed here is
# skipped. Verified against every ingested match's raw_response: Kill (785 events),
# DefuserPlantComplete (22), DefuserDisableComplete (2), Death (4). A gadget kill is not a
# separate event type -- it is a Kill whose cause names a gadget (see _resolve_kill_cause).
KILL_FEED_EVENT_TYPES = {
    "Kill": "kill",
    "DefuserPlantComplete": "plant",
    # a disable is NOT a defuse: the defuser defuses the bomb and the attackers win, so
    # "defuse" on a defender's event names the opposite outcome
    "DefuserDisableComplete": "disable",
    "Death": "death",
}


def _sides_by_username(round_data: dict) -> Dict[str, str]:
    """{username: "Attacker"/"Defender"} for one round, resolved through players[].teamIndex
    into teams[].role. A name whose side does not resolve is absent from the map rather than
    guessed at."""
    teams = round_data.get("teams") or []
    sides = {}
    for player in round_data.get("players") or []:
        index = player.get("teamIndex")
        if isinstance(index, bool) or not isinstance(index, int):
            continue
        if not 0 <= index < len(teams):
            continue
        side = SIDE_BY_TEAM_ROLE.get((teams[index] or {}).get("role"))
        if side:
            sides[player.get("username")] = side
    return sides


def _plant_names_a_defender(event_type: str, actor_side: Optional[str]) -> bool:
    """True for a plant credited to a player who was defending that round -- something Siege
    cannot produce, since attackers plant the defuser and defenders disable it. r6-rec-parser
    mis-credits every plant it emits this way; the check stays after that is fixed, so a
    regression upstream cannot put an impossible line back on the screen. A side that does not
    resolve is not evidence of an impossible event, so it keeps its attribution."""
    return event_type == "plant" and actor_side == "Defender"


def _kill_feed_text(event_type: str, event: dict, attributed: bool = True) -> Optional[str]:
    """One human-readable line for a matchFeedback event, or None when the event is too
    malformed to describe. rec-parser's raw_response carries no pre-composed text field, so
    compose it here. A malformed event is skipped, never raised on -- one bad event must not
    discard the whole match.

    attributed=False composes the line without naming anyone, for an event whose named actor
    could not have performed it. The event is real, so it keeps its place in the feed; only
    the name is dropped, and no substitute actor is invented.
    """
    username = event.get("username")
    if not username:
        return None
    if event_type == "kill":
        target = event.get("target")
        return f"{username} killed {target}" if target else None
    if event_type == "plant":
        return f"{username} planted the bomb" if attributed else "The bomb was planted"
    if event_type == "disable":
        return f"{username} disabled the defuser"
    if event_type == "death":
        return f"{username} died"
    return None


def _resolve_kill_cause(event: dict, killer_loadout: dict) -> Tuple[Optional[str], bool]:
    """What to show for a kill-feed line: (cause_name, confirmed).

    recparser's per-kill `cause` names the weapon, gadget, ability or melee behind the kill, and
    is independent of loadouts -- so a named cause also covers killers whose loadout never
    decoded. Ids absent from recparser.cause_names resolve to None, and fall back to the primary
    weapon: the modal cause, but a guess, which callers must not present as fact.
    """
    name = ((event.get("cause") or {}).get("name") or "").strip()
    if name:
        return name, True
    return killer_loadout.get("primaryWeapon"), False


# rec-parser's timeInSeconds counts DOWN from Siege's round timer, so no usable value can
# exceed it. One ingested match reports 1,733-1,779 on every round, which rendered as a
# 29-minute clock on a 16-minute match -- an impossible reading that makes the whole scoreboard
# look broken. Those are shown as unknown instead.
MAX_ROUND_CLOCK_SECS = 180.0


def _round_clock(raw_time) -> Optional[float]:
    """A kill-feed timestamp, or None when it cannot be a round clock. Zero is kept: on a
    countdown that is the round timer expiring, which is a real thing to have died to."""
    if isinstance(raw_time, bool) or not isinstance(raw_time, (int, float)):
        return None
    value = float(raw_time)
    return value if 0.0 <= value <= MAX_ROUND_CLOCK_SECS else None


def _build_kill_feed(round_data: dict) -> list:
    """One round's kill feed: [{"type", "text", "time_in_seconds", "actor_operator"}, ...],
    plus, for "kill"-type entries only, {"killer", "target", "killer_operator", "kill_cause",
    "kill_cause_confirmed", "target_operator"}. Operators resolve from this round's loadouts[]
    by username; the cause comes from the Kill event itself (see _resolve_kill_cause).
    "actor_operator" is the acting player's operator (the killer for a kill, the planter or the
    player who disabled the defuser for those events, the player who died for a death) on every
    entry, kill included -- a plain duplicate of killer_operator there, kept universal so the
    frontend has one field name to read regardless of event type. Any name with no loadout
    entry (a bot, a round rec-parser didn't capture the player's loadout for, or a match
    ingested before this field existed) resolves these to None rather than raising -- the
    frontend falls back to plain text/glyph in that case.

    A plant credited to a defender that round is rendered unnamed, with no actor_operator --
    see _plant_names_a_defender.

    CLOCK CAVEAT: rec-parser's timeInSeconds is a COUNTDOWN -- it decreases as the round
    progresses -- so sorting descending puts the feed in real chronological order. Entries
    with no usable timestamp sort last (treated as 0.0, the end of the round).
    """
    loadout_by_name = {lo.get("username"): lo for lo in round_data.get("loadouts") or []}
    side_by_name = _sides_by_username(round_data)
    feed = []
    for event in round_data.get("matchFeedback") or []:
        event_type = KILL_FEED_EVENT_TYPES.get((event.get("type") or {}).get("name"))
        if event_type is None:
            continue
        misattributed = _plant_names_a_defender(event_type, side_by_name.get(
            event.get("username")))
        text = _kill_feed_text(event_type, event, attributed=not misattributed)
        if text is None:
            continue
        raw_time = event.get("timeInSeconds")
        actor_loadout = loadout_by_name.get(event.get("username"), {})
        entry = {
            "type": event_type,
            "text": text,
            "time_in_seconds": _round_clock(raw_time),
            # the operator is an attribution too: a defender's icon beside an unnamed plant
            # would put the name straight back on the line
            "actor_operator": (None if misattributed
                                else (actor_loadout.get("operator") or {}).get("name")),
        }
        if event_type == "kill":
            killer = event.get("username")
            target = event.get("target")
            killer_loadout = actor_loadout
            target_loadout = loadout_by_name.get(target, {})
            entry["killer"] = killer
            entry["target"] = target
            entry["killer_operator"] = (killer_loadout.get("operator") or {}).get("name")
            entry["kill_cause"], entry["kill_cause_confirmed"] = _resolve_kill_cause(
                event, killer_loadout)
            entry["target_operator"] = (target_loadout.get("operator") or {}).get("name")
        feed.append(entry)
    feed.sort(key=lambda e: e["time_in_seconds"] or 0.0, reverse=True)
    return feed


def get_match_detail(username: str, match_id: Optional[str] = None,
                     mode: Optional[str] = None, map: Optional[str] = None,
                     date_range: Optional[Tuple[object, object]] = None,
                     offset: int = 0) -> Optional[dict]:
    """
    Rich round-by-round detail for one match: the given match_id, or username's most recent
    ingested match if match_id is None. `mode`/`map`/`date_range` narrow the most-recent lookup
    with get_match_history()'s exact semantics; a named map or date_range always filters
    (issues #204/#45), an unrecognized mode applies no filter. `offset` (default 0) selects the
    match `offset` positions back from the most recent match satisfying the other filters --
    0 is today's existing "most recent" behavior, 1 is the second-most-recent, etc. All four are
    ignored when match_id is given. Returns None if no matching match exists.
    {"match_id", "username", "played_at", "map", "mode", "blue_score", "orange_score",
     "won": bool or None (whether `username`'s own team won -- resolved independently of
            blue/orange, which are keyed to the recording client's team, not the asked
            player; None when it can't be determined, e.g. a tie or missing team data),
     "duration_minutes": float or None (approximate; None for a single-round recording or
            missing round timestamps -- see _match_duration_minutes),
     "times_last_alive": int or None (how many rounds `username` became the sole surviving
            member of their team while an enemy was still alive, regardless of whether they
            then won or died -- a broader count than any round's is_clutch, which also
            requires surviving AND winning; None when raw_response is unavailable, e.g. a
            match ingested before that column existed),
     "rounds": [{"round_number",
                 "attack":  [{"username", "operator", "primary_weapon", "secondary_weapon",
                              "kills", "deaths", "shots_fired", "shots_hit",
                              "shot_accuracy_pct", "headshots", "headshot_pct", "is_clutch",
                              "rank_points_at_match"}, ...],
                 "defense": [ ...same shape... ],
                 "kill_feed": [{"type", "text", "time_in_seconds"}, ...],
                 "engagements": [ ...the replay endpoint's shape for this round... ],
                 "origin": the replay endpoint's own round-start timer, so a consumer can turn
                           an engagement's elapsed kill_t back into the countdown clock the
                           kill feed uses; None when the round has no readable positions,
                 "hit_link": the replay endpoint's own hit-link coverage for this round --
                             {"hits_total", "linked", "pct"} or None before parser 0.4.0 or
                             without a census}, ...]}
    Every captured player is included, not just `username` -- the side split comes from the
    stored `side` column, so rows carry no `side` key of their own. `username` is echoed back
    so consumers can still scope a summary to the asked player. Solo/local recordings capture
    only one player and render with the other side empty.
    kill_feed is parsed from raw_response at answer time (empty for matches ingested before
    that column existed, since raw_response is NULL for those). engagements is built by
    replay_positions from the same raw_response, so the card's list equals the replay
    endpoint's (ADR-0021); it is [] whenever that round has no positions or its positions
    cannot be read, which never costs the round its scoreboard or the match its card.
    Never raises: any DB error or missing match folds into None, matching
    get_coaching_signals()'s existing contract.
    """
    # kept local: replay_ingest and replay_positions read the same raw_response, and neither
    # may import the other at module load.
    from siege_coach_backend.data import replay_positions

    try:
        conn = get_conn()
        try:
            cur = conn.cursor()

            if match_id is None:
                query = """
                    SELECT match_id FROM replay_match_player_summary
                    WHERE LOWER(username) = LOWER(%s)
                """
                params = [username]
                pattern = MODE_PATTERNS.get(mode) if mode else None
                if pattern:
                    query += " AND match_type ILIKE %s"
                    params.append(pattern)
                map_filter = _resolve_map_filter(cur, map)
                if map_filter:
                    query += " AND map ILIKE %s"
                    params.append(map_filter)
                if date_range:
                    query += " AND played_at >= %s AND played_at < %s"
                    params.extend([date_range[0], date_range[1]])
                query += _exclude_custom_sql()
                query += " ORDER BY played_at DESC LIMIT 1"
                if offset:
                    query += " OFFSET %s"
                    params.append(offset)
                cur.execute(query, params)
                row = cur.fetchone()
                if not row:
                    return None
                match_id = row[0]

            cur.execute(
                """
                SELECT match_id, played_at, map, mode, blue_score, orange_score, raw_response,
                       parser_version
                FROM replay_matches WHERE match_id = %s
                """,
                (match_id,),
            )
            match_row = cur.fetchone()
            if not match_row:
                return None
            (m_id, played_at, map_name, mode, blue_score, orange_score, raw_response,
             parser_version) = match_row

            cur.execute(
                """
                SELECT r.round_number, r.username, r.side, r.operator, r.primary_weapon,
                       r.secondary_weapon, r.kills, r.deaths, r.shots_fired, r.shots_hit,
                       r.shot_accuracy_pct, r.headshots, r.headshot_pct, r.is_clutch,
                       rpr.rank_points_at_match
                FROM replay_operator_round_stats r
                LEFT JOIN replay_player_ranks rpr
                    ON rpr.match_id = r.match_id AND LOWER(rpr.username) = LOWER(r.username)
                WHERE r.match_id = %s
                ORDER BY r.round_number, r.side, LOWER(r.username)
                """,
                (match_id,),
            )
            player_columns = ["round_number", "username", "side", "operator", "primary_weapon",
                              "secondary_weapon", "kills", "deaths", "shots_fired", "shots_hit",
                              "shot_accuracy_pct", "headshots", "headshot_pct", "is_clutch",
                              "rank_points_at_match"]
            by_round = {}
            for r in cur.fetchall():
                d = dict(zip(player_columns, r))
                if d["shot_accuracy_pct"] is not None:
                    d["shot_accuracy_pct"] = float(d["shot_accuracy_pct"])
                if d["headshot_pct"] is not None:
                    d["headshot_pct"] = float(d["headshot_pct"])
                round_number = d.pop("round_number")
                # side is popped, not kept: grouping into attack/defense expresses it, and a
                # per-row copy would just be a second source of truth for the same fact.
                side = d.pop("side")
                entry = by_round.setdefault(
                    round_number,
                    {"round_number": round_number, "attack": [], "defense": [],
                     "kill_feed": [], "engagements": [], "origin": None, "hit_link": None},
                )
                entry["attack" if side == "Attacker" else "defense"].append(d)

            # round_number is the enumerate() index into raw_response["rounds"] (see the
            # ingestion loop above), so events join to rounds by plain list index.
            raw_rounds = (raw_response or {}).get("rounds") or []
            round_results = _round_results(raw_response or {}, username)
            for round_number, entry in by_round.items():
                entry["round_won"] = round_results.get(round_number)
                if 0 <= round_number < len(raw_rounds):
                    entry["kill_feed"] = _build_kill_feed(raw_rounds[round_number])
                    # contained per round: a positions block this round cannot be read from must
                    # cost that round its engagements, not the whole match card.
                    try:
                        players_out, dur, org, _ = replay_positions.round_players_for_facts(
                            raw_rounds[round_number])
                        entry["origin"] = round(org, 3) if org is not None else None
                        entry["hit_link"] = replay_positions.hit_link_coverage(
                            raw_rounds[round_number], parser_version)
                        entry["engagements"] = (
                            replay_positions.round_engagements(cur, m_id, round_number,
                                                               players_out, dur, org,
                                                               hit_link=entry["hit_link"])
                            if dur is not None else [])
                    except Exception:
                        logger.exception(
                            "engagements failed for match_id=%s round=%s", m_id, round_number)
                        entry["engagements"] = []

            rounds = [by_round[n] for n in sorted(by_round)]

            times_last_alive = (
                sum(1 for r in raw_rounds if _was_last_alive(r, username))
                if raw_rounds else None
            )

            return {
                "match_id": m_id, "username": username, "played_at": played_at,
                "map": map_name, "mode": mode,
                "blue_score": blue_score, "orange_score": orange_score,
                "won": _player_won(raw_response or {}, username),
                "duration_minutes": _match_duration_minutes(raw_response or {}),
                "times_last_alive": times_last_alive,
                "rounds": rounds,
            }
        finally:
            conn.close()
    except Exception:
        logger.exception("get_match_detail failed for username=%s match_id=%r", username, match_id)
        return None
