"""Deterministic command-trigger matching.

Reuses Revel phrase normalization. Does not call an LLM. AI-intent triggers
are candidates only; live execution stays on the existing function-call path.
"""
from __future__ import annotations

from typing import Any

from .revel_match import normalize_phrase

MATCH_EXACT = "exact"
MATCH_KEYWORD = "keyword"
MATCH_AI_INTENT = "ai_intent"
MATCH_METHODS = (MATCH_EXACT, MATCH_KEYWORD, MATCH_AI_INTENT)

_NEGATION = {
    "dont",
    "don't",
    "do not",
    "never",
    "not",
    "no",
    "stop",
    "cancel",
    "wont",
    "won't",
    "wouldnt",
    "wouldn't",
    "cant",
    "can't",
    "cannot",
    "didnt",
    "didn't",
    "without",
}
_NEGATION_WINDOW = 6


def tokenize(text: str | None) -> list[str]:
    normalized = normalize_phrase(text)
    tokens = normalized.split() if normalized else []
    cleaned: list[str] = []
    for token in tokens:
        if token.endswith("'s") and len(token) > 2:
            cleaned.append(token[:-2])
        else:
            cleaned.append(token)
    return cleaned


_REFUSAL = {
    "dont",
    "don't",
    "never",
    "stop",
    "cancel",
    "wont",
    "won't",
    "wouldnt",
    "wouldn't",
    "cant",
    "can't",
    "cannot",
    "didnt",
    "didn't",
}


def _calendar_refused(tokens: list[str]) -> bool:
    joined = " ".join(tokens)
    refuse_phrases = (
        "don't show",
        "don't display",
        "don't open",
        "dont show",
        "dont display",
        "do not show",
        "do not display",
        "never show",
        "stop showing",
        "don't see",
        "dont see",
        "do not see",
    )
    if any(phrase in joined for phrase in refuse_phrases):
        return True
    tell_at = None
    for index, token in enumerate(tokens):
        if token == "tell" and index > 0 and tokens[index - 1] in {"don't", "dont"}:
            tell_at = index
            break
        if token == "tell" and index > 1 and tokens[index - 2 : index] == ["do", "not"]:
            tell_at = index
            break
    if tell_at is not None:
        after = tokens[tell_at + 1 :]
        cut = next((i for i, item in enumerate(after) if item in {"trivia", "trirevia", "weather", "tvio", "show", "display"}), len(after))
        told = set(after[:cut])
        if told & {"calendar", "schedule", "appointment", "appointments"}:
            return True
    for index, token in enumerate(tokens):
        if token not in {"show", "display", "open", "put"}:
            continue
        window = _window_after_other_topic(tokens[max(0, index - _NEGATION_WINDOW) : index])
        window = _permission_filtered(window)
        if "do not" in " ".join(window) or any(item in _REFUSAL or item in {"no", "not", "never"} for item in window):
            return True
        later = _permission_filtered(tokens[index + 1 :])
        refusal_at = None
        for later_index, item in enumerate(later):
            if item in _REFUSAL or item in {"no", "not"} or (
                item == "do" and later_index + 1 < len(later) and later[later_index + 1] == "not"
            ):
                refusal_at = later_index
                break
        if refusal_at is not None:
            after = later[refusal_at:]
            # A later refusal of trivia or weather does not cancel the calendar request.
            if not any(item in {"trivia", "trirevia", "weather", "tvio"} for item in after):
                return True
    for index, token in enumerate(tokens):
        if token not in {"see", "look"}:
            continue
        window = _window_after_other_topic(tokens[max(0, index - _NEGATION_WINDOW) : index])
        window = _permission_filtered(window)
        if "do not" in " ".join(window) or any(item in _REFUSAL or item in {"no", "not", "never"} for item in window):
            return True
        later = _permission_filtered(tokens[index + 1 :])
        refusal_at = None
        for later_index, item in enumerate(later):
            if item in _REFUSAL or item in {"no", "not"} or (
                item == "do" and later_index + 1 < len(later) and later[later_index + 1] == "not"
            ):
                refusal_at = later_index
                break
        if refusal_at is not None:
            after = later[refusal_at:]
            if not any(item in {"trivia", "trirevia", "weather", "tvio"} for item in after):
                return True
    return False


def _utterance_refused(tokens: list[str]) -> bool:
    joined = " ".join(tokens)
    if "do not" in joined:
        return True
    return any(token in _REFUSAL for token in tokens)


def _utterance_negated(tokens: list[str]) -> bool:
    joined = " ".join(tokens)
    if "do not" in joined:
        return True
    return any(token in _NEGATION for token in tokens)


def _window_after_other_topic(window: list[str]) -> list[str]:
    last = None
    for index, item in enumerate(window):
        if item in {"trivia", "trirevia", "weather", "tvio"}:
            last = index
    if last is None:
        return window
    return window[last + 1 :]


