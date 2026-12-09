# db — schema and loaders

The Postgres schema definition and the loaders that populate it. Read the root `CLAUDE.md` first.

`db/` is not an importable Python package (no `__init__.py`) — its tests reach it via a
`sys.path` insert in `tests/db/conftest.py`. Tracked as issue #158.

## Schema rules

- **There is no migration framework.** `schema.sql` is designed to be safely re-run in full at
  any time, and re-running it is how schema changes are applied.
- Tables use `CREATE TABLE IF NOT EXISTS`. New columns go in via
  `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`, appended to the file.
- **Two views exist**, both created via `CREATE OR REPLACE VIEW` (not `CREATE TABLE`-style
  `IF NOT EXISTS`, since Postgres has no `CREATE VIEW IF NOT EXISTS`):
  - `replay_match_player_summary` (v3.18) — a per-(match, player) aggregate that backs
    `get_match_history()`, never exposed to LLM-generated SQL.
  - `round_performance` (v3.52, issue #170) — the opposite case: it *is* what LLM-generated SQL
    reads. The physical table is `round_performance_data`, storing 19 enum-like columns as
    `SMALLINT` FKs into 12 lookup tables; the view rebuilds the original column names so no query
    had to change. It is **not writable** (19 joins), so `load.py` targets the table directly, and
    `setup_agent_role.py` must be re-run after any rebuild — the grant lives on the view, which is
    a different object from the table it replaced. See ADR-0013.
- Rationale: `docs/adr/0008-idempotent-schema-no-migrations.md`. ER diagrams: `docs/schema.md`.

## Encyclopedia data: the API loader is canonical, the CSV loader is stale

`load_encyclopedia_from_api.py` loads the five encyclopedia tables (operators, weapons, maps,
ranks, seasons) plus `operator_weapons` from r6data's live catalog endpoints, **replacing** the
static Kaggle CSV snapshot `load.py` loads — confirmed stale (28 maps live vs. the CSV's 27, 43
seasons vs. 42). To refresh encyclopedia data, run
`venv/Scripts/python db/load_encyclopedia_from_api.py`; do not edit `load.py`'s CSV loaders for
this. `load.py`'s ranked-dump loading (below) is unaffected and still the only source for that data.

r6data lags the live game by months and is not always right, so the loader carries five
ubisoft.com-sourced override sets: `PENDING_OPERATOR_ROWS`, `PENDING_WEAPON_ROWS` and
`PENDING_SEASON_ROWS` for rows the catalog has never published, `PENDING_OPERATOR_WEAPONS` for
junction pairs it fails to produce, and `WEAPON_NAME_CORRECTIONS` for names it spells wrong
(`Lusion` -> `Luison`). `_pending_rows_still_missing()` drops each row override as soon as the
catalog carries it — necessary, not just tidy, because overrides and catalog rows share one
`INSERT ... ON CONFLICT DO UPDATE` and Postgres rejects a statement whose values conflict on the
same key twice.

Two traps worth knowing before touching any of this:

- The junction is built from each WEAPON's `operators` field, not from the operator side. A gun
  r6data has never heard of therefore contributes zero pairs, which is how Solid Snake ended up
  with no weapons at all. Unresolved `PENDING_OPERATOR_WEAPONS` pairs print a WARNING rather than
  being dropped silently, since a silent drop is the bug the list exists to fix.
- A name correction has to reach both `_map_weapon_row` and the junction loop. Correcting only the
  weapons row renames the gun and strands every pairing that still names the old spelling. The
  rename is applied as an in-place `UPDATE` before the upsert so the row keeps its id and FKs.

The `operators` row must exist before `load_operator_abilities.py` and `load_operator_gadgets.py`
can pick the operator up; both match on `operators.safename`.

## Loader quirks — the ranked-dump CSVs

Two format mismatches `load.py` normalizes. Get either wrong and FK matching fails silently,
which is the worst possible failure mode here:

- `operator` arrives as `SWAT-CASTLE` (unit abbreviation + safename, uppercase). `resolve_operator()`
  splits on the **first** `-` only (`raw.split("-", 1)`, then takes `parts[-1]`), lowercases, and
  replaces underscores with spaces — then looks up the no-space form first
  (`candidate.replace(" ", "")`), falling back to the spaced form, against `operators.safename`.
- `mapname` arrives as `CLUB_HOUSE` (uppercase, underscores). `resolve_map()` runs it through
  `normalize_name()` (lowercase, strip spaces/underscores) — and `maps.safename` was populated
  through the **same** `normalize_name()` at encyclopedia load time, so both sides go through
  identical normalization before comparison. A small `MAP_ALIASES` dict handles three codes
  `normalize_name()` alone can't resolve (`FAVELAS`, `PLANE`, `BARTLETT_U.` — see the comment
  above `MAP_ALIASES` in `load.py` for the historical 18.8%-rows-silently-NULL incident this
  fixed).

`load.py` loads 1 CSV file by default. `--all` loads all 22 and takes a long time.

## The raw CSVs no longer exist

`r6 ranked data - historical/` was deleted 2026-07-24 after ingestion, freeing ~19 GB. The data
lives in `round_performance`. A full rebuild would require re-downloading the dump from Kaggle.

## Attribution

The encyclopedia CSVs come from Kaggle under CC BY-SA 4.0. Attribution is required in `README.md`.
Two of the seven CSVs are deliberately not loaded: `attachments.csv` and `charms.csv` are
cosmetics, not useful for the agent.
