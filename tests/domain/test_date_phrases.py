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


def test_resolve_date_phrase_future_leap_day_rollback_to_non_leap_year_returns_none():
    # Finding 1 (final review): Feb 29 is valid in the reference year (2028, a leap year), but
    # the phrase is in the future relative to `now` so the existing rollback logic drops to
    # 2027 -- not a leap year, so the rolled-back date is invalid. That must degrade to the
    # normal "unparseable phrase" None result, not raise ValueError uncaught. 2028 and 2027 are
    # fixed literal years here deliberately (leap-year-ness is a deterministic calendar fact,
    # not something that drifts with "today").
    now = datetime(2028, 1, 15, tzinfo=timezone.utc)
    assert date_phrases.resolve_date_phrase("February 29th", now) is None


def test_resolve_date_phrase_numeric_date_with_explicit_year_fails_closed():
    # Finding 2 (final review): neither date regex captures a trailing year, so "12/25/2024"
    # would otherwise silently match just "12/25" and resolve to whatever year the year-less
    # rollback logic happens to pick -- silently wrong by a year, with the caller never told a
    # year was even in the question. Must fail closed (None) instead.
    assert date_phrases.resolve_date_phrase("12/25/2024", NOW) is None


def test_resolve_date_phrase_month_name_date_with_explicit_year_fails_closed():
    assert date_phrases.resolve_date_phrase("January 1st 2025", NOW) is None


def test_resolve_date_phrase_month_day_without_year_still_resolves():
    # Confirms the trailing-year guard doesn't false-positive on year-less phrases.
    start, end = date_phrases.resolve_date_phrase("July 17th", NOW)
    assert start == datetime(2026, 7, 17, 0, 0, tzinfo=timezone.utc)
    assert end == datetime(2026, 7, 18, 0, 0, tzinfo=timezone.utc)


def test_resolve_date_phrase_numeric_date_without_year_still_resolves():
    start, end = date_phrases.resolve_date_phrase("7/17", NOW)
    assert start == datetime(2026, 7, 17, 0, 0, tzinfo=timezone.utc)


def test_resolve_date_phrase_month_day_comma_year_still_fails_closed():
    assert date_phrases.resolve_date_phrase("July 17th, 2026", NOW) is None


def test_resolve_date_phrase_month_name_apostrophe_year_still_fails_closed():
    assert date_phrases.resolve_date_phrase("December 25th '24", NOW) is None


# --- abbreviated months and relative months (issue #277) ---

def test_resolve_date_phrase_accepts_the_abbreviation_the_app_itself_displays():
    """The match list labels a row "AUG 4, 2026", so "Aug 4" must resolve."""
    assert date_phrases.resolve_date_phrase("Aug 4", NOW) == \
        date_phrases.resolve_date_phrase("August 4th", NOW)


def test_resolve_date_phrase_accepts_abbreviations_with_a_trailing_period():
    assert date_phrases.resolve_date_phrase("Sept. 3", NOW) == \
        date_phrases.resolve_date_phrase("September 3rd", NOW)


def test_resolve_date_phrase_abbreviation_does_not_shadow_the_full_month_name():
    """"jun" must not consume the start of "june" and leave the rest unmatched."""
    for full, abbrev in (("june 4", "jun 4"), ("july 4", "jul 4"),
                         ("march 4", "mar 4"), ("december 4", "dec 4")):
        assert date_phrases.resolve_date_phrase(full, NOW) == \
            date_phrases.resolve_date_phrase(abbrev, NOW), full


def test_resolve_date_phrase_abbreviations_still_reject_an_explicit_year():
    assert date_phrases.resolve_date_phrase("Aug 4 2025", NOW) is None


def test_resolve_date_phrase_last_month_is_the_previous_calendar_month():
    start, end = date_phrases.resolve_date_phrase("last month", NOW)
    assert start == datetime(2026, 7, 1, 0, 0, tzinfo=timezone.utc)
    assert end == datetime(2026, 8, 1, 0, 0, tzinfo=timezone.utc)


def test_resolve_date_phrase_this_month_is_the_current_calendar_month():
    start, end = date_phrases.resolve_date_phrase("this month", NOW)
    assert start == datetime(2026, 8, 1, 0, 0, tzinfo=timezone.utc)
    assert end == datetime(2026, 9, 1, 0, 0, tzinfo=timezone.utc)


def test_resolve_date_phrase_last_month_crosses_the_year_boundary():
    january = datetime(2026, 1, 17, 9, 0, tzinfo=timezone.utc)
    start, end = date_phrases.resolve_date_phrase("last month", january)
    assert start == datetime(2025, 12, 1, 0, 0, tzinfo=timezone.utc)
    assert end == datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)


def test_resolve_date_phrase_this_month_crosses_the_year_boundary():
    december = datetime(2026, 12, 9, 9, 0, tzinfo=timezone.utc)
    start, end = date_phrases.resolve_date_phrase("this month", december)
    assert start == datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    assert end == datetime(2027, 1, 1, 0, 0, tzinfo=timezone.utc)


def test_resolve_date_phrase_month_relative_beats_a_month_name_in_the_same_phrase():
    """"last month" must not be read as the day-of-month parse for some named month."""
    start, end = date_phrases.resolve_date_phrase("how did i do last month", NOW)
    assert (start, end) == (datetime(2026, 7, 1, 0, 0, tzinfo=timezone.utc),
                            datetime(2026, 8, 1, 0, 0, tzinfo=timezone.utc))
