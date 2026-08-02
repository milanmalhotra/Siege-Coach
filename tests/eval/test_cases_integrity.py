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
  PLAYER-scoped column  varies from player to player inside one round -- role, team, haswon,
                        operator_id/operator_raw, clearancelevel, skillrank, the weapon/sight/
                        grip/underbarrel/barrel/gadget columns, nbkills, isdead.

Verified empirically against the real DB over a 20,000-round sample: skillrank varied within
19,425 of those rounds and clearancelevel within 19,999, while platform, gamemode, map_id,
winrole, objectivelocation, dateid and endroundreason varied within 0.

Only a SIDE's win rate whose filters are ALL round-scoped is expected to total 100% across the
two sides.
"""

import json
import math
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
#
# Kept deliberately in step with the other two places this classification is written down --
# `docs/schema.md`'s "round-scoped vs player-scoped" table and `STATIC_SCHEMA_FALLBACK` in
# `siege_coach_backend/data/schema_context.py`. If you add a column here, add it there too.
PLAYER_SCOPED_FILTER_COLUMNS = (
    "skillrank",
    "clearancelevel",
    "haswon",
    "operator_id",
    "operator_raw",
    "nbkills",
    "isdead",
    "team",
    "primaryweapon",
    "primaryweapontype",
    "primarysight",
    "primarygrip",
    "primaryunderbarrel",
    "primarybarrel",
    "secondaryweapon",
    "secondaryweapontype",
    "secondarysight",
    "secondarygrip",
    "secondaryunderbarrel",
    "secondarybarrel",
    "secondarygadget",
)

# Columns constant across every row of one round, so safe to filter on inside a dedup CTE.
ROUND_SCOPED_COLUMNS = (
    "matchid",
    "roundnumber",
    "map_id",
    "mapname_raw",
    "gamemode",
    "platform",
    "dateid",
    "objectivelocation",
    "winrole",
    "endroundreason",
)

SIDES = ("Attacker", "Defender")

# Subset used to decide whether a case's POPULATION is narrowed to a subgroup of players.
# `haswon` is excluded for the same reason `role` is: in a by-side win rate both are intrinsic to
# expressing the metric (which side, and did it win) rather than restricting who is counted. The
# full tuple above is still what the dedup-CTE leak check uses, since a `haswon` predicate inside a
# round-dedup CTE genuinely does change which rounds qualify.
SUBPOPULATION_FILTER_COLUMNS = tuple(
    c for c in PLAYER_SCOPED_FILTER_COLUMNS if c != "haswon"
)

# A question asking for the win rate OF A SIDE, as opposed to of an operator/weapon/rank.
SIDE_WORD_RE = re.compile(r"\b(attacker|attackers|defender|defenders|attack|defence|defense)\b", re.I)
WIN_RATE_RE = re.compile(r"win rate|winrate|win percentage|resulted in wins", re.I)


def _mentions_player_scoped_column(sql: str) -> list:
    """Any player-scoped column, `haswon` included -- used for the dedup-CTE leak check."""
    return [c for c in PLAYER_SCOPED_FILTER_COLUMNS if re.search(rf"\b{c}\b", sql, re.I)]


def _mentions_subpopulation_filter(sql: str) -> list:
    """Player-scoped columns that narrow WHO is counted, excluding `haswon` -- used to classify a
    case as subpopulation-scoped vs round-scoped."""
    return [c for c in SUBPOPULATION_FILTER_COLUMNS if re.search(rf"\b{c}\b", sql, re.I)]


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


def _is_round_scoped_side_win_rate(case: dict) -> bool:
    """A win rate OF A SIDE whose filters are all round-scoped, so it must be computed at round
    grain. Identified from the question (a side word plus win-rate phrasing) rather than from the
    SQL's shape, since the SQL's shape is exactly what the invariant below asserts -- keying off it
    would make the test circular and vacuous."""
    sql = case.get("expected_sql")
    if not sql:
        return False
    question = case["question"]
    if not (SIDE_WORD_RE.search(question) and WIN_RATE_RE.search(question)):
        return False
    # An operator/weapon/rank-scoped win rate is player-row grain even if it says "defender".
    return not _mentions_subpopulation_filter(sql)


def _side_pair(case: dict):
    """If the case's expected answer is one row per side, return (attacker_pct, defender_pct).

    Deliberately strict -- exactly 2 rows, exactly one Attacker/Defender label per row, exactly one
    numeric per row. It returns None rather than guessing on anything else, so a case whose shape
    changes drops out of the sum invariants instead of being silently mis-measured. The
    non-vacuity tests below name the cases that must stay in, so a silent drop-out fails loudly."""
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


@pytest.mark.parametrize(
    "case",
    [c for c in CASES if c.get("expected_answer")],
    ids=[c["id"] for c in CASES if c.get("expected_answer")],
)
def test_numeric_ground_truth_is_stored_as_numbers_not_strings(case):
    """
    Tripwire for issue #10. The seeder used to persist ground truth with `default=str`, so a
    Decimal aggregate landed in cases.json as the string "53.06" instead of the number 53.06.
    That was self-concealing: the comparator stringified the agent's Decimal the same way, so
    both sides matched and the suite stayed green while the stored ground truth was wrong.

    A numeric-looking string here means the seeder has regressed to a str-coercing default.
    Genuinely textual values (map names, operator names, enum labels) are unaffected -- only
    values that parse as a number are rejected.
    """
    for row in case["expected_answer"]:
        for col, value in row.items():
            if not isinstance(value, str):
                continue
            try:
                float(value)
            except ValueError:
                continue  # a real string, e.g. "Clubhouse"
            raise AssertionError(
                f"{case['id']}.{col} = {value!r} is a numeric value stored as a string. "
                f"Re-seed with `python eval/run_eval.py --seed` (see issue #10)."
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


# The rank-filtered side-pair cases. Named explicitly so that a case silently dropping out of
# `_side_pair` classification -- e.g. someone adds a column and the shape check stops matching --
# fails loudly instead of quietly reducing coverage to nothing.
EXPECTED_PLAYER_SCOPED_SIDE_PAIRS = {
    "clubhouse_gold_winrate_by_role",
    "map_bank_winrate_by_role_platinum",
}

# The side win rates that must be computed at round grain. Same reasoning: pinned by name so
# coverage loss is a failure, not a silent skip.
EXPECTED_ROUND_SCOPED_SIDE_WIN_RATES = {
    "overall_attacker_winpct",
    "map_highest_attacker_winrate",
    "hostage_defender_winrate",
    "border_defender_winrate",
    "map_compare_bank_chalet_attacker_winrate",
}


def test_player_scoped_side_pair_invariant_is_not_vacuous():
    """The subpopulation tripwire must cover exactly the known rank-filtered pairs -- it is the one
    that would have caught fix round 1 re-seeding them to total 100%."""
    covered = {c["id"] for c in SIDE_PAIR_CASES
               if _mentions_subpopulation_filter(c.get("expected_sql", ""))}
    assert covered == EXPECTED_PLAYER_SCOPED_SIDE_PAIRS, (
        f"player-scoped side-pair coverage changed: expected "
        f"{sorted(EXPECTED_PLAYER_SCOPED_SIDE_PAIRS)}, got {sorted(covered)}. "
        "If a case was intentionally added or removed, update the constant; if it dropped out of "
        "_side_pair classification unintentionally, that is the coverage loss this guards."
    )


def test_round_scoped_side_win_rate_invariant_is_not_vacuous():
    covered = {c["id"] for c in CASES if _is_round_scoped_side_win_rate(c)}
    assert covered == EXPECTED_ROUND_SCOPED_SIDE_WIN_RATES, (
        f"round-scoped side win-rate coverage changed: expected "
        f"{sorted(EXPECTED_ROUND_SCOPED_SIDE_WIN_RATES)}, got {sorted(covered)}"
    )


@pytest.mark.parametrize(
    "case",
    [c for c in CASES if _is_round_scoped_side_win_rate(c)],
    ids=[c["id"] for c in CASES if _is_round_scoped_side_win_rate(c)],
)
def test_round_scoped_side_win_rate_deduplicates_to_round_grain(case):
    """The live tripwire for the ORIGINAL #151 bug.

    The sum invariant below can only fire on a case that returns one row per side, and every
    two-sided case in the suite is rank-filtered -- so it covers nothing. This is the structural
    equivalent and it covers five cases: a side's win rate under round-scoped filters MUST
    deduplicate to one row per round before aggregating, because player-rows per round are uneven
    between the sides. Computing it with a plain player-row COUNT(*) denominator is precisely the
    bug (Clubhouse attack + defence totalled 101.92%)."""
    bodies = _round_dedup_bodies(case["expected_sql"])
    assert bodies, (
        f"case {case['id']!r} is a side win rate with only round-scoped filters, so its "
        f"expected_sql must deduplicate to one row per round (a CTE selecting DISTINCT over "
        f"matchid + roundnumber) before aggregating. Without it the denominator counts "
        f"player-rounds, which weights each round by recorded headcount and inflates every "
        f"side's win rate -- the original issue #151 bug.\nexpected_sql: {case['expected_sql']}"
    )


@pytest.mark.parametrize(
    "case",
    [c for c in SIDE_PAIR_CASES if not _mentions_subpopulation_filter(c.get("expected_sql", ""))],
    ids=[c["id"] for c in SIDE_PAIR_CASES
         if not _mentions_subpopulation_filter(c.get("expected_sql", ""))],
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
    [c for c in SIDE_PAIR_CASES if _mentions_subpopulation_filter(c.get("expected_sql", ""))],
    ids=[c["id"] for c in SIDE_PAIR_CASES
         if _mentions_subpopulation_filter(c.get("expected_sql", ""))],
)
def test_player_scoped_side_pair_documents_that_it_need_not_total_100(case):
    """The claim that started the whole error chain lived in a `notes` field: "win_rate_pct should
    sum to ~100 across the two roles" on a rank-filtered case. That made a correct 105.70% look
    like a defect. Require these cases to say the opposite, so the wrong expectation cannot be
    reintroduced by someone reading the notes."""
    notes = (case.get("notes") or "").lower()
    assert "not expected to sum" in notes or "not expected to total" in notes, (
        f"case {case['id']!r} filters on a player-scoped column "
        f"{_mentions_subpopulation_filter(case['expected_sql'])}, which selects a subpopulation "
        f"rather than partitioning each round. Its notes must state that the two roles are NOT "
        f"expected to sum to ~100%, so the total is not mistaken for a bug."
    )
    assert "sum to ~100" not in notes.replace("not expected to sum to ~100", ""), (
        f"case {case['id']!r} still claims its roles should sum to ~100%, which is false for a "
        "player-scoped subpopulation."
    )


# ------------------------------------------------------------------- value ranges (#160)

# Matches every percentage-shaped column in the suite: attacker_win_rate_pct, dead_pct,
# defender_win_rate_pct, win_pct, win_rate, win_rate_pct. 'ratio' deliberately does NOT match:
# a K/D-style ratio is non-negative but has no 100 ceiling.
PCT_COLUMN_RE = re.compile(r"pct|percent|rate", re.I)


def _as_float(value):
    """Numeric view of an expected_answer value, else None. Strings like '53.06' count;
    labels like 'Favela' and bools do not."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


