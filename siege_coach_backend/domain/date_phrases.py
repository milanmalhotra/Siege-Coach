"""Deterministic, LLM-free resolution of raw date/time phrases (issue #45) into a concrete
[start, end) datetime range for filtering replay_matches.played_at. classify_intent() only ever
extracts the raw phrase text (ADR-0004: the LLM phrases, it never computes) -- this module does
the actual date arithmetic, entirely in pure Python so it's testable without any LLM call or
dependency on the real clock (now is always an injected parameter, never read internally)."""

import re
from datetime import datetime, timedelta
from typing import Optional, Tuple

_WEEKDAYS = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
    "friday": 4, "saturday": 5, "sunday": 6,
}

# Abbreviations are included because the app's own match list labels rows "AUG 4, 2026" --
# a format it then has to accept. Both "sep" and "sept" are in common use.
_MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8,
    "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12,
}

# Longest name first, so "june 4" cannot match the "jun" alternative and then fail on "e 4".
_MONTH_NAMES_LONGEST_FIRST = sorted(_MONTHS, key=len, reverse=True)

_MONTH_DAY_RE = re.compile(
    r"\b(" + "|".join(_MONTH_NAMES_LONGEST_FIRST) + r")\.?\s+(\d{1,2})(?:st|nd|rd|th)?\b"
)
_NUMERIC_DATE_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})\b")

# An explicit trailing year (e.g. "12/25/2024", "January 1st 2025", "July 17th, 2026",
# "Dec 25 '24") immediately after a matched month/day span. Neither date regex above captures a
# year itself, so without this guard a named year would be silently discarded and the phrase
# would resolve to whatever year the year-less rollback logic below happens to pick -- exactly
# the "confident but silently wrong" failure mode this module exists to prevent. Once a filter
# is named it must be honored or the phrase must fail closed (return None); explicit-year
# support itself is out of scope, so this only detects and rejects rather than parsing the year.
_TRAILING_YEAR_RE = re.compile(r"^[\s,/]*'?\d{2,4}\b")


def _day_start(day: datetime) -> datetime:
    return day.replace(hour=0, minute=0, second=0, microsecond=0)


def _day_range(day: datetime) -> Tuple[datetime, datetime]:
    start = _day_start(day)
    return start, start + timedelta(days=1)


def _week_range(reference: datetime, weeks_back: int) -> Tuple[datetime, datetime]:
    """[start, end) for the Monday-Sunday calendar week `weeks_back` weeks before the one
    containing `reference` (0 = the week containing `reference` itself)."""
    monday = _day_start(reference) - timedelta(days=reference.weekday() + weeks_back * 7)
    return monday, monday + timedelta(days=7)


def _weekend_range(reference: datetime, weekends_back: int) -> Tuple[datetime, datetime]:
    """[start, end) for the Saturday-Sunday weekend `weekends_back` weekends before the most
    recent Saturday at-or-before `reference` (0 = that most recent Saturday)."""
    days_since_saturday = (reference.weekday() - 5) % 7
    saturday = _day_start(reference) - timedelta(days=days_since_saturday + weekends_back * 7)
    return saturday, saturday + timedelta(days=2)


def _month_range(reference: datetime, months_back: int) -> Tuple[datetime, datetime]:
    """[start, end) for the calendar month `months_back` months before the one containing
    `reference` (0 = the month containing `reference` itself)."""
    index = reference.year * 12 + (reference.month - 1) - months_back
    start = _day_start(reference).replace(
        year=index // 12, month=index % 12 + 1, day=1)
    end = start.replace(year=(index + 1) // 12, month=(index + 1) % 12 + 1)
    return start, end


def resolve_date_phrase(phrase: Optional[str], now: datetime) -> Optional[Tuple[datetime, datetime]]:
    """Resolves a raw date/time phrase (as extracted verbatim by classify_intent(), e.g.
    "yesterday", "last Tuesday", "July 17th") into a [start, end) datetime range for filtering
    played_at, using `now` as the reference clock -- always injected by the caller, never read
    from the real clock here, so tests (and the eventual caller) fully control it.

    Checked in order of specificity so substring overlaps resolve correctly (e.g. "weekend"
    contains "week", so weekend phrases must be checked first). Returns None for anything not
    recognized -- callers must treat that as a hard error (issues #45/#204's fail-closed
    principle: once a filter is named, silently dropping it is worse than not having it).
    """
    if not phrase:
        return None
    lowered = phrase.strip().lower()

    if "yesterday" in lowered or "last night" in lowered:
        return _day_range(now - timedelta(days=1))
    if "today" in lowered:
        return _day_range(now)
    if "this weekend" in lowered:
        return _weekend_range(now, 0)
    if "last weekend" in lowered:
        return _weekend_range(now, 1)
    if "this week" in lowered:
        return _week_range(now, 0)
    if "last week" in lowered:
        return _week_range(now, 1)
    if "this month" in lowered:
        return _month_range(now, 0)
    if "last month" in lowered or "past month" in lowered:
        return _month_range(now, 1)

    for name, weekday in _WEEKDAYS.items():
        if name in lowered:
            days_back = (now.weekday() - weekday) % 7
            days_back = days_back or 7  # naming today's own weekday means "last week", not today
            return _day_range(now - timedelta(days=days_back))

    for pattern in (_MONTH_DAY_RE, _NUMERIC_DATE_RE):
        match = pattern.search(lowered)
        if not match:
            continue
        if _TRAILING_YEAR_RE.match(lowered[match.end():]):
            return None
        if pattern is _MONTH_DAY_RE:
            month, day = _MONTHS[match.group(1)], int(match.group(2))
        else:
            month, day = int(match.group(1)), int(match.group(2))
        try:
            candidate = _day_start(now).replace(month=month, day=day)
            if candidate > _day_start(now):
                candidate = candidate.replace(year=candidate.year - 1)
        except ValueError:
            return None
        return _day_range(candidate)

    return None
