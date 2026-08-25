"""
Classifies a question as one of three intents: about the static historical dataset (Season 5
ranked dump + encyclopedia), about a specific live player's current stats (r6data API,
including first-person "my"/"I" questions about the asker's own account), or out of scope
entirely (not about Rainbow Six Siege data at all). Reuses ask_model() like every other LLM
call in this codebase -- never a separate Anthropic client.
"""

import json
import logging
import re
from siege_coach_backend.clients.anthropic_client import ask_model

logger = logging.getLogger(__name__)

CLASSIFY_SYSTEM_PROMPT = """You classify a question about Rainbow Six Siege as one of three
intents: "historical" (the aggregate Season 5 ranked dataset or encyclopedia data),
"live_player" (a specific live player's current stats, rank, bans, or history -- including
first-person questions like "my" or "I" that refer to the asker's own account), or
"out_of_scope" (anything not about Rainbow Six Siege data at all).

Respond with ONLY a JSON object, no markdown fences, no explanation:
{"intent": "historical" or "live_player" or "out_of_scope",
 "usernames": [string, ...] or [],
 "platform": "uplay" or "psn" or "xbl" or "steam" or null,
 "stat_type": "account_info" or "stats" or "operator_stats" or "evaluation" or "ban_status" or "season_history" or "playtime" or "match_history" or "weakest_map" or "first_shooter_win_rate" or "positioning_approach" or "accuracy_trend" or "recoil_control" or null,
 "operator": string or null,
 "playlist": "ranked" or "quick-match" or "standard" or "event" or "arcade" or "dual-front" or null,
 "match_count": integer or null,
 "mode": "ranked" or "quick-match" or "standard" or "event" or "arcade" or "dual-front" or null,
 "map": string or null,
 "date_phrase": string or null,
 "match_offset": integer or null,
 "evaluation_polarity": "best" or "weakest" or null,
 "season_named": true or false}

Rules:
- Set intent to "live_player" if the question asks about a specific player's current/live
  stats, rank, level, bans, playtime, or performance history -- whether the player is named
  explicitly (e.g. "GreasyJam") or referred to in first person ("my stats", "am I improving",
  "what's my K/D").
- If the question names two players and asks to compare them (e.g. "who's better, X or Y"),
  set "usernames" to both, in the order mentioned. Two-player comparisons NEVER get
  stat_type "evaluation", even when the phrasing uses "better"/"best"/"weakness" framing --
  Impact Score comparisons between two players aren't supported yet, so these stay on the
  raw-stat comparison path. Pick stat_type based on what's actually being compared instead:
  "operator_stats" if a specific operator is named (e.g. "compare their K/D on Ash"), otherwise
  "stats" for a general "who's better" with no operator named.
- If the question is first-person ("my", "I", "me") and does not also name a specific player,
  set "usernames" to [] -- the caller will ask the user to identify themselves.
- Set intent to "out_of_scope" only if the question's subject isn't Rainbow Six Siege at all
  (e.g. general trivia, other games, unrelated topics). A question about Siege rounds, matches,
  operators, weapons, maps, seasons or ranks is never out_of_scope, even when it is vaguely
  worded or asks for something the data might not cover.
- Otherwise set intent to "historical" (this covers all questions about the aggregate Season 5
  ranked dataset, operator/weapon/map encyclopedia data, or any question that doesn't name or
  refer to a specific live player).
- If platform isn't stated in the question, set it to null (a default will be applied later).
- Set "playlist" only when the question explicitly names a playlist/mode, normalized to these
  exact spellings: "ranked"; "quick-match" (for "quick match", "quick play", or "casual");
  "standard"; "event"; "arcade"; "dual-front". Set it to null when no playlist is named (a
  default will be applied later) or when intent is "historical" or "out_of_scope".
- Set "match_count" only when the question names a specific number of matches (e.g. "last 3
  matches" -> 3). Set it to null when no number is named (the caller returns all ingested
  matches for that player) or when stat_type is not "match_history".
- Set "mode" only when the question explicitly names a mode/playlist for a match_history
  question, using the same normalized spellings as "playlist" above. Set it to null when no mode
  is named (the caller applies no filter) or when stat_type is not "match_history".
- Set "map" only when the question explicitly names a specific map for a match_history question
  (e.g. "my last match on Border" -> "Border", "how'd I do on Chalet last night" -> "Chalet").
  Use the map name exactly as named in the question -- do not normalize casing or spelling.
  Set it to null when no map is named or when stat_type is not "match_history". Once set, the
  caller always filters on it, so never invent a map that wasn't actually named.
- Set "date_phrase" only when the question explicitly names a specific date or time window for
  a match_history question (e.g. "yesterday", "last Tuesday", "last week", "July 17th"). Use the
  phrase exactly as named in the question -- do not compute or normalize it to an actual date; a
  separate deterministic step resolves it. Set it to null when no date/time window is named or
  when stat_type is not "match_history".
- Set "match_offset" only when the question names one specific match by its position relative to
  the most recent match, using ordinal phrasing -- "second-to-last match" -> 1, "the match before
  my last one" -> 1, "third-to-last game" -> 2 (0-indexed from the most recent match, so the most
  recent match itself would be 0, though a plain "my last match" should leave this null and rely
  on the existing singular-match default instead of setting 0 explicitly). Set it to null when no
  ordinal position is named or when stat_type is not "match_history".
- Set "evaluation_polarity" only when stat_type is "evaluation", to whichever end of the
  player's roster the question is asking about. "weakest" covers every way of asking what is
  going badly -- "what am I bad at", "which op is holding me back", "which operator should I
  stop playing", "where am I losing games", "my worst operator". "best" covers the opposite --
  "who's my best operator", "which operator should I main", "what am I good at". Judge the
  question's meaning, not its vocabulary: neither word need appear. Use null when stat_type is
  not "evaluation", or when the question asks for a rating without naming an end ("what's my
  Impact Score", "how good am I with Ash").
- Choose stat_type based on what's being asked:
  - "evaluation" for single-player questions framed around overall operator skill/impact/rating
    -- "what's my Impact Score", "how good am I", "rate my skill", "what's my weakness" (meaning
    which OPERATOR is weakest), "who's my best operator" (by performance/impact, not by
    playtime), "which operator should I main", "give me a recommendation" / "what should I
    improve". This is different from "operator_stats" below: "evaluation" is for impact/rating-
    framed questions, "operator_stats" is for raw stat lookups. Never used for two-player
    comparisons -- see the two-username rule above.
  - "operator_stats" for raw performance lookups on a specific operator (K/D, win %, headshot
    %, "most played operator") -- NOT "best operator" or "biggest weakness" style questions,
    which are "evaluation" instead. Also NOT "clutch rate" or "entry success rate" -- these are
    computed Impact Score components, not raw API fields, so a question phrased around them
    (e.g. "what's my clutch rate on X", "how's my entry success rate") is "evaluation" too,
    scoped to the named operator, even though it names a single stat rather than asking "how
    good am I" outright.
  - "weakest_map" for questions asking specifically which MAP a player performs worst on --
    "which map am I weakest on", "what's my worst map", "which maps should I avoid/ban". Do NOT
    use "evaluation" for these even though they use "weak"/"worst" wording -- "evaluation" is
    about operator-level skill, this is specifically about per-map accuracy.
  - "first_shooter_win_rate" for questions specifically about gunfight/duel/engagement outcomes
    tied to who shoots first -- "why do I lose gunfights", "am I winning my duels", "do I win
    more when I shoot first". Different from "evaluation": this isn't about overall skill or an
    operator breakdown, it's specifically the shoot-first-vs-not win-rate split.
  - "positioning_approach" for questions about holding angles vs. swinging/pushing -- "should I
    hold angles or swing more", "am I too passive/aggressive with my positioning".
  - "accuracy_trend" for questions about whether shot accuracy is improving, declining, or
    stable over time, per attack/defense side -- "is my aim getting better", "am I improving on
    attack", "is my accuracy declining on defense". Different from "evaluation" (overall
    operator impact) and "weakest_map" (per-map, not a trend over time).
  - "recoil_control" for questions about recoil, spray control, bursting versus spraying, or
    crosshair placement -- "how's my recoil control", "am I spraying too much", "is my
    crosshair placement good", "do I control my spray better on attack or defense". Different
    from "accuracy_trend": that is hit rate over time, this is how the aim moves while firing.
  - "stats" for rank, MMR, rank points, wins/losses/kills at the account level
  - "account_info" for level, XP, or general profile questions
  - "ban_status" for whether a player has been banned, reported, or is suspected of cheating
  - "season_history" for questions about improvement, trends, or stats over time/across seasons
  - "match_history" for questions about specific recent games/matches/sessions -- "how did I do
    in my last N matches", "recent games", "how'd I do last night/this week/yesterday" -- as
    opposed to "season_history", which is for season-level or long-run trend questions ("this
    season", "over the seasons", "am I improving"). If the question is ambiguous between the
    two, prefer "season_history" only when it explicitly says "season" or names a season;
    otherwise prefer "match_history" for anything framed around a count of games or a recent
    time window.
  - "playtime" for questions about how much or how long a player has played overall
  - null if intent is "historical" or "out_of_scope"
- Set "operator" to the specific operator named in the question (e.g. "Ash", "Rook"), only when
  stat_type is "evaluation" or "operator_stats" and a specific operator is named. Set it to null
  otherwise -- including roster-wide evaluation questions like "what's my weakness" or "who's my
  best operator", which intentionally don't name one operator.
- Set "season_named" to true only when stat_type is "stats" AND the question explicitly names a
  specific season (a code like "Y8S2", or "last season"/"past season") or explicitly scopes the
  answer to the current one ("this season", "current season", "right now"). Set it to false for
  every other case, including when stat_type is anything other than "stats" (the field is only
  meaningful there) and for a plain "stats" question with no season/time wording at all -- e.g.
  "who's better, X or Y", "what's my rank", "what's my K/D" all get false. A "stats" question
  with season_named=false is answered from an all-time career aggregate instead of the current
  season's snapshot -- getting this wrong toward false on a question that DID name a season is
  the worse mistake (it silently substitutes the wrong data), so when genuinely unsure, prefer
  true."""


