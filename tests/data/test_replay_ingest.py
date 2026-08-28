import json
import os
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import psycopg2.extras
import pytest

import siege_coach_backend.data.replay_ingest as replay_ingest
from siege_coach_backend.data import replay_positions

# --- derive_local_round_stats (issue #66: r6-rec-parser ingestion) ---------------------------

def _kill_event(username, target, time_in_seconds, headshot=False):
    return {"type": {"name": "Kill", "id": 0}, "username": username, "target": target,
            "headshot": headshot, "time": "0:00", "timeInSeconds": time_in_seconds}


def _shot(shooter, time_secs, hit=None):
    return {"shooter": shooter, "shooterUnknownReason": None if shooter else "no_kill_anchor",
            "timeSecs": time_secs, "hit": hit}


def _hit(shooter, victim, time_secs, headshot=False, is_kill=False):
    return {"shooter": shooter, "victim": victim, "timeSecs": time_secs,
            "hpBefore": 100.0, "hpAfter": 0.0 if is_kill else 76.0, "maxHp": 100.0,
            "damage": 24.0, "headshot": headshot, "isKill": is_kill,
            "shooterUnknownReason": None}


LOCAL_ROUND_BASIC = {
    "players": [
        {"username": "alice", "teamIndex": 0, "operator": {"name": "Ash", "id": 1}},
        {"username": "bob", "teamIndex": 1, "operator": {"name": "Rook", "id": 2}},
    ],
    "teams": [
        {"name": "YOUR TEAM", "startingScore": 0, "score": 1, "won": True, "role": "Attack"},
        {"name": "ENEMY TEAM", "startingScore": 0, "score": 0, "won": False, "role": "Defense"},
    ],
    "matchFeedback": [_kill_event("alice", "bob", 140.0, headshot=True)],
    "hits": [_hit("alice", "bob", 140.0, headshot=True, is_kill=True)],
    "shots": [_shot("alice", 141.0), _shot("alice", 140.0, hit={"victim": "bob", "damage": 24.0, "isKill": True})],
    "loadouts": [
        {"username": "alice", "operator": {"name": "Ash", "id": 1},
         "primaryWeapon": "R4-C", "secondaryWeapon": "M45 MEUSOC", "gadgets": []},
        {"username": "bob", "operator": {"name": "Rook", "id": 2},
         "primaryWeapon": "MP5", "secondaryWeapon": "P9", "gadgets": []},
    ],
}


def test_derive_local_round_stats_kills_deaths_from_matchfeedback():
    rows = replay_ingest.derive_local_round_stats(LOCAL_ROUND_BASIC)
    by_username = {r["username"]: r for r in rows}
    assert by_username["alice"]["kills"] == 1
    assert by_username["alice"]["deaths"] == 0
    assert by_username["bob"]["kills"] == 0
    assert by_username["bob"]["deaths"] == 1


# --- issue #177: final match score -----------------------------------------------------------

def _scored_round(your_score, enemy_score, your_start=0, enemy_start=0, your_first=True):
    your = {"name": "YOUR TEAM", "startingScore": your_start, "score": your_score,
            "won": False, "role": "Attack"}
    enemy = {"name": "ENEMY TEAM", "startingScore": enemy_start, "score": enemy_score,
             "won": False, "role": "Defense"}
    return {"teams": [your, enemy] if your_first else [enemy, your]}


def test_final_score_reads_the_last_round_not_the_first():
    # teams[].score is the score AFTER that round, so only the last round carries the final.
    match_json = {"rounds": [
        _scored_round(0, 1), _scored_round(1, 1), _scored_round(5, 4, 4, 4),
    ]}
    assert replay_ingest._final_score(match_json) == (5, 4)


def test_final_score_maps_by_team_name_not_array_position():
    # Verified live: the teams array order is NOT stable across matches (Chalet lists YOUR
    # TEAM first, Consulate and Calypso list ENEMY TEAM first). Indexing would silently swap
    # the scoreboard on over half the matches.
    your_first = {"rounds": [_scored_round(5, 3, your_first=True)]}
    enemy_first = {"rounds": [_scored_round(5, 3, your_first=False)]}
    assert replay_ingest._final_score(your_first) == (5, 3)
    assert replay_ingest._final_score(enemy_first) == (5, 3)


def test_final_score_accepts_a_scoreless_partial_recording():
    # 12 of 35 live matches are single-round captures whose scores don't sum to the round
    # count (custom games sitting at 0-0, or a mid-match round). 0-0 is the honest recorded
    # score and must not be rejected as "missing".
    assert replay_ingest._final_score({"rounds": [_scored_round(0, 0)]}) == (0, 0)


def test_final_score_returns_none_when_the_expected_team_names_are_absent():
    # Rather than guess by position when the parser's vocabulary changes.
    match_json = {"rounds": [{"teams": [
        {"name": "TEAM A", "score": 5}, {"name": "TEAM B", "score": 3}]}]}
    assert replay_ingest._final_score(match_json) == (None, None)


def test_final_score_returns_none_for_missing_or_empty_rounds():
    assert replay_ingest._final_score({}) == (None, None)
    assert replay_ingest._final_score({"rounds": []}) == (None, None)
    assert replay_ingest._final_score({"rounds": [{}]}) == (None, None)


# --- win/loss for the FINAL scoreboard tile --------------------------------------------------

def _round_with_teams_and_player(username, team_index, scores):
    return {
        "teams": [{"score": s} for s in scores],
        "players": [{"username": username, "teamIndex": team_index}],
    }


def test_player_won_true_when_on_the_higher_scoring_team():
    match_json = {"rounds": [_round_with_teams_and_player("alice", 0, [5, 3])]}
    assert replay_ingest._player_won(match_json, "alice") is True


def test_player_won_false_when_on_the_lower_scoring_team():
    match_json = {"rounds": [_round_with_teams_and_player("alice", 1, [5, 3])]}
    assert replay_ingest._player_won(match_json, "alice") is False


def test_player_won_reads_the_last_round_not_the_first():
    # Team identity is fixed for the whole match, but only the last round's teams[].score
    # reflects the final result -- same "last round carries the final" fact as _final_score.
    match_json = {"rounds": [
        _round_with_teams_and_player("alice", 0, [1, 0]),
        _round_with_teams_and_player("alice", 0, [5, 4]),
    ]}
    assert replay_ingest._player_won(match_json, "alice") is True


def test_player_won_returns_none_for_a_tie():
    match_json = {"rounds": [_round_with_teams_and_player("alice", 0, [4, 4])]}
    assert replay_ingest._player_won(match_json, "alice") is None


def test_player_won_returns_none_for_untracked_player():
    match_json = {"rounds": [_round_with_teams_and_player("alice", 0, [5, 3])]}
    assert replay_ingest._player_won(match_json, "someone_else") is None


def test_player_won_returns_none_for_missing_or_empty_rounds():
    assert replay_ingest._player_won({}, "alice") is None
    assert replay_ingest._player_won({"rounds": []}, "alice") is None
    assert replay_ingest._player_won({"rounds": [{}]}, "alice") is None


def test_player_won_returns_none_when_team_count_is_not_two():
    match_json = {"rounds": [{
        "teams": [{"score": 5}],
        "players": [{"username": "alice", "teamIndex": 0}],
    }]}
    assert replay_ingest._player_won(match_json, "alice") is None


def test_player_won_returns_none_when_a_score_is_missing():
    match_json = {"rounds": [{
        "teams": [{"score": 5}, {"score": None}],
        "players": [{"username": "alice", "teamIndex": 0}],
    }]}
    assert replay_ingest._player_won(match_json, "alice") is None


# --- match duration for the summary tile ------------------------------------------------------

def _timed_round(timestamp):
    return {"timestamp": timestamp}


def test_match_duration_minutes_adds_average_gap_for_the_last_round():
    match_json = {"rounds": [
        _timed_round("2026-01-01T00:00:00Z"),
        _timed_round("2026-01-01T00:05:00Z"),
        _timed_round("2026-01-01T00:15:00Z"),
    ]}
    # span (first->last) = 15 min; avg gap = 15/2 = 7.5 min; total = 22.5 min.
    assert replay_ingest._match_duration_minutes(match_json) == 22.5


def test_match_duration_minutes_returns_none_for_a_single_round():
    match_json = {"rounds": [_timed_round("2026-01-01T00:00:00Z")]}
    assert replay_ingest._match_duration_minutes(match_json) is None


def test_match_duration_minutes_returns_none_for_missing_or_empty_rounds():
    assert replay_ingest._match_duration_minutes({}) is None
    assert replay_ingest._match_duration_minutes({"rounds": []}) is None


def test_match_duration_minutes_returns_none_for_a_missing_timestamp():
    match_json = {"rounds": [_timed_round("2026-01-01T00:00:00Z"), {}]}
    assert replay_ingest._match_duration_minutes(match_json) is None


def test_match_duration_minutes_returns_none_for_an_unparseable_timestamp():
    match_json = {"rounds": [
        _timed_round("2026-01-01T00:00:00Z"), _timed_round("not-a-date"),
    ]}
    assert replay_ingest._match_duration_minutes(match_json) is None


# --- times_last_alive: a broader "sole survivor" count than is_clutch -------------------------

def test_was_last_alive_true_when_sole_survivor_with_enemy_alive():
    assert replay_ingest._was_last_alive(LOCAL_CLUTCH_ROUND, "alice") is True


def test_was_last_alive_false_when_never_sole_survivor():
    assert replay_ingest._was_last_alive(LOCAL_CLUTCH_ROUND, "ally") is False


def test_was_last_alive_true_even_when_the_player_then_dies():
    # Unlike is_clutch (requires surviving AND the team winning), a lost clutch attempt still
    # counts here -- alice becomes the sole survivor of team 0 with bob (team 1) still alive,
    # then dies too, and the round is lost.
    round_json = {
        **LOCAL_CLUTCH_ROUND,
        "matchFeedback": [
            _kill_event("bob", "ally", 150.0),   # alice becomes sole survivor, bob still alive
            _kill_event("bob", "alice", 100.0),  # alice then dies -- still a clutch attempt
        ],
        "teams": [
            {"name": "YOUR TEAM", "startingScore": 0, "score": 0, "won": False, "role": "Attack"},
            {"name": "ENEMY TEAM", "startingScore": 1, "score": 1, "won": True, "role": "Defense"},
        ],
    }
    assert replay_ingest._was_last_alive(round_json, "alice") is True


def test_was_last_alive_false_when_no_enemy_is_alive_at_that_moment():
    # bob (team 1's only player) dies first; ally then dies, leaving alice the sole survivor
    # of team 0 -- but with no enemy left alive, that's a mop-up, not a clutch situation.
    round_json = {
        **LOCAL_CLUTCH_ROUND,
        "matchFeedback": [
            _kill_event("alice", "bob", 200.0),  # bob (only enemy) dies first
            _kill_event("bob", "ally", 100.0),   # ally dies -- but bob's already dead
        ],
    }
    assert replay_ingest._was_last_alive(round_json, "alice") is False


def test_was_last_alive_returns_false_for_an_untracked_player():
    assert replay_ingest._was_last_alive(LOCAL_CLUTCH_ROUND, "someone_not_in_this_round") is False


def test_was_last_alive_returns_false_for_missing_matchfeedback():
    assert replay_ingest._was_last_alive({"players": LOCAL_CLUTCH_ROUND["players"]}, "alice") is False


def test_was_last_alive_skips_kill_with_victim_not_in_players():
    round_json = {
        **LOCAL_CLUTCH_ROUND,
        "matchFeedback": [
            _kill_event("bob", "ally", 150.0),
            _kill_event("someone_who_left", "ghost_player", 120.0),
        ],
    }
    assert replay_ingest._was_last_alive(round_json, "alice") is True


# --- issue #165: teamkills must not count as kills or won engagements -----------------------

LOCAL_ROUND_TEAMKILL = {
    **LOCAL_ROUND_BASIC,
    "players": [
        {"username": "alice", "teamIndex": 0, "operator": {"name": "Ash", "id": 1}},
        {"username": "carol", "teamIndex": 0, "operator": {"name": "Thermite", "id": 3}},
        {"username": "bob", "teamIndex": 1, "operator": {"name": "Rook", "id": 2}},
    ],
    # alice kills her own teammate carol, then kills the enemy bob
    "matchFeedback": [
        _kill_event("alice", "carol", 150.0),
        _kill_event("alice", "bob", 140.0),
    ],
    "hits": [_hit("alice", "bob", 140.0, is_kill=True)],
    "shots": [_shot("alice", 151.0), _shot("alice", 141.0)],
    "loadouts": [
        {"username": "alice", "operator": {"name": "Ash", "id": 1},
         "primaryWeapon": "R4-C", "secondaryWeapon": "M45 MEUSOC", "gadgets": []},
        {"username": "carol", "operator": {"name": "Thermite", "id": 3},
         "primaryWeapon": "556XI", "secondaryWeapon": "M45 MEUSOC", "gadgets": []},
        {"username": "bob", "operator": {"name": "Rook", "id": 2},
         "primaryWeapon": "MP5", "secondaryWeapon": "P9", "gadgets": []},
    ],
}


def test_derive_local_round_stats_excludes_teamkills_from_kills():
    rows = replay_ingest.derive_local_round_stats(LOCAL_ROUND_TEAMKILL)
    by_username = {r["username"]: r for r in rows}
    # alice landed two Kill events but only one was an enemy
    assert by_username["alice"]["kills"] == 1


def test_derive_local_round_stats_keeps_teamkill_as_a_death():
    # A teamkill death is still a real death -- the victim did die. Only the killer's
    # credit is withdrawn.
    rows = replay_ingest.derive_local_round_stats(LOCAL_ROUND_TEAMKILL)
    by_username = {r["username"]: r for r in rows}
    assert by_username["carol"]["deaths"] == 1
    assert by_username["bob"]["deaths"] == 1


def test_derive_local_round_stats_counts_kill_when_team_is_unknown():
    # A killer or victim absent from players[] has no knowable team. Dropping the kill would
    # lose real data on a guess; keep it and only exclude provable same-team kills.
    round_json = {
        **LOCAL_ROUND_TEAMKILL,
        "matchFeedback": [_kill_event("alice", "ghost", 150.0)],
    }
    rows = replay_ingest.derive_local_round_stats(round_json)
    assert {r["username"]: r for r in rows}["alice"]["kills"] == 1


def test_derive_local_engagements_skips_teamkills():
    # A teamkill is not a gunfight won -- leaving it in inflates first-shooter and
    # positioning win rates, which is the whole point of these rows.
    engs = replay_ingest.derive_local_engagements(LOCAL_ROUND_TEAMKILL)
    assert [(e["player_a"], e["player_b"]) for e in engs] == [("alice", "bob")]


def test_derive_local_engagements_keeps_kill_when_team_is_unknown():
    round_json = {
        **LOCAL_ROUND_TEAMKILL,
        "matchFeedback": [_kill_event("alice", "ghost", 150.0)],
    }
    engs = replay_ingest.derive_local_engagements(round_json)
    assert [(e["player_a"], e["player_b"]) for e in engs] == [("alice", "ghost")]


def test_derive_local_round_stats_shots_and_accuracy():
    rows = replay_ingest.derive_local_round_stats(LOCAL_ROUND_BASIC)
    alice = {r["username"]: r for r in rows}["alice"]
    assert alice["shots_fired"] == 2
    assert alice["shots_hit"] == 1
    assert alice["shot_accuracy_pct"] == 50.0
    assert alice["headshots"] == 1
    assert alice["headshot_pct"] == 100.0


def test_derive_local_round_stats_counts_headshot_kill_with_no_matching_hit():
    # The kill feed flags the headshot; hits[] has no record of that shot landing. Counting
    # headshots out of hits[] loses the kill entirely.
    round_json = {
        **LOCAL_ROUND_BASIC,
        "matchFeedback": [_kill_event("alice", "bob", 140.0, headshot=True)],
        "hits": [_hit("alice", "bob", 155.0)],
        "shots": [_shot("alice", 155.0), _shot("alice", 140.0)],
    }
    rows = replay_ingest.derive_local_round_stats(round_json)
    alice = {r["username"]: r for r in rows}["alice"]
    assert alice["kills"] == 1
    assert alice["headshots"] == 1


def test_derive_local_round_stats_headshots_never_exceed_kills():
    # A teamkill earns no kill credit, so it must earn no headshot credit either, or
    # headshots/kills reads over 100%.
    round_json = {
        **LOCAL_ROUND_TEAMKILL,
        "matchFeedback": [
            _kill_event("alice", "carol", 150.0, headshot=True),
            _kill_event("alice", "bob", 140.0, headshot=True),
        ],
    }
    rows = replay_ingest.derive_local_round_stats(round_json)
    alice = {r["username"]: r for r in rows}["alice"]
    assert alice["kills"] == 1
    assert alice["headshots"] == 1


def test_derive_local_round_stats_telemetry_missing_guard():
    # bob's killer (alice) has real shots/hits, but bob himself never fires -- this is the
    # ordinary "genuinely fired nothing" case, not telemetry-missing. To test the guard we
    # need a player with a KILL (from matchFeedback) but zero shots[] entries attributed to
    # them by name -- the r6-rec-parser no_kill_anchor case (issue #4).
    round_json = {
        **LOCAL_ROUND_BASIC,
        "matchFeedback": [_kill_event("bob", "alice", 140.0)],
        "shots": [_shot(None, 140.0)],  # bob's shot exists but has no attributed shooter
        "hits": [],
    }
    rows = replay_ingest.derive_local_round_stats(round_json)
    bob = {r["username"]: r for r in rows}["bob"]
    assert bob["kills"] == 1
    assert bob["shots_fired"] is None
    assert bob["shots_hit"] is None
    assert bob["shot_accuracy_pct"] is None
    # headshots comes off the same kill feed as kills, so missing shot telemetry cannot
    # make it unknowable: bob's one kill was not a headshot.
    assert bob["headshots"] == 0
    assert bob["headshot_pct"] is None


def test_derive_local_round_stats_counts_headshots_with_no_shot_telemetry():
    round_json = {
        **LOCAL_ROUND_BASIC,
        "matchFeedback": [_kill_event("bob", "alice", 140.0, headshot=True)],
        "shots": [_shot(None, 140.0)],
        "hits": [],
    }
    rows = replay_ingest.derive_local_round_stats(round_json)
    bob = {r["username"]: r for r in rows}["bob"]
    assert bob["shots_hit"] is None
    assert bob["headshots"] == 1


def test_derive_local_round_stats_zero_shots_without_kills_stays_zero():
    round_json = {**LOCAL_ROUND_BASIC, "matchFeedback": [], "shots": [], "hits": []}
    rows = replay_ingest.derive_local_round_stats(round_json)
    alice = {r["username"]: r for r in rows}["alice"]
    assert alice["shots_fired"] == 0
    assert alice["shots_hit"] == 0
    assert alice["shot_accuracy_pct"] is None
    assert alice["headshots"] == 0
    assert alice["headshot_pct"] is None


def test_derive_local_round_stats_passes_weapon_names_through_unnormalized():
    # Documents the known casing gap (design spec): r6-rec-parser's weapon names don't all
    # exactly match Siege Coach's weapons.csv encyclopedia (e.g. "1911 TACOPS" vs
    # "1911 Tacops"). primary_weapon/secondary_weapon are plain TEXT with no FK, so this is a
    # documented, non-blocking gap -- a future enrichment feature joining against `weapons`
    # needs case-insensitive matching, not a fix here.
    round_json = {
        **LOCAL_ROUND_BASIC,
        "loadouts": [{"username": "alice", "operator": {"name": "Ash", "id": 1},
                       "primaryWeapon": "1911 TACOPS", "secondaryWeapon": None, "gadgets": []}],
    }
    rows = replay_ingest.derive_local_round_stats(round_json)
    alice = {r["username"]: r for r in rows}["alice"]
    assert alice["primary_weapon"] == "1911 TACOPS"  # passed through as-is, not normalized


# Clutch scenario: alice's team (0) starts with 2 players (alice, ally). ally dies first,
# leaving alice the sole survivor on team 0 while enemies are still alive. alice then wins
# the round (team 0's "won": True) -- a real clutch.
LOCAL_CLUTCH_ROUND = {
    "players": [
        {"username": "alice", "teamIndex": 0, "operator": {"name": "Ash", "id": 1}},
        {"username": "ally", "teamIndex": 0, "operator": {"name": "Sledge", "id": 3}},
        {"username": "bob", "teamIndex": 1, "operator": {"name": "Rook", "id": 2}},
    ],
    "teams": [
        {"name": "YOUR TEAM", "startingScore": 0, "score": 1, "won": True, "role": "Attack"},
        {"name": "ENEMY TEAM", "startingScore": 0, "score": 0, "won": False, "role": "Defense"},
    ],
    # countdown clock: HIGHER timeInSeconds = EARLIER in real time. ally dies at 150 (early),
    # bob dies at 50 (later) -- so real order is ally's death, then bob's.
    "matchFeedback": [
        _kill_event("bob", "ally", 150.0),
        _kill_event("alice", "bob", 50.0),
    ],
    "hits": [], "shots": [],
    "loadouts": [],
}


def test_derive_local_round_stats_clutch_detected():
    rows = replay_ingest.derive_local_round_stats(LOCAL_CLUTCH_ROUND)
    alice = {r["username"]: r for r in rows}["alice"]
    assert alice["is_clutch"] is True


def test_derive_local_round_stats_no_clutch_when_never_sole_survivor():
    bob_kills_nobody = {
        **LOCAL_CLUTCH_ROUND,
        "matchFeedback": [_kill_event("alice", "bob", 50.0)],
    }
    rows = replay_ingest.derive_local_round_stats(bob_kills_nobody)
    ally = {r["username"]: r for r in rows}["ally"]
    assert ally["is_clutch"] is False


def test_derive_local_round_stats_clutch_skips_kill_with_victim_not_in_players():
    # Real backfill data (3/30 folders): a matchFeedback Kill event's target can reference a
    # username that isn't in this round's players[] roster (e.g. someone who disconnected but
    # still appears in the kill feed). This death can't tell us anything about a KNOWN player's
    # clutch status, so it must be skipped for clutch-tracking purposes -- not guessed at, and
    # never a crash. The legitimate alice/ally/bob clutch scenario must still resolve correctly
    # alongside the unresolvable event.
    round_json = {
        **LOCAL_CLUTCH_ROUND,
        "matchFeedback": [
            _kill_event("bob", "ally", 150.0),
            _kill_event("someone_who_left", "ghost_player", 120.0),
            _kill_event("alice", "bob", 50.0),
        ],
    }
    rows = replay_ingest.derive_local_round_stats(round_json)
    alice = {r["username"]: r for r in rows}["alice"]
    assert alice["is_clutch"] is True


def test_derive_local_round_stats_no_winner_round_ingests_with_no_clutches():
    # Issue #116: a truncated/corrupt .rec or abandoned match can produce a round whose
    # winner is unresolvable -- here neither cumulative score moved off the 0-0 baseline.
    # That must be a handled case (a clutch requires the survivor's team to have won, so no
    # winner simply means nobody clutched) -- not a crash that fails the whole match and
    # poisons its folder into a parse-and-fail loop.
    no_winner = {
        **LOCAL_CLUTCH_ROUND,
        "teams": [
            {"name": "YOUR TEAM", "startingScore": 0, "score": 0, "won": False, "role": "Attack"},
            {"name": "ENEMY TEAM", "startingScore": 0, "score": 0, "won": False, "role": "Defense"},
        ],
    }
    rows = replay_ingest.derive_local_round_stats(no_winner)
    by_username = {r["username"]: r for r in rows}
    assert set(by_username) == {"alice", "ally", "bob"}
    # alice is still the sole survivor while enemies live, but with no winning team she
    # cannot have clutched.
    assert by_username["alice"]["is_clutch"] is False


# --- issue #306: clutch detection must not read teams[].won ----------------------------------

def _double_winner_round(your_score, enemy_score):
    # 20 of 148 live rounds report won=true for BOTH teams (r6-rec-parser issue #24 stamps the
    # DefusedBomb condition onto Defense as well). teams[].score stays coherent, so it decides.
    return {
        **LOCAL_CLUTCH_ROUND,
        "teams": [
            {"name": "YOUR TEAM", "startingScore": 0, "score": your_score, "won": True,
             "role": "Attack"},
            {"name": "ENEMY TEAM", "startingScore": 0, "score": enemy_score, "won": True,
             "role": "Defense"},
        ],
    }


def test_derive_local_round_stats_clutch_ignores_won_when_both_teams_claim_the_round():
    # alice is the sole survivor with an enemy alive, but the score says her team (index 0)
    # did not take the round, so it is not a clutch. Reading teams[].won resolves the winner
    # to whichever team is listed first, which would call this True.
    rows = replay_ingest.derive_local_round_stats(_double_winner_round(0, 1))
    assert {r["username"]: r for r in rows}["alice"]["is_clutch"] is False


