"""Resident-safe speech and recognition guards.

Provider failures, including HTTP 200 bodies that contain an error object,
must never be spoken, stored as an assistant reply, or fed back to the model.
Diagnostics stay in server logs and are sanitized before logging.
"""
from __future__ import annotations

import json
import re
from typing import Any

SAFE_PROVIDER_FAILURE = (
    "I'm sorry, I'm having a little trouble with that right now. We can try again."
)
SAFE_ASR_RETRY = "I didn't catch that. Could you say that again?"
SAFE_CAMERA_UNAVAILABLE = (
    "I couldn't take a photo just now. We can try again in a moment."
)

_PROVIDER_ERROR_RE = re.compile(
    r"("
    r"api_error"
    r"|ollama服务响应异常"
    r"|error code:\s*\d+"
    r"|httpstatuserror"
    r"|cudaMalloc"
    r"|out of memory"
    r"|sha256-[0-9a-f]{16,}"
    r"|traceback \(most recent call last\)"
    r"|'param':\s*none"
    r"|\"param\":\s*null"
    r"|'code':\s*none"
    r"|llama runner process has terminated"
    r"|unable to allocate cuda"
    r"|服务响应异常"
    r"|openai服务响应异常"
    r")",
    re.IGNORECASE,
)
_HEX_BLOB_RE = re.compile(r"\b[0-9a-f]{32,}\b", re.IGNORECASE)
_SECRET_RE = re.compile(
    r"(?i)(authorization|api[_-]?key|password|secret|bearer)\s*[:=]\s*\S+"
)
_CJK_RE = re.compile(r"[\u3400-\u9fff]")
_LATIN_RE = re.compile(r"[A-Za-z]")


def sanitize_diagnostic(text: Any) -> str:
    """Keep a short server-side diagnostic without secrets or raw bodies."""
    raw = str(text or "")
    raw = _SECRET_RE.sub(r"\1=REDACTED", raw)
    raw = _HEX_BLOB_RE.sub("[redacted-id]", raw)
    raw = re.sub(r"\s+", " ", raw).strip()
    return raw[:240]


def looks_like_provider_error(text: Any) -> bool:
    raw = str(text or "")
    if not raw.strip():
        return False
    if _PROVIDER_ERROR_RE.search(raw):
        return True
    if _HEX_BLOB_RE.search(raw):
        return True
    return _looks_like_json_provider_error(raw)


def _looks_like_json_provider_error(raw: str) -> bool:
    """Reject provider-error objects. Ordinary replies may contain those words."""
    lowered = raw.lstrip()
    if not lowered.startswith("{"):
        return False
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError):
        return '"error"' in lowered and '"message"' in lowered and (
            "api_error" in lowered.lower() or '"code"' in lowered or '"type"' in lowered
        )
    if not isinstance(parsed, dict):
        return False
    error = parsed.get("error")
    if error is None:
        return False
    if isinstance(error, dict):
        return True
    return "message" in parsed or "code" in parsed or "type" in parsed


def safe_spoken_reply(text: Any) -> str:
    """Return resident-safe speech. Provider error text becomes a warm retry."""
    raw = "" if text is None else str(text)
    if looks_like_provider_error(raw):
        return SAFE_PROVIDER_FAILURE
    return raw


def assistant_context_text(text: Any) -> str:
    """Text that may be stored or sent back to the model as an assistant reply."""
    return safe_spoken_reply(text)


def _language_code(language: str | None) -> str:
    value = (language or "").strip().lower()
    if value in {"english", "en", "en-us", "en-gb"}:
        return "en"
    if value.startswith("zh") or value in {"chinese", "中文", "cantonese", "yue"}:
        return "zh"
    if value in {"auto", "multilingual"}:
        return "auto"
    return value


def recognition_decision(
    text: str | None,
    *,
    agent_language: str | None,
    asr_language: str | None = None,
    confidence: float | None = None,
) -> dict[str, Any]:
    """Decide whether a transcript may enter the conversation.

    English Agents reject a transcript that is mostly Chinese. Agents whose
    configured language is Chinese or multilingual keep that speech. Sherpa
    Whisper does not currently return a confidence score; a missing score is
    not treated as failure by itself.
    """
    raw = (text or "").strip()
    lang = _language_code(agent_language) or _language_code(asr_language) or "en"
    cjk = len(_CJK_RE.findall(raw))
    latin = len(_LATIN_RE.findall(raw))
    if not raw:
        return {"accept": False, "reason": "empty", "speak": None, "language": lang}
    if confidence is not None and confidence < 0.35:
        return {
            "accept": False,
            "reason": "low_confidence",
            "speak": SAFE_ASR_RETRY,
            "language": lang,
        }
    if lang == "en" and cjk >= 2 and cjk > latin:
        return {
            "accept": False,
            "reason": "language_mismatch",
            "speak": SAFE_ASR_RETRY,
            "language": lang,
        }
    if lang == "zh" and latin >= 8 and cjk == 0:
        # Chinese Agent heard only Latin text. Keep it: names and device words
        # are often Latin, and this guard must not disable multilingual Agents.
        return {"accept": True, "reason": "accepted", "speak": None, "language": lang}
    return {"accept": True, "reason": "accepted", "speak": None, "language": lang}