# Deterministic playlist keyword -> normalized-spelling map, mirroring the same normalization
# the CLASSIFY_SYSTEM_PROMPT asks the model to perform. Used only as a fallback (see
# _playlist_from_text): the LLM intermittently drops informal phrasings like "casual", which
# would otherwise silently fall through to answer_live()'s ranked default and return the wrong
# playlist's rows. Ordered so multi-word phrases are tried before their bare-word cousins, and
# patterns use word boundaries so e.g. "unranked" doesn't match "ranked".
_PLAYLIST_PATTERNS = [
    (r"\bquick[\s-]?match\b", "quick-match"),
    (r"\bquick[\s-]?play\b", "quick-match"),
    (r"\bcasual\b", "quick-match"),
    (r"\bdual[\s-]?front\b", "dual-front"),
    (r"\branked\b", "ranked"),
    (r"\bstandard\b", "standard"),
    (r"\bevent\b", "event"),
    (r"\barcade\b", "arcade"),
]


def _playlist_from_text(question: str) -> str | None:
    """Return the normalized playlist named in the question text, or None if none is named.
    Deterministic mirror of the prompt's normalization rules; no LLM call."""
    lowered = question.lower()
    for pattern, normalized in _PLAYLIST_PATTERNS:
        if re.search(pattern, lowered):
            return normalized
    return None


