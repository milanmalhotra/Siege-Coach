# ADR-0002: Eval-first development with a hand-rolled runner

**Status:** Accepted (retroactive — decided at project start, documented 2026-07-24)

## Context

This is explicitly a learning/portfolio project whose stated goal is a *measurable*
agent, not a demo: a documented accuracy progression across versions. LLM eval
frameworks (promptfoo, Braintrust, LangSmith evals) exist, but each brings its own
config surface, hosting assumptions, and abstractions to learn before the first score
exists.

## Decision

The eval sets exist before (and independently of) the agent. Two suites, both plain
JSON cases plus a small Python runner: `eval/cases.json` + `run_eval.py` (historical,
seeded from ground-truth DB queries) and `eval/live_cases.json` + `run_live_smoke.py`
(live paths, frozen API fixtures with a few `--live` canaries). Every version ends with
a score, recorded in CHANGELOG.md. No eval framework.

## Consequences

- Every change has a number attached; regressions are visible the same day they're
  introduced. The CHANGELOG doubles as the accuracy progression the project exists to
  demonstrate.
- Hand-rolled scoring is fully transparent — when a case fails, the diff between
  expected and actual is right there, with no framework indirection.
- Frozen fixtures make the live suite deterministic and free (zero API calls) while
  canaries still catch real-API drift.
- Trade-off accepted: no framework niceties (dashboards, regression history UI,
  parallel runs). At ~90 cases the runner is a few hundred lines and fits in one head.
- The suites only measure what their cases cover — coverage gaps are themselves
  tracked as GitHub issues rather than assumed away.