def _permission_filtered(tokens: list[str]) -> list[str]:
    """Drop polite hedges that are not refusals of the asked request."""
    filtered: list[str] = []
    index = 0
    while index < len(tokens):
        pair = tokens[index : index + 2]
        if pair in (
            ["no", "problem"],
            ["no", "worries"],
            ["not", "sure"],
            ["dont", "worry"],
            ["don't", "worry"],
        ):
            index += 2
            continue
        filtered.append(tokens[index])
        index += 1
    return filtered


def _contains_negation_before(tokens: list[str], start: int) -> bool:
    window = _permission_filtered(tokens[max(0, start - _NEGATION_WINDOW) : start])
    joined = " ".join(window)
    if "do not" in joined:
        return True
    return any(token in _NEGATION for token in window)


def _find_span(haystack: list[str], needle: list[str]) -> int | None:
    if not needle or len(needle) > len(haystack):
        return None
    last = len(haystack) - len(needle)
    for i in range(last + 1):
        if haystack[i : i + len(needle)] == needle:
            return i
    return None


# Natural spoken variants for the existing Basic Portal Information phrases.
# These aliases apply only when that configured phrase is already on an
# assigned trigger. They do not bind a library or authorize an Agent.
_PORTAL_ALIASES: dict[str, tuple[str, ...]] = {
    "what is my heart rate": (
        "what's my heart rate",
        "what is my heart rate",
        "how's my heart rate",
        "how is my heart rate",
        "what is my pulse",
        "what's my pulse",
        "how is my pulse",
        "how's my pulse",
    ),
    "what was my last blood pressure": (
        "what was my last blood pressure",
        "what's my blood pressure",
        "what is my blood pressure",
        "what's my current blood pressure",
        "what is my current blood pressure",
        "how's my blood pressure",
    ),
    "what is my blood oxygen": (
        "what is my blood oxygen",
        "what's my blood oxygen",
        "what's my oxygen level",
        "what is my oxygen level",
        "how is my oxygen",
        "how's my oxygen",
        "what's my o2",
        "what is my o2",
        "what is my oxygen saturation",
        "what's my oxygen saturation",
        "what is my spo2",
        "what's my spo2",
        "what's my blood oxygen level",
    ),
    "what was my skin temperature": (
        "what was my skin temperature",
        "what's my skin temperature",
        "what is my skin temperature",
    ),
    "what is my heart rate variability": (
        "what is my heart rate variability",
        "what's my heart rate variability",
        "what is my hrv",
        "what's my hrv",
    ),
    "how many steps have i taken": (
        "how many steps have i taken",
        "how many steps did i take",
        "how many steps have i taken today",
        "how many steps did i take today",
        "do you know how many steps i took so far today",
        "what's my step count",
        "what is my step count",
    ),
    "how much sleep was recorded": (
        "how much sleep was recorded",
        "how much did i sleep",
        "how much sleep did i get",
        "what was my sleep",
    ),
    "who are my assigned caregivers": (
        "who are my assigned caregivers",
        "who are my caregivers",
        "who is my caregiver",
    ),
    "what is the briefs sensor humidity": (
        "what is the briefs sensor humidity",
        "what's the briefs sensor humidity",
        "what is my briefs humidity",
    ),
    "what is the room temperature": (
        "what is the room temperature",
        "what's the room temperature",
        "how's the room temperature",
    ),
    "was movement recorded": (
        "was movement recorded",
        "was there movement",
        "did the motion sensor record movement",
    ),
    "what is the sensor battery level": (
        "what is the sensor battery level",
        "what's the sensor battery level",
        "what is the sensor battery",
    ),
}


# Spoken measurement names. A question that names two of these is ambiguous
# even when only one assigned trigger phrase matched.
_PORTAL_METRIC_GROUPS: tuple[tuple[str, tuple[tuple[str, ...], ...]], ...] = (
    ("hrv", (("heart", "rate", "variability"), ("hrv",))),
    ("heart rate", (("heart", "rate"), ("pulse",), ("heart",))),
    ("blood oxygen", (("blood", "oxygen"), ("oxygen",), ("o2",), ("spo2",))),
    ("blood pressure", (("blood", "pressure"),)),
    ("skin temperature", (("skin", "temperature"),)),
    ("room temperature", (("room", "temperature"),)),
    ("steps", (("steps",), ("step", "count"))),
    ("distance", (("walking", "distance"),)),
    ("sleep", (("sleep",),)),
    ("activity", (("activity",),)),
    ("caregivers", (("caregiver",), ("caregivers",))),
    ("briefs humidity", (("briefs", "humidity"), ("briefs",))),
    ("movement", (("movement",),)),
    ("sensor battery", (("sensor", "battery"),)),
)


def _trigger_actions(trigger: dict[str, Any]) -> list[dict[str, Any]]:
    actions = trigger.get("actions") or []
    if isinstance(actions, list):
        return [item for item in actions if isinstance(item, dict)]
    return []


def _trigger_is_conversational_portal(trigger: dict[str, Any]) -> bool:
    for action in _trigger_actions(trigger):
        if action.get("type") == "portal_information_request":
            if str(action.get("requestMode") or "").strip().lower() == "conversational":
                return True
    return False


