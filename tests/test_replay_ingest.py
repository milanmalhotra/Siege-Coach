import json
import os

import replay_ingest

FIXTURE_PATH = os.path.join(os.path.dirname(__file__), "..", "_replay_response.json")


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


def test_derive_operator_round_stats_handles_zero_shots_fired():
    round0 = _load_round0()
    rows = replay_ingest.derive_operator_round_stats(round0)
    by_username = {r["username"]: r for r in rows}

    alpha = by_username["Alpha11719"]
    assert alpha["shots_fired"] == 0
    assert alpha["shots_hit"] == 0
    assert alpha["shot_accuracy_pct"] is None


def test_derive_operator_round_stats_deduplicates_dbno_and_kill_hit_entries():
    # chibbing.npc (Jager) died to a single bullet from GreasyJam, but the raw "hits" list
    # logs it twice (once as a DBNO event, once as the kill confirmation, identical
    # shotTimeSecs) -- this must count as exactly one death, not two.
    round0 = _load_round0()
    rows = replay_ingest.derive_operator_round_stats(round0)
    by_username = {r["username"]: r for r in rows}
    assert by_username["chibbing.npc"]["deaths"] == 1


def test_derive_engagements_no_return_fire():
    round0 = _load_round0()
    engagements = replay_ingest.derive_engagements(round0)
    match = next(e for e in engagements if e["player_b"] == "chibbing.npc")
    assert match["player_a"] == "GreasyJam"
    assert match["first_shooter"] == "GreasyJam"
    assert match["winner"] == "GreasyJam"
    assert match["outcome"] == "shooter_won_no_return_fire"


def test_derive_engagements_returns_one_row_per_kill():
    round0 = _load_round0()
    engagements = replay_ingest.derive_engagements(round0)
    assert len(engagements) == 3
