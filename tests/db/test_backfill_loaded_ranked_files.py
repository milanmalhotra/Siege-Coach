from unittest.mock import MagicMock

import pytest

import backfill_loaded_ranked_files as backfill


def test_backfill_inserts_the_single_historically_loaded_file():
    cur = MagicMock()
    cur.fetchone.return_value = (4_000_000,)
    cur.rowcount = 1

    result = backfill.backfill_loaded_ranked_files(cur)

    cur.execute.assert_any_call("SELECT COUNT(*) FROM round_performance")
    insert_call = cur.execute.call_args_list[-1]
    sql, params = insert_call.args
    assert "ON CONFLICT (filename) DO NOTHING" in sql
    assert params == ("datadump_s5-000.csv", 4_000_000)
    assert result == 1


def test_backfill_refuses_to_run_against_an_unexpected_row_count():
    cur = MagicMock()
    cur.fetchone.return_value = (8_000_000,)

    with pytest.raises(RuntimeError, match="8,000,000"):
        backfill.backfill_loaded_ranked_files(cur)

    assert cur.execute.call_count == 1  # only the COUNT(*) check ran, no INSERT attempted
