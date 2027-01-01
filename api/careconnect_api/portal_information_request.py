"""Portal Information Request: request/response, not escalation or notify.

Existing Care & Wellness, escalation, and trigger-report JSON contracts stay
unchanged. Live Portal POST requires global execution and Agent authorization.
When execution is OFF, Nexus does not retrieve or speak Portal facts.
Isolated mock adapter tests remain available. Nexus never invents missing
Portal facts.
"""
from __future__ import annotations

import json
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .conversation_triggers import authorized_resident_id, resolve_agent_type
from .models import AiAgent, CcPortalInformationRequest
from .portal_authorization import (
    fresh_portal_execute_authorized,
    fresh_resolve_portal_mapping,
    portal_execute_authorized,
    resolve_portal_mapping,
)
from .portal_execution_setting import (
    fresh_portal_execution_runtime_enabled,
    portal_execution_runtime_enabled,
)
from .portal_information_deadline import (
    conversational_http_timeout_s,
    local_processing_deadline,
    timely_acceptance,
)
from .portal_information_http import post_portal_information
from .portal_information_metrics import (
    CHECKING_READINGS_SPEECH,
    COMPANION_ID_MAX,
    CONVERSATIONAL_LOCAL_MARGIN_S,
    CONVERSATIONAL_TTL_S,
    PERIODS,
    QUESTION_MAX,
    REQUEST_ID_MAX,
    REQUEST_TTL_S,
    normalize_companion_id,
    normalize_portal_selectors,
    normalize_request_mode,
    sensor_type_matches_device,
)
from .portal_information_mock import parse_adapter_body
from .portal_information_speech import (
    UNAVAILABLE_SPEECH,
    conversational_speech_from_validated_response,
    speech_from_validated_response,
)
from .resident_speech import looks_like_provider_error, safe_resident_text

log = logging.getLogger("portal_information_request")

UNAUTHORIZED_SPEECH = "I cannot retrieve that portal information."
EXPIRED_SPEECH = "That portal request expired before the answer arrived."
# Ids sent to BridgingCare.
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
OPTIONAL_BRIDGINGCARE_FIELDS = (
    "metric",
    "sensorType",
    "registeredDeviceId",
)
CONVERSATIONAL_BRIDGINGCARE_FIELDS = (
    "requestMode",
    "question",
    "includeLatest",
    "period",
    "periodFrom",
    "periodTo",
)
ALLOWED_REQUEST_FIELDS = (
    set(BRIDGINGCARE_REQUEST_FIELDS) | set(OPTIONAL_BRIDGINGCARE_FIELDS) | set(CONVERSATIONAL_BRIDGINGCARE_FIELDS)
)
ISO_UTC_Z = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?Z$"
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
    return _now().replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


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
    from .portal_information_metrics import normalize_information_type as _normalize

    return _normalize(raw)


