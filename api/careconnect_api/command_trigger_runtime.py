"""Run ordered trigger actions once and record each result.

Caregiver notification is simulated. This module never POSTs to BridgingCare
and never marks a notification delivered unless delivery is confirmed.
"""
from __future__ import annotations

import json
import logging
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from .command_trigger_actions import (
    ACTION_ASSESSMENT,
    ACTION_DEVICE,
    ACTION_NOTIFY,
    ACTION_PORTAL,
    ACTION_PORTAL_REQUEST,
    ACTION_SPOKEN,
    SEVERITY_RANK,
    load_actions,
)
from .models import (
    AiAgent,
    CcCareNotification,
    CcTriggerEvent,
    CcTriggerEventAction,
    ClientKnowledgeBase,
)
from .settings import settings

log = logging.getLogger("command_trigger_runtime")


def _severity_meets(actual: str | None, minimum: str | None) -> bool:
    if not minimum:
        return True
    return SEVERITY_RANK.get(str(actual or "").lower(), 0) >= SEVERITY_RANK.get(str(minimum).lower(), 99)


async def _existing_event(db: AsyncSession, key: str) -> CcTriggerEvent | None:
    return (
        await db.execute(select(CcTriggerEvent).where(CcTriggerEvent.idempotency_key == key))
    ).scalar_one_or_none()


async def _record_action(
    db: AsyncSession,
    event_id: int,
    action: dict[str, Any],
    status: str,
    result: dict[str, Any],
) -> None:
    db.add(
        CcTriggerEventAction(
            event_id=event_id,
            action_type=str(action.get("type")),
            sort_order=int(action.get("order") or 0),
            status=status,
            result_json=json.dumps(result, separators=(",", ":")),
        )
    )


async def _run_assessment(db: AsyncSession, agent_id: str, message_id: int | None) -> dict[str, Any]:
    from .assessment_engine.schedule import TRIGGER_ESCALATION
    from .triage.runner import run_for_agent

    row = await run_for_agent(
        db,
        agent_id,
        trigger_type=TRIGGER_ESCALATION,
        trigger_message_id=message_id,
    )
    if row is None:
        return {"status": "failed", "reason": "assessment_unavailable"}
    from .assessment_status import assessment_completed, public_status

    if not assessment_completed(row):
        return {
            "status": public_status(row),
            "assessmentId": row.id,
            "riskLevel": None,
            "reason": "assessment_failed",
        }
    return {
        "status": "completed",
        "assessmentId": row.id,
        "riskLevel": row.risk_level,
        "reason": "assessment_completed",
    }


async def _assigned_knowledge_ids(db: AsyncSession, agent_id: str) -> list[int]:
    rows = (
        await db.execute(
            select(ClientKnowledgeBase.knowledge_base_id).where(
                ClientKnowledgeBase.agent_id == agent_id,
                ClientKnowledgeBase.enabled == 1,
            )
        )
    ).scalars().all()
    return [int(item) for item in rows]


async def _portal_information(
    db: AsyncSession,
    *,
    agent_id: str,
    action: dict[str, Any],
    utterance: str,
) -> dict[str, Any]:
    assigned = await _assigned_knowledge_ids(db, agent_id)
    requested = [int(item) for item in (action.get("knowledgeBaseIds") or [])]
    if requested:
        scope = [item for item in requested if item in assigned]
        if len(scope) != len(requested):
            return {"status": "denied", "reason": "knowledge_not_assigned", "results": []}
    else:
        scope = assigned
    if not scope:
        return {"status": "unavailable", "reason": "no_assigned_knowledge", "results": []}
    query = str(action.get("question") or utterance or "").strip()
    try:
        from .knowledge_retrieval import semantic_search

        searched = await semantic_search(db, knowledge_base_ids=scope, query=query, limit=5)
    except Exception:
        log.info("portal information unavailable agent=%s", agent_id)
        return {"status": "unavailable", "reason": "portal_unavailable", "results": []}
    hits = []
    for row in list(searched.get("results") or [])[:5]:
        hits.append(
            {
                "knowledgeBaseId": row.get("knowledgeBaseId") or row.get("knowledge_base_id"),
                "title": row.get("title") or row.get("sourceName"),
            }
        )
    return {"status": "completed", "reason": "retrieved", "knowledgeBaseIds": scope, "results": hits}


def notification_endpoint_available() -> bool:
    """True when a BridgingCare ingest URL is configured. The URL is not returned."""
    return bool((getattr(settings, "bridgingcare_ingest_url", "") or "").strip())


