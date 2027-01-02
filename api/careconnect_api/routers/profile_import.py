"""Read-only administration and internal First Encounter / profile import routes."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import CurrentUser, get_current_user
from ..db import get_db
from ..envelope import APIException
from ..first_encounter import (
    first_encounter_admin_view,
    mark_introduction_delivered,
    mark_introduction_queued,
    prepare_first_encounter_turn,
)
from ..models import AiDevice
from ..personal_profile_import import (
    profile_import_status_for_client,
    sync_client_profile,
)
from ..private_knowledge import resolve_solid_assignment, resolve_virtual_assignment
from ..rbac import assert_can_access_agent
from .internal import require_internal_token

router = APIRouter(tags=["profile-import"])


class EncounterTurnIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    utterance: str = Field(default="", max_length=1024)
    companionName: str = Field(default="", max_length=64)
    triggerHandled: bool = False
    connectionOnly: bool = False


async def _admin_client_view(
    db: AsyncSession, user: CurrentUser, client_id: str | None
) -> dict[str, Any]:
    if not user.is_admin:
        raise APIException(403, "administrator required")
    if not client_id:
        return {
            "clientAssociation": None,
            "associationStatus": "unassigned",
            "importStatus": "not_imported",
            "importedRevision": None,
            "lastSynchronization": None,
            "firstEncounterStatus": "pending",
        }
    await assert_can_access_agent(db, user, client_id)
    try:
        view = await first_encounter_admin_view(db, client_id)
    except ValueError as exc:
        raise APIException(404, str(exc)) from exc
    await db.commit()
    return view


@router.get("/device/{device_id}/profile-import-status", response_model=None)
async def get_solid_profile_import_status(
    device_id: str,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    device = await db.get(AiDevice, device_id)
    if device is None:
        raise APIException(404, "device not found")
    return await _admin_client_view(db, user, device.agent_id)


@router.get("/agent/{agent_id}/profile-import-status", response_model=None)
async def get_agent_profile_import_status(
    agent_id: str,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    binding, agent, client = await resolve_virtual_assignment(db, agent_id)
    if binding is not None and client is not None:
        return await _admin_client_view(db, user, client.id)
    if agent is None:
        raise APIException(404, "agent not found")
    return await _admin_client_view(db, user, None)


@router.post(
    "/internal/device/{mac}/profile-import-sync",
    response_model=None,
    dependencies=[Depends(require_internal_token)],
)
async def internal_solid_profile_sync(
    mac: str,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    _device, client = await resolve_solid_assignment(db, mac)
    if client is None:
        return {"ok": False, "reason": "unassigned", "usable": False}
    result = await sync_client_profile(db, client.id, reason="connection")
    await db.commit()
    return {
        "ok": result.get("ok"),
        "reason": result.get("reason"),
        "usable": result.get("usable"),
        "importStatus": (result.get("state") or {}).get("importStatus"),
        "importedRevision": (result.get("state") or {}).get("importedRevision"),
        "firstEncounterStatus": (result.get("state") or {}).get("firstEncounterStatus"),
    }


@router.post(
    "/internal/device/{mac}/first-encounter-turn",
    response_model=None,
    dependencies=[Depends(require_internal_token)],
)
async def internal_solid_first_encounter_turn(
    mac: str,
    payload: EncounterTurnIn,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    device, client = await resolve_solid_assignment(db, mac)
    if client is None:
        return {"active": False, "reason": "unassigned", "status": "pending", "instructions": ""}
    companion_name = ""
    if device is not None:
        companion_name = (device.alias or device.requested_name or "").strip()
    result = await prepare_first_encounter_turn(
        db,
        client_id=client.id,
        utterance=payload.utterance,
        companion_name=payload.companionName or companion_name,
        trigger_handled=payload.triggerHandled,
        connection_only=payload.connectionOnly,
    )
    await db.commit()
    return result


@router.post(
    "/internal/device/{mac}/first-encounter-queued",
    response_model=None,
    dependencies=[Depends(require_internal_token)],
)
async def internal_solid_first_encounter_queued(
    mac: str,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    _device, client = await resolve_solid_assignment(db, mac)
    if client is None:
        return {"status": "pending", "completed": False}
    result = await mark_introduction_queued(db, client.id)
    await db.commit()
    return result


@router.post(
    "/internal/device/{mac}/first-encounter-delivered",
    response_model=None,
    dependencies=[Depends(require_internal_token)],
)
async def internal_solid_first_encounter_delivered(
    mac: str,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    _device, client = await resolve_solid_assignment(db, mac)
    if client is None:
        return {"status": "pending", "completed": False}
    result = await mark_introduction_delivered(db, client.id)
    await db.commit()
    return result


@router.post(
    "/internal/agent/{agent_id}/first-encounter-turn",
    response_model=None,
    dependencies=[Depends(require_internal_token)],
)
async def internal_virtual_first_encounter_turn(
    agent_id: str,
    payload: EncounterTurnIn,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    binding, agent, client = await resolve_virtual_assignment(db, agent_id)
    if binding is None or client is None:
        return {"active": False, "reason": "unassigned", "status": "pending", "instructions": ""}
    companion_name = (agent.bot_name or agent.agent_name or "") if agent is not None else ""
    result = await prepare_first_encounter_turn(
        db,
        client_id=client.id,
        utterance=payload.utterance,
        companion_name=payload.companionName or companion_name,
        trigger_handled=payload.triggerHandled,
        connection_only=payload.connectionOnly,
    )
    await db.commit()
    return result
