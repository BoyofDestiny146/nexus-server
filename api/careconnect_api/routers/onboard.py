"""Client onboarding + device-attach write endpoints.

Mounted at /api by main.py. These power the multi-step "Add Client" wizard
in the Next.js dashboard, which replaces the manual ``scripts/add_client.py``
CLI flow. Column defaults here mirror that script so a wizard-created client
is indistinguishable from a CLI-created one at the DB layer.

Endpoints
---------

* ``POST /api/agent/onboard``  — wizard "Create Client" submit. All-or-nothing
  insert of ai_agent (+ optional ai_device + cc_admin_client_access).
* ``POST /api/device/attach``  — standalone Watcher attach for an existing
  client. Idempotent if the EUI is already bound to the same agent.
  A Watcher bound to a different client is rejected with
  ``watcher_already_bound`` unless ``force=true``. The dashboard attach
  modal never sends force — it only offers unbound Watchers.
* ``POST /api/device/{deviceId}/unbind`` — return a Watcher to the unbound
  pool. Preserves the ``ai_device`` row, client/person, chat, assessments,
  and reminders. Clears voice config + per-device Chroma and best-effort
  closes the live XiaoZhi WebSocket.
* ``DELETE /api/device/{deviceId}`` — hard-delete the Watcher row only.
  Preserves the client/person. Also clears voice config + per-device
  Chroma and best-effort closes the live session.
* ``GET /api/onboard/template``    — empty wizard template (defaults).

RBAC
----

* Onboard is open to any authenticated user. If a non-root admin creates a
  client we auto-grant them an ``cc_admin_client_access`` row so they can
  see the client they just made (otherwise the scoped-list filter would
  hide it from them immediately).
* Device attach + delete check ``assert_can_access_agent`` against the agent
  the device is (or will be) bound to.
"""
from __future__ import annotations

import json
import logging
import re
import time
import uuid
from typing import Any

import httpx
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Literal

from ..auth import ROLE_ROOT, CurrentUser, get_current_user, require_root
from ..client_profile import (
    PROFILE_KEYS,
    build_system_prompt,
    dump_profile,
    effective_profile,
    merge_profile,
    profile_from_onboard,
)
from ..db import get_db
from ..envelope import APIException
from ..models import (
    AdminClientAccess,
    AiAgent,
    AiAgentChatHistory,
    AiDevice,
    AiMedicalAssessment,
    CcAssessmentDeliveryAttempt,
    CcAssessmentDeliveryJob,
    CcBridgingcareCompanionMap,
    CcBridgingcareDeliveryAttempt,
    CcBridgingcareDeliveryJob,
    ClientIntegration,
    CcVirtualAgentBinding,
    CcVirtualAgentMessage,
    RevelPlayerMap,
)
from ..personalities.store import (
    default_personality_id,
    personality_mapping,
)
from ..organizations import resolve_organization_id
from ..rbac import assert_can_access_agent
from ..settings import settings
from ..watcher_device import get_watcher_device


log = logging.getLogger("onboard")


router = APIRouter(tags=["onboard"])


# ---------- request / response models ----------

DeviceType = Literal["W1-A", "W1-B"]
FirmwareType = Literal["sensecraft", "xiaozhi"]


def _validate_device_combo(device_type: DeviceType | None, firmware_type: FirmwareType | None) -> None:
    """Cross-field validation for the device_type / firmware_type pair.

    Rules:
      * W1-B is always SenseCraft (Seeed only sells it that way) — reject
        the (W1-B, xiaozhi) combination outright.
      * The XiaoZhi option is gated by the feature flag
        ``settings.xiaozhi_ingest_enabled`` until the xiaozhi-server ingest
        path is verified end-to-end. Reject with 400 if the caller asks for
        ``xiaozhi`` while the flag is off.
    """
    if device_type == "W1-B" and firmware_type == "xiaozhi":
        raise APIException(
            400,
            "device_type=W1-B is incompatible with firmware_type=xiaozhi "
            "(Seeed ships W1-B only with SenseCraft factory firmware)",
        )
    if firmware_type == "xiaozhi" and not settings.xiaozhi_ingest_enabled:
        raise APIException(
            400,
            "firmware_type=xiaozhi is disabled on this server "
            "(set CC_XIAOZHI_INGEST_ENABLED=true to re-enable)",
        )


