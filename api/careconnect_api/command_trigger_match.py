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
