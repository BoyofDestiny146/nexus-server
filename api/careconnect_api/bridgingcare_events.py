"""Nexus JSON events for BridgingCare escalation and trigger reports.

Scheduled assessment delivery stays on BRIDGINGCARE_EXECUTE_ENABLED.
These two paths use BRIDGINGCARE_EVENT_EXECUTE_ENABLED and never place
calls or SMS. The payload always asks BridgingCare to record only.
"""
from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse, urlunparse

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .bridgingcare_mapping import resolve_verified_mapping
from .models import CcBridgingcareEvent, CcVirtualAgentBinding
from .settings import settings

log = logging.getLogger("bridgingcare_events")

KIND_ESCALATION = "escalation_phrase"
KIND_TRIGGER = "command_trigger"
STATUS_HELD = "held"
STATUS_SENT = "sent"
STATUS_FAILED = "failed"
STATUS_UNAVAILABLE = "unavailable"

_DISPLAY_STRIP = re.compile(r"[^\w\s.,!?'\":;()\-]", re.UNICODE)


def bridgingcare_event_execute_enabled() -> bool:
    raw = os.environ.get("BRIDGINGCARE_EVENT_EXECUTE_ENABLED")
    if raw is None:
        raw = os.environ.get("CC_BRIDGINGCARE_EVENT_EXECUTE_ENABLED")
    if raw is None:
        raw = str(getattr(settings, "bridgingcare_event_execute_enabled", False))
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def _ingest_url() -> str:
    return (getattr(settings, "bridgingcare_ingest_url", "") or "").strip().rstrip("/")


def event_url(kind: str) -> str:
    ingest = _ingest_url()
    if not ingest:
        return ""
    parsed = urlparse(ingest if "://" in ingest else f"https://{ingest}")
    path = parsed.path.rstrip("/")
    if path.endswith("/assessments"):
        path = path[: -len("/assessments")]
    suffix = "/escalations" if kind == KIND_ESCALATION else "/trigger-reports"
    return urlunparse((parsed.scheme, parsed.netloc, f"{path}{suffix}", "", "", ""))


def _api_key() -> str | None:
    path = getattr(settings, "bridgingcare_api_key_file", None)
    if path is None:
        return None
    from pathlib import Path

    file_path = Path(path)
    if not file_path.exists():
        return None
    value = file_path.read_text().strip()
    return value or None


def _now_z() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


async def mapping_for_agent(db: AsyncSession, agent_id: str):
    mapped = await resolve_verified_mapping(db, agent_id)
    if mapped is not None:
        return mapped
    binding = (
        await db.execute(
            select(CcVirtualAgentBinding).where(CcVirtualAgentBinding.virtual_agent_id == agent_id)
        )
    ).scalars().first()
    if binding is None:
        return None
    return await resolve_verified_mapping(db, binding.client_id)


async def portal_mapping_for_agent(db: AsyncSession, agent_id: str, *, refresh: bool = False):
    from .bridgingcare_mapping import resolve_verified_portal_mapping

    mapped = await resolve_verified_portal_mapping(db, agent_id, refresh=refresh)
    if mapped is not None:
        return mapped
    binding_stmt = select(CcVirtualAgentBinding).where(CcVirtualAgentBinding.virtual_agent_id == agent_id)
    if refresh:
        binding_stmt = binding_stmt.execution_options(populate_existing=True)
    binding = (await db.execute(binding_stmt)).scalars().first()
    if binding is None:
        return None
    return await resolve_verified_portal_mapping(db, binding.client_id, refresh=refresh)


def escalation_payload(
    *,
    event_id: str,
    companion_id: str,
    account_id: str,
    client_id: str,
    phrase: str,
    utterance: str,
) -> dict[str, Any]:
    return {
        "schemaVersion": "1.0",
        "eventId": event_id,
        "source": "nexus",
        "kind": KIND_ESCALATION,
        "companionId": companion_id,
        "accountId": account_id,
        "clientId": client_id,
        "generatedAt": _now_z(),
        "phrase": phrase[:200],
        "utterance": utterance[:500],
        "callTree": {"notify": True, "placeCalls": False, "placeSms": False},
    }


