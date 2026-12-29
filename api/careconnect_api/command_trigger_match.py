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
    return normalized.split() if normalized else []


def _contains_negation_before(tokens: list[str], start: int) -> bool:
    window = tokens[max(0, start - _NEGATION_WINDOW) : start]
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
    ("heart rate", (("heart", "rate"), ("pulse",))),
    ("blood oxygen", (("blood", "oxygen"), ("oxygen",), ("o2",), ("spo2",))),
    ("blood pressure", (("blood", "pressure"),)),
    ("skin temperature", (("skin", "temperature"),)),
    ("room temperature", (("room", "temperature"),)),
    ("steps", (("steps",), ("step", "count"))),
    ("sleep", (("sleep",),)),
    ("caregivers", (("caregiver",), ("caregivers",))),
    ("briefs humidity", (("briefs", "humidity"), ("briefs",))),
    ("movement", (("movement",),)),
    ("sensor battery", (("sensor", "battery"),)),
)


def _trigger_is_conversational_portal(trigger: dict[str, Any]) -> bool:
    actions = trigger.get("actions") or []
    if not isinstance(actions, list):
        return False
    for action in actions:
        if isinstance(action, dict) and action.get("type") == "portal_information_request":
            if str(action.get("requestMode") or "").strip().lower() == "conversational":
                return True
    return False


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
        for phrase in phrases:
            if not isinstance(phrase, str):
                continue
            matched, phrase_negated = phrase_matches(utterance, phrase, method if method != MATCH_AI_INTENT else MATCH_KEYWORD)
            if not matched:
                continue
            if phrase_negated:
                negated = True
                best_phrase = None
                break
            if best_phrase is None or len(tokenize(phrase)) > len(tokenize(best_phrase)):
                best_phrase = phrase
                best_negated = False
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
        return {
            "matched": False,
            "ambiguous": False,
            "negated": negated,
            "reason": "negated" if negated else "no_match",
            "trigger": None,
        }

    if len(_mentioned_portal_metrics(tokenize(utterance))) > 1:
        conversational_hits = [item for item in hits if _trigger_is_conversational_portal(item)]
        if not conversational_hits:
            return {
                "matched": False,
                "ambiguous": True,
                "negated": False,
                "reason": "ambiguous",
                "trigger": None,
                "candidates": [item.get("name") for item in hits],
            }
        hits = conversational_hits

    hits.sort(
        key=lambda item: (
            _method_rank(str(item.get("matchingMethod"))),
            int(item.get("priority") or 0),
            len(tokenize(str(item.get("matchedPhrase") or ""))),
        ),
        reverse=True,
    )
    winner = hits[0]
    winner_key = (
        _method_rank(str(winner.get("matchingMethod"))),
        int(winner.get("priority") or 0),
    )
    rivals = [
        item
        for item in hits[1:]
        if (
            _method_rank(str(item.get("matchingMethod"))),
            int(item.get("priority") or 0),
        )
        == winner_key
        and (
            item.get("commandName") != winner.get("commandName")
            or item.get("arguments") != winner.get("arguments")
            or item.get("id") != winner.get("id")
        )
    ]
    if rivals:
        return {
            "matched": False,
            "ambiguous": True,
            "negated": False,
            "reason": "ambiguous",
            "trigger": None,
            "candidates": [winner.get("name"), *[item.get("name") for item in rivals]],
        }
    return {
        "matched": True,
        "ambiguous": False,
        "negated": False,
        "reason": "matched",
        "trigger": winner,
    }
