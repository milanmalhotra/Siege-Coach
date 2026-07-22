import json
import os
from pathlib import Path

import psycopg2.extras
import pytest

import siege_coach_backend.data.replay_ingest as replay_ingest

FIXTURE_PATH = os.path.join(os.path.dirname(__file__), "..", "fixtures", "_replay_response.json")


def _load_round0():
    raw = json.loads(open(FIXTURE_PATH).read())
    return raw["rounds"][0]


def test_derive_operator_round_stats_computes_accuracy_and_kills():
    round0 = _load_round0()
    rows = replay_ingest.derive_operator_round_stats(round0)
    by_username = {r["username"]: r for r in rows}

    greasyjam = by_username["GreasyJam"]
    assert greasyjam["operator"] == "Osa"
    assert greasyjam["side"] == "Attacker"
    assert greasyjam["shots_fired"] == 109
    assert greasyjam["shots_hit"] == 3
    assert greasyjam["shot_accuracy_pct"] == 2.75
    assert greasyjam["kills"] == 3
    assert greasyjam["deaths"] == 0


def test_derive_operator_round_stats_counts_all_gameevents_kills():
    # Issue #58: analysis.hits misses kills entirely (only 3 of round 0's 5 kills have isKill
    # hit rows). gameEvents is the complete record, corroborated by deathTimings (5 == 5).
    round0 = _load_round0()
    rows = replay_ingest.derive_operator_round_stats(round0)
    by_username = {r["username"]: r for r in rows}
    assert sum(r["kills"] for r in rows) == 5
    assert sum(r["deaths"] for r in rows) == 5
    assert by_username["Alpha11719"]["kills"] == 1  # invisible to hits-based counting
    assert by_username["Xquiset"]["kills"] == 1     # invisible to hits-based counting


def test_derive_operator_round_stats_nulls_accuracy_family_when_telemetry_missing():
    # Alpha11719 has a confirmed kill (gameEvents) but ZERO rows in analysis.shots -- shot
    # telemetry is provably missing for him, so the whole accuracy family must be None
    # ("unknown"), never a false "0 shots fired" sitting next to a real kill.
    round0 = _load_round0()
    rows = replay_ingest.derive_operator_round_stats(round0)
    alpha = {r["username"]: r for r in rows}["Alpha11719"]
    assert alpha["kills"] == 1
    assert alpha["shots_fired"] is None
    assert alpha["shots_hit"] is None
    assert alpha["shot_accuracy_pct"] is None
    assert alpha["headshots"] is None
    assert alpha["headshot_pct"] is None


# Hand-built round: one player genuinely fires nothing and gets no kill. The telemetry guard
# must NOT fire -- 0 keeps meaning "fired nothing", None keeps meaning "telemetry missing".
ZERO_SHOTS_ROUND = {
    "header": {"players": [
        {"username": "Quiet", "loadout": {}},
        {"username": "Busy", "loadout": {}},
    ]},
    "analysis": {
        "players": [
            {"playerIndex": 0, "username": "Quiet", "operator": "Rook", "isAttacker": False, "teamIndex": 0},
            {"playerIndex": 1, "username": "Busy", "operator": "Ash", "isAttacker": True, "teamIndex": 1},
        ],
        "shots": [{"playerIndex": 1, "timeInSeconds": 1.0}],
        "hits": [],
        "gameEvents": [],
        "deathTimings": [],
        "outcome": {"winningTeam": 1},
    },
}


def test_derive_operator_round_stats_zero_shots_without_kills_stays_zero():
    rows = replay_ingest.derive_operator_round_stats(ZERO_SHOTS_ROUND)
    quiet = {r["username"]: r for r in rows}["Quiet"]
    assert quiet["shots_fired"] == 0
    assert quiet["shots_hit"] == 0
    assert quiet["shot_accuracy_pct"] is None
    assert quiet["headshots"] == 0
    assert quiet["headshot_pct"] is None


