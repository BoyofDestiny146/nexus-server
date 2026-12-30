"""Resident-safe text for API conversation paths, including Virtual Agents."""
from __future__ import annotations

import json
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


def safe_resident_text(text: Any) -> str:
    raw = "" if text is None else str(text)
    if looks_like_provider_error(raw):
        return SAFE_PROVIDER_FAILURE
    return raw
