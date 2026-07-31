from unittest.mock import MagicMock

import backfill_recruit_operator_ids


def test_backfill_updates_one_batch_per_role():
    cur = MagicMock()
    cur.rowcount = 7

    total = backfill_recruit_operator_ids.backfill_recruit_operator_ids(cur)

    assert cur.execute.call_count == 2
    executed_params = [call.args[1] for call in cur.execute.call_args_list]
    assert ("recruitattacker", "Attacker") in executed_params
    assert ("recruitdefender", "Defender") in executed_params
    assert total == 14  # 7 rowcount x 2 roles, since the mock returns 7 for every call


def test_backfill_reuses_loads_recruit_safenames_not_a_second_copy():
    # DRY check, same as backfill_map_ids: the role -> safename mapping must come from
    # load.RECRUIT_SAFENAMES, not a second hand-maintained dict that could drift.
    import load

    assert backfill_recruit_operator_ids.ROLE_TO_SAFENAME is load.RECRUIT_SAFENAMES


def test_ensure_recruit_rows_inserts_the_loader_override_rows():
    # The rows inserted must be load_encyclopedia_from_api.RECRUIT_ROWS themselves, so the
    # backfill can never install rows the canonical encyclopedia loader wouldn't.
    import load_encyclopedia_from_api as enc_loader

    cur = MagicMock()
    backfill_recruit_operator_ids.ensure_recruit_rows(cur)

    assert cur.execute.call_count == len(enc_loader.RECRUIT_ROWS)
    executed_params = [call.args[1] for call in cur.execute.call_args_list]
    assert executed_params == enc_loader.RECRUIT_ROWS