def _trigger_is_portal_information(trigger: dict[str, Any]) -> bool:
    if any(action.get("type") == "portal_information_request" for action in _trigger_actions(trigger)):
        return True
    return str(trigger.get("commandName") or "") == "portal_information_request"


def _trigger_is_care_report(trigger: dict[str, Any]) -> bool:
    if _trigger_is_portal_information(trigger):
        return False
    library_type = str(trigger.get("libraryType") or "")
    command = str(trigger.get("commandName") or "")
    if library_type == "care_wellness" or command in {"care_wellness", "care_wellness_assessment"}:
        return True
    return any(
        str(action.get("type") or "") in {"care_wellness_assessment", "portal_information", "caregiver_notification"}
        for action in _trigger_actions(trigger)
    )


def _trigger_is_display(trigger: dict[str, Any]) -> bool:
    if _trigger_is_portal_information(trigger) or _trigger_is_care_report(trigger):
        return False
    library_type = str(trigger.get("libraryType") or "")
    command = str(trigger.get("commandName") or "")
    return library_type in {"", "device_interaction"} or command.startswith(("nexus_", "revel_"))


_INFO_TOKENS = {
    "what",
    "whats",
    "what's",
    "when",
    "who",
    "which",
    "how",
    "how's",
    "tell",
    "compare",
    "comparison",
    "latest",
    "last",
    "current",
}
_INFO_PHRASES = (
    "what is",
    "what's",
    "whats",
    "what was",
    "what are",
    "tell me",
    "how has",
    "how's",
    "how is",
    "how have",
    "compare my",
    "who are",
    "who is",
)
_DISPLAY_TOKENS = {"show", "display", "screen", "television", "tv", "open", "put"}
_DISPLAY_PHRASES = (
    "on the display",
    "on my display",
    "on the screen",
    "on the television",
    "on the tv",
)
_SYMPTOM_TOKENS = {
    "hurting",
    "hurt",
    "hurts",
    "pain",
    "painful",
    "ache",
    "aching",
    "bleeding",
    "dizzy",
    "faint",
    "fainting",
    "emergency",
}
_CAREGIVER_TOKENS = {"caregiver", "caregivers"}
_HISTORY_TOKENS = {"week", "weeks", "days", "yesterday", "today", "history", "historical", "changed", "been"}
_COMPARE_TOKENS = {"compare", "comparison", "versus", "vs"}
_PERIOD_PHRASES = (
    "right now",
    "this morning",
    "this afternoon",
    "this evening",
    "last three days",
    "last 3 days",
    "last week",
    "last two weeks",
    "last 2 weeks",
    "past week",
    "past two weeks",
)
CLARIFY_MEASUREMENT_SPEECH = "Which measurement should I check?"


def clarify_measurement_speech(utterance: str) -> str:
    metrics = sorted(_mentioned_portal_metrics(tokenize(utterance)) - {"caregivers"})
    if len(metrics) < 2:
        return CLARIFY_MEASUREMENT_SPEECH
    if len(metrics) == 2:
        named = f"{metrics[0]} or {metrics[1]}"
    else:
        named = ", ".join(metrics[:-1]) + f", or {metrics[-1]}"
    return f"Which measurement should I check: {named}?"


def mentioned_time_period(utterance: str) -> str | None:
    text, _tokens, token_set = _utterance_text(utterance)
    if "last two weeks" in text or "last 2 weeks" in text or "past two weeks" in text:
        return "14d"
    if "last three days" in text or "last 3 days" in text:
        return "3d"
    if "last week" in text or "past week" in text or " this week " in f" {text} ":
        return "7d"
    if "yesterday" in token_set:
        return "yesterday"
    if "today" in token_set or "this morning" in text or "this afternoon" in text or "this evening" in text:
        return "today"
    if "right now" in text or "currently" in token_set or "current" in token_set:
        return "latest"
    return None


def is_historical_measurement_request(utterance: str) -> bool:
    period = mentioned_time_period(utterance)
    if period in {"7d", "14d", "3d", "yesterday"}:
        return True
    _text, _tokens, token_set = _utterance_text(utterance)
    return bool(token_set & {"week", "weeks", "yesterday", "history", "historical", "changed", "been"})


def prefers_history_trigger(utterance: str) -> bool:
    """Prefer week and history triggers. Yesterday and today stay on the latest trigger."""
    period = mentioned_time_period(utterance)
    if period in {"today", "yesterday", "latest"}:
        return False
    if period in {"7d", "14d"}:
        return True
    _text, _tokens, token_set = _utterance_text(utterance)
    return bool(token_set & {"week", "weeks", "history", "historical", "changed", "been", "lately"})