def test_derive_local_round_stats_clutch_true_when_the_score_says_the_survivor_won():
    rows = replay_ingest.derive_local_round_stats(_double_winner_round(1, 0))
    assert {r["username"]: r for r in rows}["alice"]["is_clutch"] is True


def test_derive_local_round_stats_clutch_resolves_the_winner_against_the_previous_round():
    # With no startingScore to read, teams[].score is cumulative and a mid-match round only
    # names a winner relative to the round before it: 2-3 is a win for team 0 after 1-3, and
    # a loss after 2-2.
    mid_match = {
        **LOCAL_CLUTCH_ROUND,
        "teams": [
            {"name": "YOUR TEAM", "score": 2, "won": True, "role": "Attack"},
            {"name": "ENEMY TEAM", "score": 3, "won": True, "role": "Defense"},
        ],
    }
    won = replay_ingest.derive_local_round_stats(mid_match, prev_scores=(1, 3))
    assert {r["username"]: r for r in won}["alice"]["is_clutch"] is True

    lost = replay_ingest.derive_local_round_stats(mid_match, prev_scores=(2, 2))
    assert {r["username"]: r for r in lost}["alice"]["is_clutch"] is False

# --- issue #315: startingScore is the round's own baseline ------------------------------------

def _mid_match_opening_round(your_start, enemy_start, your_score, enemy_score):
    return {
        **LOCAL_CLUTCH_ROUND,
        "teams": [
            {"name": "YOUR TEAM", "startingScore": your_start, "score": your_score,
             "won": True, "role": "Attack"},
            {"name": "ENEMY TEAM", "startingScore": enemy_start, "score": enemy_score,
             "won": False, "role": "Defense"},
        ],
    }


def test_round_winner_reads_startingScore_when_the_recording_opens_mid_match():
    # A recording that starts at 0-1 opens round 0 already scored, so the 0-0 baseline sees a
    # +1/+1 delta and names no winner. startingScore carries the real pre-round score.
    teams = _mid_match_opening_round(0, 1, 1, 1)["teams"]
    assert replay_ingest._round_winner(teams, (0, 0)) == 0


def test_round_winner_falls_back_to_prev_scores_when_startingScore_is_absent():
    teams = [
        {"name": "YOUR TEAM", "score": 2, "won": True, "role": "Attack"},
        {"name": "ENEMY TEAM", "score": 3, "won": True, "role": "Defense"},
    ]
    assert replay_ingest._round_winner(teams, (1, 3)) == 0
    assert replay_ingest._round_winner(teams, (2, 2)) == 1


def test_derive_local_round_stats_clutch_resolves_mid_match_without_a_threaded_baseline():
    # startingScore makes the per-round derive self-contained: a caller with no previous round
    # to hand it still gets the right winner, and so the right clutch.
    rows = replay_ingest.derive_local_round_stats(_mid_match_opening_round(0, 1, 1, 1))
    assert {r["username"]: r for r in rows}["alice"]["is_clutch"] is True


def test_insert_derived_rows_local_carries_cumulative_scores_between_rounds():
    # The per-round derive is pure, so the cumulative baseline has to come from the caller.
    # Round 1 is 1-1 after a 1-0 round 0: the enemy took it and alice did not clutch.
    class _StubCursor:
        def __init__(self):
            self.clutches = []

        def execute(self, sql, params):
            if "replay_operator_round_stats" in sql and params[2] == "alice":
                self.clutches.append((params[1], params[14]))

    def _round(your_score, enemy_score):
        # No startingScore, so the threaded baseline is the only thing that can name a winner.
        return {
            **LOCAL_CLUTCH_ROUND,
            "teams": [
                {"name": "YOUR TEAM", "score": your_score, "won": True, "role": "Attack"},
                {"name": "ENEMY TEAM", "score": enemy_score, "won": True, "role": "Defense"},
            ],
        }

    cur = _StubCursor()
    replay_ingest._insert_derived_rows_local(
        cur, "m", {"rounds": [_round(1, 0), _round(1, 1)]}
    )
    assert cur.clutches == [(0, True), (1, False)]


# --- derive_local_engagements (issue #66) ------------------------------------------------

# --- issue #308: per-kill weapon cause on the engagement row ----------------------------------

def _round_with_cause(cause_name):
    kill = {**_kill_event("alice", "bob", 140.0)}
    if cause_name is not None:
        kill["cause"] = {"name": cause_name, "id": 137}
    return {**LOCAL_ROUND_BASIC, "matchFeedback": [kill]}


def test_derive_local_engagements_persists_a_named_kill_cause_as_confirmed():
    (e,) = replay_ingest.derive_local_engagements(_round_with_cause("PDW9"))
    assert e["kill_cause"] == "PDW9"
    assert e["kill_cause_confirmed"] is True


def test_derive_local_engagements_marks_the_primary_weapon_fallback_unconfirmed():
    # An id absent from recparser.cause_names resolves to no cause. The round's primary weapon
    # is the modal answer but a guess, so nothing may present it as fact.
    (e,) = replay_ingest.derive_local_engagements(_round_with_cause(None))
    assert e["kill_cause"] == "R4-C"
    assert e["kill_cause_confirmed"] is False


def test_derive_local_engagements_kill_cause_is_null_when_the_killer_has_no_loadout():
    round_json = {**_round_with_cause(None), "loadouts": []}
    (e,) = replay_ingest.derive_local_engagements(round_json)
    assert e["kill_cause"] is None
    assert e["kill_cause_confirmed"] is False


def test_derive_local_engagements_keeps_gadget_and_melee_causes_distinct_from_weapons():
    (e,) = replay_ingest.derive_local_engagements(_round_with_cause("NITRO CELL"))
    assert e["kill_cause"] == "NITRO CELL"
    assert e["kill_cause_confirmed"] is True


def test_derive_local_engagements_basic_fields():
    engs = replay_ingest.derive_local_engagements(LOCAL_ROUND_BASIC)
    (e,) = engs
    assert e["player_a"] == "alice"
    assert e["player_b"] == "bob"
    assert e["winner"] == "alice"
    assert e["headshot"] is True
    assert e["is_trade"] is False
    assert e["time_in_seconds"] == 140.0
    assert e["kill_sequence"] == 0


def test_derive_local_engagements_kill_sequence_is_feed_order():
    round_json = {
        **LOCAL_ROUND_BASIC,
        "matchFeedback": [
            _kill_event("alice", "bob", 150.0),
            _kill_event("bob", "alice", 50.0),
        ],
    }
    engs = replay_ingest.derive_local_engagements(round_json)
    assert [e["kill_sequence"] for e in engs] == [0, 1]


def test_derive_local_engagements_no_return_fire():
    # alice fires only well before the kill (outside the window); bob never fires at all.
    round_json = {
        **LOCAL_ROUND_BASIC,
        "matchFeedback": [_kill_event("alice", "bob", 140.0)],
        "shots": [_shot("alice", 140.0)],  # alice's kill shot itself, no return fire from bob
    }
    engs = replay_ingest.derive_local_engagements(round_json)
    (e,) = engs
    assert e["first_shooter"] == "alice"
    assert e["outcome"] == "shooter_won_no_return_fire"


def test_derive_local_engagements_shooter_fired_first_countdown_aware():
    # Countdown clock: kill at 140.0. alice (killer) fired at 141.0 (1s BEFORE the kill --
    # higher countdown value). bob (victim) fired at 140.5 (0.5s before the kill, but LATER
    # than alice's shot in real time -- lower countdown value than alice's, higher than the
    # kill). alice fired first in real time -> shooter_won_after_return_fire.
    round_json = {
        **LOCAL_ROUND_BASIC,
        "matchFeedback": [_kill_event("alice", "bob", 140.0)],
        "shots": [_shot("alice", 141.0), _shot("bob", 140.5)],
    }
    engs = replay_ingest.derive_local_engagements(round_json)
    (e,) = engs
    assert e["first_shooter"] == "alice"
    assert e["outcome"] == "shooter_won_after_return_fire"


def test_derive_local_engagements_victim_fired_first_countdown_aware():
    # Same shape, but bob (victim) fired at 141.5 -- EARLIER in real time than alice's 141.0
    # shot (higher countdown value) -- bob got the drop, alice still won.
    round_json = {
        **LOCAL_ROUND_BASIC,
        "matchFeedback": [_kill_event("alice", "bob", 140.0)],
        "shots": [_shot("alice", 141.0), _shot("bob", 141.5)],
    }
    engs = replay_ingest.derive_local_engagements(round_json)
    (e,) = engs
    assert e["first_shooter"] == "bob"
    assert e["outcome"] == "shooter_won_despite_taking_first_shot"


def test_derive_local_engagements_honesty_guard_no_kill_anchor():
    # alice has a kill but zero shots[] entries attributed to her by name (issue #4's
    # no_kill_anchor case) -- first_shooter/outcome must be None, not a guessed
    # "shooter_won_no_return_fire".
    round_json = {
        **LOCAL_ROUND_BASIC,
        "matchFeedback": [_kill_event("alice", "bob", 140.0)],
        "shots": [_shot(None, 140.0)],
    }
    engs = replay_ingest.derive_local_engagements(round_json)
    (e,) = engs
    assert e["first_shooter"] is None
    assert e["outcome"] is None


def test_derive_local_engagements_skips_events_missing_username_or_target():
    round_json = {**LOCAL_ROUND_BASIC, "matchFeedback": [
        {"type": {"name": "Kill", "id": 0}, "time": "0:00", "timeInSeconds": 140.0},
    ]}
    engs = replay_ingest.derive_local_engagements(round_json)
    assert engs == []


# --- real r6-rec-parser fixture (issue #66, Task 7): end-to-end schema-shape validation ------

REC_PARSER_FIXTURE_PATH = os.path.join(
    os.path.dirname(__file__), "..", "fixtures", "_rec_parser_response.json"
)


def _load_local_round0():
    raw = json.loads(open(REC_PARSER_FIXTURE_PATH).read())
    return raw["rounds"][0]


@pytest.mark.skipif(
    not os.path.exists(REC_PARSER_FIXTURE_PATH), reason="_rec_parser_response.json not generated"
)
def test_derive_local_round_stats_against_real_fixture():
    round0 = _load_local_round0()
    rows = replay_ingest.derive_local_round_stats(round0)
    # Every real player has a row; every row's fields are the right types (not asserting
    # specific values -- the fixture may be regenerated as r6-rec-parser improves, and the
    # hand-built tests in Task 4/5 already pin exact expected values).
    assert len(rows) == len(round0["players"])
    for row in rows:
        assert isinstance(row["username"], str) and row["username"]
        assert isinstance(row["kills"], int)
        assert isinstance(row["deaths"], int)
        assert isinstance(row["is_clutch"], bool)
        assert row["side"] in ("Attacker", "Defender", None)


@pytest.mark.skipif(
    not os.path.exists(REC_PARSER_FIXTURE_PATH), reason="_rec_parser_response.json not generated"
)
def test_derive_local_engagements_against_real_fixture():
    round0 = _load_local_round0()
    engs = replay_ingest.derive_local_engagements(round0)
    real_kills = sum(1 for u in round0["matchFeedback"] if u["type"]["name"] == "Kill"
                      and u.get("username") and u.get("target"))
    assert len(engs) == real_kills
    for e in engs:
        assert isinstance(e["player_a"], str)
        assert isinstance(e["player_b"], str)
        assert e["kill_sequence"] >= 0


# --- _classify_positioning_approach (issue #68: positioning approach signal) -----------------

def test_classify_positioning_approach_holding_when_movement_negligible():
    trace = [(10.0, 0.0, 0.0, 0.0), (9.5, 0.02, 0.01, 0.0)]
    yaw = []
    assert replay_ingest._classify_positioning_approach(trace, yaw, 5.0, 10.0) == "holding"


def test_classify_positioning_approach_swinging_when_movement_large():
    trace = [(10.0, 0.0, 0.0, 0.0), (9.5, 3.0, 4.0, 0.0)]
    yaw = [(10.0, 0.0), (9.7, 90.0), (9.4, 180.0)]
    assert replay_ingest._classify_positioning_approach(trace, yaw, 5.0, 10.0) == "swinging"


def test_classify_positioning_approach_none_when_score_ambiguous():
    trace = [(10.0, 0.0, 0.0, 0.0), (9.5, 1.0, 0.0, 0.0)]
    yaw = [(10.0, 0.0), (9.5, 5.0)]
    assert replay_ingest._classify_positioning_approach(trace, yaw, 5.0, 10.0) is None


def test_classify_positioning_approach_none_when_trace_empty():
    assert replay_ingest._classify_positioning_approach([], [], 5.0, 10.0) is None


def test_classify_positioning_approach_ignores_points_outside_window():
    # A huge displacement sits entirely outside [5.0, 10.0] -- must not count.
    trace = [
        (20.0, 0.0, 0.0, 0.0), (19.5, 50.0, 50.0, 0.0),   # outside window, ignored
        (10.0, 0.0, 0.0, 0.0), (9.5, 0.02, 0.01, 0.0),    # inside window, negligible
    ]
    assert replay_ingest._classify_positioning_approach(trace, [], 5.0, 10.0) == "holding"


def test_classify_positioning_approach_handles_lists_not_just_tuples():
    # raw_response comes back from JSONB as lists (JSON has no tuple type), not tuples --
    # the function must not assume tuple indexing/unpacking only works on tuples.
    trace = [[10.0, 0.0, 0.0, 0.0], [9.5, 3.0, 4.0, 0.0]]
    yaw = [[10.0, 0.0], [9.7, 90.0], [9.4, 180.0]]
    assert replay_ingest._classify_positioning_approach(trace, yaw, 5.0, 10.0) == "swinging"


def test_classify_positioning_approach_yaw_wraparound_uses_shortest_angle():
    # 359 -> 1 degrees is a 2-degree turn through the 0/360 wrap, not the naive 358-degree
    # difference a plain subtraction would give. With zero position movement, the correct delta
    # (2.0) scores "holding" (<= POSITIONING_HOLD_MAX_SCORE = 3.0), while the naive/buggy delta
    # (358.0) would score "swinging" (>= POSITIONING_SWING_MIN_SCORE = 15.0) -- opposite buckets,
    # so this pins the modular-arithmetic line and would fail if it regressed to abs(b - a).
    trace = [(10.0, 0.0, 0.0, 0.0), (9.5, 0.0, 0.0, 0.0)]  # no position movement
    yaw = [(10.0, 359.0), (9.5, 1.0)]
    assert replay_ingest._classify_positioning_approach(trace, yaw, 5.0, 10.0) == "holding"


# --- _insert_derived_rows_local (issue #66, Task 8): real-DB write path ----------------------
# Reuses the module-level db_conn fixture (defined further down with the other real-Postgres
# tests). Cleanup is rollback-only: nothing in this test ever commits, so the rollback in the
# finally block guarantees no rows persist even when an assertion fails mid-test.

def test_insert_derived_rows_local_writes_round_stats_and_engagements(db_conn):
    try:
        cur = db_conn.cursor()
        match_id = "test-match-insert-local-rows"
        cur.execute(
            "INSERT INTO replay_matches (match_id, source) VALUES (%s, 'rec-parser') "
            "ON CONFLICT (match_id) DO NOTHING",
            (match_id,),
        )
        match_json = {"rounds": [LOCAL_ROUND_BASIC]}
        inserted = replay_ingest._insert_derived_rows_local(cur, match_id, match_json)
        assert inserted == len(LOCAL_ROUND_BASIC["players"])

        cur.execute(
            "SELECT username, kills FROM replay_operator_round_stats WHERE match_id = %s",
            (match_id,),
        )
        rows = {r[0]: r[1] for r in cur.fetchall()}
        assert rows["alice"] == 1

        cur.execute(
            "SELECT player_a, player_b, kill_sequence FROM replay_engagements WHERE match_id = %s",
            (match_id,),
        )
        eng_rows = cur.fetchall()
        assert eng_rows == [("alice", "bob", 0)]
    finally:
        db_conn.rollback()


def test_insert_derived_rows_local_persists_the_kill_cause(db_conn):
    try:
        cur = db_conn.cursor()
        match_id = "test-match-insert-kill-cause"
        cur.execute(
            "INSERT INTO replay_matches (match_id, source) VALUES (%s, 'rec-parser') "
            "ON CONFLICT (match_id) DO NOTHING",
            (match_id,),
        )
        kill = {**_kill_event("alice", "bob", 140.0), "cause": {"name": "PDW9", "id": 137}}
        match_json = {"rounds": [{**LOCAL_ROUND_BASIC, "matchFeedback": [kill]}]}
        replay_ingest._insert_derived_rows_local(cur, match_id, match_json)

        cur.execute(
            "SELECT kill_cause, kill_cause_confirmed FROM replay_engagements "
            "WHERE match_id = %s",
            (match_id,),
        )
        assert cur.fetchall() == [("PDW9", True)]
    finally:
        db_conn.rollback()


def test_scan_match_folders_finds_match_directories_only(tmp_path):
    (tmp_path / "Match-2026-07-01_21-43-55-32520").mkdir()
    (tmp_path / "Match-2026-07-02_15-00-39-13688").mkdir()
    (tmp_path / "not_a_match_folder").mkdir()
    (tmp_path / "some_file.txt").write_text("not a folder")

    folders = replay_ingest.scan_match_folders(tmp_path)

    assert [f.name for f in folders] == [
        "Match-2026-07-01_21-43-55-32520",
        "Match-2026-07-02_15-00-39-13688",
    ]


def test_scan_match_folders_missing_directory_returns_empty():
    assert replay_ingest.scan_match_folders(Path("/nonexistent/path")) == []


def test_plan_ingestion_never_ingested_folder_needs_ingest(tmp_path):
    folder = tmp_path / "Match-new"
    folder.mkdir()
    plan = replay_ingest.plan_ingestion([folder], stored_versions={}, current_version="0.2.0")
    assert plan == [{"folder": folder, "action": "ingest"}]


def test_plan_ingestion_up_to_date_folder_is_skipped(tmp_path):
    folder = tmp_path / "Match-current"
    folder.mkdir()
    plan = replay_ingest.plan_ingestion(
        [folder], stored_versions={"Match-current": "0.2.0"}, current_version="0.2.0",
    )
    assert plan == []


def test_plan_ingestion_stale_version_needs_reingest(tmp_path):
    folder = tmp_path / "Match-stale"
    folder.mkdir()
    plan = replay_ingest.plan_ingestion(
        [folder], stored_versions={"Match-stale": "0.1.0"}, current_version="0.2.0",
    )
    assert plan == [{"folder": folder, "action": "ingest"}]


def test_plan_ingestion_r6data_sourced_row_needs_reingest(tmp_path):
    # A row with parser_version None (never derived with a trackable version -- either a
    # pre-#58-fix legacy r6data row, or an old 'skipped_backlog' row) always mismatches, so
    # it's always eligible.
    folder = tmp_path / "Match-legacy"
    folder.mkdir()
    plan = replay_ingest.plan_ingestion(
        [folder], stored_versions={"Match-legacy": None}, current_version="0.2.0",
    )
    assert plan == [{"folder": folder, "action": "ingest"}]


def test_stored_versions_surfaces_stamped_failures_so_planning_skips_them(db_conn):
    # Issue #116: the planning query must report a failed folder's failed_parser_version as
    # its stored version. plan_ingestion() then skips it while the parser is unchanged (same
    # parser -> same deterministic failure) and retries it on a parser upgrade. Unstamped
    # failures (pre-#116 rows, empty folders, recording-died cases) surface as None -> always
    # re-planned, exactly like today.
    sv_match_id = "test-sv-match-do-not-use-elsewhere"
    folder_names = ["Match-sv-success", "Match-sv-failed-cur",
                    "Match-sv-failed-old", "Match-sv-failed-null"]

    def _cleanup_sv(conn):
        cur = conn.cursor()
        cur.execute("DELETE FROM ingested_replays WHERE folder_name = ANY(%s)", (folder_names,))
        cur.execute("DELETE FROM replay_matches WHERE match_id = %s", (sv_match_id,))
        conn.commit()

    _cleanup_sv(db_conn)
    try:
        cur = db_conn.cursor()
        cur.execute(
            "INSERT INTO replay_matches (match_id, parser_version) VALUES (%s, %s)",
            (sv_match_id, "0.2.0"),
        )
        cur.execute(
            "INSERT INTO ingested_replays (folder_name, status, match_id) "
            "VALUES (%s, 'success', %s)",
            ("Match-sv-success", sv_match_id),
        )
        for name, stamp in [("Match-sv-failed-cur", "0.2.0"),
                            ("Match-sv-failed-old", "0.1.0"),
                            ("Match-sv-failed-null", None)]:
            cur.execute(
                "INSERT INTO ingested_replays (folder_name, status, failed_parser_version) "
                "VALUES (%s, 'failed', %s)",
                (name, stamp),
            )
        db_conn.commit()

        stored = replay_ingest._stored_versions(db_conn.cursor())
        assert stored["Match-sv-success"] == "0.2.0"       # from replay_matches, as before
        assert stored["Match-sv-failed-cur"] == "0.2.0"    # from the failure stamp
        assert stored["Match-sv-failed-old"] == "0.1.0"
        assert stored["Match-sv-failed-null"] is None

        plan = replay_ingest.plan_ingestion(
            [Path(n) for n in folder_names], stored, current_version="0.2.0",
        )
        assert {item["folder"].name for item in plan} == {
            "Match-sv-failed-old", "Match-sv-failed-null",
        }
    finally:
        _cleanup_sv(db_conn)


# The tests below exercise _ingest_one_folder() against the REAL local Postgres database (the
# one thing this module's ingestion path had never actually run before) using a mocked
# rec_parser_client.parse_match_local() response -- no real .rec parsing, no r6data API call,
# but a real SQL/schema round-trip against the same tables the live feature writes to. Issue
# #66: _ingest_one_folder() now sources exclusively from r6-rec-parser (full replacement, not
# hybrid, of the previous live_client.upload_replay()-based implementation) -- these tests
# replace the old upload_replay()-mocking equivalents wholesale.

TEST_MATCH_ID = "test-fixture-match-do-not-use-elsewhere"


@pytest.fixture
def db_conn():
    conn = replay_ingest.get_conn()
    yield conn
    conn.close()


def _cleanup_test_rows(conn, folder_name):
    cur = conn.cursor()
    cur.execute("DELETE FROM replay_engagements WHERE match_id = %s", (TEST_MATCH_ID,))
    cur.execute("DELETE FROM replay_operator_round_stats WHERE match_id = %s", (TEST_MATCH_ID,))
    cur.execute("DELETE FROM replay_shot_bursts WHERE match_id = %s", (TEST_MATCH_ID,))
    cur.execute("DELETE FROM replay_matches WHERE match_id = %s", (TEST_MATCH_ID,))
    cur.execute("DELETE FROM ingested_replays WHERE folder_name = %s", (folder_name,))
    conn.commit()


def _local_round(overrides=None):
    """LOCAL_ROUND_BASIC (alice headshot-kills bob) plus the match/round-level fields
    _ingest_one_folder reads directly (timestamp/map/gamemode) that the smaller
    derive_local_*-focused fixture above never needed."""
    round_json = {
        **LOCAL_ROUND_BASIC,
        "timestamp": "2026-01-01T00:00:00Z",
        "map": {"name": "BorderY10", "id": 407987100456},
        "gamemode": {"name": "QuickMatchBomb", "id": 400168582901},
        "matchType": {"name": "Ranked", "id": 2},
    }
    if overrides:
        round_json.update(overrides)
    return round_json


def _local_match(rounds, match_id=TEST_MATCH_ID, parser_version="0.2.0"):
    return {"matchID": match_id, "parserVersion": parser_version, "rounds": rounds}


def test_ingest_one_folder_local_persists_derived_rows(tmp_path, monkeypatch, db_conn):
    folder = tmp_path / "Match-test-fixture"
    folder.mkdir()
    (folder / "Match-test-fixture-R01.rec").write_bytes(b"fake")

    fake_match = _local_match([_local_round()])
    monkeypatch.setattr(replay_ingest.rec_parser_client, "parse_match_local", lambda f: fake_match)

    _cleanup_test_rows(db_conn, folder.name)
    try:
        replay_ingest._ingest_one_folder(db_conn, folder)

        cur = db_conn.cursor()
        cur.execute(
            "SELECT status, match_id FROM ingested_replays WHERE folder_name = %s", (folder.name,)
        )
        assert cur.fetchone() == ("success", TEST_MATCH_ID)

        cur.execute(
            "SELECT map, mode, match_type, rounds_count FROM replay_matches WHERE match_id = %s",
            (TEST_MATCH_ID,),
        )
        # mode (gamemode.name) and match_type (matchType.name) are captured independently --
        # this fixture deliberately gives them unrelated values to prove neither is derived from
        # the other.
        # issue #169: the fixture's raw parser code "BorderY10" is resolved at ingestion
        assert cur.fetchone() == ("Border", "QuickMatchBomb", "Ranked", 1)

        cur.execute(
            "SELECT shots_fired, shots_hit, shot_accuracy_pct, kills, deaths "
            "FROM replay_operator_round_stats WHERE match_id = %s AND username = %s",
            (TEST_MATCH_ID, "alice"),
        )
        assert cur.fetchone() == (2, 1, 50.0, 1, 0)

        cur.execute(
            "SELECT count(*) FROM replay_engagements WHERE match_id = %s", (TEST_MATCH_ID,)
        )
        assert cur.fetchone()[0] == 1
    finally:
        _cleanup_test_rows(db_conn, folder.name)