async def build_request_context(
    db: AsyncSession,
    *,
    agent_id: str,
    information_type: str,
    session_id: str | None,
    agent_type: str | None = None,
    metric: str | None = None,
    sensor_type: str | None = None,
    device_id: str | None = None,
    registered_device_id: str | None = None,
    request_id: str | None = None,
    correlation_id: str | None = None,
    device_mac: str | None = None,
    request_mode: str | None = None,
    question: str | None = None,
    include_latest: bool | None = None,
    period: str | None = None,
    period_from: str | None = None,
    period_to: str | None = None,
) -> dict[str, Any]:
    """Build context from server-side associations only."""
    resolved_mode = normalize_request_mode(request_mode)
    selectors = normalize_portal_selectors(
        information_type=information_type,
        metric=metric,
        sensor_type=sensor_type,
        registered_device_id=registered_device_id,
        device_id=device_id,
    )
    agent = await db.get(AiAgent, agent_id)
    if agent is None:
        raise ValueError("agent not found")
    resolved_type = agent_type or await resolve_agent_type(db, agent_id)
    resident_id = await authorized_resident_id(db, agent_id, resolved_type)
    if not resident_id:
        raise ValueError("authorized resident is missing")
    mapped, mapping_reason = await resolve_portal_mapping(db, agent_id, device_mac=device_mac)
    ttl_s = CONVERSATIONAL_TTL_S if resolved_mode == "conversational" else REQUEST_TTL_S
    expires = _now() + timedelta(seconds=ttl_s)
    recognized_question = str(question or "").strip()
    kept_request = str(request_id or "").strip()
    kept_correlation = str(correlation_id or "").strip()
    request_id = kept_request[:REQUEST_ID_MAX] if kept_request else f"pir-{uuid.uuid4().hex}"[:REQUEST_ID_MAX]
    correlation_id = (
        kept_correlation[:REQUEST_ID_MAX] if kept_correlation else f"corr-{uuid.uuid4().hex}"[:REQUEST_ID_MAX]
    )
    try:
        companion_id = normalize_companion_id(mapped.companion_id if mapped is not None else None)
    except ValueError:
        companion_id = None
    context = {
        "requestId": request_id,
        "correlationId": correlation_id,
        "organizationId": agent.organization_id,
        "authorizedResidentId": resident_id,
        "agentId": agent_id,
        "agentType": resolved_type,
        "conversationSessionId": session_id,
        "informationType": selectors["informationType"],
        "metric": selectors["metric"],
        "sensorType": selectors["sensorType"],
        "registeredDeviceId": selectors["registeredDeviceId"],
        "timestamp": _now_z(),
        "expiration": expires.replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "accountId": mapped.account_id if mapped is not None else None,
        "clientId": mapped.client_id if mapped is not None else None,
        "companionId": companion_id,
        "mapped": mapped is not None and companion_id is not None,
        "mappingReason": mapping_reason,
        "mappingSource": mapped.source if mapped is not None else None,
        "deviceMac": device_mac,
        "requestMode": resolved_mode,
        "question": recognized_question if resolved_mode == "conversational" else None,
        "includeLatest": include_latest if resolved_mode == "conversational" else None,
        "period": str(period).strip() if resolved_mode == "conversational" and period else None,
        "periodFrom": str(period_from).strip() if resolved_mode == "conversational" and period_from else None,
        "periodTo": str(period_to).strip() if resolved_mode == "conversational" and period_to else None,
    }
    return context