def is_portal_connectivity_question(utterance: str) -> bool:
    text, _tokens, token_set = _utterance_text(utterance)
    if "portal" not in token_set and "bridgingcare" not in token_set:
        return False
    asked = bool(token_set & _INFO_TOKENS) or (utterance or "").strip().endswith("?")
    asked = asked or any(word in token_set for word in {"able", "can", "could", "access", "connect", "connected"})
    connectish = any(
        phrase in text
        for phrase in (
            "connect to the portal",
            "access the portal",
            "reach the portal",
            "portal access",
            "connect to bridgingcare",
            "access bridgingcare",
        )
    )
    connect_verb = bool(token_set & {"able", "connect", "connected", "access", "reach"})
    return bool(asked and (connectish or connect_verb))


def _utterance_text(utterance: str) -> tuple[str, list[str], set[str]]:
    tokens = tokenize(utterance)
    text = " ".join(tokens)
    return text, tokens, set(tokens)


def is_display_request(utterance: str) -> bool:
    text, _tokens, token_set = _utterance_text(utterance)
    return bool(token_set & _DISPLAY_TOKENS) or any(phrase in text for phrase in _DISPLAY_PHRASES)


def is_symptom_statement(utterance: str) -> bool:
    _text, _tokens, token_set = _utterance_text(utterance)
    if token_set & _SYMPTOM_TOKENS:
        return True
    # Chest pressure is a symptom. It must not be rewritten as a blood-pressure request.
    return "chest" in token_set and "pressure" in token_set


def is_walking_distance_request(utterance: str) -> bool:
    """True for a question about recorded walking distance. Statements stay conversational."""
    text, tokens, token_set = _utterance_text(utterance)
    if not tokens or is_display_request(utterance) or is_symptom_statement(utterance):
        return False
    asked = bool(token_set & _INFO_TOKENS) or (utterance or "").strip().endswith("?")
    asked = asked or any(phrase in text for phrase in _INFO_PHRASES)
    asked = asked or "explain" in token_set or "report" in token_set
    if not asked:
        return False
    if "how far" in text:
        return bool(token_set & {"walk", "walked", "walking"})
    return "walking distance" in text


def is_period_followup(utterance: str) -> bool:
    """True when the utterance only supplies a period for an earlier question."""
    text = " ".join(tokenize(utterance))
    return text in {
        "so far today",
        "and today",
        "for today",
        "so far",
    }


def followup_measurement_question(previous: str, followup: str) -> str:
    """Keep the earlier measurement question and add today's period."""
    base = str(previous or "").strip().rstrip(".?")
    period = "today" if "today" in set(tokenize(followup)) or "so far" in " ".join(tokenize(followup)) else ""
    if not period:
        period = " ".join(tokenize(followup))
    if period and period not in base.casefold():
        return f"{base} {period}?"
    return previous.strip()


_NON_CALENDAR_SCHEDULE = {
    "medication",
    "medicine",
    "bus",
    "train",
    "weather",
    "work",
    "shift",
}


def _calendar_topic(token_set: set[str], text: str) -> bool:
    if token_set & {"calendar", "appointment", "appointments"}:
        return True
    if token_set & _NON_CALENDAR_SCHEDULE:
        return False
    return any(
        phrase in text
        for phrase in (
            "my schedule",
            "the schedule",
            "today schedule",
            "todays schedule",
            "my calendar",
            "the calendar",
        )
    )


def _see_request(text: str, phrase: str) -> bool:
    """True when a see-phrase is a display request. 'I see' is a statement."""
    start = 0
    while True:
        at = text.find(phrase, start)
        if at < 0:
            return False
        before = text[:at].rstrip()
        if before != "i" and not before.endswith(" i"):
            return True
        start = at + len(phrase)


def is_calendar_display_request(utterance: str) -> bool:
    """Display calendar or schedule. A verbal appointment question is not a display request."""
    text, _tokens, token_set = _utterance_text(utterance)
    if token_set & {"weather", "trivia", "trirevia"} and not _calendar_topic(token_set, text):
        return False
    asked = bool(token_set & {"when", "what", "whats", "did", "have", "has", "can", "could", "do", "does"})
    asked = asked or (utterance or "").strip().endswith("?")
    see_display = not asked and (
        _see_request(text, "see my calendar")
        or _see_request(text, "see the calendar")
        or _see_request(text, "see my schedule")
        or _see_request(text, "see the schedule")
        or _see_request(text, "see today schedule")
        or _see_request(text, "see todays schedule")
        or _see_request(text, "see today calendar")
        or _see_request(text, "see todays calendar")
        or "want to see" in text
        or "like to see" in text
    )
    display = (
        is_display_request(utterance)
        or "let me see" in text
        or "let me look" in text
        or see_display
    )
    if not display:
        return False
    return _calendar_topic(token_set, text)