async def _notify(
    db: AsyncSession,
    *,
    event_id: int,
    agent: AiAgent,
    action: dict[str, Any],
    assessment: dict[str, Any] | None,
) -> dict[str, Any]:
    if assessment is not None and str(assessment.get("status") or "") != "completed":
        return {
            "status": "skipped",
            "reason": "assessment_failed",
            "deliveryConfirmed": False,
            "severity": None,
        }
    risk = (assessment or {}).get("riskLevel")
    if assessment is not None and not risk:
        return {
            "status": "skipped",
            "reason": "assessment_failed",
            "deliveryConfirmed": False,
            "severity": None,
        }
    severity = str(risk or action.get("severity") or "elevated")
    message = str(action.get("message") or "")[:240]
    # Delivery stays simulated or unavailable. This function never POSTs.
    if not notification_endpoint_available():
        status = "unavailable"
        reason = "portal_unavailable"
    else:
        status = "simulated"
        reason = "simulated_delivery"
    row = CcCareNotification(
        event_id=event_id,
        agent_id=agent.id,
        organization_id=agent.organization_id,
        severity=severity,
        message=message,
        status=status,
        delivery_confirmed=0,
    )
    db.add(row)
    await db.flush()
    return {
        "status": status,
        "reason": reason,
        "notificationId": row.id,
        "deliveryConfirmed": False,
        "severity": severity,
    }


async def _duplicate_result(db: AsyncSession, prior: CcTriggerEvent) -> dict[str, Any]:
    rows = (
        await db.execute(
            select(CcTriggerEventAction)
            .where(CcTriggerEventAction.event_id == prior.id)
            .order_by(CcTriggerEventAction.sort_order.asc())
        )
    ).scalars().all()
    return {
        "duplicate": True,
        "eventId": prior.id,
        "actions": [
            {
                "type": row.action_type,
                "order": row.sort_order,
                "status": row.status,
                "result": json.loads(row.result_json or "{}"),
            }
            for row in rows
        ],
    }


def _condition_allows(action: dict[str, Any], assessment: dict[str, Any] | None) -> tuple[bool, str]:
    condition = str(action.get("condition") or "always")
    if condition == "always":
        return True, "ok"
    if assessment is None or assessment.get("status") != "completed":
        return False, "assessment_incomplete"
    if condition == "after_assessment":
        return True, "ok"
    if condition == "min_severity":
        if _severity_meets(assessment.get("riskLevel"), action.get("minSeverity")):
            return True, "ok"
        return False, "below_severity"
    return False, "condition_unknown"