def bridgingcare_request_payload(context: dict[str, Any]) -> dict[str, Any]:
    """Outbound body. Nexus organization and session ids stay internal."""
    payload = {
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
    if context.get("metric"):
        payload["metric"] = context["metric"]
    if context.get("sensorType"):
        payload["sensorType"] = context["sensorType"]
    if context.get("registeredDeviceId"):
        payload["registeredDeviceId"] = context["registeredDeviceId"]
    if str(context.get("requestMode") or "") == "conversational":
        question = str(context.get("question") or "").strip()
        if not question:
            raise ValueError("conversational question is required")
        if len(question) > QUESTION_MAX:
            raise ValueError("conversational question exceeds 500 characters")
        payload["requestMode"] = "conversational"
        payload["question"] = question
        if context.get("includeLatest") is not None:
            payload["includeLatest"] = bool(context.get("includeLatest"))
        period = str(context.get("period") or "").strip()
        if period:
            if period not in PERIODS:
                raise ValueError("period is not a supported conversational window")
            payload["period"] = period
        period_from = str(context.get("periodFrom") or "").strip()
        period_to = str(context.get("periodTo") or "").strip()
        if period_from or period_to:
            if not period_from or not period_to:
                raise ValueError("periodFrom and periodTo must be sent together")
            payload["periodFrom"] = period_from
            payload["periodTo"] = period_to
        generated = _parse_z(str(payload["generatedAt"]))
        expires_at = _parse_z(str(payload["expiresAt"]))
        if generated is None or expires_at is None or (expires_at - generated).total_seconds() > CONVERSATIONAL_TTL_S:
            raise ValueError("conversational expiry must be at most 25 seconds")
    extra = set(payload) - ALLOWED_REQUEST_FIELDS
    if extra:
        raise ValueError("unknown portal information request field")
    if not ISO_UTC_Z.fullmatch(str(payload["generatedAt"])) or not ISO_UTC_Z.fullmatch(str(payload["expiresAt"])):
        raise ValueError("generatedAt and expiresAt must be UTC ISO-8601 ending in Z")
    from .bridgingcare_mapping import is_stored_companion_id

    if not is_stored_companion_id(str(payload.get("companionId") or "")):
        raise ValueError("companionId must be the stored BridgingCare registeredDeviceId")
    return payload


async def _store_request(
    db: AsyncSession,
    context: dict[str, Any],
    *,
    status: str,
    spoken: str | None = None,
    response: dict[str, Any] | None = None,
    speech_delivered: bool = False,
    adapter: str | None = None,
) -> CcPortalInformationRequest:
    expires = _parse_z(str(context.get("expiration"))) or (_now() + timedelta(seconds=REQUEST_TTL_S))
    stored_response = dict(response or {})
    if adapter:
        stored_response["_nexusAdapter"] = adapter
    row = CcPortalInformationRequest(
        request_id=str(context["requestId"]),
        correlation_id=str(context["correlationId"]),
        organization_id=context.get("organizationId"),
        authorized_resident_id=str(context["authorizedResidentId"]),
        agent_id=str(context["agentId"]),
        agent_type=str(context["agentType"]),
        conversation_session_id=context.get("conversationSessionId"),
        information_type=str(context["informationType"]),
        metric=context.get("metric"),
        sensor_type=context.get("sensorType"),
        device_id=context.get("registeredDeviceId"),
        account_id=context.get("accountId"),
        client_id=context.get("clientId"),
        companion_id=context.get("companionId"),
        status=status,
        spoken_text=(spoken or None),
        speech_delivered=1 if speech_delivered else 0,
        response_json=json.dumps(stored_response, separators=(",", ":")),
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
    facts = body.get("facts") if isinstance(body.get("facts"), dict) else {}
    status = str(body.get("status") or "")
    generated_raw = str(body.get("generatedAt") or "")
    if generated_raw and not ISO_UTC_Z.fullmatch(generated_raw):
        return None, "invalid_json"
    expires = _parse_z(str(context.get("expiration")))
    current = now or _now()
    conversational = str(context.get("requestMode") or "") == "conversational"
    validation_deadline = local_processing_deadline(expires) if conversational else expires
    if validation_deadline is not None and current > validation_deadline:
        return None, "expired"
    generated = _parse_z(generated_raw)
    if generated is not None and expires is not None and generated > expires:
        return None, "expired"
    if status == "unavailable":
        return body, "unavailable"
    if status == "unauthorized":
        return body, "unauthorized"
    if status == "expired":
        return body, "expired"
    if status != "ok":
        return None, "api_failure"
    if body.get("error") is not None:
        return None, "invalid_facts"
    conversational = str(context.get("requestMode") or "") == "conversational"
    expected_metric = context.get("metric")
    if expected_metric and not conversational:
        got_metric = facts.get("metric")
        measurements = facts.get("measurements")
        if got_metric in (None, "") and isinstance(measurements, list) and len(measurements) == 1:
            got_metric = measurements[0].get("metric") if isinstance(measurements[0], dict) else None
        if str(got_metric or "") != str(expected_metric):
            return None, "metric_mismatch"
        if expected_metric == "bloodPressure" and (
            facts.get("systolic") is None or facts.get("diastolic") is None
        ):
            return None, "metric_mismatch"
    expected_sensor = context.get("sensorType")
    if expected_sensor and facts.get("deviceType") and not conversational:
        if not sensor_type_matches_device(str(expected_sensor), str(facts.get("deviceType"))):
            return None, "sensor_mismatch"
    expected_device = context.get("registeredDeviceId")
    if expected_device:
        got_device = facts.get("registeredDeviceId")
        measurements = facts.get("measurements")
        if got_device in (None, "") and isinstance(measurements, list) and measurements:
            devices = {
                str(item.get("registeredDeviceId") or "")
                for item in measurements
                if isinstance(item, dict) and item.get("registeredDeviceId")
            }
            if devices and devices != {str(expected_device)}:
                return None, "device_mismatch"
        elif got_device and str(got_device) != str(expected_device):
            return None, "device_mismatch"
    if facts.get("source") not in (None, "", "recorded") and not isinstance(facts.get("measurements"), list):
        return None, "invalid_facts"
    spoken = str(body.get("spoken") or "")
    if conversational and len(spoken) > 800:
        return None, "spoken_too_long"
    if not conversational and len(spoken) > 500:
        return None, "spoken_too_long"
    return body, None


def speech_for_failure(reason: str | None) -> str:
    if reason in {"expired"}:
        return EXPIRED_SPEECH
    if reason in {
        "unauthorized",
        "mapping_unverified",
        "organization_mismatch",
        "resident_mismatch",
        "individual_disabled",
        "association_unauthorized",
        "association_expired",
        "association_not_staging",
        "association_invalid",
        "association_device_mismatch",
        "association_restricted",
        "companion_held",
    }:
        return UNAUTHORIZED_SPEECH
    return UNAVAILABLE_SPEECH


def _result(
    *,
    status: str,
    reason: str,
    spoken: str,
    context: dict[str, Any],
    session_connected: bool,
    adapter: str,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload = {
        "status": status,
        "reason": reason,
        "posted": adapter == "http",
        "adapter": adapter,
        "message": spoken,
        "context": _public_context(context),
        "speak": session_connected and bool(spoken),
        "duplicateSpeech": False,
        "acknowledgement": None,
    }
    if extra:
        payload.update(extra)
    return payload


async def execute_portal_information_request(
    db: AsyncSession,
    *,
    agent_id: str,
    information_type: str,
    session_id: str | None,
    agent_type: str | None = None,
    session_connected: bool = True,
    dry_run: bool = False,
    metric: str | None = None,
    sensor_type: str | None = None,
    device_id: str | None = None,
    registered_device_id: str | None = None,
    request_id: str | None = None,
    correlation_id: str | None = None,
    device_mac: str | None = None,
    request_mode: str | None = None,
    question: str | None = None,
    include_latest: bool | None = None,
    period: str | None = None,
    period_from: str | None = None,
    period_to: str | None = None,
) -> dict[str, Any]:
    context = await build_request_context(
        db,
        agent_id=agent_id,
        information_type=information_type,
        session_id=session_id,
        agent_type=agent_type,
        metric=metric,
        sensor_type=sensor_type,
        device_id=device_id,
        registered_device_id=registered_device_id,
        request_id=request_id,
        correlation_id=correlation_id,
        device_mac=device_mac,
        request_mode=request_mode,
        question=question,
        include_latest=include_latest,
        period=period,
        period_from=period_from,
        period_to=period_to,
    )
    global_enabled = await portal_execution_runtime_enabled(db)
    individual_enabled = await portal_execute_authorized(db, agent_id)
    adapter = "http" if global_enabled and individual_enabled else "none"
    if not context.get("mapped"):
        spoken = UNAUTHORIZED_SPEECH
        reason = str(context.get("mappingReason") or "mapping_unverified")
        await _store_request(db, context, status="unauthorized", spoken=spoken, response={"reason": reason})
        return _result(
            status="unauthorized",
            reason=reason,
            spoken=spoken,
            context=context,
            session_connected=session_connected,
            adapter=adapter,
        )
    if dry_run:
        await _store_request(db, context, status="held", response={"reason": "dry_run"})
        return _result(
            status="held",
            reason="dry_run",
            spoken="",
            context=context,
            session_connected=False,
            adapter=adapter,
        )
    if not global_enabled:
        spoken = UNAVAILABLE_SPEECH
        await _store_request(
            db,
            context,
            status="unavailable",
            spoken=spoken,
            response={"reason": "execution_disabled"},
        )
        return _result(
            status="unavailable",
            reason="execution_disabled",
            spoken=spoken,
            context=context,
            session_connected=session_connected,
            adapter="none",
        )
    if not individual_enabled:
        spoken = UNAUTHORIZED_SPEECH
        await _store_request(
            db, context, status="unauthorized", spoken=spoken, response={"reason": "individual_disabled"}
        )
        return _result(
            status="unauthorized",
            reason="individual_disabled",
            spoken=spoken,
            context=context,
            session_connected=session_connected,
            adapter="none",
        )

    try:
        payload = bridgingcare_request_payload(context)
    except ValueError:
        spoken = UNAVAILABLE_SPEECH
        await _store_request(db, context, status="failed", spoken=spoken, response={"reason": "invalid_request"})
        return _result(
            status="failed",
            reason="invalid_request",
            spoken=spoken,
            context=context,
            session_connected=session_connected,
            adapter=adapter,
        )
    transmitted = False
    adapter = "http"
    # Fresh committed read immediately before POST. A disable, Agent
    # revocation, or mapping change blocks a request that is not yet
    # transmitted. A POST already sent is allowed to finish. Execution
    # OFF never falls back to mock or synthetic resident facts.
    live_ok = await fresh_portal_execution_runtime_enabled(db)
    agent_ok = await fresh_portal_execute_authorized(db, agent_id)
    mapped_now, mapping_reason_now = await fresh_resolve_portal_mapping(
        db, agent_id, device_mac=device_mac
    )
    mapping_ok = mapped_now is not None and (
        mapped_now.account_id == context.get("accountId")
        and mapped_now.client_id == context.get("clientId")
        and mapped_now.companion_id == context.get("companionId")
    )
    if not live_ok:
        spoken = UNAVAILABLE_SPEECH
        await _store_request(
            db,
            context,
            status="unavailable",
            spoken=spoken,
            response={"reason": "execution_disabled"},
        )
        return _result(
            status="unavailable",
            reason="execution_disabled",
            spoken=spoken,
            context=context,
            session_connected=session_connected,
            adapter="none",
        )
    if not agent_ok or not mapping_ok:
        spoken = UNAUTHORIZED_SPEECH
        reason = "individual_disabled" if not agent_ok else str(mapping_reason_now or "mapping_unverified")
        await _store_request(
            db, context, status="unauthorized", spoken=spoken, response={"reason": reason}
        )
        return _result(
            status="unauthorized",
            reason=reason,
            spoken=spoken,
            context=context,
            session_connected=False,
            adapter="none",
        )
    timeout_s = None
    if str(context.get("requestMode") or "") == "conversational":
        timeout_s = conversational_http_timeout_s(context.get("expiration"))
    http_status, raw_body, error = await post_portal_information(payload, timeout_s=timeout_s)
    transmitted = True

    accepted_at = _now()
    expires = _parse_z(str(context.get("expiration")))
    conversational = str(context.get("requestMode") or "") == "conversational"
    if expires is not None and not timely_acceptance(accepted_at, expires):
        spoken = EXPIRED_SPEECH
        await _store_request(db, context, status="expired", spoken=spoken, response={"reason": "expired"})
        return _result(
            status="expired",
            reason="expired",
            spoken=spoken,
            context=context,
            session_connected=session_connected,
            adapter=adapter,
        )
    local_deadline = local_processing_deadline(expires) if conversational else expires
    if local_deadline is not None and _now() > local_deadline:
        spoken = EXPIRED_SPEECH
        await _store_request(db, context, status="expired", spoken=spoken, response={"reason": "expired"})
        return _result(
            status="expired",
            reason="expired",
            spoken=spoken,
            context=context,
            session_connected=session_connected,
            adapter=adapter,
        )
    if error in {
        "unavailable",
        "disconnect",
        "timeout",
        "network",
        "rate_limited",
        "live_disabled",
        "no_ingest_url",
        "no_portal_information_url",
        "credential_not_configured",
        "duplicate_request",
    }:
        spoken = UNAVAILABLE_SPEECH
        status = "unavailable" if error != "disconnect" else "disconnect"
        await _store_request(
            db,
            context,
            status=status,
            spoken=spoken,
            response={"reason": error, "httpStatus": http_status},
        )
        return _result(
            status=status,
            reason=error,
            spoken=spoken,
            context=context,
            session_connected=session_connected,
            adapter=adapter,
        )
    if error in {"http_401", "unauthorized"} or http_status in {401, 403, 409}:
        spoken = UNAUTHORIZED_SPEECH
        await _store_request(db, context, status="unauthorized", spoken=spoken, response={"reason": "unauthorized"})
        return _result(
            status="unauthorized",
            reason="unauthorized",
            spoken=spoken,
            context=context,
            session_connected=session_connected,
            adapter=adapter,
        )

    parsed, parse_error = parse_adapter_body(raw_body)
    if parse_error:
        spoken = UNAVAILABLE_SPEECH
        await _store_request(db, context, status="failed", spoken=spoken, response={"reason": parse_error})
        return _result(
            status="failed",
            reason=parse_error,
            spoken=spoken,
            context=context,
            session_connected=session_connected,
            adapter=adapter,
        )

    valid, reason = validate_portal_response(parsed, context)
    if reason:
        spoken = speech_for_failure(reason)
        await _store_request(
            db,
            context,
            status="failed" if reason not in {"unavailable", "expired", "unauthorized"} else reason,
            spoken=spoken,
            response={"reason": reason, "body": parsed or {}},
        )
        return _result(
            status="failed" if reason not in {"unavailable", "expired", "unauthorized"} else reason,
            reason=reason,
            spoken=spoken,
            context=context,
            session_connected=session_connected,
            adapter=adapter,
        )

    if str(context.get("requestMode") or "") == "conversational":
        spoken, speech_error = conversational_speech_from_validated_response(valid or {})
        if spoken and not speech_error:
            from .portal_information_speech import walking_distance_speech

            spoken = walking_distance_speech(str(context.get("question") or ""), valid or {}, spoken)
    else:
        spoken, speech_error = speech_from_validated_response(valid or {}, metric=context.get("metric"))
    if spoken and looks_like_provider_error(spoken):
        spoken = safe_resident_text(spoken)
        speech_error = None
    if speech_error or not spoken:
        spoken = UNAVAILABLE_SPEECH
        await _store_request(db, context, status="failed", spoken=spoken, response={"reason": speech_error or "empty_report"})
        return _result(
            status="failed",
            reason=speech_error or "empty_report",
            spoken=spoken,
            context=context,
            session_connected=session_connected,
            adapter=adapter,
        )
    live_ok = await fresh_portal_execution_runtime_enabled(db)
    agent_ok = await fresh_portal_execute_authorized(db, agent_id)
    mapped_now, mapping_reason_now = await fresh_resolve_portal_mapping(
        db, agent_id, device_mac=device_mac
    )
    mapping_ok = mapped_now is not None and (
        mapped_now.account_id == context.get("accountId")
        and mapped_now.client_id == context.get("clientId")
        and mapped_now.companion_id == context.get("companionId")
    )
    revoked = (not mapping_ok) or (not agent_ok) or (not live_ok)
    if revoked:
        await _store_request(
            db,
            context,
            status="completed",
            spoken=spoken,
            response=valid,
            speech_delivered=False,
            adapter=adapter,
        )
        return _result(
            status="unauthorized",
            reason="revoked_after_transmit" if transmitted else "authorization_changed",
            spoken="",
            context=context,
            session_connected=False,
            adapter=adapter,
            extra={"speak": False, "revokedAfterTransmit": bool(transmitted)},
        )
    speak = bool(session_connected)
    await _store_request(
        db,
        context,
        status="completed",
        spoken=spoken,
        response=valid,
        speech_delivered=False,
        adapter=adapter,
    )
    return _result(
        status="completed",
        reason="reported",
        spoken=spoken,
        context=context,
        session_connected=session_connected,
        adapter=adapter,
        extra={
            "facts": (valid or {}).get("facts") or {},
            "originAgentId": context["agentId"],
            "originSessionId": context.get("conversationSessionId"),
            "acknowledgement": CHECKING_READINGS_SPEECH
            if str(context.get("requestMode") or "") == "conversational"
            else None,
        },
    )


async def replay_or_suppress_duplicate(
    db: AsyncSession,
    *,
    agent_id: str,
    session_id: str | None,
    prior_spoken: str | None,
    request_id: str | None = None,
    device_mac: str | None = None,
) -> dict[str, Any]:
    """Prevent a second spoken Portal answer for the same conversation turn."""
    if not request_id:
        return {"duplicateSpeech": True, "message": "", "speak": False, "reason": "missing_request"}
    row = (
        await db.execute(
            select(CcPortalInformationRequest).where(
                CcPortalInformationRequest.request_id == request_id,
                CcPortalInformationRequest.agent_id == agent_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        return {"duplicateSpeech": True, "message": "", "speak": False}
    if session_id and row.conversation_session_id and row.conversation_session_id != session_id:
        return {"duplicateSpeech": True, "message": "", "speak": False, "reason": "session_mismatch"}
    stored = (row.spoken_text or "").strip()
    if row.speech_delivered:
        # Transmission mark only. Missing firmware acknowledgement is unknown,
        # not successful playback, and not permission to speak the answer again.
        return {
            "duplicateSpeech": True,
            "message": "",
            "speak": False,
            "reason": "already_spoken",
            "requestId": row.request_id,
            "speechDelivered": True,
        }
    if row.status != "completed" or not stored:
        spoken = (prior_spoken or "").strip()
        return {
            "duplicateSpeech": False,
            "message": spoken,
            "speak": bool(spoken),
            "requestId": row.request_id,
            "speechDelivered": False,
        }
    target = await originating_delivery_target(
        db,
        request_id=row.request_id,
        agent_id=agent_id,
        session_id=session_id,
    )
    if not target.get("allowed"):
        return {
            "duplicateSpeech": True,
            "message": "",
            "speak": False,
            "reason": str(target.get("reason") or "not_deliverable"),
            "requestId": row.request_id,
            "speechDelivered": False,
        }
    live_ok = await fresh_portal_execution_runtime_enabled(db)
    agent_ok = await fresh_portal_execute_authorized(db, agent_id)
    mapped_now, _mapping_reason = await fresh_resolve_portal_mapping(
        db, agent_id, device_mac=device_mac
    )
    mapping_ok = mapped_now is not None and (
        (not row.account_id or mapped_now.account_id == row.account_id)
        and (not row.client_id or mapped_now.client_id == row.client_id)
        and (not row.companion_id or mapped_now.companion_id == row.companion_id)
    )
    # Cached Portal answers never bypass execution or Agent authorization.
    revoked = (not mapping_ok) or (not live_ok) or (not agent_ok)
    if revoked:
        return {
            "duplicateSpeech": True,
            "message": "",
            "speak": False,
            "reason": "authorization_changed",
            "requestId": row.request_id,
            "speechDelivered": False,
        }
    # Stored text is a generated answer that was not transmitted. Replay it.
    # This is not a physical playback confirmation.
    return {
        "duplicateSpeech": False,
        "message": stored,
        "speak": True,
        "reason": "replay_unheard",
        "requestId": row.request_id,
        "speechDelivered": False,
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
        "metric": context.get("metric"),
        "sensorType": context.get("sensorType"),
        "registeredDeviceId": context.get("registeredDeviceId"),
        "timestamp": context.get("timestamp"),
        "expiration": context.get("expiration"),
        "requestMode": context.get("requestMode") or "structured",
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
    if expires is not None:
        conversational = False
        try:
            stored = json.loads(row.response_json or "{}")
            facts = stored.get("facts") if isinstance(stored.get("facts"), dict) else {}
            conversational = str(facts.get("requestMode") or "") == "conversational"
        except (TypeError, ValueError, json.JSONDecodeError):
            conversational = False
        deadline = expires + timedelta(seconds=CONVERSATIONAL_LOCAL_MARGIN_S) if conversational else expires
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        compare = deadline.replace(tzinfo=None) if getattr(deadline, "tzinfo", None) else deadline
        if now > compare:
            return {"allowed": False, "reason": "expired"}
    return {
        "allowed": True,
        "agentId": row.agent_id,
        "sessionId": row.conversation_session_id,
        "agentType": row.agent_type,
        "spoken": row.spoken_text,
        "speechDelivered": bool(row.speech_delivered),
    }


async def mark_portal_speech_delivered(
    db: AsyncSession,
    *,
    request_id: str,
    agent_id: str,
    session_id: str | None,
) -> dict[str, Any]:
    """Record that the originating turn transmitted speech. Not speaker playback."""
    row = (
        await db.execute(
            select(CcPortalInformationRequest).where(CcPortalInformationRequest.request_id == request_id)
        )
    ).scalar_one_or_none()
    if row is None:
        return {"updated": False, "reason": "unknown_request"}
    if row.agent_id != agent_id:
        return {"updated": False, "reason": "agent_mismatch"}
    if session_id and row.conversation_session_id and row.conversation_session_id != session_id:
        return {"updated": False, "reason": "session_mismatch"}
    if row.status != "completed":
        return {"updated": False, "reason": "not_completed"}
    row.speech_delivered = 1
    await db.flush()
    return {"updated": True, "requestId": row.request_id}
