"""Short-lived Portal conversation context.

Nexus keeps the preceding measurement topic so a follow-up can be resolved
against that conversation. BridgingCare remains authoritative for the next
retrieval. Context is isolated by agent, resident, organization, and session.
"""
from __future__ import annotations

import time
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from .command_trigger_match import (
    is_health_information_request,
    is_period_followup,
    is_symptom_statement,
    is_walking_distance_request,
    tokenize,
)
from .conversation_triggers import authorized_resident_id, resolve_agent_type
from .models import AiAgent
from .portal_authorization import portal_execute_authorized
from .portal_execution_setting import portal_execution_runtime_enabled

CONTEXT_TTL_S = 15 * 60
CLARIFY_FOLLOWUP_SPEECH = "Which measurement should I check?"
CLARIFY_COMPARISON_SPEECH = "What should I compare that with?"

_METRIC_LABELS = {
    "bloodPressure": "blood pressure",
    "heartRate": "heart rate",
    "spo2": "blood oxygen",
    "steps": "steps",
    "distance": "walking distance",
    "sleep": "sleep",
    "activity": "activity",
    "hrv": "HRV",
    "skinTemperatureC": "skin temperature",
}

_STORE: dict[tuple[str, str], dict[str, Any]] = {}
_TRIVIA_STORE: dict[tuple[str, str], float] = {}


def clear_portal_context(agent_id: str | None, session_id: str | None) -> None:
    """Drop measurement context for one session. Trivia context stays."""
    if agent_id and session_id:
        _STORE.pop((agent_id, session_id), None)


def clear_conversation_context(agent_id: str | None = None, session_id: str | None = None) -> None:
    if agent_id and session_id:
        _STORE.pop((agent_id, session_id), None)
        _TRIVIA_STORE.pop((agent_id, session_id), None)
        return
    if agent_id and not session_id:
        # A missing session must not erase this Agent's other sessions.
        return
    _STORE.clear()
    _TRIVIA_STORE.clear()


def remember_trivia_context(agent_id: str | None, session_id: str | None) -> None:
    if agent_id and session_id:
        _TRIVIA_STORE[(agent_id, session_id)] = time.time()


def trivia_context_active(agent_id: str | None, session_id: str | None) -> bool:
    if not agent_id or not session_id:
        return False
    stamped = _TRIVIA_STORE.get((agent_id, session_id))
    if stamped is None:
        return False
    if time.time() - float(stamped) > CONTEXT_TTL_S:
        _TRIVIA_STORE.pop((agent_id, session_id), None)
        return False
    return True


def is_contextual_followup(utterance: str, *, allow_wellness: bool = False) -> bool:
    if is_symptom_statement(utterance):
        return False
    if is_health_information_request(utterance) or is_walking_distance_request(utterance):
        return False
    if is_period_followup(utterance):
        return True
    text = " ".join(tokenize(utterance))
    if text == "how that" or text.startswith("how that "):
        text = "how is that" + text[len("how that") :]
    phrases = (
        "how is that",
        "is that better",
        "what does that mean",
        "what about yesterday",
        "what about last week",
        "and last week",
        "and this week",
        "what about this week",
        "how does that compare",
        "what was my highest",
        "is that okay",
        "is that good",
    )
    # These wellness phrases are follow-ups only when the turn refers to "that"
    # or when the caller already has measurement context.
    contextual_phrases = (
        "how am i doing",
        "should i do more",
        "am i doing okay",
        "am i doing good",
    )
    remaining = f" {text} "
    found = False
    if (allow_wellness or "that" in text.split()) and " how am i doing " in remaining:
        remaining = remaining.replace(" how am i doing ", " ", 1)
        found = True
    search = phrases + contextual_phrases if allow_wellness or "that" in text.split() else phrases
    for phrase in sorted(search, key=len, reverse=True):
        needle = f" {phrase} "
        while needle in remaining:
            remaining = remaining.replace(needle, " ", 1)
            found = True
    if not found:
        return False
    allowed = {
        "please",
        "thanks",
        "then",
        "too",
        "also",
        "and",
        "so",
        "to",
        "for",
        "right",
        "now",
        "last",
        "week",
        "today",
        "yesterday",
        "this",
        "morning",
        "about",
    }
    # "Am I okay?" is a follow-up only when the turn already refers to "that".
    if allow_wellness or "that" in text.split():
        allowed.update({"am", "i", "okay", "good"})
    return all(token in allowed for token in remaining.split())


