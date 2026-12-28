"""Speak validated Portal facts. Never invent missing values or medical conclusions."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from .portal_information_metrics import (
    METRIC_UNITS,
    OUTDATED_AFTER_S,
    metric_label,
)

UNAVAILABLE_SPEECH = "The portal information is unavailable right now."
OUTDATED_PREFIX = "This recorded information may be outdated. "


def _parse_z(value: str | None) -> datetime | None:
    raw = (value or "").strip()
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


def _speak_time(value: str | None) -> str | None:
    parsed = _parse_z(value)
    if parsed is None:
        return None
    hour = parsed.strftime("%I").lstrip("0") or "12"
    return f"{parsed.strftime('%B')} {parsed.day} at {hour}:{parsed.strftime('%M %p')}"


def is_outdated(recorded_at: str | None, *, now: datetime | None = None) -> bool:
    parsed = _parse_z(recorded_at)
    if parsed is None:
        return False
    current = now or datetime.now(timezone.utc)
    return (current - parsed).total_seconds() > OUTDATED_AFTER_S


def _value_text(metric: str | None, facts: dict[str, Any]) -> str | None:
    if metric == "bloodPressure":
        systolic = facts.get("systolic")
        diastolic = facts.get("diastolic")
        if systolic is None or diastolic is None:
            value = facts.get("value")
            if value in (None, ""):
                return None
            return str(value)
        return f"{systolic}/{diastolic}"
    value = facts.get("value")
    if value in (None, ""):
        return None
    return str(value)


def speech_from_validated_response(
    body: dict[str, Any],
    *,
    metric: str | None = None,
    now: datetime | None = None,
) -> tuple[str | None, str | None]:
    """Return (speech, error). Speech uses recorded facts only."""
    facts = body.get("facts") if isinstance(body.get("facts"), dict) else {}
    info_type = str(body.get("informationType") or "")
    if info_type == "caregiver_assignment":
        names = facts.get("caregivers")
        if isinstance(names, list):
            clean = [str(item).strip() for item in names if str(item).strip()]
        else:
            one = str(facts.get("caregiver") or "").strip()
            clean = [one] if one else []
        if not clean:
            return None, "empty_report"
        if len(clean) == 1:
            spoken = f"Your assigned caregiver is {clean[0]}."
        else:
            spoken = "Your assigned caregivers are " + ", ".join(clean[:-1]) + f", and {clean[-1]}."
        recorded = _speak_time(str(facts.get("recordedAt") or "") or None)
        if recorded:
            spoken = spoken[:-1] + f", recorded {recorded}."
        if is_outdated(str(facts.get("recordedAt") or "") or None, now=now):
            spoken = OUTDATED_PREFIX + spoken
        return spoken[:500], None

    chosen = metric or (str(facts.get("metric") or "") or None)
    value = _value_text(chosen, facts)
    if value is None:
        return None, "empty_report"
    unit = str(facts.get("unit") or METRIC_UNITS.get(chosen or "", "")).strip()
    label = metric_label(chosen)
    recorded_raw = str(facts.get("recordedAt") or "") or None
    recorded = _speak_time(recorded_raw)
    spoken = f"Your latest recorded {label} is {value}"
    if unit:
        spoken += f" {unit}"
    if recorded:
        spoken += f", recorded {recorded}"
    spoken += "."
    if is_outdated(recorded_raw, now=now):
        spoken = OUTDATED_PREFIX + spoken
    return spoken[:500], None