def is_ambiguous_schedule_question(utterance: str) -> bool:
    """True for a spoken schedule question that is not an explicit display request."""
    if is_calendar_display_request(utterance) or is_display_request(utterance):
        return False
    text, tokens, token_set = _utterance_text(utterance)
    if token_set & {"weather", "trivia", "trirevia"} and not _calendar_topic(token_set, text):
        return False
    if not _calendar_topic(token_set, text) and not (
        token_set & {"meeting", "meetings"} and not (token_set & _NON_CALENDAR_SCHEDULE)
    ):
        return False
    asked = bool(token_set & {"what", "whats", "when", "any"})
    asked = asked or bool(token_set & {"do", "does"} and token_set & {"i", "we", "you"})
    asked = asked or bool(tokens[:2] in (["have", "i"], ["have", "we"], ["have", "you"], ["do", "we"], ["do", "i"]))
    asked = asked or (utterance or "").strip().endswith("?")
    return asked


_TRIVIA_TOKENS = {"trivia", "trirevia"}
_TRIVIA_CONTEXT_TOKENS = {"tvio"}
_TRIVIA_PLAY_TOKENS = {"play", "game", "show", "start"}


def is_trivia_request(utterance: str, *, trivia_context: bool = False) -> bool:
    """True for a trivia request. ASR aliases stay limited and contextual.

    ``trirevia`` is an observed recognition of trivia. ``Tvio`` matches only
    after a trivia-related turn. Unrestricted fuzzy matching is not used.
    """
    tokens = tokenize(utterance)
    token_set = set(tokens)
    matched_at = None
    for index, token in enumerate(tokens):
        if token in _TRIVIA_TOKENS:
            matched_at = index
            break
        if (
            trivia_context
            and token in _TRIVIA_CONTEXT_TOKENS
            and bool(token_set & _TRIVIA_PLAY_TOKENS)
        ):
            matched_at = index
            break
    if matched_at is None:
        return False
    return not _contains_negation_before(tokens, matched_at)


def _trivia_display_trigger(trigger: dict[str, Any]) -> bool:
    if not _trigger_is_display(trigger):
        return False
    arguments = trigger.get("arguments") if isinstance(trigger.get("arguments"), dict) else {}
    zone = str(arguments.get("zone") or trigger.get("zoneName") or "").strip().casefold()
    name = str(trigger.get("name") or "").casefold()
    phrases = " ".join(str(item) for item in (trigger.get("phrases") or [])).casefold()
    return zone == "trivia" or name == "trivia game" or "trivia" in phrases


def is_health_information_request(utterance: str) -> bool:
    text, tokens, token_set = _utterance_text(utterance)
    if not tokens or is_display_request(utterance):
        return False
    if is_walking_distance_request(utterance):
        return True
    metrics = _mentioned_portal_metrics(tokens) - {"distance"}
    caregiver = bool(token_set & _CAREGIVER_TOKENS)
    extra_health = bool(token_set & {"temperature", "hrv", "steps", "sleep", "activity", "pulse", "pressure"})
    if not metrics and not caregiver and not extra_health:
        return False
    asked = bool(token_set & _INFO_TOKENS) or any(phrase in text for phrase in _INFO_PHRASES)
    asked = asked or (utterance or "").strip().endswith("?")
    asked = asked or bool(mentioned_time_period(utterance))
    asked = asked or any(phrase in text for phrase in _PERIOD_PHRASES)
    asked = asked or "let me see" in text or "let me look" in text
    if is_symptom_statement(utterance) and not asked:
        return False
    return asked


def _conversational_information_type(trigger: dict[str, Any]) -> str:
    for action in _trigger_actions(trigger):
        if action.get("type") == "portal_information_request":
            return str(action.get("informationType") or "")
    return ""


def _conversational_intent_score(utterance: str, trigger: dict[str, Any]) -> int:
    text, tokens, token_set = _utterance_text(utterance)
    metrics = _mentioned_portal_metrics(tokens)
    phrases = " ".join(str(item) for item in (trigger.get("phrases") or [])).casefold()
    phrase_metrics = _mentioned_portal_metrics(tokenize(phrases))
    score = 0
    if metrics and phrase_metrics:
        if metrics & phrase_metrics:
            score += 10
        else:
            score -= 5
    if "temperature" in token_set and "temperature" in phrases:
        score += 10
    compare_asked = bool(token_set & _COMPARE_TOKENS or "compare" in text)
    phrase_list = [str(item).casefold() for item in (trigger.get("phrases") or [])]
    comparison_only = bool(phrase_list) and all("compare" in phrase or "comparison" in phrase for phrase in phrase_list)
    if compare_asked and len(metrics) <= 1:
        score += 8 if comparison_only or "compare" in phrases or "comparison" in phrases else 1
    elif comparison_only:
        score -= 8
    if len(metrics) > 1:
        score += 8 if (" and " in phrases or "together" in phrases or "compare" in phrases) else 1
    elif " and " in phrases or "together" in phrases:
        score -= 4
    week_history = prefers_history_trigger(utterance)
    if week_history:
        score += 6 if any(word in phrases for word in ("week", "weeks", "changed", "history", "lately")) else 1
    if not week_history and len(metrics) <= 1 and not compare_asked:
        score += 4 if not any(word in phrases for word in ("week", "compare", "together")) else 0
    return score


