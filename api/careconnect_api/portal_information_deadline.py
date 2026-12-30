"""Shared Portal Information request deadline.

Conversational requests live up to 25 seconds. Structured requests keep the
existing 30-second window and the existing BridgingCare HTTP timeout.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from .portal_information_metrics import (
    CONVERSATIONAL_LOCAL_MARGIN_S,
    CONVERSATIONAL_TTL_S,
    CONVERSATIONAL_WAIT_S,
    REQUEST_TTL_S,
)

__all__ = [
    "CONVERSATIONAL_LOCAL_MARGIN_S",
    "CONVERSATIONAL_TTL_S",
    "CONVERSATIONAL_WAIT_S",
    "REQUEST_TTL_S",
    "conversational_http_timeout_s",
    "local_processing_deadline",
    "parse_deadline",
    "remaining_seconds",
    "timely_acceptance",
]


def parse_deadline(value: Any) -> datetime | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        parsed = datetime.fromisoformat(raw)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except ValueError:
        return None


def remaining_seconds(expires_at: datetime | None, *, now: datetime | None = None) -> float:
    if expires_at is None:
        return 0.0
    current = now or datetime.now(timezone.utc)
    return (expires_at - current).total_seconds()


def conversational_http_timeout_s(
    expires_at: datetime | str | None,
    *,
    now: datetime | None = None,
) -> float:
    """Wait for BridgingCare until the conversational expiresAt, not the old 5s cap."""
    deadline = expires_at if isinstance(expires_at, datetime) else parse_deadline(expires_at)
    remaining = remaining_seconds(deadline, now=now)
    if remaining <= 0:
        return 0.1
    return min(float(CONVERSATIONAL_TTL_S), remaining)


def timely_acceptance(accepted_at: datetime, expires_at: datetime | None) -> bool:
    if expires_at is None:
        return True
    return accepted_at <= expires_at


def local_processing_deadline(expires_at: datetime | None) -> datetime | None:
    if expires_at is None:
        return None
    return expires_at + timedelta(seconds=CONVERSATIONAL_LOCAL_MARGIN_S)
