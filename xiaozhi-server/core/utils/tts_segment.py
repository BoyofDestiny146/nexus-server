"""TTS sentence-segmentation helpers.

Short complete one-shot sentences stay one speech fragment. Long replies and
ordinary streaming conversation keep the existing punctuation split.
"""
from __future__ import annotations

import re

# Short Portal answers such as the oxygen sentence are well under this length.
SHORT_SINGLE_SENTENCE_LIMIT = 160
_SENTENCE_SPLIT_RE = re.compile(r"[.!?。！？]+")


def is_short_single_sentence(text: str | None) -> bool:
    """True when text is one short complete sentence, including internal commas."""
    cleaned = (text or "").strip()
    if not cleaned or len(cleaned) > SHORT_SINGLE_SENTENCE_LIMIT:
        return False
    parts = [part.strip() for part in _SENTENCE_SPLIT_RE.split(cleaned) if part.strip()]
    return len(parts) == 1


def is_short_complete_sentence(text: str | None) -> bool:
    """True when a short single sentence already includes its ending punctuation."""
    cleaned = (text or "").strip()
    if not cleaned or cleaned[-1] not in ".!?。！？":
        return False
    return is_short_single_sentence(cleaned)