def conversational_natural_phrase(utterance: str, trigger: dict[str, Any]) -> str | None:
    """Match a conversational Portal trigger from a natural information request."""
    if not _trigger_is_conversational_portal(trigger):
        return None
    if is_display_request(utterance) or not is_health_information_request(utterance):
        return None
    _text, tokens, token_set = _utterance_text(utterance)
    info_type = _conversational_information_type(trigger)
    caregiver = bool(token_set & _CAREGIVER_TOKENS)
    if info_type == "caregiver_assignment":
        return "natural caregiver request" if caregiver else None
    if caregiver and not _mentioned_portal_metrics(tokens):
        return None
    if info_type and info_type != "latest_sensor_measurement":
        return None
    extra_health = bool(token_set & {"temperature", "hrv", "steps", "sleep", "activity", "pulse", "pressure", "heart"})
    if (
        not _mentioned_portal_metrics(tokens)
        and "reading" not in token_set
        and "readings" not in token_set
        and not extra_health
    ):
        return None
    metrics = _mentioned_portal_metrics(tokens)
    phrases = " ".join(str(item) for item in (trigger.get("phrases") or [])).casefold()
    phrase_metrics = _mentioned_portal_metrics(tokenize(phrases))
    if metrics and phrase_metrics and not (metrics & phrase_metrics):
        return None
    return "natural information request"


def _calendar_display_trigger(trigger: dict[str, Any]) -> bool:
    if not _trigger_is_display(trigger):
        return False
    arguments = trigger.get("arguments") if isinstance(trigger.get("arguments"), dict) else {}
    zone = str(arguments.get("zone") or trigger.get("zoneName") or "").strip().casefold()
    name = str(trigger.get("name") or "").casefold()
    return zone == "calendar" or name == "calendar display"


def _distance_portal_trigger(trigger: dict[str, Any]) -> bool:
    if not _trigger_is_conversational_portal(trigger):
        return False
    if _conversational_information_type(trigger) != "latest_sensor_measurement":
        return False
    phrases = " ".join(str(item) for item in (trigger.get("phrases") or [])).casefold()
    if "distance" in phrases or "walk" in phrases:
        return True
    # Live library 14 has no distance trigger. Conversational mode sends the
    # full question, and the Portal contract supports the distance metric.
    # Prefer a latest trigger. Do not use a week, comparison, or steps trigger,
    # and do not estimate distance from steps.
    return str(trigger.get("name") or "").casefold() == "latest activity"


def _mentioned_portal_metrics(utter_tokens: list[str]) -> set[str]:
    found: set[str] = set()
    for name, groups in _PORTAL_METRIC_GROUPS:
        if name == "heart rate" and "hrv" in found:
            continue
        if any(_find_span(utter_tokens, list(group)) is not None for group in groups):
            found.add(name)
    return found


def _alias_match(utter_tokens: list[str], phrase: str) -> int | None:
    aliases = _PORTAL_ALIASES.get(" ".join(tokenize(phrase)))
    if not aliases:
        return None
    best = None
    for alias in aliases:
        start = _find_span(utter_tokens, tokenize(alias))
        if start is None:
            continue
        if best is None or start < best:
            best = start
    return best


def phrase_matches(utterance: str, phrase: str, method: str) -> tuple[bool, bool]:
    """Return ``(matched, negated)`` for one phrase."""
    utter_tokens = tokenize(utterance)
    phrase_tokens = tokenize(phrase)
    if not utter_tokens or not phrase_tokens:
        return False, False
    if method == MATCH_EXACT:
        if utter_tokens != phrase_tokens:
            return False, False
        # An exact configured phrase is intentional even if it contains a negation word.
        return True, False
    start = _find_span(utter_tokens, phrase_tokens)
    if start is None:
        start = _alias_match(utter_tokens, phrase)
    if start is None:
        return False, False
    return True, _contains_negation_before(utter_tokens, start)


def _method_rank(method: str) -> int:
    if method == MATCH_EXACT:
        return 3
    if method == MATCH_KEYWORD:
        return 2
    if method == MATCH_AI_INTENT:
        return 1
    return 0