def percentage_violations(cases):
    """(case_id, column, value) for every percentage-shaped value outside [0, 100]."""
    out = []
    for case in cases:
        for row in case.get("expected_answer") or []:
            for col, value in row.items():
                num = _as_float(value)
                if num is None or not PCT_COLUMN_RE.search(col):
                    continue
                if not 0.0 <= num <= 100.0:
                    out.append((case["id"], col, num))
    return out


def negative_value_violations(cases):
    """(case_id, column, value) for every negative numeric value. Nothing in this suite's
    domain -- counts, rates, kills, damage, speed -- can legitimately be negative."""
    out = []
    for case in cases:
        for row in case.get("expected_answer") or []:
            for col, value in row.items():
                num = _as_float(value)
                if num is not None and (num < 0 or not math.isfinite(num)):
                    out.append((case["id"], col, num))
    return out


# Pinned in the file's usual style: if a rename makes a percentage column stop matching
# PCT_COLUMN_RE, the range check must fail loudly rather than silently lose coverage.
# Limitation: the pin only compares against what the regex already caught, so a NEW
# percentage column that dodges the regex entirely (e.g. 'attacker_share') escapes both --
# when adding a percentage-valued column, name it to match PCT_COLUMN_RE or extend the regex.
EXPECTED_PCT_COLUMNS = {
    "attacker_win_rate_pct",
    "dead_pct",
    "defender_win_rate_pct",
    "win_pct",
    "win_rate",
    "win_rate_pct",
}


