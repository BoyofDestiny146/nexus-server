"""Speak validated Portal facts. Never invent missing values or medical conclusions."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .portal_information_metrics import (
    CONVERSATIONAL_SPOKEN_MAX,
    OUTDATED_AFTER_S,
    STRUCTURED_SPOKEN_MAX,
    metric_label,
    metric_unit,
)
from .resident_speech import looks_like_provider_error, safe_resident_text

UNAVAILABLE_SPEECH = "The portal information is unavailable right now."
DISTANCE_UNAVAILABLE_SPEECH = (
    "I could not retrieve a recorded walking distance. "
    "I will not use steps as walking distance."
)
OUTDATED_PREFIX = "This measurement is outdated. "
FORBIDDEN_SPEECH = ("healthy", "normal", "stable", "concerning", "diagnos", "reassur")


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


def _zone(tz_name: str | None) -> ZoneInfo | None:
    name = (tz_name or "").strip()
    if not name:
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return None


def _speak_time(value: str | None, tz_name: str | None = None) -> str | None:
    parsed = _parse_z(value)
    if parsed is None:
        return None
    zone = _zone(tz_name)
    local = parsed.astimezone(zone) if zone is not None else parsed
    hour = local.strftime("%I").lstrip("0") or "12"
    stamp = f"{local.strftime('%B')} {local.day} at {hour}:{local.strftime('%M %p')}"
    if zone is None:
        stamp += " UTC"
    return stamp


def is_outdated(recorded_at: str | None, *, now: datetime | None = None, freshness: str | None = None) -> bool:
    if str(freshness or "").strip() == "outdated":
        return True
    parsed = _parse_z(recorded_at)
    if parsed is None:
        return False
    current = now or datetime.now(timezone.utc)
    return (current - parsed).total_seconds() > OUTDATED_AFTER_S


def _bool_text(value: Any) -> str | None:
    if isinstance(value, bool):
        return "true" if value else "false"
    if value in (0, 1, "0", "1"):
        return str(int(value))
    return None


_SPOKEN_UNITS = {
    "bpm": "beats per minute",
    "%": "percent",
    "mmHg": "millimeters of mercury",
    "°C": "degrees Celsius",
    "°F": "degrees Fahrenheit",
    "ms": "milliseconds",
    "kcal": "kilocalories",
}


def _spoken_unit(unit: str) -> str:
    raw = (unit or "").strip()
    if raw in {"recorded", "state"}:
        return ""
    return _SPOKEN_UNITS.get(raw, raw)


def _value_text(metric: str | None, facts: dict[str, Any]) -> str | None:
    if metric == "bloodPressure":
        systolic = facts.get("systolic")
        diastolic = facts.get("diastolic")
        if systolic is None or diastolic is None:
            return None
        return f"{systolic} over {diastolic}"
    value = facts.get("value")
    if value in (None, ""):
        return None
    flag = _bool_text(value)
    if flag is not None and (
        metric in {"charging", "fallDetected"} or str(metric or "").startswith("alarm_")
    ):
        return flag
    return str(value)


def _safe(spoken: str, *, limit: int = STRUCTURED_SPOKEN_MAX) -> str | None:
    clipped = spoken[:limit]
    lower = clipped.casefold()
    if any(word in lower for word in FORBIDDEN_SPEECH):
        return None
    return clipped


def _speak_one(
    facts: dict[str, Any],
    *,
    metric: str | None,
    now: datetime | None,
    tz_name: str | None,
) -> str | None:
    chosen = metric or (str(facts.get("metric") or "") or None)
    value = _value_text(chosen, facts)
    if value is None:
        return None
    unit = _spoken_unit(metric_unit(chosen, str(facts.get("unit") or "") or None))
    label = metric_label(chosen)
    recorded_raw = str(facts.get("recordedAt") or "") or None
    recorded = _speak_time(recorded_raw, tz_name)
    spoken = f"Your latest recorded {label} is {value}"
    if unit:
        spoken += f" {unit}"
    if recorded:
        spoken += f", recorded {recorded}"
    spoken += "."
    if chosen in {"skinTemperatureC", "briefTemperature", "sensorTemperature"}:
        spoken = spoken[:-1] + ". This is not a body temperature."
    if chosen == "fallDetected" or str(chosen or "").startswith("alarm_"):
        spoken = spoken[:-1] + ". This is a recorded flag, not a verified current emergency."
    if is_outdated(recorded_raw, now=now, freshness=str(facts.get("freshness") or "") or None):
        spoken = OUTDATED_PREFIX + spoken
    return spoken


def _caregiver_names(facts: dict[str, Any]) -> list[str]:
    names: list[str] = []
    raw = facts.get("caregivers")
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                name = str(item.get("displayName") or "").strip()
            else:
                name = str(item).strip()
            if name and name not in names:
                names.append(name)
    one = str(facts.get("caregiver") or "").strip()
    if one and one not in names:
        names.append(one)
    return names


def speech_from_validated_response(
    body: dict[str, Any],
    *,
    metric: str | None = None,
    now: datetime | None = None,
    tz_name: str | None = None,
) -> tuple[str | None, str | None]:
    """Return (speech, error). Speech uses recorded facts only."""
    facts = body.get("facts") if isinstance(body.get("facts"), dict) else {}
    info_type = str(body.get("informationType") or "")
    if info_type == "caregiver_assignment":
        names = _caregiver_names(facts)
        if not names:
            return None, "empty_report"
        spoken = "Assigned caregivers: " + ", ".join(names) + "."
        recorded = _speak_time(str(facts.get("recordedAt") or "") or None, tz_name)
        if recorded:
            spoken = spoken[:-1] + f", recorded {recorded}."
        if is_outdated(str(facts.get("recordedAt") or "") or None, now=now):
            spoken = OUTDATED_PREFIX + spoken
        safe = _safe(spoken)
        return (safe, None) if safe else (None, "unsafe_speech")

    measurements = facts.get("measurements")
    if isinstance(measurements, list) and not metric:
        parts: list[str] = []
        for item in measurements:
            if not isinstance(item, dict):
                continue
            piece = _speak_one(item, metric=str(item.get("metric") or "") or None, now=now, tz_name=tz_name)
            if piece:
                parts.append(piece)
        if not parts:
            return None, "empty_report"
        safe = _safe(" ".join(parts))
        return (safe, None) if safe else (None, "unsafe_speech")

    spoken = _speak_one(facts, metric=metric, now=now, tz_name=tz_name)
    if not spoken:
        return None, "empty_report"
    safe = _safe(spoken)
    return (safe, None) if safe else (None, "unsafe_speech")


def _fact_metrics(body: dict[str, Any]) -> set[str]:
    facts = body.get("facts") if isinstance(body.get("facts"), dict) else {}
    found: set[str] = set()
    for key in ("measurements", "metrics"):
        rows = facts.get(key)
        if not isinstance(rows, list):
            continue
        for item in rows:
            if isinstance(item, dict) and str(item.get("metric") or "").strip():
                found.add(str(item.get("metric")).strip())
    metric = str(facts.get("metric") or "").strip()
    if metric:
        found.add(metric)
    return found


def walking_distance_speech(question: str, body: dict[str, Any], spoken: str | None) -> str | None:
    """Keep a walking-distance answer on recorded distance. Never convert steps."""
    from .command_trigger_match import is_walking_distance_request

    if not is_walking_distance_request(question):
        return spoken
    metrics = _fact_metrics(body)
    spoken_text = str(spoken or "")
    if "distance" in metrics and "step" not in spoken_text.casefold():
        return spoken
    if "distance" in metrics and "distance" in spoken_text.casefold():
        return spoken
    return DISTANCE_UNAVAILABLE_SPEECH


def conversational_speech_from_validated_response(body: dict[str, Any]) -> tuple[str | None, str | None]:
    """Speak validated BridgingCare conversational spoken text. Facts stay supporting context."""
    spoken = str(body.get("spoken") or "").strip()
    if not spoken:
        return None, "empty_report"
    if len(spoken) > CONVERSATIONAL_SPOKEN_MAX:
        return None, "spoken_too_long"
    if looks_like_provider_error(spoken):
        return safe_resident_text(spoken), None
    safe = _safe(spoken, limit=CONVERSATIONAL_SPOKEN_MAX)
    return (safe, None) if safe else (None, "unsafe_speech")