class OnboardRequest(BaseModel):
    name: str
    dob: str | None = None
    age: int | None = None
    condition: str | None = None
    tags: list[str] = Field(default_factory=list)
    escalationPhrases: list[str] = Field(default_factory=list)
    topicsToAvoid: list[str] = Field(default_factory=list)
    personaOverride: str | None = None
    personalityId: str | None = None
    organizationId: str | None = None
    botName: str | None = None
    # Optional device attach in same call (the wizard's last step)
    eui: str | None = None
    deviceAlias: str | None = None
    clientDeviceId: str | None = None  # optional external id from the client's system
    deviceType: DeviceType | None = None
    firmwareType: FirmwareType | None = None

    @model_validator(mode="after")
    def _check_device_combo(self) -> "OnboardRequest":
        _validate_device_combo(self.deviceType, self.firmwareType)
        return self


class DeviceAttachRequest(BaseModel):
    agentId: str
    eui: str
    alias: str | None = None
    clientDeviceId: str | None = None  # optional external id from the client's system
    force: bool = False
    deviceType: DeviceType | None = None
    firmwareType: FirmwareType | None = None

    @model_validator(mode="after")
    def _check_device_combo(self) -> "DeviceAttachRequest":
        _validate_device_combo(self.deviceType, self.firmwareType)
        return self


# ---------- helpers ----------

# Accepts either contiguous hex (e.g. ``2CF7F1C972900104``) or colon/dash
# separated MACs (e.g. ``D8:3A:DD:00:00:01``). After normalization we accept
# 12 hex (6-byte MAC) or 16 hex (8-byte EUI-64).
_EUI_HEX_RE = re.compile(r"^[0-9A-F]+$")


def _normalize_eui(raw: str) -> str:
    """Uppercase + strip separators. Raise 400 if not 12 or 16 hex chars."""
    if raw is None:
        raise APIException(400, "eui is required")
    cleaned = raw.strip().upper().replace(":", "").replace("-", "").replace(" ", "")
    if not cleaned:
        raise APIException(400, "eui is empty")
    if not _EUI_HEX_RE.match(cleaned):
        raise APIException(400, f"eui contains non-hex characters: {raw!r}")
    if len(cleaned) not in (12, 16):
        raise APIException(
            400,
            f"eui must be 12 (MAC) or 16 (EUI-64) hex chars after stripping separators, got {len(cleaned)}",
        )
    return cleaned


def _device_id_for(eui: str) -> str:
    """Mirror add_client.py's id convention: ``watcher-<lowercase-eui[:24]>``."""
    return f"watcher-{eui.lower()[:24]}"


def _sanitize_bot_name(raw: str | None) -> str | None:
    cleaned = " ".join((raw or "").split())
    if any(ord(ch) < 32 for ch in cleaned):
        raise APIException(400, "botName cannot contain control characters")
    if len(cleaned) > 64:
        raise APIException(400, "botName must be 64 characters or fewer")
    return cleaned or None


async def _compose_client_prompt(
    db: AsyncSession,
    *,
    name: str,
    profile: dict[str, Any],
    bot_name: str | None,
) -> str:
    mapping = await personality_mapping(db, profile.get("personalityId"))
    return build_system_prompt(
        name=name,
        profile=profile,
        assistant_name=bot_name,
        personality=mapping,
    )


async def _onboard_profile(db: AsyncSession, req: OnboardRequest) -> dict[str, Any]:
    profile = profile_from_onboard(req)
    if not profile.get("personalityId"):
        profile["personalityId"] = await default_personality_id(db)
    return profile


def _build_persona_prompt(req: OnboardRequest) -> str:
    """Sync fallback used only by tests that still call it directly."""
    return build_system_prompt(name=req.name.strip(), profile=profile_from_onboard(req))


def _device_response(dev: AiDevice, *, previous_agent_id: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "deviceId": dev.id,
        "eui": dev.mac_address,
        "clientDeviceId": dev.client_device_id,
        "agentId": dev.agent_id,
        "alias": dev.alias,
        "deviceType": dev.device_type,
        "firmwareType": dev.firmware_type,
    }
    if previous_agent_id is not None:
        out["previousAgentId"] = previous_agent_id
    return out


async def _best_effort_forget_device_runtime(mac: str, device_id: str) -> None:
    """Voice config + live WS close + per-device Chroma. Never raises."""
    try:
        from .voice import forget_device_voice

        await forget_device_voice(mac or "")
    except Exception as exc:
        log.warning("voice config cleanup failed device=%s: %s", device_id, exc)
    try:
        from ..xiaozhi_control import notify_xiaozhi_session_close

        await notify_xiaozhi_session_close(
            mac=mac, device_id=device_id, clear_memory=True
        )
    except Exception as exc:
        log.warning("xiaozhi session-close failed device=%s: %s", device_id, exc)