def test_pct_classification_is_not_vacuous():
    covered = {
        col
        for case in CASES
        for row in case.get("expected_answer") or []
        for col, value in row.items()
        if _as_float(value) is not None and PCT_COLUMN_RE.search(col)
    }
    assert covered == EXPECTED_PCT_COLUMNS, (
        f"percentage-column coverage changed: expected {sorted(EXPECTED_PCT_COLUMNS)}, got "
        f"{sorted(covered)}. If a case was intentionally added/renamed, update the constant; "
        "otherwise a rate column just escaped the range invariant."
    )


def test_no_percentage_out_of_range():
    assert percentage_violations(CASES) == [], (
        "a two-sided rate cannot leave [0, 100] -- impossible ground truth (issue #160)"
    )


def test_no_negative_expected_values():
    assert negative_value_violations(CASES) == []


def test_percentage_violation_detected():
    bad = [{"id": "synthetic", "expected_answer": [{"win_rate_pct": "105.70"}]}]
    assert percentage_violations(bad) == [("synthetic", "win_rate_pct", 105.70)]


def test_percentage_check_ignores_non_rate_columns():
    ok = [{"id": "synthetic", "expected_answer": [{"total_kills": 198867}]}]
    assert percentage_violations(ok) == []


def test_negative_value_detected():
    bad = [{"id": "synthetic", "expected_answer": [{"count": -1}]}]
    assert negative_value_violations(bad) == [("synthetic", "count", -1.0)]