def test_ingest_one_folder_local_persists_new_columns(tmp_path, monkeypatch, db_conn):
    folder = tmp_path / "Match-test-fixture-newcols"
    folder.mkdir()
    (folder / "Match-test-fixture-newcols-R01.rec").write_bytes(b"fake")

    fake_match = _local_match([_local_round()])
    monkeypatch.setattr(replay_ingest.rec_parser_client, "parse_match_local", lambda f: fake_match)

    _cleanup_test_rows(db_conn, folder.name)
    try:
        replay_ingest._ingest_one_folder(db_conn, folder)

        cur = db_conn.cursor()
        cur.execute(
            "SELECT headshots, headshot_pct, primary_weapon, secondary_weapon, is_clutch "
            "FROM replay_operator_round_stats WHERE match_id = %s AND username = %s",
            (TEST_MATCH_ID, "alice"),
        )
        row = cur.fetchone()
        assert row[0] == 1             # headshots
        assert float(row[1]) == 100.0  # headshot_pct
        assert row[2] == "R4-C"        # primary_weapon
        assert row[3] == "M45 MEUSOC"  # secondary_weapon
        assert row[4] is False         # is_clutch

        cur.execute(
            "SELECT is_trade FROM replay_engagements WHERE match_id = %s LIMIT 1",
            (TEST_MATCH_ID,),
        )
        assert cur.fetchone()[0] is False

        cur.execute("SELECT raw_response FROM replay_matches WHERE match_id = %s", (TEST_MATCH_ID,))
        raw = cur.fetchone()[0]
        assert raw["matchID"] == TEST_MATCH_ID
        assert len(raw["rounds"]) == 1
    finally:
        _cleanup_test_rows(db_conn, folder.name)


def test_ingest_one_folder_local_deletes_stale_bursts_on_reingest(tmp_path, monkeypatch, db_conn):
    # A re-ingest of the same match_id (parser upgrade, or any other run over an already-seen
    # folder) goes through the ON CONFLICT DO UPDATE path on replay_matches, not a fresh INSERT
    # -- so without an explicit delete first, replay_shot_bursts rows from the earlier ingest
    # would survive alongside the freshly-derived ones and double the count.
    folder = tmp_path / "Match-test-fixture-burst-reingest"
    folder.mkdir()
    (folder / "Match-test-fixture-burst-reingest-R01.rec").write_bytes(b"fake")

    fake_match = _local_match([_local_round({"shotRays": [_ray(150.0), _ray(149.9)]})])
    monkeypatch.setattr(replay_ingest.rec_parser_client, "parse_match_local", lambda f: fake_match)

    _cleanup_test_rows(db_conn, folder.name)
    try:
        replay_ingest._ingest_one_folder(db_conn, folder)
        replay_ingest._ingest_one_folder(db_conn, folder)  # re-ingest of the same match_id

        cur = db_conn.cursor()
        cur.execute(
            "SELECT count(*) FROM replay_shot_bursts WHERE match_id = %s", (TEST_MATCH_ID,)
        )
        assert cur.fetchone()[0] == 1
    finally:
        _cleanup_test_rows(db_conn, folder.name)


def test_ingest_one_folder_local_persists_parser_version_headshot_and_guard_nulls(
    tmp_path, monkeypatch, db_conn
):
    folder = tmp_path / "Match-test-fixture-58"
    folder.mkdir()
    (folder / "Match-test-fixture-58-R01.rec").write_bytes(b"fake")

    # bob's kill (of alice) has a matchFeedback entry but zero shots[] entries attributed to
    # him by name -- r6-rec-parser's no_kill_anchor case (issue #4) -- so his accuracy family
    # must round-trip through the DB as NULL, not a false zero.
    guard_round = _local_round({
        "matchFeedback": [_kill_event("bob", "alice", 140.0)],
        "shots": [_shot(None, 140.0)],
        "hits": [],
    })
    fake_match = _local_match([guard_round])
    monkeypatch.setattr(replay_ingest.rec_parser_client, "parse_match_local", lambda f: fake_match)

    _cleanup_test_rows(db_conn, folder.name)
    try:
        replay_ingest._ingest_one_folder(db_conn, folder)

        cur = db_conn.cursor()
        cur.execute("SELECT parser_version FROM replay_matches WHERE match_id = %s", (TEST_MATCH_ID,))
        assert cur.fetchone()[0] == "0.2.0"

        cur.execute(
            "SELECT headshot FROM replay_engagements WHERE match_id = %s AND player_b = %s",
            (TEST_MATCH_ID, "alice"),
        )
        assert cur.fetchone()[0] is False

        # bob: 1 kill, provably-missing shot telemetry -> guard NULLs round-trip the DB.
        cur.execute(
            "SELECT shots_fired, shots_hit, kills FROM replay_operator_round_stats "
            "WHERE match_id = %s AND username = %s",
            (TEST_MATCH_ID, "bob"),
        )
        assert cur.fetchone() == (None, None, 1)
    finally:
        _cleanup_test_rows(db_conn, folder.name)


def test_ingest_one_folder_local_records_failed_on_malformed_match_json(tmp_path, monkeypatch, db_conn):
    folder = tmp_path / "Match-test-fixture-bad"
    folder.mkdir()
    (folder / "Match-test-fixture-bad-R01.rec").write_bytes(b"fake")

    # Missing "matchID" -- triggers a KeyError deep inside _ingest_one_folder, AFTER
    # parse_match_local() itself succeeds. Proves the wide try/except (covering the whole
    # function body, not just the parse call) catches it, rolls back, and records 'failed'
    # instead of propagating and silently aborting every other folder queued in the same
    # sync_replays() run.
    monkeypatch.setattr(
        replay_ingest.rec_parser_client, "parse_match_local", lambda f: {"rounds": []}
    )

    _cleanup_test_rows(db_conn, folder.name)
    try:
        replay_ingest._ingest_one_folder(db_conn, folder)  # must not raise

        cur = db_conn.cursor()
        cur.execute(
            "SELECT status, match_id FROM ingested_replays WHERE folder_name = %s", (folder.name,)
        )
        assert cur.fetchone() == ("failed", None)
    finally:
        _cleanup_test_rows(db_conn, folder.name)


def test_ingest_one_folder_failure_recording_on_dead_connection_never_raises(tmp_path, monkeypatch):
    # Issue #117: when the ORIGINAL ingest error is connection-level (Postgres restart,
    # network drop), every DB call in the except block -- rollback, the 'failed' INSERT, the
    # commit -- runs on that same dead connection and raises again. That secondary failure
    # must be swallowed (logged), never allowed to escape _ingest_one_folder: escaping aborts
    # every folder still queued in the same sync run, breaking the "one bad folder never
    # blocks the others" guarantee for exactly the failure class most likely to hit ALL
    # folders at once. Self-healing next launch either way (no 'failed' row gets written, so
    # the folder is re-planned).
    folder = tmp_path / "Match-test-fixture-deadconn"
    folder.mkdir()
    (folder / "Match-test-fixture-deadconn-R01.rec").write_bytes(b"fake")

    fake_match = _local_match([_local_round()])
    monkeypatch.setattr(replay_ingest.rec_parser_client, "parse_match_local", lambda f: fake_match)

    dead = psycopg2.OperationalError("server closed the connection unexpectedly")
    dead_conn = mock.Mock()
    dead_conn.cursor.return_value.execute.side_effect = dead
    dead_conn.rollback.side_effect = dead
    dead_conn.commit.side_effect = dead

    assert replay_ingest._ingest_one_folder(dead_conn, folder) == 0  # must not raise


def test_ingest_one_folder_stamps_failed_parser_version_on_parse_failure(
    tmp_path, monkeypatch, db_conn
):
    # Issue #116: a parse failure is deterministic -- retrying the same folder with the same
    # parser fails identically, forever. Stamping the failing parser version onto the failed
    # row lets planning skip the folder until a parser upgrade gives an actual reason to retry.
    folder = tmp_path / "Match-test-fixture-stamp"
    folder.mkdir()
    (folder / "Match-test-fixture-stamp-R01.rec").write_bytes(b"fake")

    def _raise(f):
        raise replay_ingest.rec_parser_client.RecParserError("boom")

    monkeypatch.setattr(replay_ingest.rec_parser_client, "parse_match_local", _raise)
    monkeypatch.setattr(
        replay_ingest.rec_parser_client, "current_parser_version", lambda: "9.9.9-test"
    )

    _cleanup_test_rows(db_conn, folder.name)
    try:
        replay_ingest._ingest_one_folder(db_conn, folder)

        cur = db_conn.cursor()
        cur.execute(
            "SELECT status, failed_parser_version FROM ingested_replays "
            "WHERE folder_name = %s",
            (folder.name,),
        )
        assert cur.fetchone() == ("failed", "9.9.9-test")
    finally:
        _cleanup_test_rows(db_conn, folder.name)


def test_ingest_one_folder_success_clears_failed_parser_version(tmp_path, monkeypatch, db_conn):
    # A folder that failed under an old parser and now succeeds must not keep its stale
    # failure stamp around.
    folder = tmp_path / "Match-test-fixture-stamp-clear"
    folder.mkdir()
    (folder / "Match-test-fixture-stamp-clear-R01.rec").write_bytes(b"fake")

    def _raise(f):
        raise replay_ingest.rec_parser_client.RecParserError("boom")

    monkeypatch.setattr(replay_ingest.rec_parser_client, "parse_match_local", _raise)
    monkeypatch.setattr(
        replay_ingest.rec_parser_client, "current_parser_version", lambda: "0.1.0-test"
    )

    _cleanup_test_rows(db_conn, folder.name)
    try:
        replay_ingest._ingest_one_folder(db_conn, folder)  # fails, stamped 0.1.0-test

        fake_match = _local_match([_local_round()])
        monkeypatch.setattr(
            replay_ingest.rec_parser_client, "parse_match_local", lambda f: fake_match
        )
        replay_ingest._ingest_one_folder(db_conn, folder)  # "parser upgrade" -> succeeds

        cur = db_conn.cursor()
        cur.execute(
            "SELECT status, failed_parser_version FROM ingested_replays "
            "WHERE folder_name = %s",
            (folder.name,),
        )
        assert cur.fetchone() == ("success", None)
    finally:
        _cleanup_test_rows(db_conn, folder.name)


def test_ingest_one_folder_empty_folder_is_not_version_stamped(tmp_path, db_conn):
    # Deliberately NOT stamped (issue #116): an empty folder can be a match the game is still
    # recording -- stamp-skipping it would silently ignore its .rec files once they appear,
    # until the next parser bump. Its retry is also cheap (a glob, no parse), so unlike parse
    # failures the eternal retry costs nothing and stays correct for late-arriving files.
    folder = tmp_path / "Match-test-fixture-empty-nostamp"
    folder.mkdir()  # no .rec files

    _cleanup_test_rows(db_conn, folder.name)
    try:
        replay_ingest._ingest_one_folder(db_conn, folder)

        cur = db_conn.cursor()
        cur.execute(
            "SELECT status, failed_parser_version FROM ingested_replays "
            "WHERE folder_name = %s",
            (folder.name,),
        )
        assert cur.fetchone() == ("failed", None)
    finally:
        _cleanup_test_rows(db_conn, folder.name)


def test_ingest_one_folder_local_retries_from_failed_to_success(tmp_path, monkeypatch, db_conn):
    # sync_replays() deliberately retries a 'failed' folder on a later launch (that's the whole
    # point of excluding status='failed' from already_seen) -- but a plain INSERT on a second
    # call would collide with the row the first, failed attempt already wrote, since
    # folder_name is the PRIMARY KEY. This proves the ON CONFLICT ... DO UPDATE fix actually
    # lets a folder transition from 'failed' to 'success' instead of raising UniqueViolation.
    folder = tmp_path / "Match-test-fixture-retry"
    folder.mkdir()
    (folder / "Match-test-fixture-retry-R01.rec").write_bytes(b"fake")

    fake_match = _local_match([_local_round()])

    _cleanup_test_rows(db_conn, folder.name)
    try:
        # First attempt: malformed response -> recorded 'failed'.
        monkeypatch.setattr(
            replay_ingest.rec_parser_client, "parse_match_local", lambda f: {"rounds": []}
        )
        replay_ingest._ingest_one_folder(db_conn, folder)

        cur = db_conn.cursor()
        cur.execute(
            "SELECT status, match_id FROM ingested_replays WHERE folder_name = %s", (folder.name,)
        )
        assert cur.fetchone() == ("failed", None)

        # Second attempt (the retry): a real response this time -> must transition to 'success',
        # not raise a duplicate-key error.
        monkeypatch.setattr(
            replay_ingest.rec_parser_client, "parse_match_local", lambda f: fake_match
        )
        replay_ingest._ingest_one_folder(db_conn, folder)  # must not raise

        cur.execute(
            "SELECT status, match_id FROM ingested_replays WHERE folder_name = %s", (folder.name,)
        )
        assert cur.fetchone() == ("success", TEST_MATCH_ID)

        cur.execute(
            "SELECT count(*) FROM replay_matches WHERE match_id = %s", (TEST_MATCH_ID,)
        )
        assert cur.fetchone()[0] == 1
    finally:
        _cleanup_test_rows(db_conn, folder.name)


def test_ingest_one_folder_local_retries_from_failed_to_failed_again(tmp_path, monkeypatch, db_conn):
    # A folder that fails twice in a row must not raise a duplicate-key error on the second
    # attempt either -- it should just stay 'failed' (with an updated timestamp).
    folder = tmp_path / "Match-test-fixture-retry-fail"
    folder.mkdir()
    (folder / "Match-test-fixture-retry-fail-R01.rec").write_bytes(b"fake")

    monkeypatch.setattr(
        replay_ingest.rec_parser_client, "parse_match_local", lambda f: {"rounds": []}
    )

    _cleanup_test_rows(db_conn, folder.name)
    try:
        replay_ingest._ingest_one_folder(db_conn, folder)
        replay_ingest._ingest_one_folder(db_conn, folder)  # must not raise on the second failure

        cur = db_conn.cursor()
        cur.execute(
            "SELECT status, match_id FROM ingested_replays WHERE folder_name = %s", (folder.name,)
        )
        assert cur.fetchone() == ("failed", None)
    finally:
        _cleanup_test_rows(db_conn, folder.name)


# The tests below exercise get_coaching_signals() (Phase 3.5.2) against the REAL local Postgres
# database, reusing the module-level db_conn fixture defined above.

COACH_USERNAME = "CoachTestUser"


def _insert_replay_match(conn, match_id, played_at, map_name):
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO replay_matches (match_id, played_at, map, mode, rounds_count)
        VALUES (%s, %s, %s, 'QuickMatchBomb', 1)
        ON CONFLICT (match_id) DO NOTHING
        """,
        (match_id, played_at, map_name),
    )
    conn.commit()


def _insert_round_stat(conn, match_id, username, side, accuracy):
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO replay_operator_round_stats
            (match_id, round_number, username, operator, side, shots_fired, shots_hit,
             shot_accuracy_pct, kills, deaths)
        VALUES (%s, 0, %s, 'Ash', %s, 10, 5, %s, 1, 0)
        """,
        (match_id, username, side, accuracy),
    )
    conn.commit()


def _insert_engagement(conn, match_id, player_a, player_b, first_shooter, winner):
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO replay_engagements
            (match_id, round_number, player_a, player_b, first_shooter, winner, outcome)
        VALUES (%s, 0, %s, %s, %s, %s, 'shooter_won_no_return_fire')
        """,
        (match_id, player_a, player_b, first_shooter, winner),
    )
    conn.commit()


def _cleanup_coaching_test_rows(conn, match_ids):
    cur = conn.cursor()
    cur.execute("DELETE FROM replay_engagements WHERE match_id = ANY(%s)", (match_ids,))
    cur.execute("DELETE FROM replay_operator_round_stats WHERE match_id = ANY(%s)", (match_ids,))
    cur.execute("DELETE FROM replay_matches WHERE match_id = ANY(%s)", (match_ids,))
    conn.commit()


POSITION_USERNAME = "PositionUser"


def _insert_rec_parser_match_with_positions(conn, match_id, played_at, map_name, rounds_positions):
    """rounds_positions: list of {username: {"trace": [...], "yaw": [...]}}, one dict per round
    index -- rounds_positions[i] becomes raw_response["rounds"][i]["positions"]["players"].
    Only the "positions" key is populated; everything else in the round dict this feature
    doesn't read is omitted."""
    rounds = [
        {"positions": {"players": [
            {"username": username, "attribution": "binding",
             "trace": data["trace"], "yaw": data["yaw"], "death": None}
            for username, data in round_players.items()
        ]}}
        for round_players in rounds_positions
    ]
    raw_response = {"matchID": match_id, "rounds": rounds}
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO replay_matches
            (match_id, played_at, map, mode, rounds_count, raw_response, source)
        VALUES (%s, %s, %s, 'QuickMatchBomb', %s, %s, 'rec-parser')
        ON CONFLICT (match_id) DO NOTHING
        """,
        (match_id, played_at, map_name, len(rounds), psycopg2.extras.Json(raw_response)),
    )
    conn.commit()


def _insert_positioning_engagement(
    conn, match_id, round_number, player_a, player_b, winner, time_in_seconds,
):
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO replay_engagements
            (match_id, round_number, player_a, player_b, winner, outcome, time_in_seconds)
        VALUES (%s, %s, %s, %s, %s, 'shooter_won_no_return_fire', %s)
        """,
        (match_id, round_number, player_a, player_b, winner, time_in_seconds),
    )
    conn.commit()


def _holding_trace():
    return [(10.0, 0.0, 0.0, 0.0), (9.5, 0.02, 0.01, 0.0)]


def _swinging_trace():
    return [(10.0, 0.0, 0.0, 0.0), (9.5, 3.0, 4.0, 0.0)]


def _swinging_yaw():
    return [(10.0, 0.0), (9.7, 90.0), (9.4, 180.0)]


def test_get_coaching_signals_positioning_approach_buckets_hold_vs_swing(db_conn):
    # MIN_COACHING_ROUNDS gate: 10 throwaway r6data-sourced rounds, unrelated to positioning.
    round_stat_match_ids = [f"pos-roundstat-{i}" for i in range(10)]
    pos_match_id = "pos-match-happy"
    try:
        for i, mid in enumerate(round_stat_match_ids):
            _insert_replay_match(db_conn, mid, f"2026-06-{i + 1:02d}", "Bank")
            _insert_round_stat(db_conn, mid, POSITION_USERNAME, "Attacker", 25.0)

        # 5 "holding" rounds (0-4), 5 "swinging" rounds (5-9), one PositionUser trace per round.
        rounds_positions = [
            {POSITION_USERNAME: {"trace": _holding_trace(), "yaw": []}} for _ in range(5)
        ] + [
            {POSITION_USERNAME: {"trace": _swinging_trace(), "yaw": _swinging_yaw()}}
            for _ in range(5)
        ]
        _insert_rec_parser_match_with_positions(
            db_conn, pos_match_id, "2026-06-20T00:00:00Z", "Border", rounds_positions,
        )

        # Holding: 4 wins, 1 loss -> 80%. Swinging: 1 win, 4 losses -> 20%. (Mirrors the
        # first_shooter_win_rate happy-path test's asymmetric split for easy verification.)
        engagements = [
            (0, POSITION_USERNAME, "Bot1", POSITION_USERNAME),
            (1, POSITION_USERNAME, "Bot2", POSITION_USERNAME),
            (2, POSITION_USERNAME, "Bot3", POSITION_USERNAME),
            (3, POSITION_USERNAME, "Bot4", POSITION_USERNAME),
            (4, "Bot5", POSITION_USERNAME, "Bot5"),
            (5, "Bot6", POSITION_USERNAME, "Bot6"),
            (6, "Bot7", POSITION_USERNAME, "Bot7"),
            (7, "Bot8", POSITION_USERNAME, "Bot8"),
            (8, "Bot9", POSITION_USERNAME, "Bot9"),
            (9, POSITION_USERNAME, "Bot10", POSITION_USERNAME),
        ]
        for round_number, player_a, player_b, winner in engagements:
            _insert_positioning_engagement(
                db_conn, pos_match_id, round_number, player_a, player_b, winner, 5.0,
            )

        result = replay_ingest.get_coaching_signals(POSITION_USERNAME)

        assert result["positioning_approach"] == {
            "holding": {"win_rate": 80.0, "engagements": 5},
            "swinging": {"win_rate": 20.0, "engagements": 5},
        }
    finally:
        _cleanup_coaching_test_rows(db_conn, round_stat_match_ids + [pos_match_id])


def test_get_coaching_signals_positioning_approach_none_below_minimum_engagements(db_conn):
    round_stat_match_ids = [f"pos-gap-roundstat-{i}" for i in range(10)]
    pos_match_id = "pos-match-gap"
    try:
        for i, mid in enumerate(round_stat_match_ids):
            _insert_replay_match(db_conn, mid, f"2026-06-{i + 1:02d}", "Bank")
            _insert_round_stat(db_conn, mid, "GapPositionUser", "Attacker", 25.0)

        # 5 holding rounds meet the minimum, but only 3 swinging rounds -- below
        # MIN_ENGAGEMENTS_FOR_POSITIONING, so the whole signal must be None.
        rounds_positions = [
            {"GapPositionUser": {"trace": _holding_trace(), "yaw": []}} for _ in range(5)
        ] + [
            {"GapPositionUser": {"trace": _swinging_trace(), "yaw": _swinging_yaw()}}
            for _ in range(3)
        ]
        _insert_rec_parser_match_with_positions(
            db_conn, pos_match_id, "2026-06-20T00:00:00Z", "Border", rounds_positions,
        )
        for round_number in range(5):
            _insert_positioning_engagement(
                db_conn, pos_match_id, round_number,
                "GapPositionUser", f"Bot{round_number}", "GapPositionUser", 5.0,
            )
        for round_number in range(5, 8):
            _insert_positioning_engagement(
                db_conn, pos_match_id, round_number,
                f"Bot{round_number}", "GapPositionUser", f"Bot{round_number}", 5.0,
            )

        result = replay_ingest.get_coaching_signals("GapPositionUser")

        assert result["positioning_approach"] is None
    finally:
        _cleanup_coaching_test_rows(db_conn, round_stat_match_ids + [pos_match_id])


def test_get_coaching_signals_returns_none_below_minimum_total_rounds(db_conn):
    match_ids = ["coach-sparse-1", "coach-sparse-2", "coach-sparse-3"]
    try:
        for i, match_id in enumerate(match_ids):
            _insert_replay_match(db_conn, match_id, f"2026-02-{i + 1:02d}", "Bank")
            _insert_round_stat(db_conn, match_id, "SparseUser", "Attacker", 25.0)

        assert replay_ingest.get_coaching_signals("SparseUser") is None
    finally:
        _cleanup_coaching_test_rows(db_conn, match_ids)


