"""Tripwires for eval/cases.json -- the historical eval's ground truth (issue #151).

Nothing guarded this file before. Two real bugs got in through that gap:

1. The original #151 bug: side win rates computed with a player-row COUNT(*) denominator, so
   Clubhouse attack + defense summed to 101.92% instead of 100%. Ground truth certified it.
2. The over-correction (fix round 1): three RANK-FILTERED cases were re-seeded to round-grain
   dedup so they would total 100%. skillrank is a PLAYER-scoped column, so a rank filter selects
   a subpopulation of players rather than partitioning each round into two complementary halves
   -- most filtered rounds contain players of that rank on only one side. Putting the rank filter
   inside a dedup CTE silently redefines the metric as "rounds containing >=1 player of that rank
   on EITHER side", which totals 100% by construction and answers a different question.

The distinction these tests encode:

  ROUND-scoped column   constant across every row of one round -- map_id, mapname_raw, gamemode,
                        platform, dateid, objectivelocation, winrole, endroundreason.
  PLAYER-scoped column  varies from player to player inside one round -- role, team, operator_id,
                        clearancelevel, skillrank, the weapon columns, nbkills, isdead.

Verified empirically against the real DB over a 20,000-round sample: skillrank varied within
19,425 of those rounds and clearancelevel within 19,999, while platform, gamemode, map_id,
winrole, objectivelocation, dateid and endroundreason varied within 0.

Only a SIDE's win rate whose filters are ALL round-scoped is expected to total 100% across the
two sides.
"""

import json
import re
from pathlib import Path

import pytest
from dotenv import load_dotenv

load_dotenv()

CASES_PATH = Path(__file__).parent.parent.parent / "eval" / "cases.json"
CASES = json.loads(CASES_PATH.read_text(encoding="utf-8"))

# Percentage points. Two values each rounded to 2dp can drift ~0.01 from a true 100; the
# duplicate-winrole rows noted in #151 (33 of 427,917) can add a shade more.
SUM_TOLERANCE = 0.5

# Columns that vary player-to-player within a round, EXCLUDING `role`. `role` is excluded on
# purpose: for a by-side win rate it is the split key, not a subpopulation filter, so treating it
# as one would make every by-side case skip these checks.
PLAYER_SCOPED_FILTER_COLUMNS = (
    "skillrank",
    "clearancelevel",
    "operator_id",
    "operator_raw",
    "nbkills",
    "isdead",
    "team",
    "primaryweapon",
    "primaryweapontype",
    "secondaryweapon",
    "secondaryweapontype",
    "secondarygadget",
)

SIDES = ("Attacker", "Defender")


def _mentions_player_scoped_column(sql: str) -> list:
    return [c for c in PLAYER_SCOPED_FILTER_COLUMNS if re.search(rf"\b{c}\b", sql, re.I)]


def _cte_bodies(sql: str) -> list:
    """Return the body text of every `<name> AS ( ... )` CTE in the statement."""
    bodies = []
    for match in re.finditer(r"\bAS\s*\(", sql, re.I):
        depth, start = 1, match.end()
        for i in range(start, len(sql)):
            if sql[i] == "(":
                depth += 1
            elif sql[i] == ")":
                depth -= 1
                if depth == 0:
                    bodies.append(sql[start:i])
                    break
    return bodies


def _round_dedup_bodies(sql: str) -> list:
    """CTE bodies that deduplicate round_performance down to one row per round."""
    return [
        body for body in _cte_bodies(sql)
        if re.search(r"SELECT\s+DISTINCT", body, re.I)
        and re.search(r"\bmatchid\b", body, re.I)
        and re.search(r"\broundnumber\b", body, re.I)
    ]


def _numeric_values(row: dict) -> list:
    out = []
    for value in row.values():
        try:
            out.append(float(value))
        except (TypeError, ValueError):
            continue
    return out


def _side_pair(case: dict):
    """If the case's expected answer is one row per side, return (attacker_pct, defender_pct)."""
    rows = case.get("expected_answer")
    if not isinstance(rows, list) or len(rows) != 2:
        return None
    by_side = {}
    for row in rows:
        labels = [v for v in row.values() if isinstance(v, str) and v in SIDES]
        numbers = _numeric_values(row)
        if len(labels) != 1 or len(numbers) != 1:
            return None
        by_side[labels[0]] = numbers[0]
    if set(by_side) != set(SIDES):
        return None
    return by_side["Attacker"], by_side["Defender"]


SIDE_PAIR_CASES = [c for c in CASES if _side_pair(c) is not None]


# --------------------------------------------------------------------------- structure


def test_cases_file_is_a_nonempty_list():
    assert isinstance(CASES, list) and CASES


@pytest.mark.parametrize("case", CASES, ids=[c.get("id", "?") for c in CASES])
def test_required_keys_present(case):
    for key in ("id", "question", "difficulty"):
        assert case.get(key), f"case {case.get('id')!r} is missing {key!r}"
    assert case["difficulty"] in {"easy", "medium", "hard"}, case["difficulty"]
    # every case must be scorable by exactly one of run_eval.py's three branches
    scorable = (
        case.get("expected_answer") is not None
        or case.get("expect_decline")
        or case.get("acceptable_metrics")
    )
    assert scorable, (
        f"case {case['id']!r} has no expected_answer, expect_decline or acceptable_metrics -- "
        "run_eval.py would silently SKIP it"
    )
    if case.get("expected_answer") is not None:
        assert case.get("expected_sql"), (
            f"case {case['id']!r} has an expected_answer but no expected_sql, so it cannot be "
            "re-derived with --seed"
        )


def test_case_ids_are_unique():
    ids = [c["id"] for c in CASES]
    duplicates = sorted({i for i in ids if ids.count(i) > 1})
    assert not duplicates, f"duplicate case ids: {duplicates}"


