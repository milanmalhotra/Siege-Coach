from unittest.mock import MagicMock

import backfill_engagement_outcomes


def test_backfill_engagement_outcomes_targets_mislabeled_rows_only():
    cur = MagicMock()
    cur.rowcount = 7

    total = backfill_engagement_outcomes.backfill_engagement_outcomes(cur)

    assert cur.execute.call_count == 1
    sql = cur.execute.call_args.args[0]
    assert "SET outcome = 'shooter_won_despite_taking_first_shot'" in sql
    assert "WHERE outcome = 'shooter_won_after_return_fire' AND first_shooter = player_b" in sql
    assert total == 7