def test_get_coaching_signals_full_happy_path_all_signals_present(db_conn):
    match_ids = [f"coach-happy-{i}" for i in range(10)]
    # Attacker rounds (matches 0-5): accuracy [10,10,10,30,30,30] -> avg 20.0; first-half avg 10
    # vs second-half avg 30 -> "improving". Matches 0-2 on Bank, 3-5 on Clubhouse.
    attacker_accuracy = [10.0, 10.0, 10.0, 30.0, 30.0, 30.0]
    attacker_maps = ["Bank", "Bank", "Bank", "Clubhouse", "Clubhouse", "Clubhouse"]
    # Defender rounds (matches 6-9): accuracy all 50.0 -> avg 50.0, flat -> "stable". All on Oregon.
    defender_accuracy = [50.0, 50.0, 50.0, 50.0]

    try:
        for i in range(6):
            _insert_replay_match(db_conn, match_ids[i], f"2026-01-{i + 1:02d}", attacker_maps[i])
            _insert_round_stat(db_conn, match_ids[i], COACH_USERNAME, "Attacker", attacker_accuracy[i])
        for i in range(6, 10):
            _insert_replay_match(db_conn, match_ids[i], f"2026-01-{i + 1:02d}", "Oregon")
            _insert_round_stat(db_conn, match_ids[i], COACH_USERNAME, "Defender", defender_accuracy[i - 6])

        # 5 engagements where CoachTestUser fired first (4 wins, 1 loss -> 80% win rate).
        _insert_engagement(db_conn, match_ids[0], COACH_USERNAME, "Bot1", COACH_USERNAME, COACH_USERNAME)
        _insert_engagement(db_conn, match_ids[0], COACH_USERNAME, "Bot2", COACH_USERNAME, COACH_USERNAME)
        _insert_engagement(db_conn, match_ids[0], COACH_USERNAME, "Bot3", COACH_USERNAME, COACH_USERNAME)
        _insert_engagement(db_conn, match_ids[0], COACH_USERNAME, "Bot4", COACH_USERNAME, COACH_USERNAME)
        _insert_engagement(db_conn, match_ids[0], "Bot5", COACH_USERNAME, COACH_USERNAME, "Bot5")
        # 5 engagements where CoachTestUser did NOT fire first (1 win, 4 losses -> 20% win rate).
        _insert_engagement(db_conn, match_ids[0], "Bot6", COACH_USERNAME, "Bot6", "Bot6")
        _insert_engagement(db_conn, match_ids[0], "Bot7", COACH_USERNAME, "Bot7", "Bot7")
        _insert_engagement(db_conn, match_ids[0], "Bot8", COACH_USERNAME, "Bot8", "Bot8")
        _insert_engagement(db_conn, match_ids[0], "Bot9", COACH_USERNAME, "Bot9", "Bot9")
        _insert_engagement(db_conn, match_ids[0], COACH_USERNAME, "Bot10", "Bot10", COACH_USERNAME)

        result = replay_ingest.get_coaching_signals(COACH_USERNAME)

        assert result["total_rounds"] == 10
        assert result["shot_accuracy"]["Attacker"] == {"average": 20.0, "trend": "improving", "rounds": 6}
        assert result["shot_accuracy"]["Defender"] == {"average": 50.0, "trend": "stable", "rounds": 4}
        assert result["first_shooter_win_rate"] == {
            "first_shooter": {"win_rate": 80.0, "engagements": 5},
            "not_first_shooter": {"win_rate": 20.0, "engagements": 5},
        }
        # Issue #282: the entry now also carries the composite score and its inputs.
        assert result["weakest_map"] == {
            "map": "Bank", "accuracy": 10.0, "rounds": 3,
            "win_rate": None, "matches": 0, "score": 39.87}
        # Issue #206: #138's ranked-all-maps acceptance criterion never shipped -- weakest_map
        # stayed the single worst map for narration/backward compat, but the frontend needs
        # every qualifying map, weakest first, to chart a ranked bars card instead of one
        # unactionable data point. Ordering is the composite score since issue #282; these
        # fixtures have no resolvable results, so accuracy still decides it here.
        assert [(e["map"], e["accuracy"], e["rounds"]) for e in result["map_accuracy"]] == [
            ("Bank", 10.0, 3),
            ("Clubhouse", 30.0, 3),
            ("Oregon", 50.0, 4),
        ]
        # Regression guard: this test's engagements are on r6data-sourced matches (no
        # raw_response positions data) -- they must not contribute to positioning_approach.
        assert result["positioning_approach"] is None
    finally:
        _cleanup_coaching_test_rows(db_conn, match_ids)


def test_get_coaching_signals_omits_trend_when_side_below_minimum_rounds(db_conn):
    match_ids = [f"coach-trend-gap-{i}" for i in range(10)]
    try:
        # Attacker: 9 rounds, all 10.0 -> average 10.0, trend "stable" (>= per-side minimum).
        for i in range(9):
            _insert_replay_match(db_conn, match_ids[i], f"2026-03-{i + 1:02d}", "Bank")
            _insert_round_stat(db_conn, match_ids[i], "GapUser", "Attacker", 10.0)
        # Defender: 1 round -> below the per-side minimum, average present, trend None.
        _insert_replay_match(db_conn, match_ids[9], "2026-03-10", "Bank")
        _insert_round_stat(db_conn, match_ids[9], "GapUser", "Defender", 99.0)

        result = replay_ingest.get_coaching_signals("GapUser")

        assert result["shot_accuracy"]["Defender"] == {"average": 99.0, "trend": None, "rounds": 1}
    finally:
        _cleanup_coaching_test_rows(db_conn, match_ids)


def test_get_coaching_signals_first_shooter_win_rate_none_below_minimum_engagements(db_conn):
    match_ids = [f"coach-fewduels-{i}" for i in range(10)]
    try:
        for i in range(10):
            _insert_replay_match(db_conn, match_ids[i], f"2026-04-{i + 1:02d}", "Bank")
            _insert_round_stat(db_conn, match_ids[i], "FewDuelsUser", "Attacker", 25.0)
        # Only 3 engagements where FewDuelsUser fired first -- below the minimum.
        _insert_engagement(db_conn, match_ids[0], "FewDuelsUser", "Bot1", "FewDuelsUser", "FewDuelsUser")
        _insert_engagement(db_conn, match_ids[0], "FewDuelsUser", "Bot2", "FewDuelsUser", "FewDuelsUser")
        _insert_engagement(db_conn, match_ids[0], "FewDuelsUser", "Bot3", "FewDuelsUser", "FewDuelsUser")

        result = replay_ingest.get_coaching_signals("FewDuelsUser")

        assert result["first_shooter_win_rate"] is None
    finally:
        _cleanup_coaching_test_rows(db_conn, match_ids)


def test_get_coaching_signals_weakest_map_none_when_no_map_meets_minimum_rounds(db_conn):
    match_ids = [f"coach-scattered-{i}" for i in range(10)]
    maps = ["Bank", "Bank", "Clubhouse", "Clubhouse", "Oregon", "Oregon",
            "Chalet", "Chalet", "Kafe", "Kafe"]
    try:
        for i in range(10):
            _insert_replay_match(db_conn, match_ids[i], f"2026-05-{i + 1:02d}", maps[i])
            _insert_round_stat(db_conn, match_ids[i], "ScatteredUser", "Attacker", 25.0)

        result = replay_ingest.get_coaching_signals("ScatteredUser")

        assert result["weakest_map"] is None
        assert result["map_accuracy"] == []
    finally:
        _cleanup_coaching_test_rows(db_conn, match_ids)


def test_get_coaching_signals_map_accuracy_ranks_every_qualifying_map(db_conn):
    match_ids = [f"coach-ranked-maps-{i}" for i in range(10)]
    # Three maps meeting MIN_ROUNDS_PER_MAP=3 (Kafe worst, Oregon best), and >= the
    # MIN_COACHING_ROUNDS=10 total-rounds gate for get_coaching_signals() to return at all.
    maps = ["Kafe", "Kafe", "Kafe", "Bank", "Bank", "Bank", "Oregon", "Oregon", "Oregon", "Oregon"]
    accuracy = [10.0, 10.0, 10.0, 25.0, 25.0, 25.0, 60.0, 60.0, 60.0, 60.0]
    try:
        for i in range(10):
            _insert_replay_match(db_conn, match_ids[i], f"2026-06-{i + 1:02d}", maps[i])
            _insert_round_stat(db_conn, match_ids[i], "RankedMapsUser", "Attacker", accuracy[i])

        result = replay_ingest.get_coaching_signals("RankedMapsUser")

        assert [m["map"] for m in result["map_accuracy"]] == ["Kafe", "Bank", "Oregon"]
        assert result["weakest_map"] == result["map_accuracy"][0]
    finally:
        _cleanup_coaching_test_rows(db_conn, match_ids)


def test_get_coaching_signals_first_shooter_win_rate_excludes_unknown_first_shooter(db_conn):
    # Regression guard for the honesty-guard bug (issue #58 follow-up): engagements whose
    # first_shooter is NULL (shot telemetry provably missing for the killer) must land in
    # NEITHER the first_shooter nor not_first_shooter bucket -- an unknown must never be
    # silently counted as "did not fire first". This mirrors
    # test_get_coaching_signals_full_happy_path_all_signals_present's engagement setup exactly,
    # then adds NULL-first_shooter engagements (some the user wins, some they lose) and asserts
    # the win rates/counts are IDENTICAL to the happy-path result.
    match_ids = [f"coach-unknown-fs-{i}" for i in range(10)]
    try:
        for i in range(6):
            _insert_replay_match(db_conn, match_ids[i], f"2026-06-{i + 1:02d}", "Bank")
            _insert_round_stat(db_conn, match_ids[i], COACH_USERNAME, "Attacker", 25.0)
        for i in range(6, 10):
            _insert_replay_match(db_conn, match_ids[i], f"2026-06-{i + 1:02d}", "Oregon")
            _insert_round_stat(db_conn, match_ids[i], COACH_USERNAME, "Defender", 25.0)

        # 5 engagements where CoachTestUser fired first (4 wins, 1 loss -> 80% win rate).
        _insert_engagement(db_conn, match_ids[0], COACH_USERNAME, "Bot1", COACH_USERNAME, COACH_USERNAME)
        _insert_engagement(db_conn, match_ids[0], COACH_USERNAME, "Bot2", COACH_USERNAME, COACH_USERNAME)
        _insert_engagement(db_conn, match_ids[0], COACH_USERNAME, "Bot3", COACH_USERNAME, COACH_USERNAME)
        _insert_engagement(db_conn, match_ids[0], COACH_USERNAME, "Bot4", COACH_USERNAME, COACH_USERNAME)
        _insert_engagement(db_conn, match_ids[0], "Bot5", COACH_USERNAME, COACH_USERNAME, "Bot5")
        # 5 engagements where CoachTestUser did NOT fire first (1 win, 4 losses -> 20% win rate).
        _insert_engagement(db_conn, match_ids[0], "Bot6", COACH_USERNAME, "Bot6", "Bot6")
        _insert_engagement(db_conn, match_ids[0], "Bot7", COACH_USERNAME, "Bot7", "Bot7")
        _insert_engagement(db_conn, match_ids[0], "Bot8", COACH_USERNAME, "Bot8", "Bot8")
        _insert_engagement(db_conn, match_ids[0], "Bot9", COACH_USERNAME, "Bot9", "Bot9")
        _insert_engagement(db_conn, match_ids[0], COACH_USERNAME, "Bot10", "Bot10", COACH_USERNAME)

        # Extra engagements with first_shooter == NULL (unknown -- shot telemetry provably
        # missing for the killer, honesty guard from issue #58). These involve the user both
        # as winner and as loser, and must not shift either bucket's counts or win rates.
        _insert_engagement(db_conn, match_ids[0], COACH_USERNAME, "BotU1", None, COACH_USERNAME)
        _insert_engagement(db_conn, match_ids[0], COACH_USERNAME, "BotU2", None, "BotU2")
        _insert_engagement(db_conn, match_ids[0], "BotU3", COACH_USERNAME, None, COACH_USERNAME)
        _insert_engagement(db_conn, match_ids[0], "BotU4", COACH_USERNAME, None, "BotU4")

        result = replay_ingest.get_coaching_signals(COACH_USERNAME)

        assert result["first_shooter_win_rate"] == {
            "first_shooter": {"win_rate": 80.0, "engagements": 5},
            "not_first_shooter": {"win_rate": 20.0, "engagements": 5},
        }
    finally:
        _cleanup_coaching_test_rows(db_conn, match_ids)


def test_get_coaching_signals_matches_username_case_insensitively(db_conn):
    match_ids = [f"coach-case-{i}" for i in range(10)]
    try:
        for i in range(10):
            _insert_replay_match(db_conn, match_ids[i], f"2026-06-{i + 1:02d}", "Bank")
            _insert_round_stat(db_conn, match_ids[i], "MixedCaseUser", "Attacker", 25.0)

        result = replay_ingest.get_coaching_signals("mixedcaseuser")

        assert result is not None
        assert result["total_rounds"] == 10
    finally:
        _cleanup_coaching_test_rows(db_conn, match_ids)


def test_get_coaching_signals_returns_none_on_db_error(monkeypatch):
    def raise_db_error():
        raise Exception("DB down")
    monkeypatch.setattr(replay_ingest, "get_conn", raise_db_error)

    assert replay_ingest.get_coaching_signals("AnyUser") is None


def test_ingest_one_folder_local_writes_the_derived_blue_orange_score(
    tmp_path, monkeypatch, db_conn
):
    # REWRITTEN for issue #177. This test previously asserted that a re-ingestion left
    # blue_score/orange_score untouched, on the premise that "r6-rec-parser can't determine
    # blue_score/orange_score". That premise is false: teams[].score on the last round carries
    # them, verified across all 35 live matches. The old insert omitted the columns entirely,
    # which is why every match sat at NULL and the match-detail FINAL tile rendered as a dash.
    # A derived score now wins over whatever was stored.
    folder = tmp_path / "Match-test-fixture-score"
    folder.mkdir()
    (folder / "Match-test-fixture-score-R01.rec").write_bytes(b"fake")

    _cleanup_test_rows(db_conn, folder.name)
    try:
        cur = db_conn.cursor()
        cur.execute(
            "INSERT INTO replay_matches (match_id, blue_score, orange_score, source) "
            "VALUES (%s, 7, 3, 'rec-parser')",
            (TEST_MATCH_ID,),
        )
        db_conn.commit()

        fake_match = _local_match([_local_round()])  # YOUR TEAM 1 - ENEMY TEAM 0
        monkeypatch.setattr(
            replay_ingest.rec_parser_client, "parse_match_local", lambda f: fake_match
        )
        replay_ingest._ingest_one_folder(db_conn, folder)

        cur.execute(
            "SELECT blue_score, orange_score, map FROM replay_matches WHERE match_id = %s",
            (TEST_MATCH_ID,),
        )
        blue, orange, map_name = cur.fetchone()
        assert (blue, orange) == (1, 0)      # derived from the last round, replacing the stale 7-3
        assert map_name == "Border"          # other columns still update normally (#169: resolved)
    finally:
        _cleanup_test_rows(db_conn, folder.name)


def test_ingest_one_folder_local_keeps_existing_score_when_none_can_be_derived(
    tmp_path, monkeypatch, db_conn
):
    # The protective half of the rewritten test above, kept as real tested behavior rather
    # than a side effect of omitting the columns. When this parse yields no derivable score
    # (unrecognized team names here), the ON CONFLICT clause COALESCEs, so an existing score
    # survives instead of being clobbered to NULL.
    folder = tmp_path / "Match-test-fixture-noscore"
    folder.mkdir()
    (folder / "Match-test-fixture-noscore-R01.rec").write_bytes(b"fake")

    _cleanup_test_rows(db_conn, folder.name)
    try:
        cur = db_conn.cursor()
        cur.execute(
            "INSERT INTO replay_matches (match_id, blue_score, orange_score, source) "
            "VALUES (%s, 7, 3, 'rec-parser')",
            (TEST_MATCH_ID,),
        )
        db_conn.commit()

        unscorable = _local_round()
        unscorable["teams"] = [{"name": "TEAM A", "score": 5, "role": "Attack"},
                               {"name": "TEAM B", "score": 3, "role": "Defense"}]
        monkeypatch.setattr(
            replay_ingest.rec_parser_client,
            "parse_match_local",
            lambda f: _local_match([unscorable]),
        )
        replay_ingest._ingest_one_folder(db_conn, folder)

        cur.execute(
            "SELECT blue_score, orange_score FROM replay_matches WHERE match_id = %s",
            (TEST_MATCH_ID,),
        )
        assert cur.fetchone() == (7, 3)      # preserved, not clobbered to NULL
    finally:
        _cleanup_test_rows(db_conn, folder.name)


# The tests below exercise get_match_history() (match history routing), reusing the module-level
# db_conn fixture. Uses its own test username/match IDs, distinct from COACH_USERNAME's fixtures
# above, so the two test groups never interfere.

MATCH_HISTORY_USERNAME = "TestPlayer99"
MATCH_HISTORY_IDS = ["test-mh-1", "test-mh-2", "test-mh-3"]


def _insert_match_history_fixture(conn, match_id, played_at, map_name, mode, blue_score,
                                   orange_score, kills, deaths, shots_fired, shots_hit,
                                   match_type=None):
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO replay_matches
            (match_id, played_at, map, mode, match_type, rounds_count, blue_score, orange_score)
        VALUES (%s, %s, %s, %s, %s, 1, %s, %s)
        ON CONFLICT (match_id) DO NOTHING
        """,
        (match_id, played_at, map_name, mode, match_type, blue_score, orange_score),
    )
    accuracy = round(shots_hit / shots_fired * 100, 2) if shots_fired else None
    cur.execute(
        """
        INSERT INTO replay_operator_round_stats
            (match_id, round_number, username, operator, side, shots_fired, shots_hit,
             shot_accuracy_pct, kills, deaths)
        VALUES (%s, 0, %s, 'Ash', 'Attacker', %s, %s, %s, %s, %s)
        """,
        (match_id, MATCH_HISTORY_USERNAME, shots_fired, shots_hit, accuracy, kills, deaths),
    )
    conn.commit()


def _cleanup_match_history_rows(conn, match_ids):
    cur = conn.cursor()
    cur.execute("DELETE FROM replay_operator_round_stats WHERE match_id = ANY(%s)", (match_ids,))
    cur.execute("DELETE FROM replay_matches WHERE match_id = ANY(%s)", (match_ids,))
    conn.commit()


@pytest.fixture
def match_history_fixture(db_conn):
    # mode is gamemode.name (objective type); match_type is matchType.name (playlist) -- test-mh-2
    # deliberately has mode="Bomb" (no "ranked" substring anywhere) and match_type="Ranked", to
    # mirror real r6-rec-parser data and catch a regression back to filtering on `mode`.
    _cleanup_match_history_rows(db_conn, MATCH_HISTORY_IDS)
    _insert_match_history_fixture(
        db_conn, "test-mh-1", "2026-01-01T00:00:00Z", "Oregon", "QuickMatchBomb",
        4, 3, kills=3, deaths=1, shots_fired=50, shots_hit=25, match_type="QuickMatch",
    )
    _insert_match_history_fixture(
        db_conn, "test-mh-2", "2026-01-02T00:00:00Z", "Chalet", "Bomb",
        5, 2, kills=5, deaths=2, shots_fired=80, shots_hit=40, match_type="Ranked",
    )
    _insert_match_history_fixture(
        db_conn, "test-mh-3", "2026-01-03T00:00:00Z", "Bank", "QuickMatchBomb",
        2, 6, kills=1, deaths=4, shots_fired=30, shots_hit=9, match_type="QuickMatch",
    )
    yield db_conn
    _cleanup_match_history_rows(db_conn, MATCH_HISTORY_IDS)


def test_get_match_history_defaults_to_all_matches_desc_by_played_at(match_history_fixture):
    rows = replay_ingest.get_match_history(MATCH_HISTORY_USERNAME, None, None)
    assert [r["match_id"] for r in rows] == ["test-mh-3", "test-mh-2", "test-mh-1"]
    assert rows[0]["blue_score"] == 2
    assert rows[0]["orange_score"] == 6
    assert rows[0]["kills"] == 1
    assert rows[0]["deaths"] == 4
    assert rows[0]["shot_accuracy_pct"] == 30.0
    assert isinstance(rows[0]["shot_accuracy_pct"], float)


def test_get_match_history_limits_to_n(match_history_fixture):
    rows = replay_ingest.get_match_history(MATCH_HISTORY_USERNAME, 2, None)
    assert [r["match_id"] for r in rows] == ["test-mh-3", "test-mh-2"]


def test_get_match_history_filters_by_known_mode(match_history_fixture):
    # Regression: test-mh-2's `mode` column is "Bomb" (no "ranked" substring) -- this must match
    # via match_type="Ranked", not by accidentally matching against `mode`.
    rows = replay_ingest.get_match_history(MATCH_HISTORY_USERNAME, None, "ranked")
    assert [r["match_id"] for r in rows] == ["test-mh-2"]


def test_get_match_history_unrecognized_mode_applies_no_filter(match_history_fixture):
    rows = replay_ingest.get_match_history(MATCH_HISTORY_USERNAME, None, "banana")
    assert len(rows) == 3


def test_get_match_history_no_matches_for_unknown_player(match_history_fixture):
    rows = replay_ingest.get_match_history("NobodyEverPlayedThis", None, None)
    assert rows == []


def test_get_match_history_filters_by_map_name(match_history_fixture):
    rows = replay_ingest.get_match_history(MATCH_HISTORY_USERNAME, None, None, map="Bank")
    assert [r["match_id"] for r in rows] == ["test-mh-3"]


def test_get_match_history_map_filter_is_case_insensitive(match_history_fixture):
    rows = replay_ingest.get_match_history(MATCH_HISTORY_USERNAME, None, None, map="oregon")
    assert [r["match_id"] for r in rows] == ["test-mh-1"]


def test_get_match_history_unknown_map_returns_no_matches(match_history_fixture):
    # Issue #204: a named map that doesn't match any ingested match must return an empty
    # result, never silently drop the filter and fall through to the most recent match on a
    # different map -- that silent substitution was the original bug.
    rows = replay_ingest.get_match_history(MATCH_HISTORY_USERNAME, None, None, map="Skyscraper")
    assert rows == []


def test_get_match_history_username_case_insensitive(match_history_fixture):
    rows = replay_ingest.get_match_history(MATCH_HISTORY_USERNAME.lower(), None, None)
    assert len(rows) == 3


def _set_raw_response_last_round(conn, match_id, my_score, other_score, team_index=0):
    """Stores a minimal raw_response whose last round lets _player_won resolve the fixture
    player's own result: two teams with the given scores, the player on team_index."""
    teams = [{"score": None}, {"score": None}]
    teams[team_index]["score"] = my_score
    teams[1 - team_index]["score"] = other_score
    raw = {"rounds": [{
        "teams": teams,
        "players": [{"username": MATCH_HISTORY_USERNAME, "teamIndex": team_index}],
    }]}
    cur = conn.cursor()
    cur.execute("UPDATE replay_matches SET raw_response = %s WHERE match_id = %s",
                (psycopg2.extras.Json(raw), match_id))
    conn.commit()


def _round(scores, username=None, team_index=0):
    rnd = {"teams": [{"score": scores[0]}, {"score": scores[1]}]}
    if username is not None:
        rnd["players"] = [{"username": username, "teamIndex": team_index}]
    return rnd


def test_round_results_derives_per_round_win_loss_from_score_deltas():
    # Issue #143: winner = the team whose cumulative score increased vs the previous round.
    # teams[].won is deliberately not used -- unreliable (see _final_score).
    match_json = {"rounds": [
        _round([1, 0], "P1", team_index=0),   # P1's team wins round 0
        _round([1, 1], "P1", team_index=0),   # P1's team loses round 1
        _round([2, 1], "p1", team_index=0),   # case-insensitive username match
    ]}
    assert replay_ingest._round_results(match_json, "P1") == {0: True, 1: False, 2: True}


def test_round_results_unresolvable_rounds_are_none_not_guessed():
    match_json = {"rounds": [
        _round([1, 0]),                        # player absent from players[]
        _round([1, 1], "P1", team_index=5),    # teamIndex out of range
        _round([None, 2], "P1"),               # missing score
        _round([3, 3], "P1"),                  # double increment vs prev valid [1,1]: not one winner
    ]}
    assert replay_ingest._round_results(match_json, "P1") == {0: None, 1: None, 2: None, 3: None}


def test_get_match_detail_rounds_carry_round_won(match_history_fixture):
    raw = {"rounds": [_round([1, 0], MATCH_HISTORY_USERNAME, team_index=0)]}
    cur = match_history_fixture.cursor()
    cur.execute("UPDATE replay_matches SET raw_response = %s WHERE match_id = 'test-mh-3'",
                (psycopg2.extras.Json(raw),))
    match_history_fixture.commit()
    detail = replay_ingest.get_match_detail(MATCH_HISTORY_USERNAME)
    assert detail["match_id"] == "test-mh-3"
    assert detail["rounds"][0]["round_won"] is True


def test_get_match_detail_rounds_carry_engagements(match_history_fixture):
    # The fixture's match has no raw_response, so the round has no positions to compute from --
    # the key must still be there, so the card never has to guess whether it was omitted.
    detail = replay_ingest.get_match_detail(MATCH_HISTORY_USERNAME)
    assert all("engagements" in r and isinstance(r["engagements"], list) for r in detail["rounds"])


def _seed_positions_round(conn, players, engagement=True, census=None, parser_version=None):
    """Gives test-mh-3 a raw_response whose round 0 carries the given positions players, plus
    (by default) one stored engagement for that round. Returns nothing; the fixture's
    replay_matches delete cascades the engagement away."""
    raw = {"rounds": [{
        "teams": [{"score": 1}, {"score": 0}],
        "players": [{"username": MATCH_HISTORY_USERNAME, "teamIndex": 0}],
        "positions": {"players": players},
    }]}
    if census is not None:
        raw["rounds"][0]["_census"] = census
    cur = conn.cursor()
    cur.execute("UPDATE replay_matches SET raw_response = %s, source = 'rec-parser', "
                "parser_version = %s WHERE match_id = 'test-mh-3'",
                (psycopg2.extras.Json(raw), parser_version))
    if engagement:
        cur.execute(
            """
            INSERT INTO replay_engagements
                (match_id, round_number, player_a, player_b, time_in_seconds, headshot)
            VALUES ('test-mh-3', 0, %s, 'Mxagic', 1.0, TRUE)
            """,
            (MATCH_HISTORY_USERNAME,))
    conn.commit()