@pytest.mark.parametrize(
    "case",
    [c for c in CASES if c.get("expected_sql")],
    ids=[c["id"] for c in CASES if c.get("expected_sql")],
)
def test_expected_sql_parses(case):
    """Planned (not executed) by Postgres, so a syntax error or bad column fails here."""
    from siege_coach_backend.data.connection import get_conn

    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(f"EXPLAIN {case['expected_sql']}")
    finally:
        conn.close()


# ------------------------------------------------------------------- win-rate grain


@pytest.mark.parametrize(
    "case",
    [c for c in CASES if c.get("expected_sql")],
    ids=[c["id"] for c in CASES if c.get("expected_sql")],
)
def test_no_player_scoped_filter_inside_round_dedup_cte(case):
    """The fix-round-1 mistake. A round-dedup CTE defines the population of ROUNDS, so a
    player-scoped predicate inside it changes which rounds qualify -- turning "win rate of
    players matching X" into "rounds containing >=1 player matching X on either side"."""
    for body in _round_dedup_bodies(case["expected_sql"]):
        leaked = _mentions_player_scoped_column(body)
        assert not leaked, (
            f"case {case['id']!r} filters/selects player-scoped column(s) {leaked} inside a "
            f"round-dedup CTE. That redefines the metric's population (issue #151, fix round 2). "
            f"Keep player-scoped predicates in the outer query at player-row grain.\nCTE: {body.strip()}"
        )


def test_side_pair_cases_exist():
    """Guard against these invariants silently covering nothing."""
    assert SIDE_PAIR_CASES, (
        "no case has a one-row-per-side expected answer, so the win-rate sum invariants below "
        "cover nothing -- did the expected-answer shape change?"
    )


def test_player_scoped_side_pair_invariant_is_not_vacuous():
    """The subpopulation tripwire must actually cover something -- it is the one that would have
    caught fix round 1 re-seeding the rank-filtered cases to total 100%."""
    covered = [c["id"] for c in SIDE_PAIR_CASES
               if _mentions_player_scoped_column(c.get("expected_sql", ""))]
    assert covered, (
        "no player-scoped side-pair case left to check -- if the rank-filtered cases were "
        "removed or re-seeded to round grain, that is the regression this file exists to catch"
    )


def test_round_scoped_side_pair_coverage_gap_is_visible():
    """KNOWN GAP, deliberately surfaced rather than left as a silent empty-parametrize skip.

    `test_round_scoped_side_pair_totals_100` is the tripwire for the ORIGINAL #151 bug (side win
    rates totalling ~102%). It currently parametrizes over zero cases, because every two-sided
    case in the suite is rank-filtered: the eval set has no attacker-vs-defender case whose
    filters are all round-scoped (e.g. a map-only or mode-only split). So that invariant cannot
    fire today.

    Adding such a case would close the gap, but it changes the suite's denominator, so it needs
    sign-off rather than being slipped in here. This test documents the gap and flips to a failure
    the moment one is added -- at which point delete it and let the real invariant do the work."""
    round_scoped = [c["id"] for c in SIDE_PAIR_CASES
                    if not _mentions_player_scoped_column(c.get("expected_sql", ""))]
    assert not round_scoped, (
        f"round-scoped side-pair case(s) now exist: {round_scoped}. "
        "test_round_scoped_side_pair_totals_100 is live -- delete this placeholder test."
    )


@pytest.mark.parametrize(
    "case",
    [c for c in SIDE_PAIR_CASES if not _mentions_player_scoped_column(c.get("expected_sql", ""))],
    ids=[c["id"] for c in SIDE_PAIR_CASES
         if not _mentions_player_scoped_column(c.get("expected_sql", ""))],
)
def test_round_scoped_side_pair_totals_100(case):
    """The original #151 bug: a side win rate under round-scoped filters only IS a partition of
    the rounds, so the two sides must total 100%. A player-row COUNT(*) denominator inflates both
    and lands near 102%."""
    attacker, defender = _side_pair(case)
    total = attacker + defender
    assert abs(total - 100.0) <= SUM_TOLERANCE, (
        f"case {case['id']!r} has only round-scoped filters, so Attacker + Defender must total "
        f"100% -- got {attacker} + {defender} = {total:.2f}%. A total near 102% means the win "
        f"rate was computed at player-row grain instead of deduplicating to one row per round "
        f"(issue #151)."
    )


@pytest.mark.parametrize(
    "case",
    [c for c in SIDE_PAIR_CASES if _mentions_player_scoped_column(c.get("expected_sql", ""))],
    ids=[c["id"] for c in SIDE_PAIR_CASES
         if _mentions_player_scoped_column(c.get("expected_sql", ""))],
)
def test_player_scoped_side_pair_documents_that_it_need_not_total_100(case):
    """The claim that started the whole error chain lived in a `notes` field: "win_rate_pct should
    sum to ~100 across the two roles" on a rank-filtered case. That made a correct 105.70% look
    like a defect. Require these cases to say the opposite, so the wrong expectation cannot be
    reintroduced by someone reading the notes."""
    notes = (case.get("notes") or "").lower()
    assert "not expected to sum" in notes or "not expected to total" in notes, (
        f"case {case['id']!r} filters on a player-scoped column "
        f"{_mentions_player_scoped_column(case['expected_sql'])}, which selects a subpopulation "
        f"rather than partitioning each round. Its notes must state that the two roles are NOT "
        f"expected to sum to ~100%, so the total is not mistaken for a bug."
    )
    assert "sum to ~100" not in notes.replace("not expected to sum to ~100", ""), (
        f"case {case['id']!r} still claims its roles should sum to ~100%, which is false for a "
        "player-scoped subpopulation."
    )