def measurement_label(metric: str | None) -> str:
    key = str(metric or "").strip()
    if " and " in key:
        return " and ".join(measurement_label(part) for part in key.split(" and "))
    return _METRIC_LABELS.get(key, key or "measurement")


def comparison_needs_clarification(utterance: str) -> bool:
    """True when a comparison was asked and the comparison cannot be resolved reliably."""
    text = " ".join(tokenize(utterance))
    if "better" in text and ("yesterday" in text or "last week" in text):
        return True
    if "compare" in text:
        has_period = (
            " this week " in f" {text} "
            or "last week" in text
            or "yesterday" in text
            or "today" in text
            or "this morning" in text
        )
        return not has_period
    return False


def resolve_followup_question(utterance: str, context: dict[str, Any]) -> str:
    label = measurement_label(str(context.get("measurement") or ""))
    text = " ".join(tokenize(utterance))
    period = None
    if " this week " in f" {text} ":
        period = "this week"
    elif "last week" in text:
        period = "last week"
    elif "yesterday" in text:
        period = "yesterday"
    elif "today" in text or "this morning" in text:
        period = "today"
    if "highest" in text:
        if period:
            return f"What was my highest recorded {label} {period}?"
        return f"What was my highest recorded {label}?"
    if "compare" in text:
        if "this week" in text and "last week" in text:
            return f"How does my {label} this week compare to last week?"
        if period:
            return f"How does my {label} compare to {period}?"
        return f"How does my {label} compare to last week?"
    if "better" in text:
        if period == "last week":
            return f"How does my {label} compare to last week?"
        if period == "yesterday":
            return (
                f"Is my recorded {label} yesterday better than the earlier recorded {label}? "
                "Report only the recorded measurements and when they were taken."
            )
        if period:
            return (
                f"Is my recorded {label} {period} better than the earlier recorded {label}? "
                "Report only the recorded measurements and when they were taken."
            )
        return f"Is my latest recorded {label} better than the earlier recorded {label}?"
    if period == "this week":
        if label == "walking distance":
            return "How far have I walked this week?"
        if "okay" in text or "good" in text or "doing" in text or "more" in text:
            return (
                f"Explain my recorded {label} this week. "
                "Report only the recorded measurement and when it was taken. "
                "Do not say whether the person is okay."
            )
        return f"What is my {label} this week?"
    if period == "last week":
        return f"How does my {label} compare to last week?"
    if period == "yesterday":
        return f"What was my {label} yesterday?"
    if is_period_followup(utterance) or period == "today":
        if label == "walking distance":
            return "How far have I walked so far today?"
        if "okay" in text or "good" in text or "doing" in text or "more" in text:
            return (
                f"Explain my recorded {label} today. "
                "Report only the recorded measurement and when it was taken. "
                "Do not say whether the person is okay."
            )
        return f"What is my {label} so far today?"
    if "okay" in text or "good" in text or "doing" in text or "more" in text:
        if label == "walking distance":
            return (
                "How far have I walked? "
                "Report only the recorded walking distance."
            )
        return (
            f"Explain my latest recorded {label}. "
            "Report only the recorded measurement and when it was taken. "
            "Do not say whether the person is okay."
        )
    return (
        f"Explain my latest recorded {label}. "
        "Report only the recorded measurement and when it was taken."
    )


def _fresh(entry: dict[str, Any] | None) -> dict[str, Any] | None:
    if not entry:
        return None
    if time.time() - float(entry.get("updatedAt") or 0) > CONTEXT_TTL_S:
        return None
    return entry