def _two_traced_players():
    return [
        {"username": MATCH_HISTORY_USERNAME,
         "trace": [[2.0, 0.0, 0.0, 0.0], [0.0, 5.0, 0.0, 0.0]],
         "yaw": [[2.0, 0.0]], "death": None},
        {"username": "Mxagic",
         "trace": [[2.0, 10.0, 10.0, 0.0], [1.0, 10.0, 10.0, 0.0]],
         "yaw": [[2.0, 180.0]],
         "death": {"timeSecs": 1.0, "x": 10.0, "y": 10.0, "z": 0.0}},
    ]


def test_get_match_detail_engagements_carry_the_clip_and_facts(match_history_fixture):
    _seed_positions_round(match_history_fixture, _two_traced_players())

    detail = replay_ingest.get_match_detail(MATCH_HISTORY_USERNAME)

    assert detail["match_id"] == "test-mh-3"
    engagements = detail["rounds"][0]["engagements"]
    assert len(engagements) == 1
    e = engagements[0]
    assert e["killer"] == MATCH_HISTORY_USERNAME and e["victim"] == "Mxagic"
    assert e["kill_t"] == 1.0 and e["headshot"] is True
    assert set(e["clip"]) == {"start_t", "end_t"}
    assert e["facts"]["coverage"]["a_trace"] is True


def test_get_match_detail_engagements_equal_the_replay_endpoints(match_history_fixture):
    # ADR-0021's central claim: the card and the clip are built by the same two helpers off the
    # same stored JSON, so their engagement lists are the same list.
    _seed_positions_round(match_history_fixture, _two_traced_players())

    detail = replay_ingest.get_match_detail(MATCH_HISTORY_USERNAME)
    endpoint = replay_positions.get_match_replay("test-mh-3", 0)

    assert endpoint["available"] is True
    assert len(endpoint["engagements"]) == 1
    assert detail["rounds"][0]["engagements"] == endpoint["engagements"]


def test_get_match_detail_rounds_carry_the_replay_origin(match_history_fixture):
    # The card's engagement clocks are countdown values like the kill feed's, which needs the
    # same origin the replay endpoint uses; a round with no readable positions carries None
    # rather than omitting the key.
    _seed_positions_round(match_history_fixture, _two_traced_players())

    detail = replay_ingest.get_match_detail(MATCH_HISTORY_USERNAME)
    endpoint = replay_positions.get_match_replay("test-mh-3", 0)

    assert detail["rounds"][0]["origin"] == endpoint["origin"]
    assert detail["rounds"][0]["origin"] is not None


def test_get_match_detail_rounds_carry_hit_link_coverage(match_history_fixture):
    census = {"shotRays": {"hitLink": {"hitsTotal": 20, "geometric": 14, "timeOnly": 2,
                                       "ambiguous": 0, "noRay": 0, "unlinkedTraced": 0,
                                       "onUnattributedRays": 0}}}
    _seed_positions_round(match_history_fixture, _two_traced_players(), census=census,
                          parser_version="0.4.0")

    detail = replay_ingest.get_match_detail(MATCH_HISTORY_USERNAME)
    endpoint = replay_positions.get_match_replay("test-mh-3", 0)

    assert detail["rounds"][0]["hit_link"] == endpoint["hit_link"]
    assert (detail["rounds"][0]["engagements"][0]["facts"]["coverage"]["hit_link_pct"]
            == endpoint["hit_link"]["pct"])


def test_get_match_detail_rounds_round_a_fractional_origin_to_3dp(match_history_fixture):
    # origin is the largest first-trace value across players, straight from the raw parser
    # floats. get_match_replay already rounds it to 3dp, and this card must match it exactly.
    players = _two_traced_players()
    players[0]["trace"][0][0] = 2.0016789

    _seed_positions_round(match_history_fixture, players)

    detail = replay_ingest.get_match_detail(MATCH_HISTORY_USERNAME)
    endpoint = replay_positions.get_match_replay("test-mh-3", 0)

    assert detail["rounds"][0]["origin"] == endpoint["origin"] == 2.002


def test_get_match_detail_round_without_raw_data_carries_a_null_origin(match_history_fixture):
    detail = replay_ingest.get_match_detail(MATCH_HISTORY_USERNAME)

    assert all("origin" in r for r in detail["rounds"])
    assert all(r["origin"] is None for r in detail["rounds"])


def test_get_match_detail_survives_a_round_whose_positions_cannot_be_read(match_history_fixture):
    # A trace entry with no values raises out of round_players_for_facts. Before per-round
    # containment that reached get_match_detail's outer except and nulled the whole match card,
    # losing a scoreboard that has nothing to do with positions.
    _seed_positions_round(match_history_fixture, [
        {"username": MATCH_HISTORY_USERNAME, "trace": [[]], "yaw": [], "death": None},
    ])

    detail = replay_ingest.get_match_detail(MATCH_HISTORY_USERNAME)

    assert detail is not None
    assert detail["match_id"] == "test-mh-3"
    assert detail["rounds"][0]["engagements"] == []
    assert [p["username"] for p in detail["rounds"][0]["attack"]] == [MATCH_HISTORY_USERNAME]
    assert detail["rounds"][0]["attack"][0]["kills"] == 1


def test_get_match_history_derives_won_from_stored_raw_response(match_history_fixture):
    # Issue #140: each history row carries the player's own win/loss, derived from the stored
    # raw_response's last round exactly like get_match_detail does -- never from blue/orange
    # scores, which are keyed to the recording client's team, not the asked player's.
    _set_raw_response_last_round(match_history_fixture, "test-mh-3", 2, 6)
    _set_raw_response_last_round(match_history_fixture, "test-mh-2", 5, 2, team_index=1)
    rows = replay_ingest.get_match_history(MATCH_HISTORY_USERNAME, None, None)
    by_id = {r["match_id"]: r for r in rows}
    assert by_id["test-mh-3"]["won"] is False
    assert by_id["test-mh-2"]["won"] is True
    # test-mh-1 has no raw_response stored (pre-v3.18 ingestion) -- unknown, not a guess.
    assert by_id["test-mh-1"]["won"] is None


def test_get_match_history_zero_n_applies_no_limit(match_history_fixture):
    rows = replay_ingest.get_match_history(MATCH_HISTORY_USERNAME, 0, None)
    assert [r["match_id"] for r in rows] == ["test-mh-3", "test-mh-2", "test-mh-1"]


def test_get_match_history_negative_n_applies_no_limit(match_history_fixture):
    rows = replay_ingest.get_match_history(MATCH_HISTORY_USERNAME, -1, None)
    assert [r["match_id"] for r in rows] == ["test-mh-3", "test-mh-2", "test-mh-1"]


def test_get_match_history_non_int_n_applies_no_limit(match_history_fixture):
    rows = replay_ingest.get_match_history(MATCH_HISTORY_USERNAME, "2", None)
    assert [r["match_id"] for r in rows] == ["test-mh-3", "test-mh-2", "test-mh-1"]


def test_get_match_history_filters_by_date_range(match_history_fixture):
    date_range = (datetime(2026, 1, 2, tzinfo=timezone.utc), datetime(2026, 1, 3, tzinfo=timezone.utc))
    rows = replay_ingest.get_match_history(MATCH_HISTORY_USERNAME, None, None, date_range=date_range)
    assert [r["match_id"] for r in rows] == ["test-mh-2"]


def test_get_match_history_date_range_with_no_matches_returns_empty(match_history_fixture):
    date_range = (datetime(2020, 1, 1, tzinfo=timezone.utc), datetime(2020, 1, 2, tzinfo=timezone.utc))
    rows = replay_ingest.get_match_history(MATCH_HISTORY_USERNAME, None, None, date_range=date_range)
    assert rows == []


def test_get_match_detail_date_range_filter_picks_the_match_in_range(match_history_fixture):
    date_range = (datetime(2026, 1, 2, tzinfo=timezone.utc), datetime(2026, 1, 3, tzinfo=timezone.utc))
    detail = replay_ingest.get_match_detail(MATCH_HISTORY_USERNAME, date_range=date_range)
    assert detail is not None
    assert detail["match_id"] == "test-mh-2"


def test_get_match_detail_date_range_with_no_matches_returns_none(match_history_fixture):
    date_range = (datetime(2020, 1, 1, tzinfo=timezone.utc), datetime(2020, 1, 2, tzinfo=timezone.utc))
    assert replay_ingest.get_match_detail(MATCH_HISTORY_USERNAME, date_range=date_range) is None


def test_get_match_detail_offset_picks_the_nth_most_recent_match(match_history_fixture):
    # test-mh-3 (2026-01-03) is offset 0 (most recent); test-mh-2 (2026-01-02) is offset 1.
    detail = replay_ingest.get_match_detail(MATCH_HISTORY_USERNAME, offset=1)
    assert detail is not None
    assert detail["match_id"] == "test-mh-2"


def test_get_match_detail_offset_beyond_available_matches_returns_none(match_history_fixture):
    assert replay_ingest.get_match_detail(MATCH_HISTORY_USERNAME, offset=10) is None


def test_get_match_detail_offset_zero_matches_default_behavior(match_history_fixture):
    detail = replay_ingest.get_match_detail(MATCH_HISTORY_USERNAME, offset=0)
    assert detail["match_id"] == "test-mh-3"


# The tests below exercise sync_replays_with_progress()'s progress-reporting contract. Unlike
# _ingest_one_folder's tests above (which hit the real local Postgres to exercise a genuine
# schema round-trip), these fake out get_conn() entirely -- the single JOIN SELECT
# sync_replays_with_progress() issues (folder_name -> stored parser_version, via
# ingested_replays LEFT JOIN replay_matches) is the only DB interaction on this path, and
# faking it keeps these tests fast and independent of DB state.

class _FakeCursor:
    """Answers the folder_name/parser_version JOIN SELECT sync_replays_with_progress() issues;
    everything else (INSERT/commit) is a no-op."""

    def __init__(self, stored_versions):
        self._stored_versions = stored_versions
        self._last_query_kind = None

    def execute(self, query, params=None):
        normalized = " ".join(query.split())
        if "LEFT JOIN replay_matches" in normalized:
            self._last_query_kind = "stored_versions"
        else:
            self._last_query_kind = "other"

    def fetchone(self):
        return None

    def fetchall(self):
        if self._last_query_kind == "stored_versions":
            return list(self._stored_versions.items())
        return []


class _FakeConn:
    def __init__(self, stored_versions=None):
        self._cursor = _FakeCursor(stored_versions or {})

    def cursor(self):
        return self._cursor

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


def _make_match_folder(base, name):
    folder = base / name
    folder.mkdir()
    (folder / f"{name}-R01.rec").write_bytes(b"fake")
    return folder


def test_sync_with_progress_reports_planning_then_per_folder(tmp_path, monkeypatch):
    _make_match_folder(tmp_path, "Match-A")
    _make_match_folder(tmp_path, "Match-B")

    calls = []
    monkeypatch.setattr(replay_ingest, "_ingest_one_folder", lambda conn, folder: 7)
    monkeypatch.setattr(replay_ingest.rec_parser_client, "current_parser_version", lambda: "0.2.0")
    # stored_versions is empty -- neither folder has a replay_matches row yet, so both mismatch
    # current_version and get the "ingest" action.
    monkeypatch.setattr(replay_ingest, "get_conn", lambda: _FakeConn(stored_versions={}))

    replay_ingest.sync_replays_with_progress(str(tmp_path), calls.append)

    assert calls[0] == {"matches_done": 0, "matches_total": 2, "rounds_ingested": 0}
    assert calls[1] == {"matches_done": 1, "matches_total": 2, "rounds_ingested": 7}
    assert calls[2] == {"matches_done": 2, "matches_total": 2, "rounds_ingested": 14}


def test_sync_with_progress_skips_up_to_date_folder(tmp_path, monkeypatch):
    _make_match_folder(tmp_path, "Match-A")
    _make_match_folder(tmp_path, "Match-B")

    calls = []
    monkeypatch.setattr(replay_ingest, "_ingest_one_folder", lambda conn, folder: 7)
    monkeypatch.setattr(replay_ingest.rec_parser_client, "current_parser_version", lambda: "0.2.0")
    # Match-A is already stored at the current version -- it must be excluded from the plan
    # entirely (not even reported as an "ingest" action), while Match-B (stale) still ingests.
    monkeypatch.setattr(
        replay_ingest, "get_conn",
        lambda: _FakeConn(stored_versions={"Match-A": "0.2.0", "Match-B": "0.1.0"}),
    )

    replay_ingest.sync_replays_with_progress(str(tmp_path), calls.append)

    assert calls[0] == {"matches_done": 0, "matches_total": 1, "rounds_ingested": 0}
    assert calls[1] == {"matches_done": 1, "matches_total": 1, "rounds_ingested": 7}


def test_sync_with_progress_never_raises_even_if_callback_raises(tmp_path):
    def bad_cb(p):
        raise RuntimeError("boom")

    # tmp_path has no Match-* subfolders, so scan_match_folders() returns [] and the function
    # takes the empty-folders early-return path -- no DB access needed to exercise this.
    replay_ingest.sync_replays_with_progress(str(tmp_path), bad_cb)  # must not raise


def test_sync_replays_with_progress_runs_rank_enrichment_after_ingestion(monkeypatch, tmp_path):
    fake_folder = tmp_path / "fake-match"
    fake_folder.mkdir()

    monkeypatch.setattr(replay_ingest, "scan_match_folders", lambda p: [fake_folder])
    monkeypatch.setattr(replay_ingest, "_stored_versions", lambda cur: {})
    monkeypatch.setattr(replay_ingest.rec_parser_client, "current_parser_version", lambda: "0.2.0")
    monkeypatch.setattr(
        replay_ingest, "plan_ingestion",
        lambda folders, stored, current: [{"folder": fake_folder}],
    )
    monkeypatch.setattr(replay_ingest, "_ingest_one_folder", lambda conn, folder: 0)

    calls = []
    monkeypatch.setattr(replay_ingest.rank_enrichment, "enrich_ranks", lambda: calls.append(1))

    replay_ingest.sync_replays_with_progress(str(tmp_path), lambda p: None)

    assert calls == [1]


def test_sync_replays_with_progress_ingestion_unaffected_by_enrichment_failure(monkeypatch, tmp_path):
    fake_folder = tmp_path / "fake-match"
    fake_folder.mkdir()

    monkeypatch.setattr(replay_ingest, "scan_match_folders", lambda p: [fake_folder])
    monkeypatch.setattr(replay_ingest, "_stored_versions", lambda cur: {})
    monkeypatch.setattr(replay_ingest.rec_parser_client, "current_parser_version", lambda: "0.2.0")
    monkeypatch.setattr(
        replay_ingest, "plan_ingestion",
        lambda folders, stored, current: [{"folder": fake_folder}],
    )
    ingested = []
    monkeypatch.setattr(replay_ingest, "_ingest_one_folder",
                         lambda conn, folder: ingested.append(1) or 3)

    def raise_enrich():
        raise RuntimeError("r6data down")

    monkeypatch.setattr(replay_ingest.rank_enrichment, "enrich_ranks", raise_enrich)

    reports = []
    replay_ingest.sync_replays_with_progress(str(tmp_path), lambda p: reports.append(p))

    assert ingested == [1]
    # The final ingestion-count report is now second-to-last: Task 11 inserts an additional
    # {"phase": "enriching"} report between the end of the ingestion loop and enrich_ranks(),
    # which is what this test still confirms runs (and fails) without disturbing it.
    assert reports[-2] == {"matches_done": 1, "matches_total": 1, "rounds_ingested": 3}
    assert reports[-1] == {"phase": "enriching"}


def test_sync_replays_with_progress_skips_enrichment_when_no_folders(monkeypatch, tmp_path):
    monkeypatch.setattr(replay_ingest, "scan_match_folders", lambda p: [])
    calls = []
    monkeypatch.setattr(replay_ingest.rank_enrichment, "enrich_ranks", lambda: calls.append(1))

    replay_ingest.sync_replays_with_progress(str(tmp_path), lambda p: None)

    assert calls == []


def test_sync_replays_with_progress_reports_enriching_phase_before_enrichment(monkeypatch, tmp_path):
    fake_folder = tmp_path / "fake-match"
    fake_folder.mkdir()

    monkeypatch.setattr(replay_ingest, "scan_match_folders", lambda p: [fake_folder])
    monkeypatch.setattr(replay_ingest, "_stored_versions", lambda cur: {})
    monkeypatch.setattr(replay_ingest.rec_parser_client, "current_parser_version", lambda: "0.2.0")
    monkeypatch.setattr(
        replay_ingest, "plan_ingestion",
        lambda folders, stored, current: [{"folder": fake_folder}],
    )
    monkeypatch.setattr(replay_ingest, "_ingest_one_folder", lambda conn, folder: 0)

    events = []
    monkeypatch.setattr(replay_ingest.rank_enrichment, "enrich_ranks",
                         lambda: events.append("enrich_ranks_called"))

    def cb(progress):
        if progress.get("phase") == "enriching":
            events.append("phase_reported")

    replay_ingest.sync_replays_with_progress(str(tmp_path), cb)

    assert events == ["phase_reported", "enrich_ranks_called"]


def test_ingest_one_folder_local_returns_round_stat_count(tmp_path, monkeypatch, db_conn):
    folder = tmp_path / "Match-test-fixture-count"
    folder.mkdir()
    (folder / "Match-test-fixture-count-R01.rec").write_bytes(b"fake")

    round_json = _local_round()
    fake_match = _local_match([round_json])
    monkeypatch.setattr(replay_ingest.rec_parser_client, "parse_match_local", lambda f: fake_match)

    expected_count = len(replay_ingest.derive_local_round_stats(round_json))

    _cleanup_test_rows(db_conn, folder.name)
    try:
        result = replay_ingest._ingest_one_folder(db_conn, folder)
        assert result == expected_count
    finally:
        _cleanup_test_rows(db_conn, folder.name)


def test_ingest_one_folder_local_empty_folder_records_failed(tmp_path, db_conn):
    folder = tmp_path / "Match-test-fixture-empty"
    folder.mkdir()  # no .rec files

    _cleanup_test_rows(db_conn, folder.name)
    try:
        result = replay_ingest._ingest_one_folder(db_conn, folder)
        assert result == 0

        cur = db_conn.cursor()
        cur.execute("SELECT status FROM ingested_replays WHERE folder_name = %s", (folder.name,))
        assert cur.fetchone()[0] == "failed"
    finally:
        _cleanup_test_rows(db_conn, folder.name)


def test_ingest_one_folder_local_parse_error_rolls_back_and_records_failed(
    tmp_path, monkeypatch, db_conn
):
    folder = tmp_path / "Match-test-fixture-bad-count"
    folder.mkdir()
    (folder / "Match-test-fixture-bad-count-R01.rec").write_bytes(b"fake")

    def _raise(f):
        raise replay_ingest.rec_parser_client.RecParserError("boom")

    monkeypatch.setattr(replay_ingest.rec_parser_client, "parse_match_local", _raise)

    _cleanup_test_rows(db_conn, folder.name)
    try:
        result = replay_ingest._ingest_one_folder(db_conn, folder)
        assert result == 0

        cur = db_conn.cursor()
        cur.execute("SELECT status FROM ingested_replays WHERE folder_name = %s", (folder.name,))
        assert cur.fetchone()[0] == "failed"
    finally:
        _cleanup_test_rows(db_conn, folder.name)


def test_sync_replays_still_never_raises(tmp_path):
    replay_ingest.sync_replays(str(tmp_path / "nonexistent"))  # unchanged contract


# reingest_local_matches() (issue #66, Task 11): the standalone one-shot backfill wrapper.
# Real-Postgres round-trip like the _ingest_one_folder tests above; own match ID + cleanup
# so re-runs stay green (a leftover success row at the current parser version would make the
# planner skip the folder on the next run).

REINGEST_LOCAL_ID = "test-match-reingest-local"


def _cleanup_reingest_rows(conn, folder_name):
    cur = conn.cursor()
    cur.execute("DELETE FROM replay_engagements WHERE match_id = %s", (REINGEST_LOCAL_ID,))
    cur.execute("DELETE FROM replay_operator_round_stats WHERE match_id = %s", (REINGEST_LOCAL_ID,))
    cur.execute("DELETE FROM replay_matches WHERE match_id = %s", (REINGEST_LOCAL_ID,))
    cur.execute("DELETE FROM ingested_replays WHERE folder_name = %s", (folder_name,))
    conn.commit()


def test_reingest_local_matches_ingests_stale_and_new_folders(tmp_path, monkeypatch, db_conn):
    replay_dir = tmp_path / "replays"
    replay_dir.mkdir()
    folder = replay_dir / "Match-2026-01-01_00-00-00-00002"
    folder.mkdir()
    (folder / "Match-...-R01.rec").write_bytes(b"fake")

    fake_match = {
        "parserVersion": "0.2.0",
        "matchID": REINGEST_LOCAL_ID,
        "rounds": [LOCAL_ROUND_BASIC],
    }
    monkeypatch.setattr(replay_ingest.rec_parser_client, "parse_match_local", lambda f: fake_match)

    _cleanup_reingest_rows(db_conn, folder.name)
    try:
        summary = replay_ingest.reingest_local_matches(str(replay_dir))
        assert summary == {"ingested": 1, "failed": 0}
    finally:
        _cleanup_reingest_rows(db_conn, folder.name)


# The tests below exercise get_match_detail(), reusing the db_conn fixture. Uses its own
# match ID, distinct from the fixtures above, so test groups never interfere.

MATCH_DETAIL_ID = "test-md-1"
MATCH_DETAIL_USERNAME = "DetailTestUser"


@pytest.fixture
def match_detail_fixture(db_conn):
    cur = db_conn.cursor()
    cur.execute("DELETE FROM replay_engagements WHERE match_id = %s", (MATCH_DETAIL_ID,))
    cur.execute("DELETE FROM replay_operator_round_stats WHERE match_id = %s", (MATCH_DETAIL_ID,))
    cur.execute("DELETE FROM replay_matches WHERE match_id = %s", (MATCH_DETAIL_ID,))
    db_conn.commit()

    # rec-parser shape (issue #149: r6data shape no longer exists anywhere in the codebase --
    # matchFeedback Kill events replace analysis.gameEvents, matching
    # test_get_match_detail_play_by_play_for_rec_parser_sourced_match's shape below).
    raw_response = {
        "matchID": MATCH_DETAIL_ID,
        "rounds": [
            {
                "matchFeedback": [
                    {"type": {"name": "Kill", "id": 0}, "username": "DetailTestUser",
                     "target": "Bot1", "headshot": True, "time": "0:10", "timeInSeconds": 10.0},
                ],
                "hits": [], "shots": [], "loadouts": [], "players": [], "teams": [],
            },
        ],
    }
    cur.execute(
        """
        INSERT INTO replay_matches (match_id, played_at, map, mode, rounds_count, blue_score,
                                     orange_score, raw_response, source)
        VALUES (%s, '2026-07-01T00:00:00Z', 'Bank', 'QuickMatchBomb', 1, 5, 2, %s, 'rec-parser')
        """,
        (MATCH_DETAIL_ID, psycopg2.extras.Json(raw_response)),
    )
    cur.execute(
        """
        INSERT INTO replay_operator_round_stats
            (match_id, round_number, username, operator, side, shots_fired, shots_hit,
             shot_accuracy_pct, kills, deaths, headshots, headshot_pct, primary_weapon,
             secondary_weapon, is_clutch)
        VALUES (%s, 0, %s, 'Ash', 'Attacker', 10, 5, 50.0, 1, 0, 1, 100.0, 'R4-C', '5.7 USG', TRUE)
        """,
        (MATCH_DETAIL_ID, MATCH_DETAIL_USERNAME),
    )
    cur.execute(
        """
        INSERT INTO replay_engagements
            (match_id, round_number, player_a, player_b, first_shooter, winner, outcome, is_trade)
        VALUES (%s, 0, %s, 'Bot1', %s, %s, 'shooter_won_no_return_fire', FALSE)
        """,
        (MATCH_DETAIL_ID, MATCH_DETAIL_USERNAME, MATCH_DETAIL_USERNAME, MATCH_DETAIL_USERNAME),
    )
    db_conn.commit()
    yield db_conn
    cur.execute("DELETE FROM replay_engagements WHERE match_id = %s", (MATCH_DETAIL_ID,))
    cur.execute("DELETE FROM replay_operator_round_stats WHERE match_id = %s", (MATCH_DETAIL_ID,))
    cur.execute("DELETE FROM replay_matches WHERE match_id = %s", (MATCH_DETAIL_ID,))
    db_conn.commit()


MULTI_MATCH_ID = "test-md-multi"


