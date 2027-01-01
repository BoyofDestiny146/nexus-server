"""Resolve Calendar Display versus Portal information requests.

"When is my next appointment?" is an information question. It must not fire
Calendar Display, so existing Google Calendar grounding can answer.
"Show my calendar on the television." keeps the Calendar Display / Revel action.
Ambiguous requests ask for clarification. Existing Revel commands stay intact.
"""
from __future__ import annotations

from typing import Any

from .command_trigger_actions import ACTION_PORTAL_REQUEST
from .command_trigger_match import (
    is_ambiguous_schedule_question,
    is_calendar_display_request,
    tokenize,
)

CLARIFY_SPEECH = (
    "Do you want me to show the calendar on the display, or tell you the appointment information?"
)

_DISPLAY_TOKENS = {
    "show",
    "display",
    "screen",
    "zone",
    "open",
    "put",
    "television",
    "tv",
}
_DISPLAY_PHRASES = (
    "on the display",
    "on my display",
    "on the screen",
    "on my screen",
    "on the television",
    "on my television",
    "on the tv",
    "on my tv",
    "calendar display",
)
_INFO_TOKENS = {
    "what",
    "whats",
    "when",
    "who",
    "which",
    "tell",
    "next",
    "latest",
}
_INFO_PHRASES = (
    "what is",
    "what's",
    "tell me",
    "my next",
    "next appointment",
    "do i have",
)
_CALENDAR_WORDS = {
    "appointment",
    "appointments",
    "calendar",
    "meeting",
    "meetings",
    "schedule",
    "scheduled",
}
_QUESTION_TOKENS = {
    "do",
    "does",
    "did",
    "is",
    "are",
    "can",
    "could",
    "have",
    "has",
}


def classify_request_intent(utterance: str) -> str:
    text = " ".join(tokenize(utterance))
    tokens = set(text.split())
    display = bool(tokens & _DISPLAY_TOKENS) or any(phrase in text for phrase in _DISPLAY_PHRASES)
    information = bool(tokens & _INFO_TOKENS) or any(phrase in text for phrase in _INFO_PHRASES)
    if display and not information:
        return "display"
    if information and not display:
        return "information"
    if display and information:
        return "ambiguous"
    return "ambiguous"


def appointment_question_skips_calendar_display(utterance: str) -> bool:
    """True when a calendar question should keep spoken retrieval.

    Ambiguous schedule questions still display Calendar when that trigger is
    assigned. Spoken Google Calendar retrieval continues after the display
    command. Explicit display requests do not skip Calendar Display.
    """
    if is_calendar_display_request(utterance):
        return False
    if is_ambiguous_schedule_question(utterance):
        return False
    intent = classify_request_intent(utterance)
    if intent == "display":
        return False
    if intent == "information":
        return True
    text = " ".join(tokenize(utterance))
    tokens = set(text.split())
    calendarish = bool(tokens & _CALENDAR_WORDS)
    questionish = (utterance or "").strip().endswith("?") or bool(tokens & _QUESTION_TOKENS)
    return calendarish and questionish


def _actions(trigger: dict[str, Any]) -> list[dict[str, Any]]:
    raw = trigger.get("actions")
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict)]
    return []


def is_portal_information_request(trigger: dict[str, Any] | None) -> bool:
    if not trigger:
        return False
    return any(str(item.get("type")) == ACTION_PORTAL_REQUEST for item in _actions(trigger))


def is_calendar_display(trigger: dict[str, Any] | None) -> bool:
    if not trigger:
        return False
    if is_portal_information_request(trigger):
        return False
    library_type = str(trigger.get("libraryType") or "")
    command = str(trigger.get("commandName") or "")
    arguments = trigger.get("arguments") if isinstance(trigger.get("arguments"), dict) else {}
    zone = str(arguments.get("zone") or trigger.get("zoneName") or "").strip().casefold()
    phrases = " ".join(str(item) for item in (trigger.get("phrases") or [])).casefold()
    device = library_type in {"", "device_interaction"} or command.startswith(("nexus_", "revel_"))
    calendarish = zone == "calendar" or any(
        word in phrases for word in ("calendar", "appointment", "appointments", "meeting", "meetings")
    )
    return bool(device and (zone == "calendar" or (calendarish and command == "nexus_show_zone")))


def matching_triggers(utterance: str, triggers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from .command_trigger_match import MATCH_AI_INTENT, MATCH_METHODS, phrase_matches, tokenize as _tok

    hits: list[dict[str, Any]] = []
    for trigger in triggers:
        if not trigger.get("enabled", True):
            continue
        method = str(trigger.get("matchingMethod") or "")
        if method == MATCH_AI_INTENT or method not in MATCH_METHODS:
            continue
        best = None
        for phrase in trigger.get("phrases") or []:
            if not isinstance(phrase, str):
                continue
            matched, negated = phrase_matches(utterance, phrase, method)
            if matched and not negated:
                if best is None or len(_tok(phrase)) > len(_tok(best)):
                    best = phrase
        if best is None and is_calendar_display(trigger) and (
            is_calendar_display_request(utterance) or is_ambiguous_schedule_question(utterance)
        ):
            from .command_trigger_match import _contains_negation_before

            if not _contains_negation_before(tokenize(utterance), len(tokenize(utterance))):
                best = "calendar display request" if is_calendar_display_request(utterance) else "calendar schedule question"
        if best:
            hits.append({**trigger, "matchedPhrase": best})
    return hits


def resolve_calendar_information_conflict(
    utterance: str,
    triggers: list[dict[str, Any]],
    current: dict[str, Any],
) -> dict[str, Any]:
    """Adjust a match decision when Calendar Display and information requests collide."""
    hits = matching_triggers(utterance, triggers)
    calendar_hits = [item for item in hits if is_calendar_display(item)]
    info_hits = [item for item in hits if is_portal_information_request(item)]
    intent = classify_request_intent(utterance)

    if calendar_hits and info_hits:
        if intent == "display":
            winner = calendar_hits[0]
            return {**current, "matched": True, "ambiguous": False, "reason": "matched", "trigger": winner}
        if intent == "information":
            winner = info_hits[0]
            return {**current, "matched": True, "ambiguous": False, "reason": "matched", "trigger": winner}
        return {
            **current,
            "matched": False,
            "ambiguous": True,
            "reason": "ambiguous",
            "trigger": None,
            "spokenResponse": CLARIFY_SPEECH,
            "handled": True,
        }

    if info_hits and not calendar_hits and intent == "display":
        return {
            **current,
            "matched": False,
            "ambiguous": True,
            "reason": "ambiguous",
            "trigger": None,
            "spokenResponse": CLARIFY_SPEECH,
            "handled": True,
        }

    # Ambiguous schedule questions display Calendar when that trigger is
    # assigned, and still fall through so Google Calendar grounding can speak.
    if calendar_hits and is_ambiguous_schedule_question(utterance):
        winner = calendar_hits[0]
        return {
            **current,
            "matched": True,
            "ambiguous": False,
            "reason": "calendar_display_and_speak",
            "trigger": winner,
            "continueConversation": True,
        }

    # Other calendar information questions fall through so Google Calendar
    # grounding can answer without a display command.
    if calendar_hits and appointment_question_skips_calendar_display(utterance):
        return {
            **current,
            "matched": False,
            "ambiguous": False,
            "reason": "calendar_information",
            "trigger": None,
            "spokenResponse": None,
            "handled": False,
        }

    if current.get("matched") and is_ambiguous_schedule_question(utterance) and is_calendar_display(current.get("trigger")):
        return {**current, "reason": "calendar_display_and_speak", "continueConversation": True}

    return current