async def run_trigger_actions(
    db: AsyncSession,
    *,
    trigger: dict[str, Any],
    agent_id: str,
    utterance: str,
    source: str,
    dry_run: bool,
    execute_device,
    mac: str | None,
    message_id: int | None = None,
    session_id: str | None = None,
    agent_type: str | None = None,
    session_connected: bool = True,
    speaking_mac: str | None = None,
) -> dict[str, Any]:
    actions = load_actions(trigger.get("actionsJson"), trigger)
    if trigger.get("actions"):
        actions = list(trigger["actions"])
    key = None
    if message_id is not None:
        key = f"{agent_id}:{int(message_id)}:{trigger.get('id')}"
        prior = await _existing_event(db, key)
        if prior is not None:
            return await _duplicate_result(db, prior)

    agent = await db.get(AiAgent, agent_id)
    if agent is None:
        raise ValueError("agent not found")
    event = CcTriggerEvent(
        idempotency_key=key or f"{agent_id}:adhoc:{uuid.uuid4().hex}"[:160],
        agent_id=agent_id,
        message_id=message_id,
        trigger_id=str(trigger.get("id") or ""),
        trigger_name=str(trigger.get("name") or "")[:128],
        matched_phrase=str(trigger.get("matchedPhrase") or "")[:200],
        source=source,
    )
    db.add(event)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        if key:
            prior = await _existing_event(db, key)
            if prior is not None:
                return await _duplicate_result(db, prior)
        raise

    assessment: dict[str, Any] | None = None
    results: list[dict[str, Any]] = []
    spoken = None
    device_result = None
    portal_report = None
    portal_request_only = any(str(item.get("type")) == ACTION_PORTAL_REQUEST for item in actions) and not any(
        str(item.get("type")) in {ACTION_ASSESSMENT, ACTION_PORTAL} for item in actions
    )
    care_match = str(trigger.get("libraryType") or trigger.get("commandName") or "") in {
        "care_wellness",
        "care_wellness_assessment",
    } or any(str(item.get("type")) in {ACTION_ASSESSMENT, ACTION_PORTAL} for item in actions)
    if care_match and not portal_request_only:
        from .bridgingcare_events import request_trigger_report

        portal_report = await request_trigger_report(
            db,
            agent_id=agent_id,
            event_id=event.id,
            trigger_name=str(trigger.get("name") or ""),
            matched_phrase=str(trigger.get("matchedPhrase") or ""),
            utterance=utterance,
            library_type=str(trigger.get("libraryType") or "care_wellness"),
            dry_run=dry_run,
        )
        if portal_report.get("message"):
            spoken = portal_report["message"]
        display_text = portal_report.get("displayText")
        if display_text and mac and not dry_run:
            device_result = await execute_device(
                {"commandName": "nexus_show_message", "arguments": {"v": 1, "text": display_text}},
                mac=mac,
                dry_run=False,
            )
            portal_report["display"] = {
                "attempted": True,
                "apiAccepted": bool(device_result.get("apiAccepted")),
                "reason": device_result.get("reason"),
            }
        await _record_action(
            db,
            event.id,
            {"type": "portal_report", "order": 5},
            str(portal_report.get("status") or "held"),
            portal_report,
        )
        results.append(
            {
                "type": "portal_report",
                "order": 5,
                "status": portal_report.get("status"),
                "result": portal_report,
            }
        )
    for action in sorted(actions, key=lambda item: int(item.get("order") or 0)):
        action_type = str(action.get("type"))
        allowed, reason = _condition_allows(action, assessment)
        if action_type == ACTION_NOTIFY and str(action.get("condition") or "") in {"after_assessment", "min_severity"}:
            allowed, reason = _condition_allows(action, assessment)
        if not allowed:
            result = {"status": "skipped", "reason": reason, "deliveryConfirmed": False}
            await _record_action(db, event.id, action, "skipped", result)
            results.append({"type": action_type, "order": action.get("order"), "status": "skipped", "result": result})
            continue
        if action_type == ACTION_SPOKEN:
            if not (portal_report and portal_report.get("message")):
                spoken = action.get("text")
            result = {"status": "completed", "text": spoken}
        elif action_type == ACTION_DEVICE:
            device_result = await execute_device(action, mac=mac, dry_run=dry_run)
            result = {"status": "completed" if device_result.get("apiAccepted") or dry_run else "failed", **device_result}
        elif action_type == ACTION_ASSESSMENT:
            if dry_run:
                assessment = {"status": "completed", "riskLevel": "elevated", "reason": "dry_run_assessment"}
            else:
                assessment = await _run_assessment(db, agent_id, message_id)
            result = assessment
        elif action_type == ACTION_NOTIFY:
            result = await _notify(db, event_id=event.id, agent=agent, action=action, assessment=assessment)
        elif action_type == ACTION_PORTAL:
            result = await _portal_information(db, agent_id=agent_id, action=action, utterance=utterance)
        elif action_type == ACTION_PORTAL_REQUEST:
            from .command_trigger_match import is_walking_distance_request, mentioned_time_period
            from .portal_information_request import execute_portal_information_request

            metric = action.get("metric")
            period = action.get("period")
            if (
                str(action.get("requestMode") or "").strip().lower() == "conversational"
                and is_walking_distance_request(utterance)
            ):
                # distance is a supported BridgingCare J-Style metric. Do not
                # substitute steps, and do not invent a conversion.
                metric = metric or "distance"
                mentioned = mentioned_time_period(utterance)
                if not period and mentioned in {"latest", "today", "yesterday", "24h", "7d", "14d", "30d"}:
                    period = mentioned
            result = await execute_portal_information_request(
                db,
                agent_id=agent_id,
                information_type=str(action.get("informationType") or ""),
                session_id=session_id,
                agent_type=agent_type,
                session_connected=session_connected,
                dry_run=dry_run,
                metric=metric,
                sensor_type=action.get("sensorType"),
                registered_device_id=action.get("registeredDeviceId") or action.get("deviceId"),
                device_mac=speaking_mac,
                request_mode=action.get("requestMode"),
                question=utterance,
                include_latest=action.get("includeLatest") if "includeLatest" in action else None,
                period=period,
                period_from=action.get("periodFrom"),
                period_to=action.get("periodTo"),
            )
            if result.get("message") and not (portal_report and portal_report.get("message")):
                spoken = result["message"]
        else:
            result = {"status": "skipped", "reason": "unsupported_action"}
        status = str(result.get("status") or "completed")
        await _record_action(db, event.id, action, status, result)
        results.append({"type": action_type, "order": action.get("order"), "status": status, "result": result})

    await db.commit()
    return {
        "duplicate": False,
        "eventId": event.id,
        "spokenResponse": spoken,
        "device": device_result,
        "assessment": assessment,
        "portalReport": portal_report,
        "actions": results,
    }