@pytest.fixture
def multi_player_detail_fixture(db_conn):
    cur = db_conn.cursor()
    for table in ("replay_engagements", "replay_operator_round_stats", "replay_matches"):
        cur.execute(f"DELETE FROM {table} WHERE match_id = %s", (MULTI_MATCH_ID,))
    db_conn.commit()

    raw_response = {
        "matchID": MULTI_MATCH_ID,
        "rounds": [
            {
                "matchFeedback": [
                    {"type": {"name": "Kill", "id": 0}, "username": "GreasyJam",
                     "target": "Xquiset", "time": "1:21", "timeInSeconds": 81.0},
                    {"type": {"name": "DefuserPlantComplete", "id": 7}, "username": "GreasyJam",
                     "time": "1:03", "timeInSeconds": 63.0},
                    {"type": {"name": "DefuserDisableComplete", "id": 8},
                     "username": "MeanBarrel", "time": "0:20", "timeInSeconds": 20.0},
                    {"type": {"name": "Death", "id": 1}, "username": "Mxagic",
                     "time": "1:53", "timeInSeconds": 113.0},
                ],
                "hits": [], "shots": [], "loadouts": [], "players": [], "teams": [],
            },
        ],
    }
    cur.execute(
        """
        INSERT INTO replay_matches (match_id, played_at, map, mode, rounds_count, blue_score,
                                     orange_score, raw_response, source)
        VALUES (%s, '2026-07-02T00:00:00Z', 'Clubhouse', 'Bomb', 1, 4, 3, %s, 'rec-parser')
        """,
        (MULTI_MATCH_ID, psycopg2.extras.Json(raw_response)),
    )
    for username, side, operator in (
        ("GreasyJam", "Attacker", "Ace"),
        ("Mxagic", "Attacker", "Thermite"),
        ("MeanBarrel", "Defender", "Bandit"),
    ):
        cur.execute(
            """
            INSERT INTO replay_operator_round_stats
                (match_id, round_number, username, operator, side, shots_fired, shots_hit,
                 shot_accuracy_pct, kills, deaths, headshots, headshot_pct, primary_weapon,
                 secondary_weapon, is_clutch)
            VALUES (%s, 0, %s, %s, %s, 10, 5, 50.0, 1, 0, 1, 100.0, 'R4-C', '5.7 USG', FALSE)
            """,
            (MULTI_MATCH_ID, username, operator, side),
        )
    db_conn.commit()
    yield db_conn
    for table in ("replay_engagements", "replay_operator_round_stats", "replay_matches"):
        cur.execute(f"DELETE FROM {table} WHERE match_id = %s", (MULTI_MATCH_ID,))
    db_conn.commit()


def test_get_match_detail_groups_every_player_by_side(multi_player_detail_fixture):
    detail = replay_ingest.get_match_detail("GreasyJam", MULTI_MATCH_ID)

    # The asked player is echoed back so the frontend can scope its summary tiles to them
    # now that rounds[] carries the whole lobby.
    assert detail["username"] == "GreasyJam"

    assert len(detail["rounds"]) == 1
    rnd = detail["rounds"][0]
    assert rnd["round_number"] == 0
    assert sorted(p["username"] for p in rnd["attack"]) == ["GreasyJam", "Mxagic"]
    assert [p["username"] for p in rnd["defense"]] == ["MeanBarrel"]

    # Grouping replaces the per-row side field rather than duplicating it.
    assert "side" not in rnd["attack"][0]

    # The flat pre-round-tabs fields are removed, not carried alongside.
    assert "engagements" not in detail
    assert "play_by_play" not in detail


def test_get_match_detail_kill_feed_covers_all_four_event_types_in_clock_order(
    multi_player_detail_fixture,
):
    feed = replay_ingest.get_match_detail("GreasyJam", MULTI_MATCH_ID)["rounds"][0]["kill_feed"]

    # CLOCK CAVEAT: timeInSeconds counts DOWN, so descending IS chronological order.
    assert feed == [
        {"type": "death", "text": "Mxagic died", "time_in_seconds": 113.0, "actor_operator": None},
        {"type": "kill", "text": "GreasyJam killed Xquiset", "time_in_seconds": 81.0,
         "actor_operator": None,
         "killer": "GreasyJam", "target": "Xquiset",
         "killer_operator": None, "kill_cause": None,
         "kill_cause_confirmed": False, "target_operator": None},
        {"type": "plant", "text": "GreasyJam planted the bomb", "time_in_seconds": 63.0, "actor_operator": None},
        {"type": "disable", "text": "MeanBarrel disabled the defuser", "time_in_seconds": 20.0, "actor_operator": None},
    ]


def test_get_match_detail_solo_recording_leaves_the_other_side_empty(match_detail_fixture):
    # 10 of 35 ingested matches are solo/local recordings with only one player captured.
    # They render with one side populated and the other empty -- no special-casing.
    detail = replay_ingest.get_match_detail(MATCH_DETAIL_USERNAME, MATCH_DETAIL_ID)

    rnd = detail["rounds"][0]
    assert [p["username"] for p in rnd["attack"]] == [MATCH_DETAIL_USERNAME]
    assert rnd["defense"] == []


def test_get_match_detail_returns_full_shape(match_detail_fixture):
    detail = replay_ingest.get_match_detail(MATCH_DETAIL_USERNAME, MATCH_DETAIL_ID)

    assert detail["match_id"] == MATCH_DETAIL_ID
    assert detail["username"] == MATCH_DETAIL_USERNAME
    assert detail["map"] == "Bank"
    assert detail["blue_score"] == 5
    assert detail["orange_score"] == 2

    assert len(detail["rounds"]) == 1
    player = detail["rounds"][0]["attack"][0]
    assert player["username"] == MATCH_DETAIL_USERNAME
    assert player["headshots"] == 1
    assert player["headshot_pct"] == 100.0
    assert player["primary_weapon"] == "R4-C"
    assert player["secondary_weapon"] == "5.7 USG"
    assert player["is_clutch"] is True

    assert detail["rounds"][0]["kill_feed"] == [
        {"type": "kill", "text": "DetailTestUser killed Bot1", "time_in_seconds": 10.0,
         "actor_operator": None,
         "killer": "DetailTestUser", "target": "Bot1",
         "killer_operator": None, "kill_cause": None,
         "kill_cause_confirmed": False, "target_operator": None},
    ]


def test_get_match_detail_includes_rank_points_at_match(match_detail_fixture):
    cur = match_detail_fixture.cursor()
    cur.execute(
        "INSERT INTO replay_player_ranks (match_id, username, rank_points_at_match, "
        "rank_resolved_at) VALUES (%s, %s, 3100, now())",
        (MATCH_DETAIL_ID, MATCH_DETAIL_USERNAME),
    )
    match_detail_fixture.commit()
    try:
        detail = replay_ingest.get_match_detail(MATCH_DETAIL_USERNAME, MATCH_DETAIL_ID)
        player = detail["rounds"][0]["attack"][0]
        assert player["rank_points_at_match"] == 3100
    finally:
        cur.execute("DELETE FROM replay_player_ranks WHERE match_id = %s", (MATCH_DETAIL_ID,))
        match_detail_fixture.commit()


def test_get_match_detail_rank_points_at_match_is_none_when_unresolved(match_detail_fixture):
    detail = replay_ingest.get_match_detail(MATCH_DETAIL_USERNAME, MATCH_DETAIL_ID)
    player = detail["rounds"][0]["attack"][0]
    assert player["rank_points_at_match"] is None


def test_get_match_detail_rank_points_at_match_is_none_for_existing_unresolved_row(match_detail_fixture):
    # Covers the state enrich_ranks() actually writes most often in production: a
    # replay_player_ranks row that EXISTS (an attempt was made) but with rank_points_at_match
    # and rank_resolved_at both NULL (the attempt didn't resolve), as opposed to the "no row at
    # all" case the sibling test above covers.
    cur = match_detail_fixture.cursor()
    cur.execute(
        "INSERT INTO replay_player_ranks (match_id, username, rank_resolved_at) "
        "VALUES (%s, %s, NULL)",
        (MATCH_DETAIL_ID, MATCH_DETAIL_USERNAME),
    )
    match_detail_fixture.commit()
    try:
        detail = replay_ingest.get_match_detail(MATCH_DETAIL_USERNAME, MATCH_DETAIL_ID)
        player = detail["rounds"][0]["attack"][0]
        assert player["rank_points_at_match"] is None
    finally:
        cur.execute("DELETE FROM replay_player_ranks WHERE match_id = %s", (MATCH_DETAIL_ID,))
        match_detail_fixture.commit()


def test_get_match_detail_defaults_to_most_recent_match(match_detail_fixture):
    detail = replay_ingest.get_match_detail(MATCH_DETAIL_USERNAME)
    assert detail["match_id"] == MATCH_DETAIL_ID


def test_get_match_detail_mode_filter_picks_most_recent_match_of_that_mode(match_history_fixture):
    # test-mh-3 (QuickMatch) is the most recent overall; the ranked filter must skip past it to
    # test-mh-2. Like get_match_history, the filter matches match_type ("Ranked"), never the
    # `mode` column (test-mh-2's mode is "Bomb", no "ranked" substring).
    detail = replay_ingest.get_match_detail(MATCH_HISTORY_USERNAME, mode="ranked")
    assert detail is not None
    assert detail["match_id"] == "test-mh-2"


def test_get_match_detail_unrecognized_mode_applies_no_filter(match_history_fixture):
    detail = replay_ingest.get_match_detail(MATCH_HISTORY_USERNAME, mode="banana")
    assert detail is not None
    assert detail["match_id"] == "test-mh-3"


def test_get_match_detail_mode_with_no_matching_match_returns_none(match_history_fixture):
    detail = replay_ingest.get_match_detail(MATCH_HISTORY_USERNAME, mode="event")
    assert detail is None


def test_get_match_detail_map_filter_picks_most_recent_match_on_that_map(match_history_fixture):
    # test-mh-3 (Bank) is the most recent overall; a "chalet" filter must skip past it to
    # test-mh-2, the only Chalet match.
    detail = replay_ingest.get_match_detail(MATCH_HISTORY_USERNAME, map="chalet")
    assert detail is not None
    assert detail["match_id"] == "test-mh-2"


def test_get_match_detail_map_with_no_matching_match_returns_none(match_history_fixture):
    # Issue #204: a named map with no ingested match on it is a graceful miss, never a silent
    # fallback to the most recent match on a different map.
    detail = replay_ingest.get_match_detail(MATCH_HISTORY_USERNAME, map="Skyscraper")
    assert detail is None


def test_get_match_detail_returns_none_for_unknown_player():
    assert replay_ingest.get_match_detail("NobodyEverPlayedThis") is None


def test_get_match_detail_returns_none_for_unknown_match_id(match_detail_fixture):
    assert replay_ingest.get_match_detail(MATCH_DETAIL_USERNAME, "no-such-match") is None


def test_get_match_detail_empty_kill_feed_when_raw_response_null(db_conn):
    match_id = "test-md-nullraw"
    cur = db_conn.cursor()
    cur.execute("DELETE FROM replay_operator_round_stats WHERE match_id = %s", (match_id,))
    cur.execute("DELETE FROM replay_matches WHERE match_id = %s", (match_id,))
    db_conn.commit()
    try:
        cur.execute(
            "INSERT INTO replay_matches (match_id, played_at, map, mode, rounds_count) "
            "VALUES (%s, '2026-01-01T00:00:00Z', 'Oregon', 'QuickMatchBomb', 1)",
            (match_id,),
        )
        cur.execute(
            "INSERT INTO replay_operator_round_stats "
            "(match_id, round_number, username, operator, side, shots_fired, shots_hit, kills, deaths) "
            "VALUES (%s, 0, 'OldMatchUser', 'Ash', 'Attacker', 5, 2, 0, 0)",
            (match_id,),
        )
        db_conn.commit()

        detail = replay_ingest.get_match_detail("OldMatchUser", match_id)
        assert detail["rounds"][0]["kill_feed"] == []
    finally:
        cur.execute("DELETE FROM replay_operator_round_stats WHERE match_id = %s", (match_id,))
        cur.execute("DELETE FROM replay_matches WHERE match_id = %s", (match_id,))
        db_conn.commit()


def test_get_match_detail_skips_kill_events_missing_username_or_target(db_conn):
    # Regression guard: a malformed matchFeedback Kill event (missing "username"/"target") must
    # not crash the whole match_detail response -- it should just be skipped, not raise and
    # fold the entire match to None (which would misleadingly report "no match history found"
    # for a match that genuinely exists). rec-parser shape (issue #149: r6data shape no longer
    # exists anywhere in the codebase).
    match_id = "test-md-badevent"
    cur = db_conn.cursor()
    cur.execute("DELETE FROM replay_operator_round_stats WHERE match_id = %s", (match_id,))
    cur.execute("DELETE FROM replay_matches WHERE match_id = %s", (match_id,))
    db_conn.commit()

    raw_response = {
        "matchID": match_id,
        "rounds": [
            {
                "matchFeedback": [
                    {"type": {"name": "Kill", "id": 0}, "username": "GoodUser",
                     "target": "Bot1", "headshot": False, "time": "0:05", "timeInSeconds": 5.0},
                    # malformed: no "username"/"target" -- must be skipped, not crash.
                    {"type": {"name": "Kill", "id": 0}, "time": "0:10", "timeInSeconds": 10.0},
                ],
                "hits": [], "shots": [], "loadouts": [], "players": [], "teams": [],
            },
        ],
    }
    try:
        cur.execute(
            "INSERT INTO replay_matches "
            "(match_id, played_at, map, mode, rounds_count, raw_response, source) "
            "VALUES (%s, '2026-01-01T00:00:00Z', 'Oregon', 'QuickMatchBomb', 1, %s, 'rec-parser')",
            (match_id, psycopg2.extras.Json(raw_response)),
        )
        cur.execute(
            "INSERT INTO replay_operator_round_stats "
            "(match_id, round_number, username, operator, side, shots_fired, shots_hit, kills, deaths) "
            "VALUES (%s, 0, 'BadEventUser', 'Ash', 'Attacker', 5, 2, 1, 0)",
            (match_id,),
        )
        db_conn.commit()

        detail = replay_ingest.get_match_detail("BadEventUser", match_id)

        assert detail is not None, "a malformed matchFeedback kill event must not discard the whole match_detail response"
        assert detail["rounds"][0]["kill_feed"] == [
            {"type": "kill", "text": "GoodUser killed Bot1", "time_in_seconds": 5.0,
             "actor_operator": None,
             "killer": "GoodUser", "target": "Bot1",
             "killer_operator": None, "kill_cause": None,
             "kill_cause_confirmed": False, "target_operator": None},
        ]
    finally:
        cur.execute("DELETE FROM replay_operator_round_stats WHERE match_id = %s", (match_id,))
        cur.execute("DELETE FROM replay_matches WHERE match_id = %s", (match_id,))
        db_conn.commit()


def test_get_match_detail_kill_feed_for_rec_parser_sourced_match(db_conn):
    # Regression guard for the whole-branch-review finding: rec-parser-sourced raw_response
    # has a completely different shape than r6data's (matchFeedback, not analysis.gameEvents).
    # Without a source-aware branch, play_by_play silently stays [] for every rec-parser match.
    match_id = "test-md-recparser"
    cur = db_conn.cursor()
    cur.execute("DELETE FROM replay_operator_round_stats WHERE match_id = %s", (match_id,))
    cur.execute("DELETE FROM replay_matches WHERE match_id = %s", (match_id,))
    db_conn.commit()

    raw_response = {
        "matchID": match_id,
        "rounds": [
            {
                "matchFeedback": [
                    {"type": {"name": "Kill", "id": 0}, "username": "BallCradler",
                     "target": "Xquiset", "headshot": True, "time": "2:32",
                     "timeInSeconds": 152.0},
                    {"type": {"name": "Kill", "id": 0}, "username": "GreasyJam",
                     "target": "wiseIdea", "headshot": True, "time": "2:14",
                     "timeInSeconds": 134.0},
                    # unrecognized event type name -- must be skipped
                    {"type": {"name": "Plant", "id": 5}, "username": "GreasyJam",
                     "time": "2:00", "timeInSeconds": 120.0},
                    # missing target -- must be skipped, not crash
                    {"type": {"name": "Kill", "id": 0}, "username": "NoTarget",
                     "time": "1:50", "timeInSeconds": 110.0},
                ],
                "hits": [], "shots": [], "loadouts": [], "players": [], "teams": [],
            },
        ],
    }
    try:
        cur.execute(
            "INSERT INTO replay_matches "
            "(match_id, played_at, map, mode, rounds_count, raw_response, source) "
            "VALUES (%s, '2026-07-20T00:00:00Z', 'Border', 'QuickMatchBomb', 1, %s, 'rec-parser')",
            (match_id, psycopg2.extras.Json(raw_response)),
        )
        cur.execute(
            "INSERT INTO replay_operator_round_stats "
            "(match_id, round_number, username, operator, side, shots_fired, shots_hit, kills, deaths) "
            "VALUES (%s, 0, 'GreasyJam', 'Osa', 'Attacker', 10, 3, 1, 0)",
            (match_id,),
        )
        db_conn.commit()

        detail = replay_ingest.get_match_detail("GreasyJam", match_id)

        assert detail is not None
        assert detail["rounds"][0]["kill_feed"] == [
            {"type": "kill", "text": "BallCradler killed Xquiset", "time_in_seconds": 152.0,
             "actor_operator": None,
             "killer": "BallCradler", "target": "Xquiset",
             "killer_operator": None, "kill_cause": None,
             "kill_cause_confirmed": False, "target_operator": None},
            {"type": "kill", "text": "GreasyJam killed wiseIdea", "time_in_seconds": 134.0,
             "actor_operator": None,
             "killer": "GreasyJam", "target": "wiseIdea",
             "killer_operator": None, "kill_cause": None,
             "kill_cause_confirmed": False, "target_operator": None},
        ]
    finally:
        cur.execute("DELETE FROM replay_operator_round_stats WHERE match_id = %s", (match_id,))
        cur.execute("DELETE FROM replay_matches WHERE match_id = %s", (match_id,))
        db_conn.commit()


def test_get_match_detail_kill_feed_resolves_operator_and_cause(db_conn):
    # Regression guard for the operator/weapon icon feature: killer_operator and
    # target_operator must resolve from this round's loadouts[] by username, and fold to
    # None (not raise) when a username -- e.g. a bot -- has no loadout entry.
    # The third kill carries a v0.2.7 `cause` naming a gadget, which must win over the
    # loadout primary; the first two predate the field and fall back to it unconfirmed.
    match_id = "test-md-killicons"
    cur = db_conn.cursor()
    cur.execute("DELETE FROM replay_operator_round_stats WHERE match_id = %s", (match_id,))
    cur.execute("DELETE FROM replay_matches WHERE match_id = %s", (match_id,))
    db_conn.commit()

    raw_response = {
        "matchID": match_id,
        "rounds": [
            {
                "matchFeedback": [
                    {"type": {"name": "Kill", "id": 0}, "username": "BallCradler",
                     "target": "Xquiset", "headshot": True, "time": "2:32",
                     "timeInSeconds": 152.0},
                    # target has no loadout entry (e.g. a bot) -- must fold to None, not raise.
                    {"type": {"name": "Kill", "id": 0}, "username": "BallCradler",
                     "target": "GhostBot", "headshot": False, "time": "1:00",
                     "timeInSeconds": 60.0},
                    {"type": {"name": "Kill", "id": 0}, "username": "Xquiset",
                     "target": "BallCradler", "headshot": False, "time": "0:30",
                     "timeInSeconds": 30.0,
                     "cause": {"name": "NITRO CELL", "id": 133651070294}},
                ],
                "loadouts": [
                    {"username": "BallCradler", "operator": {"name": "Ash", "id": 1},
                     "primaryWeapon": "R4-C", "secondaryWeapon": "M45 MEUSOC", "gadgets": []},
                    {"username": "Xquiset", "operator": {"name": "Rook", "id": 2},
                     "primaryWeapon": "MP5", "secondaryWeapon": "P9", "gadgets": []},
                ],
                "hits": [], "shots": [], "players": [], "teams": [],
            },
        ],
    }
    try:
        cur.execute(
            "INSERT INTO replay_matches "
            "(match_id, played_at, map, mode, rounds_count, raw_response, source) "
            "VALUES (%s, '2026-08-01T00:00:00Z', 'Border', 'QuickMatchBomb', 1, %s, 'rec-parser')",
            (match_id, psycopg2.extras.Json(raw_response)),
        )
        cur.execute(
            "INSERT INTO replay_operator_round_stats "
            "(match_id, round_number, username, operator, side, shots_fired, shots_hit, kills, deaths) "
            "VALUES (%s, 0, 'BallCradler', 'Ash', 'Attacker', 10, 3, 2, 0)",
            (match_id,),
        )
        db_conn.commit()

        detail = replay_ingest.get_match_detail("BallCradler", match_id)

        assert detail is not None
        assert detail["rounds"][0]["kill_feed"] == [
            {"type": "kill", "text": "BallCradler killed Xquiset", "time_in_seconds": 152.0,
             "actor_operator": "Ash",
             "killer": "BallCradler", "target": "Xquiset",
             "killer_operator": "Ash", "kill_cause": "R4-C", "kill_cause_confirmed": False,
             "target_operator": "Rook"},
            {"type": "kill", "text": "BallCradler killed GhostBot", "time_in_seconds": 60.0,
             "actor_operator": "Ash",
             "killer": "BallCradler", "target": "GhostBot",
             "killer_operator": "Ash", "kill_cause": "R4-C", "kill_cause_confirmed": False,
             "target_operator": None},
            {"type": "kill", "text": "Xquiset killed BallCradler", "time_in_seconds": 30.0,
             "actor_operator": "Rook",
             "killer": "Xquiset", "target": "BallCradler",
             "killer_operator": "Rook", "kill_cause": "NITRO CELL",
             "kill_cause_confirmed": True, "target_operator": "Ash"},
        ]
    finally:
        cur.execute("DELETE FROM replay_operator_round_stats WHERE match_id = %s", (match_id,))
        cur.execute("DELETE FROM replay_matches WHERE match_id = %s", (match_id,))
        db_conn.commit()


# The tests below exercise rederive_stored_matches() (issue #58 backfill) against the REAL
# local Postgres, reusing the db_conn fixture. Own match IDs; always restricted via the
# match_ids parameter so the tests never touch real ingested matches.

REDERIVE_ID = "test-rederive-1"
REDERIVE_NORAW_ID = "test-rederive-noraw"
REDERIVE_BAD_ID = "test-rederive-bad"


def _cleanup_rederive_rows(conn, match_ids):
    cur = conn.cursor()
    cur.execute("DELETE FROM replay_engagements WHERE match_id = ANY(%s)", (match_ids,))
    cur.execute("DELETE FROM replay_operator_round_stats WHERE match_id = ANY(%s)", (match_ids,))
    cur.execute("DELETE FROM replay_matches WHERE match_id = ANY(%s)", (match_ids,))
    conn.commit()


