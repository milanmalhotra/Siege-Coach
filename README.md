# Siege Coach

A natural-language analytics agent over Rainbow Six Siege match stats. Ask it a question in plain English; it generates a SQL query, runs it against a real relational database, and returns the actual numbers.

**Data sources:**
- [Rainbow Six Siege Encyclopedia](https://www.kaggle.com/...) (CC BY-SA 4.0) — operators, weapons, maps, ranks, seasons
- [Rainbow Six Siege – S5 – Ranked Dataset](https://www.kaggle.com/...) — Season 5 (2017) historical match data; labeled as historical

---

## Architecture

```
question
  └─> schema context (v1: full schema / v2: pgvector retrieval)
        └─> Claude generates SQL
              └─> Postgres executes
                    └─> rows returned as answer
```

**Tables:** `operators`, `weapons`, `operator_weapons`, `maps`, `ranks`, `seasons`, `round_performance`

---

## Eval progression

| Version | Approach | Score |
|---------|----------|-------|
| v1 | Full schema in prompt (baseline) | 3/5 (60%) |
| v2 | pgvector schema retrieval (RAG) | 3/5 (60%) |
| v2.1 | Value-based eval comparator | 5/5 (100%) on 5 cases |
| v2.2 | Expanded to 20 eval cases | 18/20 (90%) |
| v3 | Self-correcting retry loop | TBD |

---

## Setup

**Prerequisites:** Python 3.11+, PostgreSQL with `psql` on PATH

```bash
# 1. Install dependencies
pip install -r requirements.txt

# 2. Create the database and schema
createdb siege_coach
psql siege_coach < db/schema.sql

# 3. Configure environment
cp .env.example .env
# Edit .env: set DATABASE_URL and ANTHROPIC_API_KEY

# 4. Load data (encyclopedia + 1 ranked file to start)
python db/load.py

# 5. Seed eval ground-truth answers
python eval/run_eval.py --seed

# 6. Run the agent on a question
python -m siege_coach_backend.cli "Which operator had the most wins on Clubhouse?"

# 7. Score the agent
python eval/run_eval.py
```

---

## What I'd do next

- Add pgvector for schema-chunk retrieval (v2)
- Self-correcting retry loop on SQL errors (v3)
- Wire in live r6data API for current player stats
