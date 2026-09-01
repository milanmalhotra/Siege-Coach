import pytest

from siege_coach_backend.data import replay_positions
from siege_coach_backend.data.connection import get_conn
from siege_coach_backend.data.replay_positions import get_match_replay

TEST_MATCH_ID = "test-replay-positions-match-0001"


def _cleanup(conn):
    cur = conn.cursor()
    cur.execute("DELETE FROM replay_operator_round_stats WHERE match_id = %s", (TEST_MATCH_ID,))
    cur.execute("DELETE FROM replay_matches WHERE match_id = %s", (TEST_MATCH_ID,))
    conn.commit()


@pytest.fixture
def db_conn():
    conn = get_conn()
    try:
        yield conn
    finally:
        # Always runs, even on a failed assertion mid-test -- a test's own inline
        # _cleanup(conn) calls are pre-test hygiene, not a substitute for this.
        _cleanup(conn)
        conn.close()


def _insert_match(conn, raw_response, source="rec-parser"):
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO replay_matches
            (match_id, played_at, map, mode, rounds_count, raw_response, parser_version, source)
        VALUES (%s, NOW(), 'Border', 'Bomb', %s, %s, %s, %s)
        ON CONFLICT (match_id) DO UPDATE SET raw_response = EXCLUDED.raw_response,
            parser_version = EXCLUDED.parser_version, source = EXCLUDED.source
        """,
        (TEST_MATCH_ID, len(raw_response["rounds"]), psycopg2_json(raw_response),
         raw_response.get("parserVersion"), source),
    )
    conn.commit()


def psycopg2_json(value):
    import json
    from psycopg2.extras import Json
    return Json(value)


def _insert_round_stats(conn, round_number, rows):
    cur = conn.cursor()
    for username, side, operator in rows:
        cur.execute(
            """
            INSERT INTO replay_operator_round_stats
                (match_id, round_number, username, side, operator, primary_weapon, secondary_weapon,
                 kills, deaths, shots_fired, shots_hit)
            VALUES (%s, %s, %s, %s, %s, 'R4-C', 'M45 MEUSOC', 0, 0, 0, 0)
            """,
            (TEST_MATCH_ID, round_number, username, side, operator),
        )
    conn.commit()


def _round_with_positions():
    return {
        "positions": {
            "players": [
                {
                    "username": "GreasyJam",
                    "attribution": "binding",
                    "trace": [[2.0, 0.0, 0.0, 0.0], [0.0, 5.0, 0.0, 0.0]],
                    "yaw": [[2.0, 0.0]],
                    "death": None,
                },
                {
                    "username": "Mxagic",
                    "attribution": "elimination",
                    "trace": [[2.0, 10.0, 10.0, 0.0], [1.0, 10.0, 10.0, 0.0]],
                    "yaw": [[2.0, 180.0]],
                    "death": {"timeSecs": 1.0, "x": 10.0, "y": 10.0, "z": 0.0},
                },
            ]
        },
    }


def test_get_match_replay_returns_frames_and_joins_side_and_operator(db_conn):
    _cleanup(db_conn)
    _insert_match(db_conn, {"rounds": [_round_with_positions()]})
    _insert_round_stats(db_conn, 0, [
        ("GreasyJam", "Attacker", "Ace"),
        ("Mxagic", "Defender", "Rook"),
    ])

    result = get_match_replay(TEST_MATCH_ID, 0)

    assert result["available"] is True
    assert result["duration_s"] == 2.0
    assert result["origin"] == 2.0  # max trace-start across players, the round's nominal timer
    by_username = {p["username"]: p for p in result["players"]}
    assert by_username["GreasyJam"]["side"] == "attack"
    assert by_username["GreasyJam"]["operator"] == "Ace"
    assert by_username["Mxagic"]["side"] == "defense"
    assert by_username["Mxagic"]["death"] == {"t": 1.0, "x": 10.0, "y": 10.0, "z": 0.0}
    assert len(by_username["GreasyJam"]["frames"]) > 0
    assert by_username["GreasyJam"]["frames"][0]["t"] == 0.0
    assert by_username["GreasyJam"]["shot_times"] == []  # round_data has no "shots" key

    _cleanup(db_conn)


def test_get_match_replay_maps_null_or_unrecognized_side_to_none(db_conn):
    # replay_operator_round_stats.side is nullable -- SIDE_BY_TEAM_ROLE.get(team_role) in
    # replay_ingest.py returns None for an unrecognized team_role. That genuine "unknown" case
    # must surface as side=None, never silently collapse to "defense".
    _cleanup(db_conn)
    _insert_match(db_conn, {"rounds": [_round_with_positions()]})
    _insert_round_stats(db_conn, 0, [
        ("GreasyJam", None, "Ace"),
        ("Mxagic", "Defender", "Rook"),
    ])

    result = get_match_replay(TEST_MATCH_ID, 0)

    by_username = {p["username"]: p for p in result["players"]}
    assert by_username["GreasyJam"]["side"] is None
    assert by_username["GreasyJam"]["operator"] == "Ace"
    assert by_username["Mxagic"]["side"] == "defense"

    _cleanup(db_conn)


def test_get_match_replay_returns_unavailable_for_unknown_match(db_conn):
    _cleanup(db_conn)
    result = get_match_replay("no-such-match-id", 0)
    assert result == {"available": False, "reason": "no stored replay data for this match"}


def test_get_match_replay_returns_unavailable_for_non_rec_parser_source(db_conn):
    _cleanup(db_conn)
    _insert_match(db_conn, {"rounds": [_round_with_positions()]}, source="r6data")
    result = get_match_replay(TEST_MATCH_ID, 0)
    assert result["available"] is False
    assert "rec-parser" in result["reason"]
    _cleanup(db_conn)


def test_get_match_replay_returns_unavailable_for_out_of_range_round(db_conn):
    _cleanup(db_conn)
    _insert_match(db_conn, {"rounds": [_round_with_positions()]})
    result = get_match_replay(TEST_MATCH_ID, 5)
    assert result == {"available": False, "reason": "round_number out of range"}
    _cleanup(db_conn)


def test_get_match_replay_returns_unavailable_when_round_has_no_positions(db_conn):
    _cleanup(db_conn)
    empty_round = {"positions": {"players": []}}
    _insert_match(db_conn, {"rounds": [empty_round]})
    result = get_match_replay(TEST_MATCH_ID, 0)
    assert result == {"available": False, "reason": "no positions captured for this round"}
    _cleanup(db_conn)


def test_get_match_replay_never_raises_on_db_error(monkeypatch):
    import siege_coach_backend.data.replay_positions as replay_positions

    def raise_db_error():
        raise RuntimeError("connection refused")

    monkeypatch.setattr(replay_positions, "get_conn", raise_db_error)
    result = replay_positions.get_match_replay(TEST_MATCH_ID, 0)
    assert result == {"available": False, "reason": "internal error"}


def test_get_match_replay_derives_duration_from_max_trace_start_across_players(db_conn):
    _cleanup(db_conn)
    round_with_varied_starts = {
        "positions": {
            "players": [
                {
                    "username": "Mxagic",
                    "attribution": "elimination",
                    # This player is FIRST in the list but has the LOWER trace start (120.0).
                    # A buggy implementation that used trace_starts[0]/an arbitrary player
                    # instead of max() would compute 120.0 here and fail the assertion below.
                    "trace": [[120.0, 10.0, 10.0, 0.0], [0.0, 10.0, 10.0, 0.0]],
                    "yaw": [[120.0, 180.0]],
                    "death": None,
                },
                {
                    "username": "GreasyJam",
                    "attribution": "binding",
                    # This player is SECOND but has the HIGHER trace start (150.0) --
                    # duration_s must come from the MAX across players, not the first/an
                    # arbitrary one.
                    "trace": [[150.0, 0.0, 0.0, 0.0], [0.0, 5.0, 0.0, 0.0]],
                    "yaw": [[150.0, 0.0]],
                    "death": None,
                },
            ]
        },
    }
    _insert_match(db_conn, {"rounds": [round_with_varied_starts]})
    _insert_round_stats(db_conn, 0, [
        ("Mxagic", "Defender", "Rook"),
        ("GreasyJam", "Attacker", "Ace"),
    ])

    result = get_match_replay(TEST_MATCH_ID, 0)

    assert result["available"] is True
    assert result["duration_s"] == 150.0  # the MAX across both players, not Mxagic's 120.0

    _cleanup(db_conn)


def test_get_match_replay_truncates_duration_to_last_real_trace_data(db_conn):
    _cleanup(db_conn)
    round_ending_early = {
        "positions": {
            "players": [
                {
                    "username": "GreasyJam",
                    "attribution": "binding",
                    # Nominal timer (origin) is 180s, but this player's trace stops recording
                    # at countdown 120.0 -- elapsed 60.0s -- well before the timer would hit
                    # zero (the round ended early via objective/elimination).
                    "trace": [[180.0, 0.0, 0.0, 0.0], [120.0, 5.0, 0.0, 0.0]],
                    "yaw": [[180.0, 0.0]],
                    "death": None,
                },
            ]
        },
    }
    _insert_match(db_conn, {"rounds": [round_ending_early]})
    _insert_round_stats(db_conn, 0, [("GreasyJam", "Attacker", "Ace")])

    result = get_match_replay(TEST_MATCH_ID, 0)

    assert result["available"] is True
    # duration_s must reflect the real content span (60.0s), not the nominal 180s timer.
    assert result["duration_s"] == 60.0
    assert result["origin"] == 180.0  # the nominal timer itself, distinct from duration_s
    frames = result["players"][0]["frames"]
    assert frames[-1]["t"] == 60.0  # no frames generated past the real data

    _cleanup(db_conn)


def test_get_match_replay_extracts_shot_times_per_player(db_conn):
    _cleanup(db_conn)
    round_with_shots = {
        "positions": {
            "players": [
                {
                    "username": "GreasyJam",
                    "attribution": "binding",
                    "trace": [[180.0, 0.0, 0.0, 0.0], [0.0, 5.0, 0.0, 0.0]],
                    "yaw": [[180.0, 0.0]],
                    "death": None,
                },
                {
                    "username": "Mxagic",
                    "attribution": "elimination",
                    "trace": [[180.0, 10.0, 10.0, 0.0], [0.0, 10.0, 10.0, 0.0]],
                    "yaw": [[180.0, 180.0]],
                    "death": None,
                },
            ]
        },
        # Individual trigger-pull events -- countdown-descending, same basis as the traces
        # above. GreasyJam fires twice (elapsed 10.0s and 20.0s); a shot attributed to a
        # username with no position data ("Ghost") and one with a null shooter (unresolved
        # attribution) must both be dropped rather than raising or appearing on any player.
        "shots": [
            {"shooter": "GreasyJam", "timeSecs": 170.0, "hit": None},
            {"shooter": "GreasyJam", "timeSecs": 160.0, "hit": None},
            {"shooter": "Ghost", "timeSecs": 150.0, "hit": None},
            {"shooter": None, "timeSecs": 140.0, "hit": None},
        ],
    }
    _insert_match(db_conn, {"rounds": [round_with_shots]})
    _insert_round_stats(db_conn, 0, [
        ("GreasyJam", "Attacker", "Ace"),
        ("Mxagic", "Defender", "Rook"),
    ])

    result = get_match_replay(TEST_MATCH_ID, 0)

    assert result["available"] is True
    by_username = {p["username"]: p for p in result["players"]}
    assert by_username["GreasyJam"]["shot_times"] == [10.0, 20.0]
    assert by_username["Mxagic"]["shot_times"] == []

    _cleanup(db_conn)


def test_get_match_replay_extracts_team_names_roles_and_starting_score(db_conn):
    _cleanup(db_conn)
    round_with_teams = {
        "positions": {
            "players": [
                {
                    "username": "GreasyJam",
                    "attribution": "binding",
                    "trace": [[180.0, 0.0, 0.0, 0.0], [0.0, 5.0, 0.0, 0.0]],
                    "yaw": [[180.0, 0.0]],
                    "death": None,
                },
            ]
        },
        # startingScore is the score entering THIS round (what the in-game HUD shows during
        # playback) -- score (2/1) is the score AFTER this round's result, which must NOT be
        # what's surfaced here.
        "teams": [
            {"name": "ENEMY TEAM", "role": "Attack", "startingScore": 1, "score": 2, "won": True},
            {"name": "YOUR TEAM", "role": "Defense", "startingScore": 0, "score": 1, "won": False},
        ],
    }
    _insert_match(db_conn, {"rounds": [round_with_teams]})
    _insert_round_stats(db_conn, 0, [("GreasyJam", "Attacker", "Ace")])

    result = get_match_replay(TEST_MATCH_ID, 0)

    assert result["available"] is True
    assert result["teams"]["your_team"] == {"role": "defense", "score": 0}
    assert result["teams"]["enemy_team"] == {"role": "attack", "score": 1}

    _cleanup(db_conn)


def test_get_match_replay_teams_is_none_when_teams_data_missing(db_conn):
    _cleanup(db_conn)
    _insert_match(db_conn, {"rounds": [_round_with_positions()]})
    _insert_round_stats(db_conn, 0, [
        ("GreasyJam", "Attacker", "Ace"),
        ("Mxagic", "Defender", "Rook"),
    ])

    result = get_match_replay(TEST_MATCH_ID, 0)

    assert result["available"] is True
    assert result["teams"] == {"your_team": None, "enemy_team": None}

    _cleanup(db_conn)


def test_get_match_replay_extends_duration_to_cover_a_late_death(db_conn):
    _cleanup(db_conn)
    round_with_late_death = {
        "positions": {
            "players": [
                {
                    "username": "GreasyJam",
                    "attribution": "elimination",
                    # Trace stops recording at countdown 120.5 (elapsed 59.5s), but the
                    # recorded death time is countdown 120.0 (elapsed 60.0s) -- slightly
                    # LATER than the last trace sample. duration_s must extend to cover the
                    # death, or the death-skull marker becomes unreachable during playback.
                    "trace": [[180.0, 0.0, 0.0, 0.0], [120.5, 5.0, 0.0, 0.0]],
                    "yaw": [[180.0, 0.0]],
                    "death": {"timeSecs": 120.0, "x": 5.0, "y": 0.0, "z": 0.0},
                },
            ]
        },
    }
    _insert_match(db_conn, {"rounds": [round_with_late_death]})
    _insert_round_stats(db_conn, 0, [("GreasyJam", "Attacker", "Ace")])

    result = get_match_replay(TEST_MATCH_ID, 0)

    assert result["available"] is True
    # duration_s must cover the death (60.0s), not stop at the last trace sample (59.5s).
    assert result["duration_s"] == 60.0
    assert result["players"][0]["death"]["t"] == 60.0

    _cleanup(db_conn)


def _ray(t, shooter, x=0.0, y=0.0, yaw=0.0, pitch=0.0, range_m=10.0, **extra):
    return {"timeSecs": t, "shooter": shooter, "shooterUnknownReason": None if shooter else "no_trace_match",
            "attribution": "geometric", "origin": [x, y, 1.18], "direction": [1.0, 0.0, 0.0],
            "yawDeg": yaw, "pitchDeg": pitch, "rangeM": range_m, "shotIndex": None, **extra}


def test_get_match_replay_extracts_shots_per_player_and_counts_unattributed(db_conn):
    round_data = _round_with_positions()
    round_data["shotRays"] = [
        _ray(1.9, "GreasyJam"),                                   # elapsed 0.1, 0.3.1 shape
        _ray(1.8, "GreasyJam", hitIndex=3, target={"player": "Mxagic", "missDeg": 0.0, "distanceM": 9.5}),
        _ray(1.5, "GreasyJam", hitIndex=None, target=None),      # linked-shape ray that missed
        _ray(1.0, "GreasyJam", range_m=None),                    # parser no-hit sentinel
        _ray(1.2, None),                                          # unattributed, counted only
        _ray(1.3, None, timeSecs=None),                          # unattributed with no time, still counted
    ]
    _insert_match(db_conn, {"rounds": [round_data]})
    out = replay_positions.get_match_replay(TEST_MATCH_ID, 0)
    me = next(p for p in out["players"] if p["username"] == "GreasyJam")
    assert [s["t"] for s in me["shots"]] == [0.1, 0.2, 0.5, 1.0]        # origin is 2.0
    first = me["shots"][0]
    assert first == {"t": 0.1, "x": 0.0, "y": 0.0, "z": 1.18, "yaw": 0.0, "pitch": 0.0,
                     "range_m": 10.0, "hit": None, "target": None}
    assert me["shots"][3]["range_m"] is None
    assert me["shots"][1] == {"t": 0.2, "x": 0.0, "y": 0.0, "z": 1.18, "yaw": 0.0, "pitch": 0.0,
                              "range_m": 10.0, "hit": True,
                              "target": {"player": "Mxagic", "miss_deg": 0.0, "distance_m": 9.5}}
    assert me["shots"][2]["hit"] is False and me["shots"][2]["target"] is None
    assert out["unattributed_shots"] == 2
    other = next(p for p in out["players"] if p["username"] == "Mxagic")
    assert other["shots"] == []


def test_get_match_replay_shots_absent_when_round_has_no_rays(db_conn):
    _insert_match(db_conn, {"rounds": [_round_with_positions()]})
    out = replay_positions.get_match_replay(TEST_MATCH_ID, 0)
    assert all(p["shots"] == [] for p in out["players"])
    assert out["unattributed_shots"] == 0


def test_get_match_replay_skips_ray_with_malformed_origin_without_blanking_round(db_conn):
    round_data = _round_with_positions()
    round_data["shotRays"] = [
        _ray(1.9, "GreasyJam", origin=[1.0]),   # malformed origin, must be skipped, not raise
        _ray(1.0, "GreasyJam"),                  # good ray, must still come through
    ]
    _insert_match(db_conn, {"rounds": [round_data]})
    out = replay_positions.get_match_replay(TEST_MATCH_ID, 0)
    assert out["available"] is True
    me = next(p for p in out["players"] if p["username"] == "GreasyJam")
    assert [s["t"] for s in me["shots"]] == [1.0]
    assert len(me["frames"]) > 0
    assert out["unattributed_shots"] == 0


def _insert_engagement(conn, round_number, killer, victim, kill_time_secs, **cols):
    cur = conn.cursor()
    fields = {"first_shooter": killer, "winner": killer, "outcome": "won", "headshot": False,
              "is_trade": False, "kill_sequence": 1, "kill_cause": "R4-C",
              "kill_cause_confirmed": True, **cols}
    cur.execute(
        "INSERT INTO replay_engagements (match_id, round_number, player_a, player_b, time_in_seconds, "
        + ", ".join(fields) + ") VALUES (%s, %s, %s, %s, %s, " + ", ".join(["%s"] * len(fields)) + ") RETURNING id",
        (TEST_MATCH_ID, round_number, killer, victim, kill_time_secs, *fields.values()))
    eid = cur.fetchone()[0]
    conn.commit()
    return eid


def test_get_match_replay_lists_engagements_with_facts_in_kill_order(db_conn):
    round_data = _round_with_positions()
    round_data["shotRays"] = [_ray(1.6, "GreasyJam", yaw=45.0), _ray(1.4, "Mxagic", yaw=225.0)]
    _insert_match(db_conn, {"rounds": [round_data]})
    late = _insert_engagement(db_conn, 0, "GreasyJam", "Mxagic", 1.0, headshot=True)
    early = _insert_engagement(db_conn, 0, "Mxagic", "GreasyJam", 1.5)
    out = replay_positions.get_match_replay(TEST_MATCH_ID, 0)
    assert [e["id"] for e in out["engagements"]] == [early, late]
    e = out["engagements"][1]
    assert e["killer"] == "GreasyJam" and e["victim"] == "Mxagic"
    assert e["kill_t"] == 1.0 and e["headshot"] is True and e["kill_cause"] == "R4-C"
    assert e["facts"]["shots"] == {"a": 1, "b": 1}
    assert e["facts"]["first_shot"]["player"] == "GreasyJam"     # fired at elapsed 0.4, before 0.6
    assert e["clip"]["end_t"] == 1.0 + 1.0 or e["clip"]["end_t"] == out["duration_s"]
    assert e["facts"]["coverage"]["a_trace"] and e["facts"]["coverage"]["b_trace"]


def test_get_match_replay_engagements_empty_when_none_stored(db_conn):
    _insert_match(db_conn, {"rounds": [_round_with_positions()]})
    assert replay_positions.get_match_replay(TEST_MATCH_ID, 0)["engagements"] == []


def test_get_match_replay_engagement_failure_leaves_frames_intact(db_conn, monkeypatch):
    _insert_match(db_conn, {"rounds": [_round_with_positions()]})
    _insert_engagement(db_conn, 0, "GreasyJam", "Mxagic", 1.0)
    monkeypatch.setattr(replay_positions, "engagement_facts",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    out = replay_positions.get_match_replay(TEST_MATCH_ID, 0)
    assert out["available"] is True and len(out["players"]) == 2
    assert out["engagements"] == []


def _census(hits_total, geometric, time_only=0):
    return {"shotRays": {"hitLink": {"hitsTotal": hits_total, "geometric": geometric,
                                     "timeOnly": time_only, "ambiguous": 0, "noRay": 0,
                                     "unlinkedTraced": 0, "onUnattributedRays": 0}}}


def test_hit_link_coverage_reads_the_census_and_gates_on_parser_version():
    rd = {"_census": _census(19, 10, 1)}
    assert replay_positions.hit_link_coverage(rd, "0.4.0") == {"hits_total": 19, "linked": 11, "pct": 57.9}
    assert replay_positions.hit_link_coverage(rd, "0.4.12") is not None
    assert replay_positions.hit_link_coverage(rd, "0.3.1") is None
    assert replay_positions.hit_link_coverage(rd, None) is None
    assert replay_positions.hit_link_coverage({}, "0.4.0") is None
    assert replay_positions.hit_link_coverage({"_census": {"shotRays": {}}}, "0.4.0") is None
    # hits_total 0 means the census could not count hits at all, not zero hits -- absent data,
    # not a perfect (and misleading) 100% coverage figure.
    assert replay_positions.hit_link_coverage({"_census": _census(0, 0)}, "0.4.0") is None


def test_get_match_replay_returns_hit_link_and_threads_pct_into_engagement_coverage(db_conn):
    round_data = _round_with_positions()
    round_data["_census"] = _census(20, 16)
    _insert_match(db_conn, {"parserVersion": "0.4.0", "rounds": [round_data]})
    _insert_engagement(db_conn, 0, "GreasyJam", "Mxagic", 1.0)
    out = replay_positions.get_match_replay(TEST_MATCH_ID, 0)
    assert out["hit_link"] == {"hits_total": 20, "linked": 16, "pct": 80.0}
    assert out["engagements"][0]["facts"]["coverage"]["hit_link_pct"] == 80.0


def test_get_match_replay_hit_link_none_on_pre_link_parser(db_conn):
    round_data = _round_with_positions()
    round_data["_census"] = _census(20, 16)
    _insert_match(db_conn, {"parserVersion": "0.3.1", "rounds": [round_data]})
    _insert_engagement(db_conn, 0, "GreasyJam", "Mxagic", 1.0)
    out = replay_positions.get_match_replay(TEST_MATCH_ID, 0)
    assert out["hit_link"] is None
    assert out["engagements"][0]["facts"]["coverage"]["hit_link_pct"] is None


def _round_with_lean():
    return {
        "positions": {
            "players": [
                {
                    "username": "GreasyJam",
                    "attribution": "binding",
                    "trace": [[2.0, 0.0, 0.0, 0.0], [0.0, 5.0, 0.0, 0.0]],
                    "yaw": [[2.0, 0.0]],
                    "lean": [[2.0, 0], [1.0, 1]],
                    "death": None,
                },
            ]
        },
    }


def test_get_match_replay_carries_lean_on_every_frame(db_conn):
    _cleanup(db_conn)
    _insert_match(db_conn, {"rounds": [_round_with_lean()]})
    _insert_round_stats(db_conn, 0, [("GreasyJam", "Attacker", "Ace")])

    result = get_match_replay(TEST_MATCH_ID, 0)

    frames = result["players"][0]["frames"]
    # Frames land on real ticks, so this round has three: the trace fires at elapsed 0.0 and
    # 2.0, and lean contributes 1.0 by changing there. Centered, switches, then held.
    assert [f["t"] for f in frames] == [0.0, 1.0, 2.0]
    assert [f["lean"] for f in frames] == [0, 1, 1]

    _cleanup(db_conn)


def test_get_match_replay_leaves_lean_none_when_the_parse_predates_it(db_conn):
    # Rows ingested before r6-rec-parser 0.4.2 have no "lean" key at all. The frames must
    # still ship with the key present and null so the viewer renders flat rather than break.
    _cleanup(db_conn)
    _insert_match(db_conn, {"rounds": [_round_with_positions()]})
    _insert_round_stats(db_conn, 0, [("GreasyJam", "Attacker", "Ace")])

    result = get_match_replay(TEST_MATCH_ID, 0)

    frames = {p["username"]: p["frames"] for p in result["players"]}["GreasyJam"]
    assert frames
    assert all("lean" in f for f in frames)
    assert all(f["lean"] is None for f in frames)

    _cleanup(db_conn)
