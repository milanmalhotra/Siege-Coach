"""Scoring strictness for eval/run_eval.py (issue #120).

Two leniencies let wrong answers score PASS:

1. rows_equal compared value SETS, ignoring column names -- the right number in the
   wrong column (deaths where kills was asked) passed, and duplicate values collapsed
   ({kills: 3, deaths: 3} matched any row containing a single 3).
2. acceptable_metrics cases checked only that a column NAME contained the metric
   substring -- win_rate = 9999.0 passed.

The fix cannot simply require exact column names: the agent's SQL is LLM-generated,
and in the real 51/51 run 16 of 46 cases passed under drifted names (count ->
round_entries, rounds -> times_played, name -> map, dead_pct -> pct_eliminated).
So rows_equal pairs each expected column with a semantically COMPATIBLE agent column
(exact name, shared token, or same synonym group), injectively and consistently
across all rows, and requires values to match under that pairing. The drift cases
below are regression guards: every one is a real pairing from a legitimate pass.
"""

import math

import pytest

from run_eval import metrics_sane, rows_equal


# ---------------------------------------------------------------------------
# rows_equal: strictness (these failed against the pre-#120 scorer)
# ---------------------------------------------------------------------------


def test_value_in_wrong_column_fails():
    # deaths coincidentally holds the expected kills value; kills itself is wrong
    expected = [{"kills": 5}]
    agent = [{"deaths": 5, "kills": 3}]
    assert not rows_equal(agent, expected)


def test_value_in_unrelated_column_fails():
    expected = [{"total_kills": 198867}]
    agent = [{"total_deaths": 198867}]
    assert not rows_equal(agent, expected)


def test_duplicate_expected_values_need_distinct_agent_columns():
    # pre-#120: expected values collapsed to the set {3}, so one 3 anywhere matched
    expected = [{"kills": 3, "deaths": 3}]
    agent = [{"kills": 3, "deaths": 7}]
    assert not rows_equal(agent, expected)


def test_column_pairing_must_be_consistent_across_rows():
    expected = [
        {"operator": "Ash", "total_kills": 100},
        {"operator": "Thermite", "total_kills": 80},
    ]
    agent = [
        {"operator_name": "Ash", "total_kills": 100},
        {"operator_name": "Thermite", "total_kills": 75, "assists": 80},
    ]
    assert not rows_equal(agent, expected)


def test_same_column_cannot_satisfy_two_expected_columns():
    expected = [{"wins": 10, "rounds": 10}]
    agent = [{"rounds": 10}]
    assert not rows_equal(agent, expected)


# ---------------------------------------------------------------------------
# rows_equal: behavior that must survive the tightening
# ---------------------------------------------------------------------------


def test_exact_names_and_values_pass():
    expected = [{"name": "Ash", "total_kills": 198867}]
    agent = [{"name": "Ash", "total_kills": 198867}]
    assert rows_equal(agent, expected)


def test_agent_extra_columns_are_allowed():
    expected = [{"name": "Ash"}]
    agent = [{"name": "Ash", "kills": 5, "deaths": 2}]
    assert rows_equal(agent, expected)


def test_row_order_is_insensitive():
    expected = [{"name": "Ash"}, {"name": "Thermite"}]
    agent = [{"name": "Thermite"}, {"name": "Ash"}]
    assert rows_equal(agent, expected)


def test_row_count_mismatch_fails():
    expected = [{"name": "Ash"}, {"name": "Thermite"}]
    agent = [{"name": "Ash"}]
    assert not rows_equal(agent, expected)


def test_wrong_value_under_matching_name_fails():
    expected = [{"total_kills": 198867}]
    agent = [{"total_kills": 190000}]
    assert not rows_equal(agent, expected)


def test_decimal_string_vs_float_normalization():
    # seeded ground truth goes through json default=str; agent rows are live types
    expected = [{"win_rate_pct": "52.10"}]
    agent = [{"win_rate_pct": "52.10"}]
    assert rows_equal(agent, expected)