def select_trigger(
    utterance: str,
    triggers: list[dict[str, Any]],
    *,
    allow_ai_intent: bool = False,
    trivia_context: bool = False,
) -> dict[str, Any]:
    """Choose one trigger or report no match / ambiguity.

    ``allow_ai_intent`` is for admin dry-run only. Live voice leaves AI-intent
    triggers to the existing function-call path.
    """
    hits: list[dict[str, Any]] = []
    negated = False
    for trigger in triggers:
        if not trigger.get("enabled", True):
            continue
        method = str(trigger.get("matchingMethod") or trigger.get("matching_method") or "")
        if method == MATCH_AI_INTENT and not allow_ai_intent:
            continue
        if method not in MATCH_METHODS:
            continue
        phrases = trigger.get("phrases") or []
        if not isinstance(phrases, list):
            continue
        best_phrase = None
        best_negated = False
        trigger_negated = False
        for phrase in phrases:
            if not isinstance(phrase, str):
                continue
            # Bio-Watch keyword "far" collides with walking questions, "so far",
            # and ordinary statements. Keep real symptom statements on Care & Wellness.
            if (
                _trigger_is_care_report(trigger)
                and tokenize(phrase) == ["far"]
                and not is_symptom_statement(utterance)
            ):
                continue
            matched, phrase_negated = phrase_matches(utterance, phrase, method if method != MATCH_AI_INTENT else MATCH_KEYWORD)
            if not matched:
                continue
            if phrase_negated:
                negated = True
                trigger_negated = True
                best_phrase = None
                break
            if best_phrase is None or len(tokenize(phrase)) > len(tokenize(best_phrase)):
                best_phrase = phrase
                best_negated = False
        if best_phrase is None:
            natural = conversational_natural_phrase(utterance, trigger)
            if natural:
                tokens = tokenize(utterance)
                start = None
                metric_tokens = {
                    "heart",
                    "pulse",
                    "pressure",
                    "oxygen",
                    "o2",
                    "spo2",
                    "steps",
                    "step",
                    "sleep",
                    "blood",
                    "temperature",
                    "hrv",
                    "activity",
                    "caregiver",
                    "caregivers",
                    "briefs",
                    "movement",
                    "battery",
                    "distance",
                }
                for index, token in enumerate(tokens):
                    if token in metric_tokens:
                        start = index
                        break
                if start is None:
                    for index, token in enumerate(tokens):
                        if token in {"reading", "readings", "measurement", "measurements"}:
                            start = index
                            break
                refused = _utterance_refused(tokens) if start is None else _contains_negation_before(tokens, start)
                if refused and not is_walking_distance_request(utterance):
                    negated = True
                    trigger_negated = True
                    continue
                if refused and is_walking_distance_request(utterance):
                    walk_at = 0
                    for index, token in enumerate(tokens):
                        if token in {"far", "distance", "walk", "walked", "walking"}:
                            walk_at = index
                            break
                    if _contains_negation_before(tokens, walk_at):
                        negated = True
                        trigger_negated = True
                        continue
                best_phrase = natural
        if trigger_negated:
            continue
        if best_phrase is None and is_calendar_display_request(utterance) and _calendar_display_trigger(trigger):
            if _calendar_refused(tokenize(utterance)):
                negated = True
                continue
            best_phrase = "calendar display request"
        if best_phrase is None and is_ambiguous_schedule_question(utterance) and _calendar_display_trigger(trigger):
            if _calendar_refused(tokenize(utterance)):
                negated = True
                continue
            best_phrase = "calendar schedule question"
        if best_phrase is None and is_trivia_request(utterance, trivia_context=trivia_context) and _trivia_display_trigger(trigger):
            best_phrase = "trivia request"
        if best_phrase is None and is_walking_distance_request(utterance) and _distance_portal_trigger(trigger):
            tokens = tokenize(utterance)
            start = 0
            for index, token in enumerate(tokens):
                if token in {"far", "distance", "walk", "walked", "walking"}:
                    start = index
                    break
            if _contains_negation_before(tokens, start):
                negated = True
                continue
            best_phrase = "walking distance request"
        if best_phrase is None:
            continue
        hits.append(
            {
                **trigger,
                "matchedPhrase": best_phrase,
                "matchingMethod": method,
                "negated": best_negated,
            }
        )

    if not hits:
        portal_candidates = [item for item in triggers if _trigger_is_portal_information(item)]
        if (
            portal_candidates
            and not negated
            and is_health_information_request(utterance)
            and not is_symptom_statement(utterance)
            and (
                len(_mentioned_portal_metrics(tokenize(utterance))) > 1
                or bool({"reading", "readings", "measurement", "measurements"} & set(tokenize(utterance)))
            )
        ):
            return {
                "matched": False,
                "ambiguous": True,
                "negated": False,
                "reason": "ambiguous",
                "trigger": None,
                "spokenResponse": clarify_measurement_speech(utterance),
            }
        return {
            "matched": False,
            "ambiguous": False,
            "negated": negated,
            "reason": "negated" if negated else "no_match",
            "trigger": None,
        }

    display_request = is_display_request(utterance)
    information_request = is_health_information_request(utterance)
    symptom = is_symptom_statement(utterance)
    mixed_symptom = symptom and information_request

    if display_request:
        display_hits = [item for item in hits if _trigger_is_display(item)]
        if display_hits:
            hits = display_hits

    if mixed_symptom:
        # Keep Bio-Watch / care-report handling. An information clause must
        # not suppress symptom or escalation handling, and must not also send
        # a Portal request for the same mixed utterance.
        care_hits = [item for item in hits if _trigger_is_care_report(item)]
        hits = care_hits
        if not hits:
            return {
                "matched": False,
                "ambiguous": False,
                "negated": negated,
                "reason": "no_match",
                "trigger": None,
            }
    elif information_request and not display_request:
        hits = [item for item in hits if not _trigger_is_care_report(item)]
        conversational_hits = [item for item in hits if _trigger_is_conversational_portal(item)]
        configured_hits = [
            item
            for item in conversational_hits
            if str(item.get("matchedPhrase") or "") in [str(phrase) for phrase in (item.get("phrases") or [])]
        ]
        if configured_hits:
            conversational_hits = configured_hits
        if conversational_hits:
            if prefers_history_trigger(utterance):
                history_hits = [
                    item
                    for item in conversational_hits
                    if any(
                        word in " ".join(str(phrase) for phrase in (item.get("phrases") or [])).casefold()
                        for word in ("week", "weeks", "changed", "history", "lately")
                    )
                ]
                if history_hits:
                    conversational_hits = history_hits
            mentioned_now = _mentioned_portal_metrics(tokenize(utterance))
            if len(mentioned_now) > 1:
                covering_now = []
                for item in conversational_hits:
                    phrases = " ".join(str(phrase) for phrase in (item.get("phrases") or []))
                    if mentioned_now <= _mentioned_portal_metrics(tokenize(phrases)):
                        covering_now.append(item)
                if covering_now:
                    conversational_hits = covering_now
            conversational_hits.sort(
                key=lambda item: (
                    _conversational_intent_score(utterance, item),
                    int(item.get("priority") or 0),
                    len(tokenize(str(item.get("matchedPhrase") or ""))),
                ),
                reverse=True,
            )
            best = conversational_hits[0]
            hits = [
                item
                for item in conversational_hits
                if _conversational_intent_score(utterance, item) == _conversational_intent_score(utterance, best)
            ]
        else:
            portal_hits = [item for item in hits if _trigger_is_portal_information(item)]
            if portal_hits:
                hits = portal_hits
        if not hits:
            return {
                "matched": False,
                "ambiguous": False,
                "negated": negated,
                "reason": "no_match",
                "trigger": None,
            }

    mentioned = _mentioned_portal_metrics(tokenize(utterance))
    if len(mentioned) > 1:
        conversational_hits = [item for item in hits if _trigger_is_conversational_portal(item)]
        covering = []
        for item in conversational_hits:
            phrases = " ".join(str(phrase) for phrase in (item.get("phrases") or []))
            covered = _mentioned_portal_metrics(tokenize(phrases))
            if mentioned <= covered:
                covering.append(item)
        if covering:
            hits = covering
        elif information_request and not symptom and any(_trigger_is_portal_information(item) for item in triggers):
            return {
                "matched": False,
                "ambiguous": True,
                "negated": False,
                "reason": "ambiguous",
                "trigger": None,
                "candidates": [item.get("name") for item in hits],
                "spokenResponse": clarify_measurement_speech(utterance),
            }
        elif (
            information_request
            and not display_request
            and not conversational_hits
            and not symptom
            and any(_trigger_is_portal_information(item) for item in triggers)
        ):
            return {
                "matched": False,
                "ambiguous": True,
                "negated": False,
                "reason": "ambiguous",
                "trigger": None,
                "candidates": [item.get("name") for item in hits],
                "spokenResponse": clarify_measurement_speech(utterance),
            }

    hits.sort(
        key=lambda item: (
            1 if information_request and _trigger_is_conversational_portal(item) else 0,
            1 if display_request and _trigger_is_display(item) else 0,
            _method_rank(str(item.get("matchingMethod"))),
            int(item.get("priority") or 0),
            _conversational_intent_score(utterance, item) if _trigger_is_conversational_portal(item) else 0,
            len(tokenize(str(item.get("matchedPhrase") or ""))),
        ),
        reverse=True,
    )
    winner = hits[0]
    winner_key = (
        1 if information_request and _trigger_is_conversational_portal(winner) else 0,
        1 if display_request and _trigger_is_display(winner) else 0,
        _method_rank(str(winner.get("matchingMethod"))),
        int(winner.get("priority") or 0),
        _conversational_intent_score(utterance, winner) if _trigger_is_conversational_portal(winner) else 0,
    )
    rivals = [
        item
        for item in hits[1:]
        if (
            1 if information_request and _trigger_is_conversational_portal(item) else 0,
            1 if display_request and _trigger_is_display(item) else 0,
            _method_rank(str(item.get("matchingMethod"))),
            int(item.get("priority") or 0),
            _conversational_intent_score(utterance, item) if _trigger_is_conversational_portal(item) else 0,
        )
        == winner_key
        and (
            item.get("commandName") != winner.get("commandName")
            or item.get("arguments") != winner.get("arguments")
            or item.get("id") != winner.get("id")
        )
    ]
    if rivals:
        result = {
            "matched": False,
            "ambiguous": True,
            "negated": False,
            "reason": "ambiguous",
            "trigger": None,
            "candidates": [winner.get("name"), *[item.get("name") for item in rivals]],
        }
        if information_request and not symptom and not display_request:
            result["spokenResponse"] = clarify_measurement_speech(utterance)
        return result
    return {
        "matched": True,
        "ambiguous": False,
        "negated": False,
        "reason": "matched",
        "trigger": winner,
    }
