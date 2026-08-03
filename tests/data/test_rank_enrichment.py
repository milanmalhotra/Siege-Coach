from datetime import datetime, timezone

import siege_coach_backend.data.rank_enrichment as rank_enrichment


def _row(ts, rank_points, rank_name="Gold II", rank_color="#abc"):
    return {"timestamp": ts, "rank_points": rank_points, "rank_name": rank_name,
            "rank_color": rank_color}


def test_resolve_rank_at_match_picks_earliest_entry_at_or_after_played_at():
    history = [
        _row("2026-08-01T00:00:00+00:00", 3000),
        _row("2026-08-03T00:00:00+00:00", 3100),
        _row("2026-08-05T00:00:00+00:00", 3200),
    ]
    played_at = datetime(2026, 8, 2, tzinfo=timezone.utc)
    entry = rank_enrichment.resolve_rank_at_match(history, played_at)
    assert entry["rank_points"] == 3100


def test_resolve_rank_at_match_returns_none_when_every_entry_predates_played_at():
    history = [_row("2026-08-01T00:00:00+00:00", 3000)]
    played_at = datetime(2026, 8, 5, tzinfo=timezone.utc)
    assert rank_enrichment.resolve_rank_at_match(history, played_at) is None


def test_resolve_rank_at_match_handles_exact_timestamp_match():
    history = [_row("2026-08-02T00:00:00+00:00", 3050)]
    played_at = datetime(2026, 8, 2, tzinfo=timezone.utc)
    entry = rank_enrichment.resolve_rank_at_match(history, played_at)
    assert entry["rank_points"] == 3050


def test_resolve_rank_at_match_returns_none_for_empty_history():
    assert rank_enrichment.resolve_rank_at_match([], datetime.now(timezone.utc)) is None


def test_resolve_rank_at_match_skips_entries_missing_rank_points():
    history = [
        {"timestamp": "2026-08-01T00:00:00+00:00", "rank_points": None,
         "rank_name": None, "rank_color": None},
        _row("2026-08-03T00:00:00+00:00", 3100),
    ]
    played_at = datetime(2026, 7, 30, tzinfo=timezone.utc)
    entry = rank_enrichment.resolve_rank_at_match(history, played_at)
    assert entry["rank_points"] == 3100


def test_resolve_rank_at_match_handles_naive_played_at():
    """played_at from Postgres may come back tz-naive (UTC implied) -- must not crash comparing
    against the tz-aware history timestamps."""
    history = [_row("2026-08-03T00:00:00+00:00", 3100)]
    played_at = datetime(2026, 8, 2)  # no tzinfo
    entry = rank_enrichment.resolve_rank_at_match(history, played_at)
    assert entry["rank_points"] == 3100
