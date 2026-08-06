from datetime import datetime, timedelta, timezone

import siege_coach_backend.domain.date_phrases as date_phrases

NOW = datetime(2026, 8, 5, 15, 30, tzinfo=timezone.utc)


def test_resolve_date_phrase_returns_none_for_empty_or_unrecognized():
    assert date_phrases.resolve_date_phrase("", NOW) is None
    assert date_phrases.resolve_date_phrase(None, NOW) is None
    assert date_phrases.resolve_date_phrase("sometime in the before times", NOW) is None


def test_resolve_date_phrase_today():
    start, end = date_phrases.resolve_date_phrase("today", NOW)
    assert start == datetime(2026, 8, 5, 0, 0, tzinfo=timezone.utc)
    assert end == datetime(2026, 8, 6, 0, 0, tzinfo=timezone.utc)


def test_resolve_date_phrase_yesterday():
    start, end = date_phrases.resolve_date_phrase("yesterday", NOW)
    assert start == datetime(2026, 8, 4, 0, 0, tzinfo=timezone.utc)
    assert end == datetime(2026, 8, 5, 0, 0, tzinfo=timezone.utc)


def test_resolve_date_phrase_last_night_matches_yesterday():
    assert date_phrases.resolve_date_phrase("last night", NOW) == \
        date_phrases.resolve_date_phrase("yesterday", NOW)


def test_resolve_date_phrase_this_week_is_the_calendar_week_containing_now():
    this_monday = (NOW - timedelta(days=NOW.weekday())).replace(
        hour=0, minute=0, second=0, microsecond=0)
    assert date_phrases.resolve_date_phrase("this week", NOW) == \
        (this_monday, this_monday + timedelta(days=7))


def test_resolve_date_phrase_last_week_is_the_calendar_week_before_this_one():
    this_monday = (NOW - timedelta(days=NOW.weekday())).replace(
        hour=0, minute=0, second=0, microsecond=0)
    expected_start = this_monday - timedelta(days=7)
    assert date_phrases.resolve_date_phrase("last week", NOW) == \
        (expected_start, this_monday)


def test_resolve_date_phrase_last_weekend_is_saturday_sunday_before_this_weekend():
    days_since_saturday = (NOW.weekday() - 5) % 7
    this_saturday = (NOW - timedelta(days=days_since_saturday)).replace(
        hour=0, minute=0, second=0, microsecond=0)
    expected_start = this_saturday - timedelta(days=7)
    assert date_phrases.resolve_date_phrase("last weekend", NOW) == \
        (expected_start, expected_start + timedelta(days=2))


def test_resolve_date_phrase_weekend_is_not_confused_with_week():
    # "weekend" contains "week" as a substring -- pins the matching-order bug this must avoid.
    weekend_range = date_phrases.resolve_date_phrase("this weekend", NOW)
    week_range = date_phrases.resolve_date_phrase("this week", NOW)
    assert weekend_range != week_range
    assert (weekend_range[1] - weekend_range[0]) == timedelta(days=2)
    assert (week_range[1] - week_range[0]) == timedelta(days=7)


def test_resolve_date_phrase_named_weekday_resolves_to_most_recent_past_occurrence():
    # Construct a `now` guaranteed to be a Tuesday via modular arithmetic, regardless of what
    # NOW actually is -- avoids hardcoding a real-world weekday fact.
    tuesday_now = NOW - timedelta(days=(NOW.weekday() - 1) % 7)
    assert tuesday_now.weekday() == 1
    wednesday_now = tuesday_now + timedelta(days=1)

    start, end = date_phrases.resolve_date_phrase("last Tuesday", wednesday_now)
    expected_start = tuesday_now.replace(hour=0, minute=0, second=0, microsecond=0)
    assert start == expected_start
    assert end == expected_start + timedelta(days=1)


def test_resolve_date_phrase_named_weekday_on_that_same_weekday_means_seven_days_ago():
    # Issue #45: asking "last Tuesday" ON a Tuesday must mean 7 days ago, not today.
    tuesday_now = NOW - timedelta(days=(NOW.weekday() - 1) % 7)
    start, end = date_phrases.resolve_date_phrase("last Tuesday", tuesday_now)
    expected_start = (tuesday_now - timedelta(days=7)).replace(
        hour=0, minute=0, second=0, microsecond=0)
    assert start == expected_start
    assert end == expected_start + timedelta(days=1)


def test_resolve_date_phrase_month_day_already_passed_this_year():
    # NOW is August 5th 2026 -- July 17th already happened this year.
    start, end = date_phrases.resolve_date_phrase("July 17th", NOW)
    assert start == datetime(2026, 7, 17, 0, 0, tzinfo=timezone.utc)
    assert end == datetime(2026, 7, 18, 0, 0, tzinfo=timezone.utc)


def test_resolve_date_phrase_month_day_in_the_future_rolls_back_a_year():
    # NOW is August 5th 2026 -- December 25th hasn't happened yet this year.
    start, end = date_phrases.resolve_date_phrase("December 25th", NOW)
    assert start == datetime(2025, 12, 25, 0, 0, tzinfo=timezone.utc)
    assert end == datetime(2025, 12, 26, 0, 0, tzinfo=timezone.utc)


def test_resolve_date_phrase_numeric_month_slash_day():
    start, end = date_phrases.resolve_date_phrase("7/17", NOW)
    assert start == datetime(2026, 7, 17, 0, 0, tzinfo=timezone.utc)


def test_resolve_date_phrase_invalid_calendar_date_returns_none():
    assert date_phrases.resolve_date_phrase("February 30th", NOW) is None