def trigger_payload(
    *,
    event_id: str,
    companion_id: str,
    account_id: str,
    client_id: str,
    trigger_name: str,
    matched_phrase: str,
    utterance: str,
    library_type: str,
) -> dict[str, Any]:
    return {
        "schemaVersion": "1.0",
        "eventId": event_id,
        "source": "nexus",
        "kind": KIND_TRIGGER,
        "companionId": companion_id,
        "accountId": account_id,
        "clientId": client_id,
        "generatedAt": _now_z(),
        "triggerName": trigger_name[:128],
        "matchedPhrase": matched_phrase[:200],
        "utterance": utterance[:500],
        "libraryType": library_type[:32],
    }


def spoken_report(body: dict[str, Any] | None) -> str:
    if not isinstance(body, dict):
        return ""
    for key in ("message", "report", "displayText"):
        value = body.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:500]
    return ""


def display_text_for_report(text: str) -> str | None:
    raw = text or ""
    lowered = raw.casefold()
    if "http://" in lowered or "https://" in lowered or "://" in lowered:
        return None
    cleaned = _DISPLAY_STRIP.sub(" ", raw)
    cleaned = " ".join(cleaned.split())[:200]
    if not cleaned:
        return None
    try:
        from .revel_nexus import build_custom_command

        build_custom_command("nexus_show_message", {"v": 1, "text": cleaned})
    except Exception:
        return None
    return cleaned


async def _record_event(
    db: AsyncSession,
    *,
    event_key: str,
    kind: str,
    agent_id: str,
    payload: dict[str, Any],
    status: str,
    http_status: int | None = None,
    response: dict[str, Any] | None = None,
) -> CcBridgingcareEvent:
    existing = (
        await db.execute(select(CcBridgingcareEvent).where(CcBridgingcareEvent.event_key == event_key))
    ).scalar_one_or_none()
    row = existing or CcBridgingcareEvent(event_key=event_key, kind=kind, agent_id=agent_id)
    row.kind = kind
    row.agent_id = agent_id
    row.payload_json = json.dumps(payload, separators=(",", ":"))
    row.status = status
    row.http_status = http_status
    row.response_json = json.dumps(response or {}, separators=(",", ":"))
    if existing is None:
        db.add(row)
    await db.flush()
    return row


async def _post_event(kind: str, payload: dict[str, Any]) -> tuple[int | None, dict[str, Any], str | None]:
    dest = event_url(kind)
    if not dest:
        return None, {}, "no_ingest_url"
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    key = _api_key()
    if key:
        headers["Authorization"] = f"x-api-key {key}"
    timeout = float(getattr(settings, "bridgingcare_timeout_s", 5.0) or 5.0)
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(dest, json=payload, headers=headers)
    except httpx.TimeoutException:
        return None, {}, "timeout"
    except httpx.HTTPError:
        return None, {}, "network"
    body: dict[str, Any] = {}
    try:
        parsed = resp.json()
        if isinstance(parsed, dict):
            body = parsed
    except Exception:
        body = {}
    if 200 <= resp.status_code < 300:
        return resp.status_code, body, None
    return resp.status_code, body, f"http_{resp.status_code}"