# Deterministic season-naming keyword patterns (issue #154), mirroring _PLAYLIST_PATTERNS'
# role: a fallback for when the LLM misses an explicit season reference. Only backfills
# False -> True (see classify_intent) -- a false negative here would silently redirect a
# question that DID name a season to the career-rollup data source instead of its snapshot.
_SEASON_NAMED_PATTERNS = [
    r"\bY\d+S\d+\b",  # a season code, e.g. "Y8S2"
    r"\bthis season\b",
    r"\bcurrent season\b",
    r"\blast season\b",
    r"\bpast season\b",
    r"\bprevious season\b",
]


def _season_named_from_text(question: str) -> bool:
    """True if the question text names or scopes a specific season. Deterministic mirror of
    the prompt's season_named rule; no LLM call."""
    return any(re.search(pattern, question, re.IGNORECASE) for pattern in _SEASON_NAMED_PATTERNS)


def _extract_json(text: str) -> dict:
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    return json.loads(text.strip())


def classify_intent(question: str) -> dict:
    """
    Returns {"intent": "historical"|"live_player"|"out_of_scope", "usernames": [str, ...],
             "platform": str|None, "stat_type": str|None, "operator": str|None,
             "playlist": str|None, "match_count": int|None, "mode": str|None,
             "map": str|None, "date_phrase": str|None, "match_offset": int|None,
             "evaluation_polarity": str|None}.
    Falls back to "historical" if the model's response can't be parsed, so a classification
    glitch degrades to the existing, well-tested SQL path rather than crashing.
    """
    try:
        raw = ask_model(question, system=CLASSIFY_SYSTEM_PROMPT, cache_system=True)
        result = _extract_json(raw)
        if not isinstance(result, dict):
            raise ValueError(f"expected a JSON object, got {type(result).__name__}")
    except Exception as e:
        logger.warning("classify_intent: model call/response failed (%s), "
                        "falling back to historical intent", e)
        return {"intent": "historical", "usernames": [], "platform": None, "stat_type": None,
                "operator": None, "playlist": None, "match_count": None, "mode": None,
                "map": None, "date_phrase": None, "match_offset": None,
                "evaluation_polarity": None, "season_named": False}

    if result.get("intent") not in ("historical", "live_player", "out_of_scope"):
        result["intent"] = "historical"

    usernames = result.get("usernames")
    if not isinstance(usernames, list):
        usernames = []

    # Deterministic fallback: the model occasionally omits an informally-named playlist (notably
    # "casual"), leaving playlist null and letting answer_live() apply its ranked default -- the
    # wrong playlist's rows. When the model gave us nothing but the question is about a live
    # player, recover the playlist from the text. Only backfills a null value (never overrides
    # the model's own extraction) and only for live_player intent (historical/out_of_scope keep
    # playlist null by design, even if the wording happens to contain a playlist keyword).
    playlist = result.get("playlist")
    if playlist is None and result.get("intent") == "live_player":
        playlist = _playlist_from_text(question)

    # Same backfill for "mode" (issue #9), which shares playlist's exact vocabulary. The
    # failure mode is different but no less real: a dropped mode applies NO filter, so
    # "my last 3 ranked games" silently widens to the last 3 matches of any playlist.
    # Scoped to match_history because that is the only stat_type the prompt defines mode for
    # and the only one whose caller reads it.
    mode = result.get("mode")
    if (
        mode is None
        and result.get("intent") == "live_player"
        and result.get("stat_type") == "match_history"
    ):
        mode = _playlist_from_text(question)

    # Issue #154: season_named only backfills False -> True, never the reverse, and only for
    # "stats" -- a false negative silently redirects to the career-rollup data source, a false
    # positive just keeps today's current-season-only behavior (no regression either way).
    season_named = bool(result.get("season_named"))
    if (
        not season_named
        and result.get("intent") == "live_player"
        and result.get("stat_type") == "stats"
    ):
        season_named = _season_named_from_text(question)

    # Impact Score is this app's own metric and its name is unambiguous, but adding a temporal
    # or map qualifier ("...in my last match") displaces the stat_type for match_history, so the
    # player silently gets a match table instead of the feature they named. Naming a scope the
    # evaluation path cannot apply should shape that answer's caveats, not replace the question.
    # Two-player comparisons stay off this path, as the prompt above requires.
    stat_type = result.get("stat_type")
    if (
        result.get("intent") == "live_player"
        and stat_type != "evaluation"
        and len(usernames) < 2
        and "impact score" in question.lower()
    ):
        stat_type = "evaluation"

    # Anything other than the two allowed values is dropped, so answer_evaluation() falls back
    # to its own keyword floor rather than acting on a value it cannot interpret.
    evaluation_polarity = result.get("evaluation_polarity")
    if evaluation_polarity not in ("best", "weakest"):
        evaluation_polarity = None

    return {
        "intent": result.get("intent"),
        "usernames": usernames,
        "platform": result.get("platform"),
        "stat_type": stat_type,
        "operator": result.get("operator"),
        "playlist": playlist,
        "match_count": result.get("match_count"),
        "mode": mode,
        "map": result.get("map"),
        "date_phrase": result.get("date_phrase"),
        "match_offset": result.get("match_offset"),
        "evaluation_polarity": evaluation_polarity,
        "season_named": season_named,
    }