# Every pairing below occurred in a legitimate PASS in the real 51/51 run
# (eval/results/eval_20260731_120613.json). Tightening must not flip these.
@pytest.mark.parametrize(
    "expected_col,agent_col",
    [
        ("wins", "total_wins"),
        ("rounds", "round_entries"),
        ("rounds", "times_played"),
        ("rounds", "usage_count"),
        ("count", "round_entries"),
        ("count", "operator_count"),
        ("win_pct", "attacker_win_rate_pct"),
        ("avg_kills", "avg_kills_per_round"),
        ("name", "map"),
        ("win_rate", "attacker_win_rate_pct"),
        ("dead_pct", "pct_eliminated"),
        ("win_rate_pct", "defender_win_rate_pct"),
        ("operator", "operator_name"),
    ],
)
def test_real_drifted_column_names_still_pass(expected_col, agent_col):
    expected = [{expected_col: 42}]
    agent = [{agent_col: 42}]
    assert rows_equal(agent, expected)


@pytest.mark.parametrize(
    "agent_col",
    [
        # observed live 2026-07-31: COUNT(DISTINCT matchid) AS unique_matches
        "unique_matches",
        "num_weapons",
        "distinct_operators",
    ],
)
def test_generic_expected_count_column_matches_any_agent_name(agent_col):
    # a bare `count` expected column carries no semantic name constraint; the
    # agent names aggregates after the counted entity
    expected = [{"count": 75157}]
    agent = [{agent_col: 75157}]
    assert rows_equal(agent, expected)


def test_generic_expected_count_still_requires_matching_value():
    expected = [{"count": 75157}]
    agent = [{"unique_matches": 75156}]
    assert not rows_equal(agent, expected)


@pytest.mark.parametrize("agent_col", ["sum", "count", "avg", "min", "max"])
def test_agent_unaliased_aggregate_default_name_matches_any_expected_column(agent_col):
    # Observed live 2026-07-31 (the chained_lmg_attacker_bank_diamond_kills oscillator):
    # the LLM sometimes writes SELECT SUM(rp.nbkills) with no alias, and Postgres names
    # the column after the aggregate function itself. That default name says WHICH
    # aggregate ran, not WHAT was aggregated -- the mirror of the bare-`count`
    # expected-side rule above -- so it carries no evidence of a wrong column. Values
    # still must match.
    expected = [{"total_kills": 2}]
    agent = [{agent_col: 2}]
    assert rows_equal(agent, expected)


def test_agent_unaliased_aggregate_still_requires_matching_value():
    expected = [{"total_kills": 2}]
    agent = [{"sum": 5}]
    assert not rows_equal(agent, expected)


def test_agent_aggregate_prefixed_name_is_not_treated_as_generic():
    # only the EXACT default output names are generic; sum_deaths is a chosen name
    # and must still be semantically compatible (it isn't, for total_kills)
    expected = [{"total_kills": 2}]
    agent = [{"sum_deaths": 2}]
    assert not rows_equal(agent, expected)


def test_multi_column_drift_with_label_swap_passes():
    # map_highest_attacker_winrate in the real run: name->map, win_rate->attacker_win_rate_pct
    expected = [{"name": "Bank", "win_rate": 52.1}]
    agent = [{"map": "Bank", "attacker_win_rate_pct": 52.1}]
    assert rows_equal(agent, expected)


# ---------------------------------------------------------------------------
# acceptable_metrics: values must be sane, not just column names present
# ---------------------------------------------------------------------------


def test_metric_in_range_passes():
    assert metrics_sane([{"win_rate": 52.3}], ["win_rate"])


def test_metric_absurd_value_fails():
    assert not metrics_sane([{"win_rate": 9999.0}], ["win_rate"])


def test_metric_matches_substring_of_column_name():
    assert metrics_sane([{"ash_win_rate_pct": 48.2}], ["win_rate"])


def test_metric_nan_fails():
    assert not metrics_sane([{"win_rate": float("nan")}], ["win_rate"])


def test_metric_infinite_fails():
    assert not metrics_sane([{"kd": float("inf")}], ["kd"])


def test_metric_non_numeric_fails():
    assert not metrics_sane([{"win_rate": "pretty good"}], ["win_rate"])


def test_metric_absent_column_fails():
    assert not metrics_sane([{"deaths": 100}], ["win_rate", "kd"])


def test_one_sane_metric_among_candidates_passes():
    # ambiguous cases list several acceptable metrics; any one sane column suffices
    assert metrics_sane([{"kills": 198867}], ["win_rate", "kill"])


def test_sane_column_passes_even_if_another_candidate_column_is_bad():
    rows = [{"win_rate": 9999.0, "kd": 1.1}]
    assert metrics_sane(rows, ["win_rate", "kd"])


def test_metric_range_checked_across_all_rows():
    rows = [{"win_rate": 51.0}, {"win_rate": 9999.0}]
    assert not metrics_sane(rows, ["win_rate"])
