from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import psycopg2

import siege_coach_backend.data.live_budget as live_budget


def _now(second=30):
    return datetime(2026, 7, 27, 12, 0, second, tzinfo=timezone.utc)


def _conn_with(fetchall_rows, fetchone_row=(0,)):
    conn = MagicMock()
    cur = conn.cursor.return_value
    cur.fetchall.return_value = fetchall_rows
    cur.fetchone.return_value = fetchone_row
    return conn, cur


def test_try_reserve_call_allows_and_commits_when_under_cap():
    conn, cur = _conn_with([
        ("minute:2026-07-27T12:00", 5), ("hour:2026-07-27T12", 5), ("day:2026-07-27", 5),
    ])
    with patch.object(live_budget, "get_conn", return_value=conn):
        allowed = live_budget.try_reserve_call(now=_now())

    assert allowed is True
    conn.commit.assert_called_once()
    conn.rollback.assert_not_called()
    # increments all three tier buckets
    update_calls = [c for c in cur.execute.call_args_list if "UPDATE" in c.args[0]]
    assert len(update_calls) == 3


def test_try_reserve_call_refuses_and_rolls_back_when_minute_cap_would_be_exceeded():
    effective_cap = int(live_budget.CAPS["minute"] * live_budget.SAFETY_FRACTION)
    conn, cur = _conn_with([
        ("minute:2026-07-27T12:00", effective_cap), ("hour:2026-07-27T12", 5), ("day:2026-07-27", 5),
    ])
    with patch.object(live_budget, "get_conn", return_value=conn):
        allowed = live_budget.try_reserve_call(now=_now())

    assert allowed is False
    conn.rollback.assert_called_once()
    conn.commit.assert_not_called()
    update_calls = [c for c in cur.execute.call_args_list if "UPDATE" in c.args[0]]
    assert len(update_calls) == 0


def test_weighted_minute_usage_counts_the_full_previous_bucket_right_at_the_boundary():
    cur = MagicMock()
    cur.fetchone.return_value = (40,)
    now = datetime(2026, 7, 27, 12, 1, 0, tzinfo=timezone.utc)  # 0s into the new minute
    usage = live_budget._weighted_minute_usage(cur, now, current_bucket_used=0)
    assert usage == 40


def test_weighted_minute_usage_decays_to_near_zero_late_in_the_minute():
    cur = MagicMock()
    cur.fetchone.return_value = (40,)
    now = datetime(2026, 7, 27, 12, 1, 59, tzinfo=timezone.utc)  # 59s into the new minute
    usage = live_budget._weighted_minute_usage(cur, now, current_bucket_used=0)
    assert usage < 1


def test_weighted_minute_usage_adds_the_current_bucket_on_top():
    cur = MagicMock()
    cur.fetchone.return_value = (0,)  # nothing in the previous bucket
    now = _now(second=0)
    usage = live_budget._weighted_minute_usage(cur, now, current_bucket_used=10)
    assert usage == 10


def test_release_call_decrements_all_three_buckets_with_a_floor_of_zero():
    conn = MagicMock()
    cur = conn.cursor.return_value
    with patch.object(live_budget, "get_conn", return_value=conn):
        live_budget.release_call(now=_now())

    assert cur.execute.call_count == 3
    for call in cur.execute.call_args_list:
        assert "GREATEST" in call.args[0]
    conn.commit.assert_called_once()


def test_release_call_swallows_a_psycopg2_error_instead_of_raising():
    # release_call() is invoked from inside exception handlers in get_live_stats() (documented
    # "never raises") -- a DB hiccup at that exact moment must not propagate out (issue #150-ish
    # follow-up from the final-review sweep).
    conn = MagicMock()
    cur = conn.cursor.return_value
    cur.execute.side_effect = psycopg2.Error("connection reset")
    with patch.object(live_budget, "get_conn", return_value=conn):
        live_budget.release_call(now=_now())  # must not raise

    conn.commit.assert_not_called()