# Hand-built round: a death with no kill event (bleed-out/suicide). deathTimings must count
# it; nobody gets kill credit.
KILLERLESS_DEATH_ROUND = {
    "header": {"players": [
        {"username": "Faller", "loadout": {}},
        {"username": "Other", "loadout": {}},
    ]},
    "analysis": {
        "players": [
            {"playerIndex": 0, "username": "Faller", "operator": "Ash", "isAttacker": True, "teamIndex": 0},
            {"playerIndex": 1, "username": "Other", "operator": "Rook", "isAttacker": False, "teamIndex": 1},
        ],
        "shots": [],
        "hits": [],
        "gameEvents": [],
        "deathTimings": [{"username": "Faller", "timeSecs": 30.0}],
        "outcome": {"winningTeam": 1},
    },
}


def test_derive_operator_round_stats_counts_killerless_death():
    rows = replay_ingest.derive_operator_round_stats(KILLERLESS_DEATH_ROUND)
    by_username = {r["username"]: r for r in rows}
    assert by_username["Faller"]["deaths"] == 1
    assert sum(r["kills"] for r in rows) == 0


# Hand-built round: kill events that don't parse to two known usernames must be skipped and
# logged -- never raise, never guess (spec rule). The structured death still counts.
MALFORMED_KILL_EVENTS_ROUND = {
    "header": {"players": [
        {"username": "A", "loadout": {}},
        {"username": "B", "loadout": {}},
    ]},
    "analysis": {
        "players": [
            {"playerIndex": 0, "username": "A", "operator": "Ash", "isAttacker": True, "teamIndex": 0},
            {"playerIndex": 1, "username": "B", "operator": "Rook", "isAttacker": False, "teamIndex": 1},
        ],
        "shots": [],
        "hits": [],
        "gameEvents": [
            {"type": "kill", "timeSecs": 5.0, "text": "A eliminated B", "headshot": False},
            {"type": "kill", "timeSecs": 6.0, "text": "Stranger killed B", "headshot": False},
            {"type": "kill", "timeSecs": 7.0},
        ],
        "deathTimings": [{"username": "B", "timeSecs": 6.0}],
        "outcome": {"winningTeam": 0},
    },
}


def test_derive_operator_round_stats_skips_unparseable_kill_events():
    rows = replay_ingest.derive_operator_round_stats(MALFORMED_KILL_EVENTS_ROUND)
    by_username = {r["username"]: r for r in rows}
    assert sum(r["kills"] for r in rows) == 0
    assert by_username["B"]["deaths"] == 1


def test_derive_operator_round_stats_deduplicates_dbno_and_kill_hit_entries():
    # chibbing.npc died exactly once. Deaths now count from deathTimings (one entry per death,
    # can't double-count); this stays as a regression guard on the old hits-based bug where a
    # single bullet's DBNO + kill-confirmation duplicate entries could count twice.
    round0 = _load_round0()
    rows = replay_ingest.derive_operator_round_stats(round0)
    by_username = {r["username"]: r for r in rows}
    assert by_username["chibbing.npc"]["deaths"] == 1


def test_derive_operator_round_stats_counts_headshots():
    # Verified directly against the fixture: all 3 of GreasyJam's distinct hits in round 0 are
    # headshots (confirmed via raw hit inspection during planning), so headshot_pct is 100.0.
    round0 = _load_round0()
    rows = replay_ingest.derive_operator_round_stats(round0)
    by_username = {r["username"]: r for r in rows}

    greasyjam = by_username["GreasyJam"]
    assert greasyjam["headshots"] == 3
    assert greasyjam["headshot_pct"] == 100.0


def test_derive_operator_round_stats_headshot_pct_none_when_no_hits():
    # Alpha11719 is the telemetry-guard case (has a gameEvents kill, zero analysis.shots rows)
    # -- headshots is None ("unknown"), not 0, under the guard established for issue #58.
    round0 = _load_round0()
    rows = replay_ingest.derive_operator_round_stats(round0)
    by_username = {r["username"]: r for r in rows}

    alpha = by_username["Alpha11719"]
    assert alpha["headshots"] is None
    assert alpha["headshot_pct"] is None


def test_derive_operator_round_stats_headshot_dedup_does_not_corrupt_kills():
    # Regression guard: headshot counting is keyed on deduped hit identity (a shot's
    # DBNO/kill-confirmation duplicate entries disagree on isKill by design but agree on
    # headshot), while kills/deaths are derived independently from gameEvents. This guards
    # against headshot dedup logic ever bleeding into and corrupting the kill/death counts.
    round0 = _load_round0()
    rows = replay_ingest.derive_operator_round_stats(round0)
    by_username = {r["username"]: r for r in rows}
    assert by_username["GreasyJam"]["kills"] == 3
    assert by_username["chibbing.npc"]["deaths"] == 1


