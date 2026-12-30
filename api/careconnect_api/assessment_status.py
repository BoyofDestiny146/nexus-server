"""Care & Wellness assessment completion status.

Historical rows are not rewritten. A stored parse-error row is interpreted as
failed when it is read. New failures are stored with status failed or
unavailable and no successful risk level.
"""
from __future__ import annotations

import json
from typing import Any

STATUS_COMPLETED = "completed"
STATUS_FAILED = "failed"
STATUS_UNAVAILABLE = "unavailable"
_FAILURE_MARKERS = ("parse_error", "llm_call_failed")


def concerns_list(raw: str | None) -> list[str]:
    try:
        parsed = json.loads(raw or "[]")
    except (TypeError, ValueError):
        return []
    if not isinstance(parsed, list):
        return []
    return [str(item) for item in parsed]


def assessment_failed(row: Any) -> bool:
    status = str(getattr(row, "status", None) or "").strip().lower()
    if status in {STATUS_FAILED, STATUS_UNAVAILABLE}:
        return True
    concerns = concerns_list(getattr(row, "concerns_json", None))
    return any(
        item == marker or item.startswith(marker + ":") or item.startswith("llm_call_failed")
        for item in concerns
        for marker in _FAILURE_MARKERS
    )


def assessment_completed(row: Any) -> bool:
    if row is None or assessment_failed(row):
        return False
    risk = str(getattr(row, "risk_level", None) or "").strip().lower()
    return risk in {"low", "moderate", "elevated", "urgent"}


def public_status(row: Any) -> str:
    if row is None:
        return STATUS_UNAVAILABLE
    status = str(getattr(row, "status", None) or "").strip().lower()
    if status in {STATUS_FAILED, STATUS_UNAVAILABLE, STATUS_COMPLETED}:
        if status == STATUS_COMPLETED and assessment_failed(row):
            return STATUS_FAILED
        return status
    if assessment_failed(row):
        return STATUS_FAILED
    if assessment_completed(row):
        return STATUS_COMPLETED
    return STATUS_UNAVAILABLE
