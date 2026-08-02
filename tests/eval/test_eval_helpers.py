"""Tests for eval/eval_helpers.py -- the shared eval-runner helpers (issues #13, #10, #11)."""

import json
from datetime import date, datetime
from decimal import Decimal
from unittest.mock import MagicMock

import eval_helpers


def test_json_default_serializes_decimal_as_a_number_not_a_string():
    # Issue #10. Under the old `default=str`, Decimal('12.5') was persisted as the JSON
    # *string* "12.5", which can never compare equal to a native 12.5 from the agent.
    assert json.dumps(Decimal("12.5"), default=eval_helpers.json_default) == "12.5"
    assert json.dumps(Decimal("0"), default=eval_helpers.json_default) == "0.0"


def test_json_default_serializes_dates_as_iso_strings():
    assert json.dumps(date(2026, 8, 2), default=eval_helpers.json_default) == '"2026-08-02"'
    assert json.dumps(
        datetime(2026, 8, 2, 12, 30), default=eval_helpers.json_default
    ) == '"2026-08-02T12:30:00"'


def test_json_default_falls_back_to_str_for_unforeseen_types():
    # The seeder must never crash on a type nobody anticipated.
    class Odd:
        def __str__(self):
            return "odd-value"

    assert json.dumps(Odd(), default=eval_helpers.json_default) == '"odd-value"'


def test_norm_makes_decimal_and_float_compare_equal():
    # The whole point: ground truth read back from JSON as a float must match a Decimal
    # coming out of psycopg2. Under `default=str` these normalized to '"12.5"' vs '12.5'.
    assert eval_helpers._norm(Decimal("12.5")) == eval_helpers._norm(12.5)
    assert eval_helpers._norm(Decimal("54.30")) == eval_helpers._norm(54.3)


def test_norm_does_not_conflate_a_numeric_string_with_a_number():
    # Type-blindness would be a scorer regression: a text column holding "12.5" is not the
    # same answer as a numeric column holding 12.5.
    assert eval_helpers._norm("12.5") != eval_helpers._norm(12.5)


def test_frozen_live_api_suppresses_cache_and_budget_writes():
    # Issue #11. The fetchers are mocked *below* get_live_stats, so before this context
    # manager an eval run still wrote fixture-era rows into live_stats_cache and counted
    # phantom calls into live_api_usage.
    live_client = MagicMock()
    live_stats = MagicMock()
    real_upsert, real_reserve = live_stats._upsert_cache, live_stats.live_budget.try_reserve_call

    with eval_helpers.frozen_live_api(live_client, live_stats):
        assert live_stats._upsert_cache is not real_upsert
        assert live_stats._upsert_cache("greasyjam", "uplay", "stats", {}) is None
        assert live_stats.live_budget.try_reserve_call is not real_reserve
        assert live_stats.live_budget.try_reserve_call(now=None) is True
        assert live_stats.live_budget.release_call(now=None) is None
        assert live_stats._get_cached("greasyjam", "uplay", "stats") is None

    # every patch is undone on exit
    assert live_stats._upsert_cache is real_upsert
    assert live_stats.live_budget.try_reserve_call is real_reserve


def test_runners_share_one_copy_of_the_helpers():
    # Issue #13: run_api_eval used to import these out of run_live_smoke's namespace.
    import run_api_eval
    import run_eval
    import run_live_smoke

    assert run_eval.run_sql is eval_helpers.run_sql
    assert run_live_smoke.run_sql is eval_helpers.run_sql
    assert run_live_smoke.check_expected_answer is eval_helpers.check_expected_answer
    assert run_api_eval.check_expected_answer is eval_helpers.check_expected_answer
    assert run_api_eval.check_required_fields is eval_helpers.check_required_fields
    assert run_api_eval._load_fixture is eval_helpers._load_fixture