def test_derive_operator_round_stats_extracts_weapons_from_header():
    round0 = _load_round0()
    rows = replay_ingest.derive_operator_round_stats(round0)
    by_username = {r["username"]: r for r in rows}

    greasyjam = by_username["GreasyJam"]
    assert greasyjam["primary_weapon"] == "PDW9"
    assert greasyjam["secondary_weapon"] == "PMM"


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
        {"name": "ENEMY TEAM", "startingScore": 1, "score": 0, "won": False, "role": "Defense"},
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


def test_derive_local_round_stats_shots_and_accuracy():
    rows = replay_ingest.derive_local_round_stats(LOCAL_ROUND_BASIC)
    alice = {r["username"]: r for r in rows}["alice"]
    assert alice["shots_fired"] == 2
    assert alice["shots_hit"] == 1
    assert alice["shot_accuracy_pct"] == 50.0
    assert alice["headshots"] == 1
    assert alice["headshot_pct"] == 100.0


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
    assert bob["headshots"] is None
    assert bob["headshot_pct"] is None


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
# the round (team 0's "won": True) -- a real clutch. Named LOCAL_CLUTCH_ROUND (not the
# brief's CLUTCH_ROUND) because a module-level CLUTCH_ROUND already exists further down for
# the r6data-shaped derive_clutches() tests -- reusing the name would rebind it for whichever
# tests run against the later definition.
LOCAL_CLUTCH_ROUND = {
    "players": [
        {"username": "alice", "teamIndex": 0, "operator": {"name": "Ash", "id": 1}},
        {"username": "ally", "teamIndex": 0, "operator": {"name": "Sledge", "id": 3}},
        {"username": "bob", "teamIndex": 1, "operator": {"name": "Rook", "id": 2}},
    ],
    "teams": [
        {"name": "YOUR TEAM", "startingScore": 0, "score": 1, "won": True, "role": "Attack"},
        {"name": "ENEMY TEAM", "startingScore": 1, "score": 0, "won": False, "role": "Defense"},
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


# --- derive_local_engagements (issue #66) ------------------------------------------------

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


def test_derive_engagements_no_return_fire():
    round0 = _load_round0()
    engagements = replay_ingest.derive_engagements(round0)
    match = next(e for e in engagements if e["player_b"] == "chibbing.npc")
    assert match["player_a"] == "GreasyJam"
    assert match["first_shooter"] == "GreasyJam"
    assert match["winner"] == "GreasyJam"
    assert match["outcome"] == "shooter_won_no_return_fire"


def test_derive_engagements_outcome_when_victim_shoots_first():
    # mona.lyssa fires within the window before GreasyJam's kill shot but still dies --
    # first_shooter is the loser here, which is a distinct outcome from a clean kill or from
    # the winner taking return fire after shooting first (GitHub issue reported by user).
    round0 = _load_round0()
    engagements = replay_ingest.derive_engagements(round0)
    match = next(e for e in engagements if e["player_b"] == "mona.lyssa")
    assert match["player_a"] == "GreasyJam"
    assert match["first_shooter"] == "mona.lyssa"
    assert match["winner"] == "GreasyJam"
    assert match["outcome"] == "shooter_won_despite_taking_first_shot"


# Hand-built round data for the one outcome branch the real fixture doesn't contain: the
# eventual winner fires first, the victim gets a shot back before dying, and the winner still
# wins. Same hand-built pattern as CLUTCH_ROUND below.
RETURN_FIRE_ROUND = {
    "analysis": {
        "players": [
            {"playerIndex": 0, "username": "Shooter"},
            {"playerIndex": 1, "username": "Victim"},
        ],
        "shots": [
            {"playerIndex": 0, "timeInSeconds": 1.0},
            {"playerIndex": 1, "timeInSeconds": 2.0},
            {"playerIndex": 0, "timeInSeconds": 3.0},
        ],
        "gameEvents": [
            {"type": "kill", "timeSecs": 3.0, "text": "Shooter killed Victim", "headshot": False},
        ],
    }
}


def test_derive_engagements_outcome_when_shooter_shoots_first_and_takes_return_fire():
    engagements = replay_ingest.derive_engagements(RETURN_FIRE_ROUND)
    assert len(engagements) == 1
    match = engagements[0]
    assert match["first_shooter"] == "Shooter"
    assert match["winner"] == "Shooter"
    assert match["outcome"] == "shooter_won_after_return_fire"


def test_derive_engagements_returns_one_row_per_kill():
    round0 = _load_round0()
    engagements = replay_ingest.derive_engagements(round0)
    # 5 kills in round 0 per gameEvents/deathTimings; hits-based counting only ever saw 3 (#58).
    assert len(engagements) == 5


def test_derive_engagements_is_trade_always_false_this_pass():
    # analysis.trades[]'s shape is undocumented by r6data and unverified (GitHub issue #23) --
    # every engagement gets is_trade=False until that's resolved with a real example.
    round0 = _load_round0()
    engagements = replay_ingest.derive_engagements(round0)
    assert all(e["is_trade"] is False for e in engagements)
    assert len(engagements) == 5


def test_derive_engagements_covers_kills_invisible_to_hits():
    # Xquiset's kill has no isKill hits row at all -- it exists only in gameEvents (#58).
    round0 = _load_round0()
    engagements = replay_ingest.derive_engagements(round0)
    match = next(e for e in engagements if e["player_a"] == "Xquiset")
    assert match["player_b"] == "Maximusbman1"
    assert match["winner"] == "Xquiset"
    assert match["first_shooter"] == "Xquiset"
    assert match["outcome"] == "shooter_won_no_return_fire"
    assert match["headshot"] is True


def test_derive_engagements_nulls_heuristic_when_shooter_telemetry_missing():
    # Alpha11719 got a kill but has zero shots rows: the first-shooter heuristic would emit a
    # false "shooter_won_no_return_fire", so both heuristic fields are None instead. The kill
    # itself is still fully credited.
    round0 = _load_round0()
    engagements = replay_ingest.derive_engagements(round0)
    match = next(e for e in engagements if e["player_a"] == "Alpha11719")
    assert match["player_b"] == "Brother_Clutch"
    assert match["winner"] == "Alpha11719"
    assert match["first_shooter"] is None
    assert match["outcome"] is None
    assert match["headshot"] is False


def test_derive_engagements_headshot_flag_from_game_events():
    round0 = _load_round0()
    engagements = replay_ingest.derive_engagements(round0)
    match = next(e for e in engagements if e["player_b"] == "chibbing.npc")
    assert match["headshot"] is True


def test_derive_engagements_skips_unparseable_kill_events():
    # Reuses MALFORMED_KILL_EVENTS_ROUND from the round-stats tests above.
    assert replay_ingest.derive_engagements(MALFORMED_KILL_EVENTS_ROUND) == []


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
            "SELECT map, mode, rounds_count FROM replay_matches WHERE match_id = %s", (TEST_MATCH_ID,)
        )
        assert cur.fetchone() == ("BorderY10", "QuickMatchBomb", 1)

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
        assert result["weakest_map"] == {"map": "Bank", "accuracy": 10.0, "rounds": 3}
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


def test_ingest_one_folder_local_preserves_existing_blue_orange_score_on_conflict(
    tmp_path, monkeypatch, db_conn
):
    # r6-rec-parser can't determine blue_score/orange_score (design spec's "Backfill UPDATE
    # semantics") -- the new INSERT's column list and its ON CONFLICT ... DO UPDATE SET clause
    # both deliberately omit them, so a pre-existing match's scores must survive a local-parser
    # re-ingestion untouched instead of getting clobbered to NULL, while other columns (e.g.
    # map) still update normally.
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

        fake_match = _local_match([_local_round()])
        monkeypatch.setattr(
            replay_ingest.rec_parser_client, "parse_match_local", lambda f: fake_match
        )
        replay_ingest._ingest_one_folder(db_conn, folder)

        cur.execute(
            "SELECT blue_score, orange_score, map FROM replay_matches WHERE match_id = %s",
            (TEST_MATCH_ID,),
        )
        blue, orange, map_name = cur.fetchone()
        assert (blue, orange) == (7, 3)      # preserved, not clobbered to NULL
        assert map_name == "BorderY10"       # other columns still update normally
    finally:
        _cleanup_test_rows(db_conn, folder.name)


# The tests below exercise get_match_history() (match history routing), reusing the module-level
# db_conn fixture. Uses its own test username/match IDs, distinct from COACH_USERNAME's fixtures
# above, so the two test groups never interfere.

MATCH_HISTORY_USERNAME = "TestPlayer99"
MATCH_HISTORY_IDS = ["test-mh-1", "test-mh-2", "test-mh-3"]


def _insert_match_history_fixture(conn, match_id, played_at, map_name, mode, blue_score,
                                   orange_score, kills, deaths, shots_fired, shots_hit):
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO replay_matches
            (match_id, played_at, map, mode, rounds_count, blue_score, orange_score)
        VALUES (%s, %s, %s, %s, 1, %s, %s)
        ON CONFLICT (match_id) DO NOTHING
        """,
        (match_id, played_at, map_name, mode, blue_score, orange_score),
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
    _cleanup_match_history_rows(db_conn, MATCH_HISTORY_IDS)
    _insert_match_history_fixture(
        db_conn, "test-mh-1", "2026-01-01T00:00:00Z", "Oregon", "QuickMatchBomb",
        4, 3, kills=3, deaths=1, shots_fired=50, shots_hit=25,
    )
    _insert_match_history_fixture(
        db_conn, "test-mh-2", "2026-01-02T00:00:00Z", "Chalet", "RankedBomb",
        5, 2, kills=5, deaths=2, shots_fired=80, shots_hit=40,
    )
    _insert_match_history_fixture(
        db_conn, "test-mh-3", "2026-01-03T00:00:00Z", "Bank", "QuickMatchBomb",
        2, 6, kills=1, deaths=4, shots_fired=30, shots_hit=9,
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
    rows = replay_ingest.get_match_history(MATCH_HISTORY_USERNAME, None, "ranked")
    assert [r["match_id"] for r in rows] == ["test-mh-2"]


def test_get_match_history_unrecognized_mode_applies_no_filter(match_history_fixture):
    rows = replay_ingest.get_match_history(MATCH_HISTORY_USERNAME, None, "banana")
    assert len(rows) == 3


def test_get_match_history_no_matches_for_unknown_player(match_history_fixture):
    rows = replay_ingest.get_match_history("NobodyEverPlayedThis", None, None)
    assert rows == []


def test_get_match_history_username_case_insensitive(match_history_fixture):
    rows = replay_ingest.get_match_history(MATCH_HISTORY_USERNAME.lower(), None, None)
    assert len(rows) == 3


def test_get_match_history_zero_n_applies_no_limit(match_history_fixture):
    rows = replay_ingest.get_match_history(MATCH_HISTORY_USERNAME, 0, None)
    assert [r["match_id"] for r in rows] == ["test-mh-3", "test-mh-2", "test-mh-1"]


def test_get_match_history_negative_n_applies_no_limit(match_history_fixture):
    rows = replay_ingest.get_match_history(MATCH_HISTORY_USERNAME, -1, None)
    assert [r["match_id"] for r in rows] == ["test-mh-3", "test-mh-2", "test-mh-1"]


def test_get_match_history_non_int_n_applies_no_limit(match_history_fixture):
    rows = replay_ingest.get_match_history(MATCH_HISTORY_USERNAME, "2", None)
    assert [r["match_id"] for r in rows] == ["test-mh-3", "test-mh-2", "test-mh-1"]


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


# Hand-built round data for clutch testing -- the one real fixture available has no clutch
# situation (round 0 is a clean 5-0 elimination where the eventual sole survivor on the losing
# team also dies before the round ends; verified during planning). Same pattern as this
# codebase's other pure-function unit tests using fixed input dicts (e.g. tests/test_evaluation.py).
CLUTCH_ROUND = {
    "analysis": {
        "players": [
            {"username": "Alice", "teamIndex": 0},
            {"username": "Bob", "teamIndex": 0},
            {"username": "Carol", "teamIndex": 1},
            {"username": "Dave", "teamIndex": 1},
        ],
        "deathTimings": [
            {"username": "Bob", "timeSecs": 10.0},
            {"username": "Carol", "timeSecs": 20.0},
            {"username": "Dave", "timeSecs": 30.0},
        ],
        "outcome": {"winningTeam": 0},
    }
}


def test_derive_clutches_credits_sole_survivor_who_wins():
    result = replay_ingest.derive_clutches(CLUTCH_ROUND)
    assert result["Alice"] is True


def test_derive_clutches_does_not_credit_a_survivor_who_then_dies():
    # Dave becomes team 1's sole survivor after Carol dies, but Dave also dies before the
    # round ends -- not a clutch even though he was briefly the last one alive.
    result = replay_ingest.derive_clutches(CLUTCH_ROUND)
    assert result["Dave"] is False


def test_derive_clutches_never_credits_a_player_who_never_becomes_sole_survivor():
    result = replay_ingest.derive_clutches(CLUTCH_ROUND)
    assert "Bob" not in result
    assert "Carol" not in result


def test_derive_clutches_real_fixture_round_has_no_clutch():
    # Round 0 of the real fixture is a clean 5-0 elimination: the team that gets reduced to
    # one survivor (Maximusbman1) also has that survivor die before the round ends.
    round0 = _load_round0()
    result = replay_ingest.derive_clutches(round0)
    assert result.get("Maximusbman1", False) is False


def test_derive_operator_round_stats_wires_in_is_clutch():
    round0 = _load_round0()
    rows = replay_ingest.derive_operator_round_stats(round0)
    by_username = {r["username"]: r for r in rows}
    # No one clutches in this round (see test above) -- every row's is_clutch is False.
    assert all(r["is_clutch"] is False for r in rows)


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

    raw_response = {
        "matchID": MATCH_DETAIL_ID,
        "rounds": [
            {"analysis": {"gameEvents": [
                {"type": "phase", "timeSecs": 0, "text": "action phase"},
                {"type": "kill", "timeSecs": 10.0, "text": "DetailTestUser killed Bot1", "headshot": True},
            ]}},
        ],
    }
    cur.execute(
        """
        INSERT INTO replay_matches (match_id, played_at, map, mode, rounds_count, blue_score,
                                     orange_score, raw_response)
        VALUES (%s, '2026-07-01T00:00:00Z', 'Bank', 'QuickMatchBomb', 1, 5, 2, %s)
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


def test_get_match_detail_returns_full_shape(match_detail_fixture):
    detail = replay_ingest.get_match_detail(MATCH_DETAIL_USERNAME, MATCH_DETAIL_ID)

    assert detail["match_id"] == MATCH_DETAIL_ID
    assert detail["map"] == "Bank"
    assert detail["blue_score"] == 5
    assert detail["orange_score"] == 2

    assert len(detail["rounds"]) == 1
    round0 = detail["rounds"][0]
    assert round0["headshots"] == 1
    assert round0["headshot_pct"] == 100.0
    assert round0["primary_weapon"] == "R4-C"
    assert round0["secondary_weapon"] == "5.7 USG"
    assert round0["is_clutch"] is True

    assert len(detail["engagements"]) == 1
    assert detail["engagements"][0]["is_trade"] is False

    assert detail["play_by_play"] == ["DetailTestUser killed Bot1"]


def test_get_match_detail_defaults_to_most_recent_match(match_detail_fixture):
    detail = replay_ingest.get_match_detail(MATCH_DETAIL_USERNAME)
    assert detail["match_id"] == MATCH_DETAIL_ID


def test_get_match_detail_returns_none_for_unknown_player():
    assert replay_ingest.get_match_detail("NobodyEverPlayedThis") is None


def test_get_match_detail_returns_none_for_unknown_match_id(match_detail_fixture):
    assert replay_ingest.get_match_detail(MATCH_DETAIL_USERNAME, "no-such-match") is None


def test_get_match_detail_empty_play_by_play_when_raw_response_null(db_conn):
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
        assert detail["play_by_play"] == []
    finally:
        cur.execute("DELETE FROM replay_operator_round_stats WHERE match_id = %s", (match_id,))
        cur.execute("DELETE FROM replay_matches WHERE match_id = %s", (match_id,))
        db_conn.commit()


def test_get_match_detail_skips_kill_events_missing_text(db_conn):
    # Regression guard: a malformed gameEvents entry (typed "kill" but missing "text") must
    # not crash the whole match_detail response -- it should just be skipped, not raise and
    # fold the entire match to None (which would misleadingly report "no match history found"
    # for a match that genuinely exists).
    match_id = "test-md-badevent"
    cur = db_conn.cursor()
    cur.execute("DELETE FROM replay_operator_round_stats WHERE match_id = %s", (match_id,))
    cur.execute("DELETE FROM replay_matches WHERE match_id = %s", (match_id,))
    db_conn.commit()

    raw_response = {
        "matchID": match_id,
        "rounds": [
            {"analysis": {"gameEvents": [
                {"type": "kill", "timeSecs": 5.0, "text": "GoodUser killed Bot1"},
                {"type": "kill", "timeSecs": 10.0},  # malformed: no "text" key
            ]}},
        ],
    }
    try:
        cur.execute(
            "INSERT INTO replay_matches (match_id, played_at, map, mode, rounds_count, raw_response) "
            "VALUES (%s, '2026-01-01T00:00:00Z', 'Oregon', 'QuickMatchBomb', 1, %s)",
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

        assert detail is not None, "a malformed gameEvents entry must not discard the whole match_detail response"
        assert detail["play_by_play"] == ["GoodUser killed Bot1"]
    finally:
        cur.execute("DELETE FROM replay_operator_round_stats WHERE match_id = %s", (match_id,))
        cur.execute("DELETE FROM replay_matches WHERE match_id = %s", (match_id,))
        db_conn.commit()


def test_get_match_detail_play_by_play_for_rec_parser_sourced_match(db_conn):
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
                    # non-Kill event -- must be skipped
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
        assert detail["play_by_play"] == [
            "BallCradler killed Xquiset",
            "GreasyJam killed wiseIdea",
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


def _insert_match_with_raw(conn, match_id, raw_response, source="r6data"):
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
    round0 = _load_round0()
    _insert_match_with_raw(db_conn, REDERIVE_ID, {"matchID": REDERIVE_ID, "rounds": [round0]})
    try:
        summary = replay_ingest.rederive_stored_matches(match_ids=[REDERIVE_ID])

        assert summary == {"rederived": 1, "skipped_no_raw": 0, "failed": 0}

        cur = db_conn.cursor()
        cur.execute(
            "SELECT kills FROM replay_operator_round_stats WHERE match_id = %s AND username = %s",
            (REDERIVE_ID, "GreasyJam"),
        )
        assert cur.fetchone() == (3,)  # stale row (kills=1) fully replaced

        cur.execute(
            "SELECT shots_fired, kills FROM replay_operator_round_stats "
            "WHERE match_id = %s AND username = %s",
            (REDERIVE_ID, "Alpha11719"),
        )
        assert cur.fetchone() == (None, 1)  # gameEvents kill + telemetry-guard NULL

        cur.execute("SELECT count(*) FROM replay_engagements WHERE match_id = %s", (REDERIVE_ID,))
        assert cur.fetchone()[0] == 5

        cur.execute("SELECT parser_version FROM replay_matches WHERE match_id = %s", (REDERIVE_ID,))
        assert cur.fetchone() == ("r6-parser-1.0.0",)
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
    round0 = _load_round0()
    # "rounds" entries missing "analysis" -> derivation raises for this match only.
    _insert_match_with_raw(db_conn, REDERIVE_BAD_ID, {"matchID": REDERIVE_BAD_ID, "rounds": [{}]})
    _insert_match_with_raw(db_conn, REDERIVE_ID, {"matchID": REDERIVE_ID, "rounds": [round0]})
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
        assert cur.fetchone()[0] == 5
    finally:
        _cleanup_rederive_rows(db_conn, ids)


REDERIVE_LOCAL_ID = "test-rederive-local"


@pytest.mark.skipif(
    not os.path.exists(REC_PARSER_FIXTURE_PATH), reason="_rec_parser_response.json not generated"
)
def test_rederive_stored_matches_dispatches_to_local_derivation_for_rec_parser_source(db_conn):
    # Issue #66 follow-up: rederive_stored_matches() must dispatch by source, the same way
    # _ingest_one_folder() already does -- a rec-parser-sourced raw_response has no "analysis"
    # key at all, so calling the r6data-shaped _insert_derived_rows() on it would raise for
    # every one of the real 30 backfilled matches whenever this ran without an explicit
    # match_ids filter excluding them.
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
