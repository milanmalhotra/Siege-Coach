from unittest.mock import MagicMock

import backfill_map_ids


def test_backfill_map_ids_updates_each_known_code():
    cur = MagicMock()
    cur.rowcount = 5

    total = backfill_map_ids.backfill_map_ids(cur)

    assert cur.execute.call_count == 3
    executed_params = [call.args[1] for call in cur.execute.call_args_list]
    assert ("favela", "FAVELAS") in executed_params
    assert ("presidentialplane", "PLANE") in executed_params
    assert ("bartlettuniversity", "BARTLETT_U.") in executed_params
    assert total == 15  # 5 rowcount x 3 codes, since the mock returns 5 for every call


def test_backfill_reuses_loads_map_aliases_not_a_second_copy():
    # DRY check: the raw-code -> safename mapping must come from load.MAP_ALIASES (Task 8),
    # not a second hand-maintained dict that could drift out of sync with it.
    import load

    assert backfill_map_ids.BACKFILL_MAP_CODES is load.MAP_ALIASES