def _insert_match_with_raw(conn, match_id, raw_response, source="rec-parser"):
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO replay_matches (match_id, played_at, map, mode, rounds_count, raw_response, source)
        VALUES (%s, '2026-01-01T00:00:00Z', 'Theme Park', 'QuickMatchBomb', 1, %s, %s)
        """,
        (match_id, psycopg2.extras.Json(raw_response) if raw_response is not None else None, source),
    )
    # A deliberately-stale derived row, as written by the old hits-based derivation.
    cur.execute(
        """
        INSERT INTO replay_operator_round_stats
            (match_id, round_number, username, operator, side, shots_fired, shots_hit, kills, deaths)
        VALUES (%s, 0, 'GreasyJam', 'Osa', 'Attacker', 109, 3, 1, 0)
        """,
        (match_id,),
    )
    conn.commit()


def test_rederive_stored_matches_replaces_stale_rows(db_conn):
    _cleanup_rederive_rows(db_conn, [REDERIVE_ID])
    round0 = _load_local_round0()
    _insert_match_with_raw(
        db_conn, REDERIVE_ID,
        {"parserVersion": "0.2.0", "matchID": REDERIVE_ID, "rounds": [round0]},
    )
    try:
        summary = replay_ingest.rederive_stored_matches(match_ids=[REDERIVE_ID])

        assert summary == {"rederived": 1, "skipped_no_raw": 0, "failed": 0}

        cur = db_conn.cursor()
        cur.execute(
            "SELECT kills FROM replay_operator_round_stats WHERE match_id = %s AND username = %s",
            (REDERIVE_ID, "GreasyJam"),
        )
        assert cur.fetchone() == (2,)  # stale row (kills=1) fully replaced

        cur.execute("SELECT count(*) FROM replay_engagements WHERE match_id = %s", (REDERIVE_ID,))
        assert cur.fetchone()[0] == 9

        cur.execute("SELECT parser_version FROM replay_matches WHERE match_id = %s", (REDERIVE_ID,))
        assert cur.fetchone() == ("0.2.0",)
    finally:
        _cleanup_rederive_rows(db_conn, [REDERIVE_ID])


def test_rederive_stored_matches_skips_null_raw_response(db_conn):
    _cleanup_rederive_rows(db_conn, [REDERIVE_NORAW_ID])
    _insert_match_with_raw(db_conn, REDERIVE_NORAW_ID, None)
    try:
        summary = replay_ingest.rederive_stored_matches(match_ids=[REDERIVE_NORAW_ID])

        assert summary == {"rederived": 0, "skipped_no_raw": 1, "failed": 0}

        cur = db_conn.cursor()
        cur.execute(
            "SELECT kills FROM replay_operator_round_stats WHERE match_id = %s AND username = %s",
            (REDERIVE_NORAW_ID, "GreasyJam"),
        )
        assert cur.fetchone() == (1,)  # untouched: nothing to re-derive from
    finally:
        _cleanup_rederive_rows(db_conn, [REDERIVE_NORAW_ID])


def test_rederive_stored_matches_isolates_per_match_failures(db_conn):
    ids = [REDERIVE_BAD_ID, REDERIVE_ID]
    _cleanup_rederive_rows(db_conn, ids)
    round0 = _load_local_round0()
    # "rounds" entries missing "players"/"matchFeedback"/etc -> derivation raises for this match only.
    _insert_match_with_raw(db_conn, REDERIVE_BAD_ID, {"matchID": REDERIVE_BAD_ID, "rounds": [{}]})
    _insert_match_with_raw(
        db_conn, REDERIVE_ID,
        {"parserVersion": "0.2.0", "matchID": REDERIVE_ID, "rounds": [round0]},
    )
    try:
        summary = replay_ingest.rederive_stored_matches(match_ids=ids)

        assert summary == {"rederived": 1, "skipped_no_raw": 0, "failed": 1}

        cur = db_conn.cursor()
        # The bad match rolled back atomically: its stale row survives.
        cur.execute(
            "SELECT kills FROM replay_operator_round_stats WHERE match_id = %s AND username = %s",
            (REDERIVE_BAD_ID, "GreasyJam"),
        )
        assert cur.fetchone() == (1,)
        # The good match was still corrected.
        cur.execute("SELECT count(*) FROM replay_engagements WHERE match_id = %s", (REDERIVE_ID,))
        assert cur.fetchone()[0] == 9
    finally:
        _cleanup_rederive_rows(db_conn, ids)


REDERIVE_LOCAL_ID = "test-rederive-local"


@pytest.mark.skipif(
    not os.path.exists(REC_PARSER_FIXTURE_PATH), reason="_rec_parser_response.json not generated"
)
def test_rederive_stored_matches_dispatches_to_local_derivation_for_rec_parser_source(db_conn):
    # Confirms rederive_stored_matches() correctly re-derives a rec-parser-sourced match's round
    # stats and engagements using the real fixture. (The r6data-shape dispatch this test
    # originally guarded against no longer exists -- all replay data is rec-parser now, see
    # issue #149.)
    _cleanup_rederive_rows(db_conn, [REDERIVE_LOCAL_ID])
    round0 = _load_local_round0()
    raw_response = {"parserVersion": "0.2.0", "matchID": REDERIVE_LOCAL_ID, "rounds": [round0]}
    _insert_match_with_raw(db_conn, REDERIVE_LOCAL_ID, raw_response, source="rec-parser")
    try:
        summary = replay_ingest.rederive_stored_matches(match_ids=[REDERIVE_LOCAL_ID])

        assert summary == {"rederived": 1, "skipped_no_raw": 0, "failed": 0}

        cur = db_conn.cursor()
        cur.execute(
            "SELECT count(*) FROM replay_operator_round_stats WHERE match_id = %s",
            (REDERIVE_LOCAL_ID,),
        )
        assert cur.fetchone()[0] == len(round0["players"])

        cur.execute("SELECT parser_version FROM replay_matches WHERE match_id = %s", (REDERIVE_LOCAL_ID,))
        assert cur.fetchone() == ("0.2.0",)
    finally:
        _cleanup_rederive_rows(db_conn, [REDERIVE_LOCAL_ID])


# The tests below exercise backfill_match_type() against the REAL local Postgres, reusing the
# db_conn fixture and _insert_match_with_raw()/_cleanup_rederive_rows() above. Own match IDs,
# always restricted via match_ids so these tests never touch real ingested matches.

BACKFILL_MT_ID = "test-backfill-mt-1"
BACKFILL_MT_NORAW_ID = "test-backfill-mt-noraw"


@pytest.mark.skipif(
    not os.path.exists(REC_PARSER_FIXTURE_PATH), reason="_rec_parser_response.json not generated"
)
def test_backfill_match_type_populates_from_raw_response(db_conn):
    _cleanup_rederive_rows(db_conn, [BACKFILL_MT_ID])
    round0 = _load_local_round0()  # matchType.name == "QuickMatch"
    _insert_match_with_raw(
        db_conn, BACKFILL_MT_ID,
        {"parserVersion": "0.2.0", "matchID": BACKFILL_MT_ID, "rounds": [round0]},
    )
    try:
        summary = replay_ingest.backfill_match_type(match_ids=[BACKFILL_MT_ID])

        assert summary == {"updated": 1, "skipped_no_raw": 0}

        cur = db_conn.cursor()
        cur.execute("SELECT match_type FROM replay_matches WHERE match_id = %s", (BACKFILL_MT_ID,))
        assert cur.fetchone() == ("QuickMatch",)
    finally:
        _cleanup_rederive_rows(db_conn, [BACKFILL_MT_ID])


def test_backfill_match_type_skips_null_raw_response(db_conn):
    _cleanup_rederive_rows(db_conn, [BACKFILL_MT_NORAW_ID])
    _insert_match_with_raw(db_conn, BACKFILL_MT_NORAW_ID, None)
    try:
        summary = replay_ingest.backfill_match_type(match_ids=[BACKFILL_MT_NORAW_ID])

        assert summary == {"updated": 0, "skipped_no_raw": 1}

        cur = db_conn.cursor()
        cur.execute(
            "SELECT match_type FROM replay_matches WHERE match_id = %s", (BACKFILL_MT_NORAW_ID,)
        )
        assert cur.fetchone() == (None,)
    finally:
        _cleanup_rederive_rows(db_conn, [BACKFILL_MT_NORAW_ID])


@pytest.mark.skipif(
    not os.path.exists(REC_PARSER_FIXTURE_PATH), reason="_rec_parser_response.json not generated"
)
def test_backfill_match_type_is_rerunnable_noop_once_populated(db_conn):
    _cleanup_rederive_rows(db_conn, [BACKFILL_MT_ID])
    round0 = _load_local_round0()
    _insert_match_with_raw(
        db_conn, BACKFILL_MT_ID,
        {"parserVersion": "0.2.0", "matchID": BACKFILL_MT_ID, "rounds": [round0]},
    )
    try:
        first = replay_ingest.backfill_match_type(match_ids=[BACKFILL_MT_ID])
        second = replay_ingest.backfill_match_type(match_ids=[BACKFILL_MT_ID])

        assert first == {"updated": 1, "skipped_no_raw": 0}
        # already populated -- match_type IS NULL no longer matches, so nothing left to do
        assert second == {"updated": 0, "skipped_no_raw": 0}
    finally:
        _cleanup_rederive_rows(db_conn, [BACKFILL_MT_ID])


# --- resolve_replay_map (issue #169: leaked map placeholders + parser map codes) --------------

# r6-rec-parser emits internal map codes ("BorderY10"), not map names, and falls back to
# "Map(<numeric id>)" for ids its hand-maintained table doesn't know yet.
MAP_BY_SAFE_FIXTURE = {
    "border": (3, "Border"),
    "clubhouse": (17, "Clubhouse"),
    "calypsocasino": (84, "Calypso Casino"),
    "kafedostoyevsky": (18, "Kafe Dostoyevsky"),
    "stadiumalpha": (19, "Stadium Alpha"),
    "stadiumbravo": (20, "Stadium Bravo"),
}

REC_PARSER_MAPS_FIXTURE = {
    419965653950: "CalypsoCasino",
    405306299908: "Stadium2020",
}


@pytest.fixture
def _stub_rec_parser_maps(monkeypatch):
    monkeypatch.setattr(
        replay_ingest, "_rec_parser_map_names", lambda: dict(REC_PARSER_MAPS_FIXTURE)
    )


@pytest.mark.parametrize(
    "raw_name,expected",
    [
        # already a clean name -- normalizes straight onto maps.safename
        ("Border", (3, "Border")),
        # the common real case: a season-suffixed parser code
        ("BorderY10", (3, "Border")),
        # camelCase parser code, and maps.name casing wins over the parser's
        ("ClubHouseY10", (17, "Clubhouse")),
        ("KafeDostoyevskyY10", (18, "Kafe Dostoyevsky")),
    ],
)
def test_resolve_replay_map_normalizes_parser_codes(raw_name, expected, _stub_rec_parser_maps):
    assert replay_ingest.resolve_replay_map(raw_name, None, MAP_BY_SAFE_FIXTURE) == expected


def test_resolve_replay_map_resolves_numeric_placeholder(_stub_rec_parser_maps):
    """'Map(419965653950)' is a stale parser fallback -- recparser.ids.MAPS knows it now."""
    assert replay_ingest.resolve_replay_map(
        "Map(419965653950)", 419965653950, MAP_BY_SAFE_FIXTURE
    ) == (84, "Calypso Casino")


def test_resolve_replay_map_prefers_raw_id_when_name_is_placeholder(_stub_rec_parser_maps):
    """The numeric id from raw_response is usable even if the stored name string is unparseable."""
    assert replay_ingest.resolve_replay_map(
        "Map(garbled", 419965653950, MAP_BY_SAFE_FIXTURE
    ) == (84, "Calypso Casino")


def test_resolve_replay_map_never_guesses_a_different_map(_stub_rec_parser_maps):
    """Stadium 2020 is a retired map absent from `maps`; aliasing it to Alpha/Bravo would be a
    fabricated answer in the exact code path this fix exists to de-garble. Keep a readable
    display name, leave map_id NULL."""
    map_id, display = replay_ingest.resolve_replay_map(
        "Stadium2020", 405306299908, MAP_BY_SAFE_FIXTURE
    )
    assert map_id is None
    assert display == "Stadium 2020"


def test_resolve_replay_map_unknown_placeholder_yields_nothing(_stub_rec_parser_maps):
    """An id recparser still can't name must not reach the user as 'Map(123)'."""
    assert replay_ingest.resolve_replay_map("Map(123)", 123, MAP_BY_SAFE_FIXTURE) == (None, None)


@pytest.mark.parametrize("raw_name", [None, ""])
def test_resolve_replay_map_handles_missing_input(raw_name, _stub_rec_parser_maps):
    assert replay_ingest.resolve_replay_map(raw_name, None, MAP_BY_SAFE_FIXTURE) == (None, None)


def test_resolve_replay_map_degrades_without_rec_parser(monkeypatch):
    """recparser is an optional dependency -- placeholder resolution degrades, never raises."""
    monkeypatch.setattr(replay_ingest, "_rec_parser_map_names", dict)
    assert replay_ingest.resolve_replay_map(
        "Map(419965653950)", 419965653950, MAP_BY_SAFE_FIXTURE
    ) == (None, None)
    # a plain code still resolves -- it never needed recparser's table
    assert replay_ingest.resolve_replay_map("BorderY10", None, MAP_BY_SAFE_FIXTURE) == (3, "Border")


# --- backfill_replay_map (issue #169) ---------------------------------------------------------

BACKFILL_MAP_CODE_ID = "test-169-code"
BACKFILL_MAP_PLACEHOLDER_ID = "test-169-placeholder"
BACKFILL_MAP_NORAW_ID = "test-169-noraw"
BACKFILL_MAP_UNCATALOGUED_ID = "test-169-uncatalogued"


def _insert_match_with_map(conn, match_id, stored_map, raw_map=None):
    """A replay_matches row holding whatever the parser wrote into `map`, pre-#169."""
    cur = conn.cursor()
    raw = None
    if raw_map is not None:
        raw = psycopg2.extras.Json({"matchID": match_id, "rounds": [{"map": raw_map}]})
    cur.execute(
        """
        INSERT INTO replay_matches
            (match_id, played_at, map, mode, rounds_count, raw_response, source)
        VALUES (%s, '2026-01-01T00:00:00Z', %s, 'Bomb', 1, %s, 'rec-parser')
        """,
        (match_id, stored_map, raw),
    )
    conn.commit()


def _stored_map(conn, match_id):
    cur = conn.cursor()
    cur.execute("SELECT map, map_id FROM replay_matches WHERE match_id = %s", (match_id,))
    return cur.fetchone()


def test_backfill_replay_map_resolves_parser_code(db_conn):
    """'BorderY10' is what 12 of 35 real rows held -- it must become 'Border'."""
    _cleanup_rederive_rows(db_conn, [BACKFILL_MAP_CODE_ID])
    _insert_match_with_map(
        db_conn, BACKFILL_MAP_CODE_ID, "BorderY10",
        raw_map={"id": 407987100456, "name": "BorderY10"},
    )
    try:
        summary = replay_ingest.backfill_replay_map(match_ids=[BACKFILL_MAP_CODE_ID])
        assert summary["updated"] == 1
        assert _stored_map(db_conn, BACKFILL_MAP_CODE_ID) == ("Border", 3)
    finally:
        _cleanup_rederive_rows(db_conn, [BACKFILL_MAP_CODE_ID])


def test_backfill_replay_map_resolves_numeric_placeholder(db_conn):
    _cleanup_rederive_rows(db_conn, [BACKFILL_MAP_PLACEHOLDER_ID])
    _insert_match_with_map(
        db_conn, BACKFILL_MAP_PLACEHOLDER_ID, "Map(419965653950)",
        raw_map={"id": 419965653950, "name": "Map(419965653950)"},
    )
    try:
        summary = replay_ingest.backfill_replay_map(match_ids=[BACKFILL_MAP_PLACEHOLDER_ID])
        assert summary["updated"] == 1
        name, map_id = _stored_map(db_conn, BACKFILL_MAP_PLACEHOLDER_ID)
        assert name == "Calypso Casino"
        assert map_id is not None
    finally:
        _cleanup_rederive_rows(db_conn, [BACKFILL_MAP_PLACEHOLDER_ID])


def test_backfill_replay_map_works_without_raw_response(db_conn):
    """Unlike match_type, the map is recoverable from the stored string alone -- a placeholder
    embeds its own numeric id, so pre-raw_response rows are still fixable."""
    _cleanup_rederive_rows(db_conn, [BACKFILL_MAP_NORAW_ID])
    _insert_match_with_map(db_conn, BACKFILL_MAP_NORAW_ID, "Map(419965653950)", raw_map=None)
    try:
        summary = replay_ingest.backfill_replay_map(match_ids=[BACKFILL_MAP_NORAW_ID])
        assert summary["updated"] == 1
        assert _stored_map(db_conn, BACKFILL_MAP_NORAW_ID)[0] == "Calypso Casino"
    finally:
        _cleanup_rederive_rows(db_conn, [BACKFILL_MAP_NORAW_ID])


def test_backfill_replay_map_keeps_uncatalogued_map_readable(db_conn):
    """Stadium 2020 has no `maps` row -- it must stay named, with a NULL FK, not be aliased."""
    _cleanup_rederive_rows(db_conn, [BACKFILL_MAP_UNCATALOGUED_ID])
    _insert_match_with_map(
        db_conn, BACKFILL_MAP_UNCATALOGUED_ID, "Stadium2020",
        raw_map={"id": 405306299908, "name": "Stadium2020"},
    )
    try:
        replay_ingest.backfill_replay_map(match_ids=[BACKFILL_MAP_UNCATALOGUED_ID])
        assert _stored_map(db_conn, BACKFILL_MAP_UNCATALOGUED_ID) == ("Stadium 2020", None)
    finally:
        _cleanup_rederive_rows(db_conn, [BACKFILL_MAP_UNCATALOGUED_ID])


def test_backfill_replay_map_is_rerunnable_noop(db_conn):
    """Re-running must report zero updates -- the column is already correct, unlike match_type
    this cannot lean on an `IS NULL` predicate to detect 'already done'."""
    _cleanup_rederive_rows(db_conn, [BACKFILL_MAP_CODE_ID])
    _insert_match_with_map(
        db_conn, BACKFILL_MAP_CODE_ID, "BorderY10",
        raw_map={"id": 407987100456, "name": "BorderY10"},
    )
    try:
        first = replay_ingest.backfill_replay_map(match_ids=[BACKFILL_MAP_CODE_ID])
        second = replay_ingest.backfill_replay_map(match_ids=[BACKFILL_MAP_CODE_ID])
        assert first["updated"] == 1
        assert second["updated"] == 0
        assert second["unchanged"] == 1
    finally:
        _cleanup_rederive_rows(db_conn, [BACKFILL_MAP_CODE_ID])


# ---------------------------------------------------------------------------
# Kill cause resolution
# ---------------------------------------------------------------------------
# recparser names about two thirds of cause ids; the rest carry an id with no name and must
# degrade to the loadout primary, flagged unconfirmed.

def test_resolve_kill_cause_prefers_the_parser_cause_over_the_loadout_primary():
    event = {"cause": {"name": "SMG-11", "id": 1366019400}}
    loadout = {"primaryWeapon": "M590A1", "secondaryWeapon": "SMG-11"}
    assert replay_ingest._resolve_kill_cause(event, loadout) == ("SMG-11", True)


def test_resolve_kill_cause_returns_non_weapon_causes_verbatim():
    # The whole point of the change: a gadget/ability/melee kill must not report a gun.
    for name in ("NITRO CELL", "ENTRY DENIAL DEVICE", "QUILL GRENADE", "MELEE"):
        event = {"cause": {"name": name, "id": 1}}
        loadout = {"primaryWeapon": "R4-C", "secondaryWeapon": "M45 MEUSOC"}
        assert replay_ingest._resolve_kill_cause(event, loadout) == (name, True)


def test_resolve_kill_cause_falls_back_to_primary_when_the_id_has_no_name():
    # 59 distinct cause ids have no entry in recparser's cause_names.py and resolve to None
    # there. Falling back keeps the feed populated, but never claims to be confirmed.
    event = {"cause": {"name": None, "id": 372271879863}}
    loadout = {"primaryWeapon": "R4-C", "secondaryWeapon": "M45 MEUSOC"}
    assert replay_ingest._resolve_kill_cause(event, loadout) == ("R4-C", False)


def test_resolve_kill_cause_falls_back_when_the_event_predates_the_cause_field():
    # Matches ingested under parser <= 0.2.6 have no "cause" key at all. Those stay readable
    # rather than losing their icon -- all 38 already-ingested matches were in this state.
    event = {"headshot": True}
    loadout = {"primaryWeapon": "MP5", "secondaryWeapon": "P9"}
    assert replay_ingest._resolve_kill_cause(event, loadout) == ("MP5", False)


def test_resolve_kill_cause_survives_a_killer_with_no_loadout():
    # 4.0% of local kills have a named cause but no loadout for the killer. Before this change
    # those rendered no icon at all; the cause is independent of loadouts, so they now resolve.
    assert replay_ingest._resolve_kill_cause({"cause": {"name": "AK-12", "id": 2}}, {}) \
        == ("AK-12", True)
    # Neither source available: unknown, never guessed.
    assert replay_ingest._resolve_kill_cause({}, {}) == (None, False)


def test_resolve_kill_cause_treats_a_blank_name_as_absent():
    event = {"cause": {"name": "", "id": 3}}
    assert replay_ingest._resolve_kill_cause(event, {"primaryWeapon": "F2"}) == ("F2", False)


# --- a kill-feed clock that cannot be a round clock is unknown, not shown (issue #278) ---

@pytest.mark.parametrize("raw,expected", [
    (0, 0.0),
    (0.0, 0.0),
    (45.5, 45.5),
    (171, 171.0),
    (180, 180.0),
])
def test_round_clock_keeps_every_value_a_round_timer_can_produce(raw, expected):
    assert replay_ingest._round_clock(raw) == expected


@pytest.mark.parametrize("raw", [181, 1779.0, 1662, -1, None, "90", True, False])
def test_round_clock_rejects_what_a_round_timer_cannot_produce(raw):
    """1779 rendered as 29:39 on a 16-minute match. Booleans are ints in Python; not a clock."""
    assert replay_ingest._round_clock(raw) is None


def test_build_kill_feed_blanks_an_impossible_clock_but_keeps_the_entry():
    round_data = {
        "loadouts": [{"username": "GreasyJam", "operator": {"name": "Ash"}}],
        "matchFeedback": [
            {"type": {"name": "Kill"}, "username": "GreasyJam", "target": "Enemy",
             "timeInSeconds": 1779.0},
        ],
    }
    feed = replay_ingest._build_kill_feed(round_data)
    assert len(feed) == 1
    assert feed[0]["time_in_seconds"] is None
    assert feed[0]["killer"] == "GreasyJam"


# --- attackers plant the defuser; defenders disable it ---

def _plant_round(role, event_name="DefuserPlantComplete", operator="Warden"):
    return {
        "teams": [{"role": "Attack"}, {"role": "Defense"}],
        "players": [{"username": "GreasyJam", "teamIndex": 0 if role == "Attack" else 1}],
        "loadouts": [{"username": "GreasyJam", "operator": {"name": operator}}],
        "matchFeedback": [
            {"type": {"name": event_name}, "username": "GreasyJam", "timeInSeconds": 63.0},
        ],
    }


def test_build_kill_feed_will_not_credit_a_plant_to_a_defender():
    """A defender cannot plant. The plant still happened, so the line keeps its place and its
    clock with no name on it, and no attacker is invented to take the credit."""
    feed = replay_ingest._build_kill_feed(_plant_round("Defense"))

    assert feed == [{"type": "plant", "text": "The bomb was planted",
                     "time_in_seconds": 63.0, "actor_operator": None}]


def test_build_kill_feed_keeps_an_attacker_plant_attributed():
    feed = replay_ingest._build_kill_feed(_plant_round("Attack", operator="Ash"))

    assert feed == [{"type": "plant", "text": "GreasyJam planted the bomb",
                     "time_in_seconds": 63.0, "actor_operator": "Ash"}]


def test_build_kill_feed_keeps_a_defender_disable_attributed():
    """Disabling the defuser is the defenders' job, so this is the one side-checked event type
    that must stay named."""
    feed = replay_ingest._build_kill_feed(
        _plant_round("Defense", event_name="DefuserDisableComplete"))

    assert feed == [{"type": "disable", "text": "GreasyJam disabled the defuser",
                     "time_in_seconds": 63.0, "actor_operator": "Warden"}]


def test_build_kill_feed_never_calls_a_disable_a_defuse():
    """In Siege the defuser defuses the bomb and the ATTACKERS win, so describing a defender's
    disable as a defuse tells the player they did the opposite of what they did."""
    feed = replay_ingest._build_kill_feed(
        _plant_round("Defense", event_name="DefuserDisableComplete"))

    assert "defused" not in feed[0]["text"]
    assert replay_ingest.KILL_FEED_EVENT_TYPES["DefuserDisableComplete"] == "disable"


def test_build_kill_feed_keeps_a_plant_attributed_when_the_side_is_unknown():
    """An unresolvable side is not evidence of an impossible event -- same never-guess rule the
    rest of this module follows."""
    round_data = _plant_round("Defense")
    round_data["players"] = []
    round_data["teams"] = []

    feed = replay_ingest._build_kill_feed(round_data)

    assert feed == [{"type": "plant", "text": "GreasyJam planted the bomb",
                     "time_in_seconds": 63.0, "actor_operator": "Warden"}]


# --- custom lobbies are practice, not results (issue #292) ---

def test_custom_games_are_excluded_by_default(monkeypatch):
    monkeypatch.delenv("SIEGE_COACH_INCLUDE_CUSTOM_GAMES", raising=False)
    assert replay_ingest.include_custom_games() is False
    clause = replay_ingest._exclude_custom_sql()
    assert "match_type NOT LIKE" in clause and "CustomGame" in clause


def test_null_match_type_is_kept_as_a_real_match(monkeypatch):
    """An unbackfilled row is a real match whose type we have not resolved, not a custom one."""
    monkeypatch.delenv("SIEGE_COACH_INCLUDE_CUSTOM_GAMES", raising=False)
    assert "IS NULL" in replay_ingest._exclude_custom_sql()


@pytest.mark.parametrize("value", ["1", "true", "TRUE", "yes"])
def test_the_env_toggle_brings_custom_games_back(monkeypatch, value):
    monkeypatch.setenv("SIEGE_COACH_INCLUDE_CUSTOM_GAMES", value)
    assert replay_ingest.include_custom_games() is True
    assert replay_ingest._exclude_custom_sql() == ""


@pytest.mark.parametrize("value", ["", "0", "false", "no", "off"])
def test_an_unset_or_falsey_toggle_keeps_them_excluded(monkeypatch, value):
    monkeypatch.setenv("SIEGE_COACH_INCLUDE_CUSTOM_GAMES", value)
    assert replay_ingest.include_custom_games() is False


