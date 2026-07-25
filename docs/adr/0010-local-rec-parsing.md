# ADR-0010: Replays are parsed locally via r6-rec-parser, not uploaded

**Status:** Accepted (retroactive — v3.31/v3.33, replacing the earlier upload-based flow; documented 2026-07-24)

## Context

Replay-derived stats originally came from uploading local `.rec` files to r6data's
parser endpoint. That coupled a core feature to an external service's availability,
upload quota, and parsing choices — and replay ingestion is exactly the kind of
deterministic pipeline (ADR-0004) that benefits from controlling its own inputs. A
sibling project, r6-rec-parser, matured to the point of producing validated positions
and orientation data locally.

## Decision

Replay parsing happens locally through the sibling r6-rec-parser project, behind its
own single-door client (`clients/rec_parser_client.py`, mirroring ADR-0003's pattern).
It is an *optional* dependency, imported lazily — the rest of the app runs without it
installed, and only actually invoking replay ingestion raises. Raw parser responses
are stored (`raw_response` JSONB) so stats can be re-derived when derivation logic
improves, and rows carry a `parser_version`.

## Consequences

- Replay ingestion works offline, costs no quota, and its behavior changes only when
  we choose to upgrade the parser — reproducibility matches the deterministic-compute
  rule.
- Stored raw responses + `parser_version` make historical rows re-derivable and
  auditable after parser upgrades — a backfill is a script, not a re-upload.
- The two-repo split means parser capabilities gate features here (e.g. pitch data is
  still missing upstream, blocking issue #69); coordination happens through issues
  rather than a monorepo.
- Optional-dependency handling adds a small amount of lazy-import ceremony in exchange
  for a working app on clones that never touch replays.
