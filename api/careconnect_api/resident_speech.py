"""Resident-safe text for API conversation paths, including Virtual Agents."""
from __future__ import annotations

import re
from typing import Any

SAFE_PROVIDER_FAILURE = (
    "I'm sorry, I'm having a little trouble with that right now. We can try again."
)

_PROVIDER_ERROR_RE = re.compile(
    r"(api_error|error code:\s*\d+|httpstatuserror|cudamalloc|sha256-[0-9a-f]{16,}|"
    r"traceback \(most recent call last\)|llama runner process has terminated|"
    r"服务响应异常)",
    re.IGNORECASE,
)
_HEX_BLOB_RE = re.compile(r"\b[0-9a-f]{32,}\b", re.IGNORECASE)


def looks_like_provider_error(text: Any) -> bool:
    raw = str(text or "")
    if not raw.strip():
        return False
    if _PROVIDER_ERROR_RE.search(raw):
        return True
    if _HEX_BLOB_RE.search(raw):
        return True
    lowered = raw.lstrip()
    return lowered.startswith("{") and "error" in lowered.lower() and "message" in lowered.lower()


def safe_resident_text(text: Any) -> str:
    raw = "" if text is None else str(text)
    if looks_like_provider_error(raw):
        return SAFE_PROVIDER_FAILURE
    return raw
