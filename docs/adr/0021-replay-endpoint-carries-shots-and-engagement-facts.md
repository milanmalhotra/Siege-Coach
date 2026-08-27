# ADR-0021: The replay endpoint carries per-bullet shots and computed engagement facts

**Status:** Accepted (2026-08-27)

## Context

ADR-0015 put match replay data on a REST endpoint outside the NL pipeline, returning resampled
position and yaw frames. The engagement clip needs, for one fight, where each bullet was aimed
and a small set of facts (who saw whom first, who fired first, reaction time, shots, distance).
The parser's shotRays are already in the stored JSON. The facts could be precomputed at ingest,
served by a separate engagement endpoint, or computed on the replay endpoint from the same
frames the viewer draws.

## Decision

The replay endpoint gains `players[].shots`, `unattributed_shots`, and `engagements[]` with a
`facts` block computed at request time by pure functions in `domain/engagement_facts.py`.
`get_match_detail()` calls the same helper so the chat card's engagement list equals the
endpoint's. Captions are produced in the chat flow (`answer_match_detail()`), never by the
endpoint, which stays LLM-free.

## Consequences

One implementation of frames and facts, no new table, no re-derive when the viewer or the facts
change. The payload grows by a few hundred shot entries per round. "In view" is a facing cone
and a range; walls are not modeled, and the facts say so in their wording. Facts are recomputed
on every fetch, which is cheap at one round per request but would need caching if the endpoint
were ever polled.