# ---------- endpoints ----------

@router.post("/agent/onboard", response_model=None)
async def onboard_agent(
    payload: OnboardRequest,
    force: bool = Query(False, description="Allow re-binding the EUI if already attached elsewhere"),
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Create a client (ai_agent), optionally bind a Watcher (ai_device), and
    grant the creating admin access (cc_admin_client_access). Single
    transaction — if the device insert fails the agent insert is rolled back
    so we don't leak orphan agents into the dashboard."""
    name = (payload.name or "").strip()
    if not name:
        raise APIException(400, "name is required")

    # Pre-validate EUI before opening the transaction so we 400 early.
    normalized_eui: str | None = None
    if payload.eui:
        normalized_eui = _normalize_eui(payload.eui)

    agent_id = uuid.uuid4().hex
    agent_code = f"AGT_{int(time.time() * 1000)}"
    profile = await _onboard_profile(db, payload)
    system_prompt = await _compose_client_prompt(
        db,
        name=name,
        profile=profile,
        bot_name=payload.botName,
    )

    # Single all-or-nothing unit of work. AsyncSession auto-begins on first
    # use, so we just commit at the end and rely on get_db() / the request
    # scope to roll back if we raise. Using `async with db.begin()` here
    # collides with the session's autobegun transaction.
    device_id: str | None = None
    previous_agent_id: str | None = None

    try:
        # 1. Insert agent. Match add_client.py's column defaults exactly.
        agent = AiAgent(
            id=agent_id,
            user_id=user.id,
            agent_code=agent_code,
            agent_name=name,
            bot_name=_sanitize_bot_name(payload.botName) if payload.botName is not None else None,
            profile_json=dump_profile(profile),
            asr_model_id="ASR_FunASR",
            vad_model_id="VAD_SileroVAD",
            llm_model_id="LLM_OllamaLLM",
            vllm_model_id="VLLM_ChatGLMVLLM",
            tts_model_id="TTS_CustomTTS",
            mem_model_id="Memory_mem_local_vector",
            intent_model_id="Intent_nointent",
            system_prompt=system_prompt,
            chat_history_conf=1,
            lang_code="en",
            language="English",
            sort=0,
            creator=user.id,
            created_at=func.now(),
            updated_at=func.now(),
            organization_id=await resolve_organization_id(db, payload.organizationId),
        )
        db.add(agent)
        await db.flush()

        # 2. Optional Watcher bind. Lookup must match colon / stripped / case
        #    variants of an already-registered Watcher (auto-reg stores colon
        #    MAC). If the row exists, UPDATE it — never INSERT a duplicate PK.
        if normalized_eui is not None:
            existing = await get_watcher_device(db, normalized_eui)

            if existing is not None:
                if existing.agent_id and existing.agent_id != agent_id and not force:
                    # Note the conflict before the rollback fires from the raise.
                    raise APIException(
                        409,
                        f"eui {normalized_eui} is already bound to agent "
                        f"{existing.agent_id}; pass ?force=true to re-bind",
                        data={"existingAgentId": existing.agent_id, "deviceId": existing.id},
                    )
                # Unbound, same agent, or force re-bind: update the existing row.
                # Preserve id, MAC spelling, battery/fw/rssi, client_device_id,
                # and other metadata. Bind fields only: agent_id, alias if given.
                previous_agent_id = (
                    existing.agent_id
                    if existing.agent_id and existing.agent_id != agent_id
                    else None
                )
                if previous_agent_id:
                    from ..private_knowledge import revoke_agent_authorization, solid_agent_key

                    await revoke_agent_authorization(db, solid_agent_key(existing.id))
                existing.agent_id = agent_id
                if payload.deviceAlias:
                    existing.alias = payload.deviceAlias
                existing.user_id = user.id
                existing.updater = user.id
                existing.update_date = func.now()
                device_id = existing.id
            else:
                device_id = _device_id_for(normalized_eui)
                device = AiDevice(
                    id=device_id,
                    user_id=user.id,
                    mac_address=normalized_eui,
                    agent_id=agent_id,
                    alias=payload.deviceAlias or f"{name}'s Watcher",
                    client_device_id=payload.clientDeviceId,
                    board="sensecap_watcher",
                    device_type=payload.deviceType or "W1-A",
                    firmware_type=payload.firmwareType or "xiaozhi",
                    sort=0,
                    creator=user.id,
                    create_date=func.now(),
                    update_date=func.now(),
                )
                db.add(device)
                await db.flush()

        # 3. Auto-grant scope to non-root creators so they can see the client
        #    they just made (root ignores cc_admin_client_access entirely).
        if user.role != ROLE_ROOT:
            db.add(AdminClientAccess(
                admin_user_id=user.id,
                agent_id=agent_id,
                granted_by=user.id,
            ))
            await db.flush()

        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise APIException(
            409,
            f"eui {normalized_eui} already exists as a Watcher; "
            "retry onboard or pass ?force=true to re-bind",
            data={"deviceId": _device_id_for(normalized_eui)} if normalized_eui else None,
        )
    except Exception:
        await db.rollback()
        raise

    out: dict[str, Any] = {"agentId": agent_id}
    if device_id is not None:
        out["deviceId"] = device_id
    if previous_agent_id is not None:
        out["previousAgentId"] = previous_agent_id
    return out


@router.post("/device/attach", response_model=None)
async def attach_device(
    payload: DeviceAttachRequest,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Bind a Watcher EUI to an existing client.

    Idempotent: re-attaching the same EUI to the same agent updates the
    alias (if provided) and returns the existing row. A Watcher that is
    already bound to a different client is rejected with conflict
    ``watcher_already_bound`` unless ``force=true``. The dashboard never
    sends force, so a stale dropdown selection cannot steal the device.
    """
    await assert_can_access_agent(db, user, payload.agentId)

    eui = _normalize_eui(payload.eui)

    # Make sure the target agent actually exists — otherwise we'd happily
    # create a device that points at nothing.
    agent_exists = (
        await db.execute(select(AiAgent.id).where(AiAgent.id == payload.agentId))
    ).scalar_one_or_none()
    if agent_exists is None:
        raise APIException(404, f"agent {payload.agentId} not found")

    existing = await get_watcher_device(db, eui)

    previous_agent_id: str | None = None
    try:
        if existing is not None:
            if existing.agent_id == payload.agentId:
                # Idempotent same-agent attach — update alias if asked.
                # Preserve id, MAC spelling, battery/fw/rssi, client_device_id.
                if payload.alias is not None:
                    existing.alias = payload.alias
                    existing.updater = user.id
                    existing.update_date = func.now()
                    await db.commit()
                return _device_response(existing)

            # Bound to a different agent. Unbound (agent_id NULL) auto-registered
            # Watchers are attachable without force. The dashboard dropdown only
            # lists unbound devices, but another caller may have bound this
            # Watcher after the list loaded — never silently steal it.
            if existing.agent_id and not payload.force:
                raise APIException(
                    409,
                    "watcher_already_bound",
                    data={
                        "conflict": "watcher_already_bound",
                        "existingAgentId": existing.agent_id,
                        "deviceId": existing.id,
                    },
                )
            if existing.agent_id:
                await assert_can_access_agent(db, user, existing.agent_id)
            previous_agent_id = existing.agent_id
            if previous_agent_id and previous_agent_id != payload.agentId:
                from ..private_knowledge import revoke_agent_authorization, solid_agent_key

                await revoke_agent_authorization(db, solid_agent_key(existing.id))
            existing.agent_id = payload.agentId
            if payload.alias is not None:
                existing.alias = payload.alias
            existing.user_id = user.id
            existing.updater = user.id
            existing.update_date = func.now()
            device = existing
        else:
            device = AiDevice(
                id=_device_id_for(eui),
                user_id=user.id,
                mac_address=eui,
                agent_id=payload.agentId,
                alias=payload.alias,
                client_device_id=payload.clientDeviceId,
                board="sensecap_watcher",
                device_type=payload.deviceType or "W1-A",
                firmware_type=payload.firmwareType or "xiaozhi",
                sort=0,
                creator=user.id,
                create_date=func.now(),
                update_date=func.now(),
            )
            db.add(device)
            await db.flush()

        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise APIException(
            409,
            f"eui {eui} already exists as a Watcher; retry attach "
            "or pass force=true to re-bind",
            data={"deviceId": _device_id_for(eui)},
        )
    except Exception:
        await db.rollback()
        raise

    return _device_response(device, previous_agent_id=previous_agent_id)


@router.post("/device/{device_id}/unbind", response_model=None)
async def unbind_device(
    device_id: str,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Return a Watcher to the unbound pool without deleting the row.

    Preserves id, MAC, board, firmware info, telemetry, and the bound
    client/person. Sets ``agent_id`` and ``alias`` to NULL. Does not delete
    chat history, assessments, reminders, or ``ai_agent``.
    """
    device = (
        await db.execute(select(AiDevice).where(AiDevice.id == device_id))
    ).scalar_one_or_none()
    if device is None:
        raise APIException(404, f"device {device_id} not found")

    if device.agent_id:
        await assert_can_access_agent(db, user, device.agent_id)

    previous_agent_id = device.agent_id
    preserved = {
        "id": device.id,
        "macAddress": device.mac_address,
        "board": device.board,
        "deviceType": device.device_type,
        "firmwareType": device.firmware_type,
        "fw": device.fw,
        "battery": device.battery,
        "rssi": device.rssi,
        "clientDeviceId": device.client_device_id,
    }

    try:
        device.agent_id = None
        device.alias = None
        device.updater = user.id
        device.update_date = func.now()
        from ..private_knowledge import revoke_agent_authorization, solid_agent_key

        await revoke_agent_authorization(db, solid_agent_key(device.id))
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    await _best_effort_forget_device_runtime(device.mac_address or "", device_id)

    return {
        "deviceId": device_id,
        "eui": device.mac_address,
        "agentId": None,
        "previousAgentId": previous_agent_id,
        "alias": None,
        "unbound": True,
        "clientPreserved": True,
        "preserved": preserved,
    }


@router.delete("/device/{device_id}", response_model=None)
async def detach_device(
    device_id: str,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Hard-delete an ai_device row (no soft-delete column today).

    RBAC is checked against whichever agent the device is currently bound
    to. Unbound devices are deletable by any authenticated user (there's
    nothing client-scoped to gate on). The bound client/person is never
    deleted. Per-device voice config and Chroma/RAG are cleared; the live
    XiaoZhi WebSocket is closed best-effort.
    """
    device = (
        await db.execute(select(AiDevice).where(AiDevice.id == device_id))
    ).scalar_one_or_none()
    if device is None:
        raise APIException(404, f"device {device_id} not found")

    if device.agent_id:
        await assert_can_access_agent(db, user, device.agent_id)

    mac = device.mac_address or ""
    previous_agent_id = device.agent_id

    try:
        from ..private_knowledge import revoke_agent_authorization, solid_agent_key

        await revoke_agent_authorization(db, solid_agent_key(device_id))
        await db.execute(delete(AiDevice).where(AiDevice.id == device_id))
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    await _best_effort_forget_device_runtime(mac, device_id)

    return {
        "deviceId": device_id,
        "eui": mac,
        "agentId": previous_agent_id,
        "deleted": True,
        "clientPreserved": True,
    }


@router.delete("/agent/{agent_id}", response_model=None)
async def delete_agent(
    agent_id: str,
    db: AsyncSession = Depends(get_db),
    _user: CurrentUser = Depends(require_root),
) -> dict[str, Any]:
    """Hard-delete a client (root only). Cascades:

      • cc_admin_client_access  — removes RBAC grants pointing at this agent
      • cc_revel_player_map      — removes stored Revel device-id mappings
      • cc_client_integration    — removes partner credentials (not Watchers)
      • cc_assessment_delivery_attempt / cc_assessment_delivery_job
      • cc_bridgingcare_delivery_attempt / cc_bridgingcare_delivery_job
      • cc_bridgingcare_companion_map
      • ai_medical_assessment    — removes triage rows
      • ai_agent_chat_history    — removes conversation rows
      • cc_virtual_agent_binding / cc_virtual_agent_message
                                 — removes links and virtual-agent turns
                                   where this client is either side
      • ai_device                — UNBINDS (sets agent_id=NULL) so the
                                   physical Watcher row survives and can be
                                   re-attached to another client
      • ai_agent                 — finally, deletes the client row itself

    All in one transaction. Devices intentionally survive — losing the
    physical hardware binding when a client row is removed would be
    surprising.
    """
    agent = (
        await db.execute(select(AiAgent).where(AiAgent.id == agent_id))
    ).scalar_one_or_none()
    if agent is None:
        raise APIException(404, f"client {agent_id} not found")

    name = agent.agent_name or "(unnamed)"

    try:
        # 1. count what we're touching, for the response payload
        device_count = (
            await db.execute(
                select(func.count()).select_from(AiDevice).where(AiDevice.agent_id == agent_id)
            )
        ).scalar_one() or 0
        chat_count = (
            await db.execute(
                select(func.count()).select_from(AiAgentChatHistory)
                .where(AiAgentChatHistory.agent_id == agent_id)
            )
        ).scalar_one() or 0
        assessment_count = (
            await db.execute(
                select(func.count()).select_from(AiMedicalAssessment)
                .where(AiMedicalAssessment.agent_id == agent_id)
            )
        ).scalar_one() or 0

        # 2. cascade deletes (RBAC grants, triage, history)
        await db.execute(
            delete(AdminClientAccess).where(AdminClientAccess.agent_id == agent_id)
        )
        await db.execute(
            delete(RevelPlayerMap).where(RevelPlayerMap.agent_id == agent_id)
        )
        await db.execute(
            delete(ClientIntegration).where(ClientIntegration.agent_id == agent_id)
        )
        job_ids = (
            await db.execute(
                select(CcAssessmentDeliveryJob.id).where(
                    CcAssessmentDeliveryJob.agent_id == agent_id
                )
            )
        ).scalars().all()
        if job_ids:
            await db.execute(
                delete(CcAssessmentDeliveryAttempt).where(
                    CcAssessmentDeliveryAttempt.job_id.in_(job_ids)
                )
            )
        await db.execute(
            delete(CcAssessmentDeliveryAttempt).where(
                CcAssessmentDeliveryAttempt.assessment_id.in_(
                    select(AiMedicalAssessment.id).where(
                        AiMedicalAssessment.agent_id == agent_id
                    )
                )
            )
        )
        await db.execute(
            delete(CcAssessmentDeliveryJob).where(
                CcAssessmentDeliveryJob.agent_id == agent_id
            )
        )
        bc_job_ids = (
            await db.execute(
                select(CcBridgingcareDeliveryJob.id).where(
                    CcBridgingcareDeliveryJob.agent_id == agent_id
                )
            )
        ).scalars().all()
        if bc_job_ids:
            await db.execute(
                delete(CcBridgingcareDeliveryAttempt).where(
                    CcBridgingcareDeliveryAttempt.job_id.in_(bc_job_ids)
                )
            )
        await db.execute(
            delete(CcBridgingcareDeliveryAttempt).where(
                CcBridgingcareDeliveryAttempt.assessment_id.in_(
                    select(AiMedicalAssessment.id).where(
                        AiMedicalAssessment.agent_id == agent_id
                    )
                )
            )
        )
        await db.execute(
            delete(CcBridgingcareDeliveryJob).where(
                CcBridgingcareDeliveryJob.agent_id == agent_id
            )
        )
        await db.execute(
            delete(CcBridgingcareCompanionMap).where(
                CcBridgingcareCompanionMap.agent_id == agent_id
            )
        )
        await db.execute(
            delete(AiMedicalAssessment).where(AiMedicalAssessment.agent_id == agent_id)
        )
        await db.execute(
            delete(AiAgentChatHistory).where(AiAgentChatHistory.agent_id == agent_id)
        )
        from ..private_knowledge import delete_client_private_knowledge

        await delete_client_private_knowledge(db, agent_id)
        await db.execute(
            delete(CcVirtualAgentMessage).where(
                (CcVirtualAgentMessage.client_id == agent_id)
                | (CcVirtualAgentMessage.virtual_agent_id == agent_id)
            )
        )
        await db.execute(
            delete(CcVirtualAgentBinding).where(
                (CcVirtualAgentBinding.client_id == agent_id)
                | (CcVirtualAgentBinding.virtual_agent_id == agent_id)
            )
        )

        # 3. unbind devices (don't delete — keep the physical Watcher rows)
        if device_count > 0:
            from sqlalchemy import update as _update
            await db.execute(
                _update(AiDevice).where(AiDevice.agent_id == agent_id).values(agent_id=None)
            )

        # 4. finally, delete the agent itself
        await db.execute(delete(AiAgent).where(AiAgent.id == agent_id))
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    return {
        "agentId": agent_id,
        "agentName": name,
        "deleted": True,
        "cascade": {
            "devicesUnbound": device_count,
            "chatRowsDeleted": chat_count,
            "assessmentsDeleted": assessment_count,
        },
    }


@router.get("/onboard/template", response_model=None)
async def onboard_template(
    _user: CurrentUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Empty defaults for the wizard form. The Next.js client fetches this
    once on mount rather than hard-coding the field shape so changes here
    don't require a frontend deploy."""
    return {
        "name": "",
        "dob": None,
        "age": None,
        "condition": "",
        "tags": [],
        "escalationPhrases": [
            "I fell",
            "chest pain",
            "I can't breathe",
            "I'm dizzy",
        ],
        "topicsToAvoid": [],
        "personaOverride": None,
        "personalityId": "sys_witty_tech_sidekick",
        "organizationId": None,
        "botName": None,
        "eui": None,
        "deviceAlias": None,
        "clientDeviceId": None,
        # Hints for the wizard — server-side authoritative so the UI doesn't
        # accept inputs the API will reject.
        "_hints": {
            "tagSuggestions": [
                "fall-risk",
                "mobility-aid",
                "low-sodium",
                "exercise-recommended",
                "diabetic",
                "memory-care",
                "post-op",
            ],
            "euiPattern": "12 or 16 hex chars (separators :/-/space allowed)",
        },
    }


# ---------- AI-assist: draft guardrails ----------

class DraftGuardrailsRequest(BaseModel):
    name: str
    age: int | None = None
    condition: str | None = None
    tags: list[str] = Field(default_factory=list)


class ClientPatchRequest(BaseModel):
    name: str | None = None
    systemPrompt: str | None = None
    botName: str | None = None
    dob: str | None = None
    age: int | None = None
    condition: str | None = None
    tags: list[str] | None = None
    escalationPhrases: list[str] | None = None
    topicsToAvoid: list[str] | None = None
    personaOverride: str | None = None
    personalityId: str | None = None
    organizationId: str | None = None


_GUARDRAIL_FALLBACK = {
    "personaOverride": "",
    "escalationPhrases": ["I need help", "Call my family"],
    "topicsToAvoid": ["medical diagnosis", "prescription advice"],
}


_GUARDRAIL_SYSTEM_PROMPT = (
    "You are an assistant that helps clinicians configure a soothing AI "
    "companion for an elderly client. Given a client's name, age, "
    "condition, and tags, produce a JSON object with three fields:\n"
    "  - personaOverride: 3-5 warm, plain-English sentences addressing the "
    "named client. Mention their condition gently if provided. Set the tone "
    "as calm, unhurried, and reassuring. No medical advice.\n"
    "  - escalationPhrases: a list of 3-6 short phrases (each <= 8 words) that, "
    "if the client says them, should trigger a caregiver alert. Tailor to "
    "the condition (e.g. fall-risk clients should include fall-related cues).\n"
    "  - topicsToAvoid: a list of 2-5 short topic labels the companion should "
    "steer away from (e.g. 'medical diagnosis', 'prescription dosage', "
    "'end-of-life decisions').\n"
    "Return ONLY a JSON object with exactly those three keys. No prose, no "
    "markdown fences."
)


def _build_guardrail_user_prompt(req: DraftGuardrailsRequest) -> str:
    parts = [f"Client name: {req.name}"]
    if req.age is not None:
        parts.append(f"Age: {req.age}")
    if req.condition and req.condition.strip():
        parts.append(f"Condition: {req.condition.strip()}")
    if req.tags:
        cleaned = [t.strip() for t in req.tags if t and t.strip()]
        if cleaned:
            parts.append("Tags: " + ", ".join(cleaned))
    return "\n".join(parts)


def _coerce_guardrail_payload(parsed: Any) -> dict[str, Any]:
    """Normalize the LLM's parsed JSON into the response shape, falling back
    to defaults for any missing/invalid field."""
    if not isinstance(parsed, dict):
        return dict(_GUARDRAIL_FALLBACK)

    persona = parsed.get("personaOverride") or parsed.get("persona_override") or ""
    if not isinstance(persona, str):
        persona = ""

    def _coerce_list(v: Any, default: list[str]) -> list[str]:
        if isinstance(v, list):
            out = [str(x).strip() for x in v if x is not None and str(x).strip()]
            return out or list(default)
        if isinstance(v, str) and v.strip():
            return [v.strip()]
        return list(default)

    return {
        "personaOverride": persona.strip(),
        "escalationPhrases": _coerce_list(
            parsed.get("escalationPhrases") or parsed.get("escalation_phrases"),
            _GUARDRAIL_FALLBACK["escalationPhrases"],
        ),
        "topicsToAvoid": _coerce_list(
            parsed.get("topicsToAvoid") or parsed.get("topics_to_avoid"),
            _GUARDRAIL_FALLBACK["topicsToAvoid"],
        ),
    }


@router.post("/agent/draft-guardrails", response_model=None)
async def draft_guardrails(
    payload: DraftGuardrailsRequest,
    _user: CurrentUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Generate a draft persona override + escalation phrases + topics to avoid
    via Ollama qwen2.5:7b. Used by the wizard's AI-assist button.

    On any LLM error or parse failure, returns a sensible static default so
    the wizard never blocks on a flaky model — the operator can always edit
    the fields by hand."""
    body = {
        "model": settings.ollama_triage_model,
        "messages": [
            {"role": "system", "content": _GUARDRAIL_SYSTEM_PROMPT},
            {"role": "user", "content": _build_guardrail_user_prompt(payload)},
        ],
        "format": "json",
        "stream": False,
        "options": {"num_predict": 600, "temperature": 0.4},
    }
    try:
        async with httpx.AsyncClient(timeout=25.0) as client:
            resp = await client.post(settings.ollama_url + "/api/chat", json=body)
        resp.raise_for_status()
        data = resp.json()
        content = (data.get("message") or {}).get("content") or ""
        if not content.strip():
            log.warning("draft-guardrails: empty Ollama content; using fallback")
            return dict(_GUARDRAIL_FALLBACK)
        # Tolerate the model wrapping its JSON in stray prose.
        first = content.find("{")
        last = content.rfind("}")
        if first < 0 or last <= first:
            log.warning("draft-guardrails: no JSON object in Ollama reply; fallback")
            return dict(_GUARDRAIL_FALLBACK)
        parsed = json.loads(content[first : last + 1])
        return _coerce_guardrail_payload(parsed)
    except (httpx.HTTPError, json.JSONDecodeError, ValueError) as exc:
        log.warning("draft-guardrails: Ollama call failed (%s); using fallback", exc)
        return dict(_GUARDRAIL_FALLBACK)


# ---------- PATCH /agent/{agent_id} — Edit Client modal ----------

@router.patch("/agent/{agent_id}", response_model=None)
async def patch_agent(
    agent_id: str,
    payload: ClientPatchRequest,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Update client identity, bot name, and structured profile/guardrails.

    Profile fields merge into ``ai_agent.profile_json`` so unknown keys and
    omitted fields are not erased. Integrations, devices, chat, and
    assessments are not touched.
    """
    await assert_can_access_agent(db, user, agent_id)

    provided = payload.model_fields_set
    name = payload.name.strip() if payload.name is not None else None
    system_prompt = payload.systemPrompt if payload.systemPrompt is not None else None
    bot_name_provided = "botName" in provided
    bot_name = _sanitize_bot_name(payload.botName) if bot_name_provided else None
    profile_keys_provided = [k for k in PROFILE_KEYS if k in provided]
    org_provided = "organizationId" in provided

    if (
        not name
        and system_prompt is None
        and not bot_name_provided
        and not profile_keys_provided
        and not org_provided
    ):
        raise APIException(
            400,
            "at least one editable client field is required",
        )
    if payload.name is not None and not name:
        raise APIException(400, "name cannot be blank")

    agent = (
        await db.execute(select(AiAgent).where(AiAgent.id == agent_id))
    ).scalar_one_or_none()
    if agent is None:
        raise APIException(404, f"agent {agent_id} not found")

    fields_changed: list[str] = []
    if name is not None and name != agent.agent_name:
        agent.agent_name = name
        fields_changed.append("name")
    if bot_name_provided and bot_name != agent.bot_name:
        agent.bot_name = bot_name
        fields_changed.append("botName")
    if org_provided:
        new_org = await resolve_organization_id(
            db,
            payload.organizationId,
            allow_inactive_id=agent.organization_id,
        )
        if new_org != agent.organization_id:
            agent.organization_id = new_org
            fields_changed.append("organizationId")

    rebuilt_prompt = False
    if profile_keys_provided or bot_name_provided or name is not None:
        existing = effective_profile(agent.profile_json, agent.system_prompt)
        patch = {k: getattr(payload, k) for k in profile_keys_provided}
        merged = merge_profile(existing, patch) if profile_keys_provided else existing
        if profile_keys_provided:
            dumped = dump_profile(merged)
            if dumped != (agent.profile_json or dump_profile({})):
                agent.profile_json = dumped
                fields_changed.extend(k for k in profile_keys_provided if k not in fields_changed)
        prompt_name = name or agent.agent_name or ""
        spoken = bot_name if bot_name_provided else agent.bot_name
        mapping = await personality_mapping(db, merged.get("personalityId"))
        new_prompt = build_system_prompt(
            name=prompt_name,
            profile=merged,
            assistant_name=spoken,
            personality=mapping,
        )
        if new_prompt != agent.system_prompt:
            agent.system_prompt = new_prompt
            fields_changed.append("systemPrompt")
        rebuilt_prompt = True

    if system_prompt is not None and not rebuilt_prompt and system_prompt != agent.system_prompt:
        agent.system_prompt = system_prompt
        fields_changed.append("systemPrompt")

    if fields_changed:
        agent.updater = user.id
        agent.updated_at = func.now()
        try:
            await db.commit()
        except Exception:
            await db.rollback()
            raise

    return {
        "agentId": agent_id,
        "updated": bool(fields_changed),
        "fields": fields_changed,
    }