async def send_escalation_event(
    db: AsyncSession,
    *,
    agent_id: str,
    message_id: int,
    phrase: str,
    utterance: str,
) -> dict[str, Any]:
    event_key = f"esc:{agent_id}:{int(message_id)}"
    mapped = await mapping_for_agent(db, agent_id)
    if mapped is None:
        payload = {"eventId": event_key, "kind": KIND_ESCALATION, "reason": "mapping_unverified"}
        await _record_event(
            db,
            event_key=event_key,
            kind=KIND_ESCALATION,
            agent_id=agent_id,
            payload=payload,
            status=STATUS_UNAVAILABLE,
        )
        await db.commit()
        return {"status": STATUS_UNAVAILABLE, "reason": "mapping_unverified", "posted": False}
    payload = escalation_payload(
        event_id=event_key,
        companion_id=mapped.companion_id,
        account_id=mapped.account_id,
        client_id=mapped.client_id,
        phrase=phrase,
        utterance=utterance,
    )
    if not bridgingcare_event_execute_enabled():
        await _record_event(
            db,
            event_key=event_key,
            kind=KIND_ESCALATION,
            agent_id=agent_id,
            payload=payload,
            status=STATUS_HELD,
            response={"reason": "event_execute_disabled", "callsPlaced": False, "smsPlaced": False},
        )
        await db.commit()
        log.info("bridgingcare escalation held agent=%s reason=event_execute_disabled", agent_id)
        return {
            "status": STATUS_HELD,
            "reason": "event_execute_disabled",
            "posted": False,
            "callsPlaced": False,
            "smsPlaced": False,
        }
    status_code, body, error = await _post_event(KIND_ESCALATION, payload)
    status = STATUS_SENT if error is None else STATUS_FAILED
    await _record_event(
        db,
        event_key=event_key,
        kind=KIND_ESCALATION,
        agent_id=agent_id,
        payload=payload,
        status=status,
        http_status=status_code,
        response={
            "reason": error or "recorded",
            "incidentId": body.get("incidentId"),
            "notificationsSent": False,
            "callsPlaced": False,
            "smsPlaced": False,
        },
    )
    await db.commit()
    return {
        "status": status,
        "reason": error or "recorded",
        "posted": error is None,
        "httpStatus": status_code,
        "incidentId": body.get("incidentId"),
        "callsPlaced": False,
        "smsPlaced": False,
    }


async def request_trigger_report(
    db: AsyncSession,
    *,
    agent_id: str,
    event_id: int | str,
    trigger_name: str,
    matched_phrase: str,
    utterance: str,
    library_type: str,
    dry_run: bool,
) -> dict[str, Any]:
    event_key = f"trg:{agent_id}:{event_id}"
    mapped = await mapping_for_agent(db, agent_id)
    if mapped is None:
        payload = {"eventId": event_key, "kind": KIND_TRIGGER, "reason": "mapping_unverified"}
        await _record_event(
            db,
            event_key=event_key,
            kind=KIND_TRIGGER,
            agent_id=agent_id,
            payload=payload,
            status=STATUS_UNAVAILABLE,
        )
        return {
            "status": STATUS_UNAVAILABLE,
            "reason": "mapping_unverified",
            "posted": False,
            "message": "",
        }
    payload = trigger_payload(
        event_id=event_key,
        companion_id=mapped.companion_id,
        account_id=mapped.account_id,
        client_id=mapped.client_id,
        trigger_name=trigger_name,
        matched_phrase=matched_phrase,
        utterance=utterance,
        library_type=library_type,
    )
    if dry_run or not bridgingcare_event_execute_enabled():
        reason = "dry_run" if dry_run else "event_execute_disabled"
        await _record_event(
            db,
            event_key=event_key,
            kind=KIND_TRIGGER,
            agent_id=agent_id,
            payload=payload,
            status=STATUS_HELD,
            response={"reason": reason},
        )
        return {"status": STATUS_HELD, "reason": reason, "posted": False, "message": ""}
    status_code, body, error = await _post_event(KIND_TRIGGER, payload)
    message = spoken_report(body)
    status = STATUS_SENT if error is None and message else STATUS_FAILED
    await _record_event(
        db,
        event_key=event_key,
        kind=KIND_TRIGGER,
        agent_id=agent_id,
        payload=payload,
        status=status,
        http_status=status_code,
        response={"reason": error or "reported", "message": message[:240]},
    )
    return {
        "status": "completed" if status == STATUS_SENT else STATUS_FAILED,
        "reason": error or ("reported" if message else "empty_report"),
        "posted": error is None,
        "httpStatus": status_code,
        "message": message,
        "displayText": display_text_for_report(str(body.get("displayText") or message)),
    }