def test_exclude_clause_qualifies_the_column_when_asked(monkeypatch):
    """The joined queries need rm.match_type; the view queries need a bare match_type."""
    monkeypatch.delenv("SIEGE_COACH_INCLUDE_CUSTOM_GAMES", raising=False)
    assert "rm.match_type" in replay_ingest._exclude_custom_sql("rm.match_type")
    assert "rm." not in replay_ingest._exclude_custom_sql()


# --- derive_local_bursts ------------------------------------------------------------------

import math as _math


def _ray(t, shooter="alice", pitch=0.0, yaw=0.0):
    p, y = _math.radians(pitch), _math.radians(yaw)
    return {"timeSecs": t, "shooter": shooter, "shooterUnknownReason": None,
            "attribution": "geometric", "origin": [0.0, 0.0, 1.18],
            "direction": [_math.cos(p) * _math.cos(y), _math.cos(p) * _math.sin(y), _math.sin(p)],
            "yawDeg": yaw, "pitchDeg": pitch, "rangeM": 10.0, "shotIndex": None}


def _round_with_rays(rays, hits=None):
    return {**LOCAL_ROUND_BASIC, "shotRays": rays, "hits": hits if hits is not None else []}


def test_derive_local_bursts_returns_empty_when_round_has_no_shot_rays():
    assert replay_ingest.derive_local_bursts(LOCAL_ROUND_BASIC) == ([], {})


def test_derive_local_bursts_one_row_per_burst_with_player_context():
    rays = [_ray(150.0, pitch=0.0), _ray(149.9, pitch=3.0), _ray(140.0, pitch=-5.0)]
    rows, aggs = replay_ingest.derive_local_bursts(_round_with_rays(rays))
    assert [r["shots"] for r in rows] == [2, 1]
    first = rows[0]
    assert first["username"] == "alice"
    # alice is teamIndex 0, whose role is "Attack" in LOCAL_ROUND_BASIC.
    assert first["side"] == "Attacker"
    assert first["operator"] == next(
        p["operator"]["name"] for p in LOCAL_ROUND_BASIC["players"] if p["username"] == "alice")
    assert first["weapon"] == next(
        lo["primaryWeapon"] for lo in LOCAL_ROUND_BASIC["loadouts"] if lo["username"] == "alice")
    assert first["vertical_drift_deg"] == pytest.approx(3.0)
    assert first["started_at_secs"] == 150.0


def test_derive_local_bursts_taps_excluded_from_averages_but_counted():
    rays = [_ray(150.0, pitch=0.0), _ray(149.9, pitch=4.0),   # burst, drift 4
            _ray(140.0, pitch=-9.0)]                           # tap
    _, aggs = replay_ingest.derive_local_bursts(_round_with_rays(rays))
    a = aggs["alice"]
    assert a["bursts"] == 2
    assert a["avg_vertical_drift_deg"] == pytest.approx(4.0)
    assert a["tap_ratio"] == pytest.approx(0.5)
    # median first pitch counts every burst, taps included: median of [0, -9]
    assert a["median_first_pitch_deg"] == pytest.approx(-4.5)


def test_derive_local_bursts_mixed_sign_bursts_keep_their_magnitude():
    # One burst climbs 3 degrees, the next drops 3. The signed mean is 0, which reads as
    # flawless control; the magnitude mean is what the trend must run on.
    rays = [_ray(150.0, pitch=0.0), _ray(149.9, pitch=3.0),
            _ray(140.0, pitch=0.0), _ray(139.9, pitch=-3.0)]
    _, aggs = replay_ingest.derive_local_bursts(_round_with_rays(rays))
    a = aggs["alice"]
    assert a["avg_vertical_drift_deg"] == pytest.approx(0.0)
    assert a["avg_abs_vertical_drift_deg"] == pytest.approx(3.0)


def test_derive_local_bursts_averages_are_none_when_only_taps():
    rays = [_ray(150.0), _ray(140.0)]
    _, aggs = replay_ingest.derive_local_bursts(_round_with_rays(rays))
    assert aggs["alice"]["avg_vertical_drift_deg"] is None
    assert aggs["alice"]["avg_spread_deg"] is None
    assert aggs["alice"]["tap_ratio"] == 1.0


def test_derive_local_bursts_unattributed_rays_count_toward_coverage_only():
    rays = [_ray(150.0), _ray(149.9), {**_ray(130.0), "shooter": None,
                                       "shooterUnknownReason": "no_trace_match"}]
    rows, aggs = replay_ingest.derive_local_bursts(_round_with_rays(rays))
    assert len(rows) == 1
    assert list(aggs) == ["alice"]
    assert aggs["alice"]["ray_coverage_pct"] == pytest.approx(66.67, abs=0.01)


def test_derive_local_bursts_kills_in_burst_counts_shooter_kills_inside_the_window():
    rays = [_ray(150.0), _ray(149.9), _ray(149.8)]
    hits = [
        {"shooter": "alice", "victim": "bob", "timeSecs": 149.85, "isKill": True, "headshot": False},
        {"shooter": "alice", "victim": "carl", "timeSecs": 120.0, "isKill": True, "headshot": False},
        {"shooter": "bob", "victim": "alice", "timeSecs": 149.9, "isKill": True, "headshot": False},
    ]
    rows, _ = replay_ingest.derive_local_bursts(_round_with_rays(rays, hits))
    assert rows[0]["kills_in_burst"] == 1


def test_derive_local_bursts_skips_rays_for_unknown_players():
    rays = [_ray(150.0, shooter="nobody")]
    rows, aggs = replay_ingest.derive_local_bursts(_round_with_rays(rays))
    assert rows == [] and aggs == {}


def test_derive_local_bursts_warns_once_per_unknown_shooter(caplog):
    # A name absent from players[] is a join gap, not the attribution gap ray_coverage_pct
    # reports, so it must be visible in the log rather than silently folded into coverage.
    rays = [_ray(150.0, shooter="nobody"), _ray(149.9, shooter="nobody"),
            _ray(140.0, shooter="alice")]
    with caplog.at_level("WARNING"):
        rows, aggs = replay_ingest.derive_local_bursts(_round_with_rays(rays))
    unknown_warnings = [r for r in caplog.records if "unknown player nobody" in r.getMessage()]
    assert len(unknown_warnings) == 1
    assert list(aggs) == ["alice"]


@pytest.mark.parametrize("rays, extra", [
    ("garbage", {}),
    ([1, 2], {}),
    # The warning names the round by its map, which is not always a dict.
    ([1, 2], {"map": "Chalet"}),
])
def test_derive_local_bursts_returns_empty_on_malformed_shot_rays(rays, extra, caplog):
    # Raising here would abort ingest after the match was version-stamped, leaving it
    # un-retryable.
    with caplog.at_level("WARNING"):
        assert replay_ingest.derive_local_bursts(
            {**_round_with_rays(rays), **extra}) == ([], {})
    assert any("malformed shotRays" in r.message for r in caplog.records)


def test_derive_local_bursts_kill_in_overlap_credits_only_the_nearer_burst():
    # Two single-shot bursts 0.4s apart: each burst's own +/-0.5s tolerance window overlaps the
    # other's, so a naive per-burst window check would double-credit a kill that falls in the
    # overlap. It must land on exactly one burst -- whichever is closer.
    rays = [_ray(150.0), _ray(149.6)]
    hits = [{"shooter": "alice", "victim": "bob", "timeSecs": 149.75,
              "isKill": True, "headshot": False}]
    rows, _ = replay_ingest.derive_local_bursts(_round_with_rays(rays, hits))
    assert sum(r["kills_in_burst"] for r in rows) == 1
    nearer = min(rows, key=lambda r: abs(r["started_at_secs"] - 149.75))
    assert nearer["kills_in_burst"] == 1
    assert sum(r["kills_in_burst"] for r in rows if r is not nearer) == 0


def test_derive_local_bursts_skips_a_shooter_whose_ray_is_malformed(caplog):
    bad_ray = {**_ray(150.0, shooter="alice"), "pitchDeg": None}
    good_rays = [_ray(150.0, shooter="bob"), _ray(149.9, shooter="bob")]
    with caplog.at_level("WARNING"):
        rows, aggs = replay_ingest.derive_local_bursts(_round_with_rays([bad_ray] + good_rays))
    assert all(r["username"] == "bob" for r in rows)
    assert "alice" not in aggs
    assert aggs["bob"]["bursts"] == 1
    assert any("alice" in r.message for r in caplog.records)


def test_insert_derived_rows_local_writes_bursts_and_round_aggregates(db_conn):
    try:
        cur = db_conn.cursor()
        match_id = "test-match-insert-bursts"
        cur.execute(
            "INSERT INTO replay_matches (match_id, source) VALUES (%s, 'rec-parser') "
            "ON CONFLICT (match_id) DO NOTHING", (match_id,))
        rays = [_ray(150.0, pitch=0.0), _ray(149.9, pitch=2.0), _ray(140.0)]
        replay_ingest._insert_derived_rows_local(
            cur, match_id, {"rounds": [_round_with_rays(rays)]})

        cur.execute("SELECT shots, vertical_drift_deg, path FROM replay_shot_bursts "
                    "WHERE match_id = %s ORDER BY started_at_secs DESC", (match_id,))
        assert [(r[0], float(r[1]), r[2]) for r in cur.fetchall()] == [
            (2, 2.0, [[0.0, 0.0], [0.0, 2.0]]), (1, 0.0, [[0.0, 0.0]])]

        cur.execute("SELECT bursts, avg_vertical_drift_deg, avg_abs_vertical_drift_deg, tap_ratio, "
                    "ray_coverage_pct FROM replay_operator_round_stats "
                    "WHERE match_id = %s AND username = 'alice'", (match_id,))
        bursts, drift, abs_drift, tap, cov = cur.fetchone()
        assert (bursts, float(drift), float(abs_drift), float(tap), float(cov)) == (
            2, 2.0, 2.0, 0.5, 100.0)

        cur.execute("SELECT bursts FROM replay_operator_round_stats "
                    "WHERE match_id = %s AND username <> 'alice'", (match_id,))
        assert all(r[0] is None for r in cur.fetchall())
    finally:
        db_conn.rollback()


def test_insert_derived_rows_local_leaves_aggregates_null_without_shot_rays(db_conn):
    try:
        cur = db_conn.cursor()
        match_id = "test-match-no-rays"
        cur.execute(
            "INSERT INTO replay_matches (match_id, source) VALUES (%s, 'rec-parser') "
            "ON CONFLICT (match_id) DO NOTHING", (match_id,))
        replay_ingest._insert_derived_rows_local(cur, match_id, {"rounds": [LOCAL_ROUND_BASIC]})
        cur.execute("SELECT count(*) FROM replay_shot_bursts WHERE match_id = %s", (match_id,))
        assert cur.fetchone()[0] == 0
        cur.execute("SELECT bursts, ray_coverage_pct FROM replay_operator_round_stats "
                    "WHERE match_id = %s", (match_id,))
        assert all(r == (None, None) for r in cur.fetchall())
    finally:
        db_conn.rollback()


def test_rederive_stored_matches_replaces_burst_rows(db_conn):
    match_id = "test-match-rederive-bursts"
    try:
        cur = db_conn.cursor()
        raw = {"parserVersion": "0.3.0", "rounds": [_round_with_rays([_ray(150.0), _ray(149.9)])]}
        cur.execute(
            "INSERT INTO replay_matches (match_id, source, raw_response) VALUES (%s, 'rec-parser', %s) "
            "ON CONFLICT (match_id) DO UPDATE SET raw_response = EXCLUDED.raw_response",
            (match_id, psycopg2.extras.Json(raw)))
        cur.execute("INSERT INTO replay_shot_bursts (match_id, round_number, username, shots) "
                    "VALUES (%s, 0, 'stale', 99)", (match_id,))
        db_conn.commit()

        summary = replay_ingest.rederive_stored_matches([match_id])
        assert summary["rederived"] == 1

        cur.execute("SELECT username, shots FROM replay_shot_bursts WHERE match_id = %s", (match_id,))
        assert cur.fetchall() == [("alice", 2)]
    finally:
        cur = db_conn.cursor()
        cur.execute("DELETE FROM replay_matches WHERE match_id = %s", (match_id,))
        db_conn.commit()


# --- recoil_control signal -----------------------------------------------------------------

def _seed_recoil_rounds(cur, match_id, played_at, drifts_by_side, username="RecoilTester"):
    """One match with one round per drift value. drifts_by_side: {side: [drift, ...]}, where a
    drift is a signed mean or a (signed_mean, magnitude_mean) pair for a mixed-sign round."""
    cur.execute(
        "INSERT INTO replay_matches (match_id, source, played_at, match_type) "
        "VALUES (%s, 'rec-parser', %s, 'Ranked') ON CONFLICT (match_id) DO NOTHING",
        (match_id, played_at))
    n = 0
    for side, drifts in drifts_by_side.items():
        for drift in drifts:
            signed, magnitude = drift if isinstance(drift, tuple) else (drift, abs(drift))
            cur.execute(
                "INSERT INTO replay_operator_round_stats (match_id, round_number, username, side, "
                "kills, deaths, bursts, avg_vertical_drift_deg, avg_abs_vertical_drift_deg, "
                "avg_spread_deg, median_first_pitch_deg, tap_ratio, ray_coverage_pct) "
                "VALUES (%s, %s, %s, %s, 0, 0, 4, %s, %s, 1.5, -6.0, 0.25, 90.0)",
                (match_id, n, username, side, signed, magnitude))
            n += 1


def _seed_bursts(cur, match_id, username, weapon, count, shots=4, kills=0, marker=0.0,
                 round_number=0):
    """count bursts of `shots` bullets on one weapon in one round. marker is the pitch of the
    second path point, so a test can tell which seeded batch a returned path came from."""
    for i in range(count):
        path = [[0.0, 0.0]] + [[0.0, marker]] * (shots - 1)
        cur.execute(
            "INSERT INTO replay_shot_bursts (match_id, round_number, username, side, weapon, "
            "started_at_secs, shots, vertical_drift_deg, spread_deg, kills_in_burst, path) "
            "VALUES (%s, %s, %s, 'Attacker', %s, %s, %s, %s, 1.0, %s, %s)",
            (match_id, round_number, username, weapon, 170.0 - i, shots, -marker, kills,
             psycopg2.extras.Json(path)))


@pytest.fixture
def recoil_rows(db_conn):
    cur = db_conn.cursor()
    ids = ["test-recoil-m1", "test-recoil-m2", "test-recoil-m3", "test-recoil-m4"]
    try:
        # 16 attacker rounds, drift falling 8 -> 2 over four matches: improving.
        # 8 defender rounds, flat at 5.0: stable.
        for i, mid in enumerate(ids):
            played_at = datetime(2026, 8, 1 + i, tzinfo=timezone.utc)
            _seed_recoil_rounds(cur, mid, played_at, {
                "Attacker": [8.0 - 2 * i] * 4, "Defender": [5.0, 5.0]})
            # SlowMover: attacker drift 6.0 for the first two matches, 5.0 for the last two -- a
            # 1-degree move, big enough to read "improving" at RECOIL_TREND_STABLE_DEG (0.5) but
            # not at the accuracy default (3.0), so this pins the recoil path to its own threshold.
            slow_drift = 6.0 if i < 2 else 5.0
            _seed_recoil_rounds(cur, mid, played_at, {"Attacker": [slow_drift] * 4},
                                 username="SlowMover")
            # DownDragger: attacker drift -2.0 then -5.0, so the muzzle ends further below
            # where the burst started. Signed drift would call that improving; magnitude
            # calls it declining.
            down_drift = -2.0 if i < 2 else -5.0
            _seed_recoil_rounds(cur, mid, played_at, {"Attacker": [down_drift] * 4},
                                 username="DownDragger")
            # SignFlipper: every round mixes a rising and a falling burst, so the signed mean
            # is 0 throughout while the magnitude shrinks 6 -> 3. Signed drift would call that
            # stable at zero; magnitude calls it improving.
            flip = (0.0, 6.0) if i < 2 else (0.0, 3.0)
            _seed_recoil_rounds(cur, mid, played_at, {"Attacker": [flip] * 4},
                                 username="SignFlipper")
            # RecoilTester sprays: 11 PDW9 bursts per match (44, above the 40 cap, so the four
            # oldest drop), 1 AK-12 burst per match (4, below the 5-burst floor), and 2-shot
            # PDW9 bursts that never qualify. Match i's bursts carry marker i + 1. The last
            # match's PDW9 bursts have a kill each.
            _seed_bursts(cur, mid, "RecoilTester", "PDW9", 11, marker=float(i + 1),
                         kills=1 if i == 3 else 0)
            _seed_bursts(cur, mid, "RecoilTester", "AK-12", 1, marker=float(i + 1))
            _seed_bursts(cur, mid, "RecoilTester", "PDW9", 3, shots=2, marker=99.0)
        db_conn.commit()
        yield
    finally:
        for mid in ids:
            cur.execute("DELETE FROM replay_matches WHERE match_id = %s", (mid,))
        db_conn.commit()


def test_get_coaching_signals_recoil_control_by_side_and_trend(recoil_rows):
    signals = replay_ingest.get_coaching_signals("RecoilTester")
    rc = signals["recoil_control"]
    assert rc["rounds"] == 24
    assert rc["bursts"] == 96
    assert rc["ray_coverage_pct"] == 90.0
    att, dfn = rc["by_side"]["Attacker"], rc["by_side"]["Defender"]
    assert att["rounds"] == 16 and att["avg_vertical_drift_deg"] == pytest.approx(5.0)
    assert att["trend"] == "improving"
    assert dfn["trend"] == "stable"
    assert att["tap_ratio"] == 0.25 and att["median_first_pitch_deg"] == -6.0


def test_get_coaching_signals_recoil_control_recent_vs_baseline(recoil_rows):
    rc = replay_ingest.get_coaching_signals("RecoilTester")["recoil_control"]
    # Last three matches (attacker 6,4,2 and defender 5) vs the first (attacker 8, defender 5).
    recent = (6 * 4 + 4 * 4 + 2 * 4 + 5 * 6) / 18
    earlier = (8 * 4 + 5 * 2) / 6
    assert rc["recent_vs_baseline"]["matches_recent"] == 3
    assert rc["recent_vs_baseline"]["vertical_drift_delta_deg"] == pytest.approx(
        round(recent - earlier, 2), abs=0.01)


def test_get_coaching_signals_recoil_control_uses_recoil_threshold_not_accuracy_default(recoil_rows):
    # 6.0 -> 5.0 is a 1-degree move: improving at RECOIL_TREND_STABLE_DEG (0.5), stable at the
    # accuracy default (3.0). Only passes if the recoil path threads its own threshold through.
    rc = replay_ingest.get_coaching_signals("SlowMover")["recoil_control"]
    assert rc["by_side"]["Attacker"]["trend"] == "improving"


def test_get_coaching_signals_recoil_control_survives_in_round_sign_cancellation(recoil_rows):
    rc = replay_ingest.get_coaching_signals("SignFlipper")["recoil_control"]
    att = rc["by_side"]["Attacker"]
    assert att["avg_vertical_drift_deg"] == pytest.approx(0.0)
    assert att["avg_abs_vertical_drift_deg"] == pytest.approx(4.5)
    assert att["trend"] == "improving"
    assert rc["recent_vs_baseline"]["vertical_drift_delta_deg"] == pytest.approx(-2.0, abs=0.01)


def test_recoil_spray_ranks_weapons_and_applies_floor_and_cap(recoil_rows):
    spray = replay_ingest.get_coaching_signals("RecoilTester")["recoil_control"]["spray"]
    assert spray["min_shots"] == 3
    assert [w["weapon"] for w in spray["weapons"]] == ["PDW9"]   # AK-12 has 4, under the floor
    pdw = spray["weapons"][0]
    assert pdw["bursts"] == 44 and pdw["shown"] == 40
    assert len(pdw["paths"]) == 40 and len(pdw["kills"]) == 40
    # Chronological: the four oldest (match 1) dropped, so 7 remain from match 1, then 11 each.
    markers = [p[1][1] for p in pdw["paths"]]
    assert markers == [1.0] * 7 + [2.0] * 11 + [3.0] * 11 + [4.0] * 11
    assert pdw["kills"] == [0] * 29 + [1] * 11
    assert pdw["kill_bursts"] == 11
    # Averages over the shown 40 only: |drift| is the marker, spread is 1.0 for every burst.
    assert pdw["avg_abs_vertical_drift_deg"] == pytest.approx(
        (7 * 1 + 11 * 2 + 11 * 3 + 11 * 4) / 40, abs=0.01)
    assert pdw["avg_spread_deg"] == pytest.approx(1.0)


def test_recoil_spray_is_none_below_the_floor(recoil_rows):
    assert replay_ingest.get_coaching_signals("SlowMover")["recoil_control"]["spray"] is None


def test_recoil_spray_excludes_custom_matches(recoil_rows, db_conn):
    cur = db_conn.cursor()
    cur.execute("INSERT INTO replay_matches (match_id, source, played_at, match_type) VALUES "
                "('test-recoil-custom', 'rec-parser', %s, 'CustomGameOnline')",
                (datetime(2026, 8, 9, tzinfo=timezone.utc),))
    _seed_bursts(cur, "test-recoil-custom", "SlowMover", "MP5", 6, marker=5.0)
    db_conn.commit()
    try:
        assert replay_ingest.get_coaching_signals("SlowMover")["recoil_control"]["spray"] is None
    finally:
        cur.execute("DELETE FROM replay_matches WHERE match_id = 'test-recoil-custom'")
        db_conn.commit()


def test_recoil_spray_failure_leaves_the_tiles_intact(recoil_rows):
    with mock.patch.object(replay_ingest, "_recoil_spray", side_effect=RuntimeError("boom")):
        rc = replay_ingest.get_coaching_signals("RecoilTester")["recoil_control"]
    assert rc is not None and "Attacker" in rc["by_side"]
    assert rc["spray"] is None


def test_recoil_spray_keeps_top_three_weapons_by_count_then_name(recoil_rows, db_conn):
    cur = db_conn.cursor()
    for weapon, n in (("MP5", 7), ("AK-12", 9), ("417", 7), ("R4-C", 6)):
        _seed_bursts(cur, "test-recoil-m4", "CapTester", weapon, n, marker=1.0)
    # CapTester also needs MIN_COACHING_ROUNDS rounds of burst data for the block to exist.
    _seed_recoil_rounds(cur, "test-recoil-m4", datetime(2026, 8, 4, tzinfo=timezone.utc),
                        {"Attacker": [2.0] * 10}, username="CapTester")
    db_conn.commit()
    spray = replay_ingest.get_coaching_signals("CapTester")["recoil_control"]["spray"]
    assert [(w["weapon"], w["bursts"]) for w in spray["weapons"]] == [
        ("AK-12", 9), ("417", 7), ("MP5", 7)]


def test_get_coaching_signals_recoil_control_trend_on_drift_magnitude(recoil_rows):
    # Drift going -2 to -5 is more drift, not less, so it must read as declining and the
    # baseline delta must be positive.
    rc = replay_ingest.get_coaching_signals("DownDragger")["recoil_control"]
    assert rc["by_side"]["Attacker"]["trend"] == "declining"
    assert rc["recent_vs_baseline"]["vertical_drift_delta_deg"] == pytest.approx(2.0, abs=0.01)


def test_get_coaching_signals_recoil_control_failure_does_not_null_other_signals(recoil_rows):
    with mock.patch.object(replay_ingest, "_median", side_effect=RuntimeError("boom")):
        signals = replay_ingest.get_coaching_signals("RecoilTester")
    assert signals is not None
    assert signals["total_rounds"] == 24
    assert signals["recoil_control"] is None


def test_get_coaching_signals_recoil_control_none_without_burst_rows(db_conn):
    cur = db_conn.cursor()
    ids = [f"test-recoil-nodata-{i}" for i in range(3)]
    try:
        for i, mid in enumerate(ids):
            cur.execute("INSERT INTO replay_matches (match_id, source, match_type) "
                        "VALUES (%s, 'rec-parser', 'Ranked')", (mid,))
            for r in range(4):
                cur.execute("INSERT INTO replay_operator_round_stats (match_id, round_number, "
                            "username, side, kills, deaths, shots_fired, shots_hit, shot_accuracy_pct) "
                            "VALUES (%s, %s, 'NoRayTester', 'Attacker', 0, 0, 10, 3, 30.0)", (mid, r))
        db_conn.commit()
        signals = replay_ingest.get_coaching_signals("NoRayTester")
        assert signals is not None
        assert signals["recoil_control"] is None
    finally:
        for mid in ids:
            cur.execute("DELETE FROM replay_matches WHERE match_id = %s", (mid,))
        db_conn.commit()


def test_accuracy_trend_threshold_parameter():
    # Drifts shrinking by 1 degree: stable at the accuracy threshold (3.0), improving at the
    # recoil threshold.
    values = [-8.0, -8.0, -7.0, -7.0]
    assert replay_ingest._accuracy_trend(values) == "stable"
    assert replay_ingest._accuracy_trend(
        values, stable_threshold=replay_ingest.RECOIL_TREND_STABLE_DEG) == "improving"