def test_non_finite_value_detected():
    """A 'NaN' string parses to nan, and nan < 0 is False -- without an explicit finiteness
    guard it would slip this check while (asymmetrically) tripping the pct range check."""
    bad = [{"id": "synthetic", "expected_answer": [{"count": "NaN"}]}]
    violations = negative_value_violations(bad)
    assert len(violations) == 1 and violations[0][:2] == ("synthetic", "count")


# ------------------------------------------------------- cross-case consistency (#160)

# Ground-truth values are stored rounded to 2dp, so a true >= can present as < by one ulp of
# that rounding.
ROUNDING_EPSILON = 0.01

# (lhs_id, lhs_col, rhs_id, rhs_col, why). Semantics: every numeric lhs_col value in the lhs
# case must be >= every numeric rhs_col value in the rhs case, within ROUNDING_EPSILON.
# The #151/#160 lesson applies here too: only relate cases computed over the SAME population
# at the SAME grain -- all cases below are round-scoped attacker win rates.
CROSS_CASE_GE_RELATIONS = [
    (
        "map_highest_attacker_winrate", "win_rate",
        "map_compare_bank_chalet_attacker_winrate", "attacker_win_rate_pct",
        "the highest attacker win rate across all maps cannot be below any named map's",
    ),
    (
        "map_highest_attacker_winrate", "win_rate",
        "overall_attacker_winpct", "win_pct",
        "the overall rate is a weighted average over maps, so it cannot exceed the maximum",
    ),
]


def _case_by_id(cases, case_id):
    for case in cases:
        if case.get("id") == case_id:
            return case
    return None


def relation_violations(cases, relations):
    """(lhs_id, lhs_value, rhs_id, rhs_value, why) for every >= relation that does not hold.
    Missing ids/columns are skipped here -- test_cross_case_relations_resolve reports those."""
    out = []
    for lhs_id, lhs_col, rhs_id, rhs_col, why in relations:
        lhs_case = _case_by_id(cases, lhs_id)
        rhs_case = _case_by_id(cases, rhs_id)
        if lhs_case is None or rhs_case is None:
            continue
        lhs_vals = []
        for row in lhs_case.get("expected_answer") or []:
            num = _as_float(row.get(lhs_col))
            if num is not None:
                lhs_vals.append(num)
        if not lhs_vals:
            continue
        floor = min(lhs_vals)
        for row in rhs_case.get("expected_answer") or []:
            rhs_val = _as_float(row.get(rhs_col))
            # 1e-9 absorbs binary float error, e.g. 53.24 - 53.23 = 0.010000000000005116
            if rhs_val is not None and (rhs_val - floor) > ROUNDING_EPSILON + 1e-9:
                out.append((lhs_id, floor, rhs_id, rhs_val, why))
    return out


def test_cross_case_relations_resolve():
    """Non-vacuity guard: every id and column named in the relations table must exist and
    yield at least one numeric value, so a renamed case fails loudly instead of silently
    dropping the relation."""
    for lhs_id, lhs_col, rhs_id, rhs_col, _why in CROSS_CASE_GE_RELATIONS:
        for cid, col in ((lhs_id, lhs_col), (rhs_id, rhs_col)):
            case = _case_by_id(CASES, cid)
            assert case is not None, f"relations table names unknown case id {cid!r}"
            vals = [_as_float(row.get(col)) for row in case.get("expected_answer") or []]
            assert any(v is not None for v in vals), (
                f"case {cid!r} has no numeric value in column {col!r} -- the relation covers nothing"
            )


def test_no_cross_case_relation_violations():
    violations = relation_violations(CASES, CROSS_CASE_GE_RELATIONS)
    assert violations == [], (
        f"cross-case ground-truth contradiction(s): {violations} -- one of the two expected "
        "values is wrong even though each may look plausible alone (issue #160)"
    )


def test_relation_violation_detected():
    cases = [
        {"id": "highest", "expected_answer": [{"win_rate": "50.00"}]},
        {"id": "specific", "expected_answer": [{"win_rate_pct": "60.00"}]},
    ]
    rels = [("highest", "win_rate", "specific", "win_rate_pct", "superlative")]
    assert relation_violations(cases, rels) == [("highest", 50.0, "specific", 60.0, "superlative")]


def test_relation_within_rounding_epsilon_passes():
    cases = [
        {"id": "highest", "expected_answer": [{"win_rate": "53.23"}]},
        {"id": "specific", "expected_answer": [{"win_rate_pct": "53.24"}]},
    ]
    rels = [("highest", "win_rate", "specific", "win_rate_pct", "rounding")]
    assert relation_violations(cases, rels) == []