async def load_conversation_context(
    db: AsyncSession,
    *,
    agent_id: str,
    session_id: str | None,
    agent_type: str | None,
) -> dict[str, Any] | None:
    if not agent_id or not session_id:
        return None
    entry = _fresh(_STORE.get((agent_id, session_id)))
    if entry is None:
        _STORE.pop((agent_id, session_id), None)
        return None
    resolved_type = agent_type or await resolve_agent_type(db, agent_id)
    resident_id = await authorized_resident_id(db, agent_id, resolved_type)
    agent = await db.get(AiAgent, agent_id)
    organization_id = agent.organization_id if agent is not None else None
    if entry.get("residentId") != resident_id or entry.get("organizationId") != organization_id:
        _STORE.pop((agent_id, session_id), None)
        return None
    if not await portal_execution_runtime_enabled(db) or not await portal_execute_authorized(db, agent_id):
        _STORE.pop((agent_id, session_id), None)
        return None
    return entry


def remember_portal_context(
    *,
    agent_id: str,
    session_id: str | None,
    resident_id: str | None,
    organization_id: str | None,
    question: str,
    spoken: str,
    portal_result: dict[str, Any],
) -> None:
    if not agent_id or not session_id or not spoken:
        return
    facts = portal_result.get("facts") if isinstance(portal_result.get("facts"), dict) else {}
    measurements = facts.get("measurements") if isinstance(facts.get("measurements"), list) else []
    rows = [item for item in measurements if isinstance(item, dict)]
    if not rows and isinstance(facts.get("metrics"), list):
        rows = [item for item in facts.get("metrics") if isinstance(item, dict)]
    if not rows and facts.get("metric"):
        rows = [facts]
    metrics = [str(item.get("metric") or "").strip() for item in rows if str(item.get("metric") or "").strip()]
    metric = " and ".join(metrics) if metrics else str(portal_result.get("metric") or facts.get("metric") or "").strip() or None
    if is_walking_distance_request(question):
        # A steps-only Portal answer is not walking distance. Keep the follow-up
        # on distance so a later turn cannot speak steps as distance.
        metric = "distance"
    first = rows[0] if rows else {}
    values: dict[str, Any] = {}
    if first.get("systolic") is not None:
        values["systolic"] = first.get("systolic")
        values["diastolic"] = first.get("diastolic")
    elif first.get("value") is not None:
        values["value"] = first.get("value")
    if len(rows) > 1:
        values["measurements"] = [
            {
                "metric": item.get("metric"),
                "value": item.get("value"),
                "systolic": item.get("systolic"),
                "diastolic": item.get("diastolic"),
                "unit": item.get("unit"),
                "recordedAt": item.get("recordedAt"),
            }
            for item in rows
        ]
    _STORE[(agent_id, session_id)] = {
        "agentId": agent_id,
        "residentId": resident_id,
        "organizationId": organization_id,
        "sessionId": session_id,
        "topic": measurement_label(metric) if metric else "measurement",
        "measurement": metric,
        "values": values,
        "unit": first.get("unit"),
        "recordedAt": first.get("recordedAt"),
        "period": facts.get("interpretedIntent") or "latest",
        "previousQuestion": question,
        "previousSpoken": spoken,
        "pendingClarification": None,
        "updatedAt": time.time(),
    }


def remember_pending_clarification(
    *,
    agent_id: str,
    session_id: str | None,
    resident_id: str | None,
    organization_id: str | None,
    utterance: str,
) -> None:
    if not agent_id or not session_id:
        return
    _STORE[(agent_id, session_id)] = {
        "agentId": agent_id,
        "residentId": resident_id,
        "organizationId": organization_id,
        "sessionId": session_id,
        "topic": None,
        "measurement": None,
        "values": {},
        "unit": None,
        "recordedAt": None,
        "period": None,
        "previousQuestion": utterance,
        "previousSpoken": None,
        "pendingClarification": utterance,
        "updatedAt": time.time(),
    }
