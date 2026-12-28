"""Portal Information Request: request/response, not escalation or notify.

Existing Care & Wellness, escalation, and trigger-report JSON contracts stay
unchanged. This path uses the mock adapter until BridgingCare Henry agrees
the live contract. Nexus never invents missing Portal facts.
"""
from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .bridgingcare_events import mapping_for_agent
from .conversation_triggers import authorized_resident_id, resolve_agent_type
from .models import AiAgent, CcPortalInformationRequest
from .portal_information_mock import (
    PROVISIONAL_CATEGORIES,
    mock_portal_information,
    parse_adapter_body,
)

log = logging.getLogger("portal_information_request")

UNAVAILABLE_SPEECH = "The portal information is unavailable right now."
UNAUTHORIZED_SPEECH = "I cannot retrieve that portal information."
EXPIRED_SPEECH = "That portal request expired before the answer arrived."
REQUEST_TTL_S = 30

# Ids sent to BridgingCare (proposed mock contract).
BRIDGINGCARE_REQUEST_FIELDS = (
    "schemaVersion",
    "requestId",
    "correlationId",
    "companionId",
    "accountId",
    "clientId",
    "informationType",
    "generatedAt",
    "expiresAt",
)
# Ids that stay inside Nexus.
INTERNAL_CONTEXT_FIELDS = (
    "organizationId",
    "authorizedResidentId",
    "agentId",
    "agentType",
    "conversationSessionId",
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _now_z() -> str:
    return _now().replace(microsecond=0).isoformat().replace("+00:00", "Z")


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


def normalize_information_type(raw: Any) -> str:
    value = str(raw or "").strip()
    if value not in PROVISIONAL_CATEGORIES:
        raise ValueError("information type is not a provisional Portal category")
    return value


async def build_request_context(
    db: AsyncSession,
    *,
    agent_id: str,
    information_type: str,
    session_id: str | None,
    agent_type: str | None = None,
) -> dict[str, Any]:
    """Build context from server-side associations only."""
    info_type = normalize_information_type(information_type)
    agent = await db.get(AiAgent, agent_id)
    if agent is None:
        raise ValueError("agent not found")
    resolved_type = agent_type or await resolve_agent_type(db, agent_id)
    resident_id = await authorized_resident_id(db, agent_id, resolved_type)
    if not resident_id:
        raise ValueError("authorized resident is missing")
    mapped = await mapping_for_agent(db, agent_id)
    expires = _now() + timedelta(seconds=REQUEST_TTL_S)
    request_id = f"pir-{uuid.uuid4().hex}"
    correlation_id = f"corr-{uuid.uuid4().hex}"
    context = {
        "requestId": request_id,
        "correlationId": correlation_id,
        "organizationId": agent.organization_id,
        "authorizedResidentId": resident_id,
        "agentId": agent_id,
        "agentType": resolved_type,
        "conversationSessionId": session_id,
        "informationType": info_type,
        "timestamp": _now_z(),
        "expiration": expires.isoformat().replace("+00:00", "Z"),
        "accountId": mapped.account_id if mapped is not None else None,
        "clientId": mapped.client_id if mapped is not None else None,
        "companionId": mapped.companion_id if mapped is not None else None,
        "mapped": mapped is not None,
    }
    return context


def bridgingcare_request_payload(context: dict[str, Any]) -> dict[str, Any]:
    """Proposed outbound body. Nexus organization and session ids stay internal."""
    return {
        "schemaVersion": "1.0",
        "requestId": context["requestId"],
        "correlationId": context["correlationId"],
        "companionId": context.get("companionId"),
        "accountId": context.get("accountId"),
        "clientId": context.get("clientId"),
        "informationType": context["informationType"],
        "generatedAt": context["timestamp"],
        "expiresAt": context["expiration"],
    }


async def _store_request(
    db: AsyncSession,
    context: dict[str, Any],
    *,
    status: str,
    spoken: str | None = None,
    response: dict[str, Any] | None = None,
    speech_delivered: bool = False,
) -> CcPortalInformationRequest:
    expires = _parse_z(str(context.get("expiration"))) or (_now() + timedelta(seconds=REQUEST_TTL_S))
    row = CcPortalInformationRequest(
        request_id=str(context["requestId"]),
        correlation_id=str(context["correlationId"]),
        organization_id=context.get("organizationId"),
        authorized_resident_id=str(context["authorizedResidentId"]),
        agent_id=str(context["agentId"]),
        agent_type=str(context["agentType"]),
        conversation_session_id=context.get("conversationSessionId"),
        information_type=str(context["informationType"]),
        account_id=context.get("accountId"),
        client_id=context.get("clientId"),
        companion_id=context.get("companionId"),
        status=status,
        spoken_text=(spoken or None),
        speech_delivered=1 if speech_delivered else 0,
        response_json=json.dumps(response or {}, separators=(",", ":")),
        expires_at=expires.replace(tzinfo=None),
    )
    db.add(row)
    await db.flush()
    return row


def validate_portal_response(
    body: dict[str, Any] | None,
    context: dict[str, Any],
    *,
    now: datetime | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    if not isinstance(body, dict):
        return None, "invalid_json"
    if str(body.get("requestId") or "") != str(context["requestId"]):
        return None, "request_mismatch"
    if str(body.get("correlationId") or "") != str(context["correlationId"]):
        return None, "correlation_mismatch"
    if str(body.get("accountId") or "") != str(context.get("accountId") or ""):
        return None, "organization_mismatch"
    if str(body.get("clientId") or "") != str(context.get("clientId") or ""):
        return None, "resident_mismatch"
    if str(body.get("informationType") or "") != str(context["informationType"]):
        return None, "information_type_mismatch"
    expires = _parse_z(str(context.get("expiration")))
    current = now or _now()
    if expires is not None and current > expires:
        return None, "expired"
    generated = _parse_z(str(body.get("generatedAt") or ""))
    if generated is not None and expires is not None and generated > expires:
        return None, "expired"
    status = str(body.get("status") or "")
    if status == "unavailable":
        return body, "unavailable"
    if status != "ok":
        return None, "api_failure"
    spoken = body.get("spoken")
    if not isinstance(spoken, str) or not spoken.strip():
        return None, "empty_report"
    return body, None


def speech_for_failure(reason: str | None) -> str:
    if reason in {"expired"}:
        return EXPIRED_SPEECH
    if reason in {"unauthorized", "mapping_unverified", "organization_mismatch", "resident_mismatch"}:
        return UNAUTHORIZED_SPEECH
    return UNAVAILABLE_SPEECH


async def execute_portal_information_request(
    db: AsyncSession,
    *,
    agent_id: str,
    information_type: str,
    session_id: str | None,
    agent_type: str | None = None,
    session_connected: bool = True,
    dry_run: bool = False,
) -> dict[str, Any]:
    context = await build_request_context(
        db,
        agent_id=agent_id,
        information_type=information_type,
        session_id=session_id,
        agent_type=agent_type,
    )
    if not context.get("mapped"):
        spoken = UNAUTHORIZED_SPEECH
        await _store_request(db, context, status="unauthorized", spoken=spoken, response={"reason": "mapping_unverified"})
        return {
            "status": "unauthorized",
            "reason": "mapping_unverified",
            "posted": False,
            "adapter": "mock",
            "message": spoken,
            "context": _public_context(context),
            "speak": session_connected,
            "duplicateSpeech": False,
        }
    if dry_run:
        await _store_request(db, context, status="held", response={"reason": "dry_run"})
        return {
            "status": "held",
            "reason": "dry_run",
            "posted": False,
            "adapter": "mock",
            "message": "",
            "context": _public_context(context),
            "speak": False,
            "duplicateSpeech": False,
        }

    payload = bridgingcare_request_payload(context)
    # Mock adapter only. Never POST to a live Portal endpoint.
    http_status, raw_body, error = await mock_portal_information(payload)
    expires = _parse_z(str(context.get("expiration")))
    if expires is not None and _now() > expires:
        spoken = EXPIRED_SPEECH
        await _store_request(db, context, status="expired", spoken=spoken, response={"reason": "expired"})
        return {
            "status": "expired",
            "reason": "expired",
            "posted": False,
            "adapter": "mock",
            "message": spoken,
            "context": _public_context(context),
            "speak": session_connected,
            "duplicateSpeech": False,
        }
    if error in {"unavailable", "disconnect", "timeout", "network"}:
        spoken = UNAVAILABLE_SPEECH
        await _store_request(
            db,
            context,
            status="unavailable" if error != "disconnect" else "disconnect",
            spoken=spoken,
            response={"reason": error, "httpStatus": http_status},
        )
        return {
            "status": "unavailable" if error != "disconnect" else "disconnect",
            "reason": error,
            "posted": False,
            "adapter": "mock",
            "message": spoken,
            "context": _public_context(context),
            "speak": session_connected,
            "duplicateSpeech": False,
        }
    if error == "http_401" or http_status == 401:
        spoken = UNAUTHORIZED_SPEECH
        await _store_request(db, context, status="unauthorized", spoken=spoken, response={"reason": "unauthorized"})
        return {
            "status": "unauthorized",
            "reason": "unauthorized",
            "posted": False,
            "adapter": "mock",
            "message": spoken,
            "context": _public_context(context),
            "speak": session_connected,
            "duplicateSpeech": False,
        }

    parsed, parse_error = parse_adapter_body(raw_body)
    if parse_error:
        spoken = UNAVAILABLE_SPEECH
        await _store_request(db, context, status="failed", spoken=spoken, response={"reason": parse_error})
        return {
            "status": "failed",
            "reason": parse_error,
            "posted": False,
            "adapter": "mock",
            "message": spoken,
            "context": _public_context(context),
            "speak": session_connected,
            "duplicateSpeech": False,
        }

    valid, reason = validate_portal_response(parsed, context)
    if reason:
        spoken = speech_for_failure(reason)
        await _store_request(
            db,
            context,
            status="failed" if reason not in {"unavailable", "expired"} else reason,
            spoken=spoken,
            response={"reason": reason, "body": parsed or {}},
        )
        return {
            "status": "failed" if reason not in {"unavailable", "expired"} else reason,
            "reason": reason,
            "posted": False,
            "adapter": "mock",
            "message": spoken,
            "context": _public_context(context),
            "speak": session_connected,
            "duplicateSpeech": False,
        }

    spoken = str(valid.get("spoken") or "").strip()[:500]
    speak = bool(session_connected)
    await _store_request(
        db,
        context,
        status="completed",
        spoken=spoken,
        response=valid,
        speech_delivered=speak,
    )
    return {
        "status": "completed",
        "reason": "reported",
        "posted": False,
        "adapter": "mock",
        "message": spoken,
        "facts": valid.get("facts") or {},
        "context": _public_context(context),
        "speak": speak,
        "duplicateSpeech": False,
        "originAgentId": context["agentId"],
        "originSessionId": context.get("conversationSessionId"),
    }


async def replay_or_suppress_duplicate(
    db: AsyncSession,
    *,
    agent_id: str,
    session_id: str | None,
    prior_spoken: str | None,
) -> dict[str, Any]:
    """Prevent a second spoken Portal answer for the same conversation turn."""
    row = (
        await db.execute(
            select(CcPortalInformationRequest)
            .where(CcPortalInformationRequest.agent_id == agent_id)
            .order_by(CcPortalInformationRequest.id.desc())
        )
    ).scalars().first()
    if row is None:
        return {"duplicateSpeech": True, "message": "", "speak": False}
    if session_id and row.conversation_session_id and row.conversation_session_id != session_id:
        return {"duplicateSpeech": True, "message": "", "speak": False, "reason": "session_mismatch"}
    if row.speech_delivered:
        return {
            "duplicateSpeech": True,
            "message": "",
            "speak": False,
            "reason": "already_spoken",
            "requestId": row.request_id,
        }
    spoken = (prior_spoken or row.spoken_text or "").strip()
    row.speech_delivered = 1
    await db.flush()
    return {
        "duplicateSpeech": False,
        "message": spoken,
        "speak": bool(spoken),
        "requestId": row.request_id,
    }


def _public_context(context: dict[str, Any]) -> dict[str, Any]:
    return {
        "requestId": context.get("requestId"),
        "correlationId": context.get("correlationId"),
        "organizationId": context.get("organizationId"),
        "authorizedResidentId": context.get("authorizedResidentId"),
        "agentId": context.get("agentId"),
        "agentType": context.get("agentType"),
        "conversationSessionId": context.get("conversationSessionId"),
        "informationType": context.get("informationType"),
        "timestamp": context.get("timestamp"),
        "expiration": context.get("expiration"),
    }


async def originating_delivery_target(
    db: AsyncSession,
    *,
    request_id: str,
    agent_id: str,
    session_id: str | None,
) -> dict[str, Any]:
    """Return the originating Agent and session. Never broadcast."""
    row = (
        await db.execute(
            select(CcPortalInformationRequest).where(CcPortalInformationRequest.request_id == request_id)
        )
    ).scalar_one_or_none()
    if row is None:
        return {"allowed": False, "reason": "unknown_request"}
    if row.agent_id != agent_id:
        return {"allowed": False, "reason": "agent_mismatch"}
    if session_id and row.conversation_session_id and row.conversation_session_id != session_id:
        return {"allowed": False, "reason": "session_mismatch"}
    expires = row.expires_at
    if expires is not None and datetime.now() > expires:
        return {"allowed": False, "reason": "expired"}
    return {
        "allowed": True,
        "agentId": row.agent_id,
        "sessionId": row.conversation_session_id,
        "agentType": row.agent_type,
        "spoken": row.spoken_text,
        "speechDelivered": bool(row.speech_delivered),
    }
