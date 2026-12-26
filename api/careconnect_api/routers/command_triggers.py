"""Admin Command Trigger Library and internal voice evaluation."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import CurrentUser, require_root
from ..command_trigger import (
    add_approved_command,
    approved_commands,
    create_trigger,
    delete_trigger,
    evaluate_utterance,
    list_history,
    list_triggers,
    public_trigger,
    get_trigger,
    update_trigger,
)
from ..db import get_db
from ..envelope import APIException
from .internal import require_internal_token

router = APIRouter(tags=["command-triggers"])


class TriggerIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=512)
    phrases: list[str] = Field(min_length=1)
    matchingMethod: str = Field(min_length=1, max_length=16)
    integration: str = Field(default="revel", max_length=32)
    commandName: str = Field(min_length=1, max_length=64)
    arguments: dict[str, Any] | str | None = None
    agentId: str = Field(min_length=1, max_length=32)
    deviceMac: str | None = Field(default=None, max_length=32)
    targetDisplay: str | None = Field(default=None, max_length=64)
    spokenResponse: str | None = Field(default=None, max_length=240)
    priority: int = 0
    cooldownSeconds: int = Field(default=0, ge=0, le=86400)
    enabled: bool = True


class TriggerPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=128)
    description: str | None = Field(default=None, max_length=512)
    phrases: list[str] | None = None
    matchingMethod: str | None = Field(default=None, max_length=16)
    integration: str | None = Field(default=None, max_length=32)
    commandName: str | None = Field(default=None, max_length=64)
    arguments: dict[str, Any] | str | None = None
    agentId: str | None = Field(default=None, max_length=32)
    deviceMac: str | None = Field(default=None, max_length=32)
    targetDisplay: str | None = Field(default=None, max_length=64)
    spokenResponse: str | None = Field(default=None, max_length=240)
    priority: int | None = None
    cooldownSeconds: int | None = Field(default=None, ge=0, le=86400)
    enabled: bool | None = None


class TestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    utterance: str = Field(min_length=1, max_length=1024)
    agentId: str = Field(min_length=1, max_length=32)
    deviceMac: str | None = Field(default=None, max_length=32)
    dryRun: bool = True
    triggerId: int | None = None


class ApproveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    integration: str = Field(default="revel", max_length=32)
    commandName: str = Field(min_length=1, max_length=64)


class VoiceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    utterance: str = Field(min_length=1, max_length=1024)
    agentId: str = Field(min_length=1, max_length=32)
    deviceMac: str | None = Field(default=None, max_length=32)


def _bad(exc: Exception) -> APIException:
    return APIException(400, str(exc))


@router.get("/admin/command-triggers", response_model=None)
async def admin_list_triggers(
    q: str | None = Query(default=None),
    integration: str | None = Query(default=None),
    agentId: str | None = Query(default=None),
    deviceMac: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    _user: CurrentUser = Depends(require_root),
) -> dict[str, Any]:
    items = await list_triggers(
        db, query=q, integration=integration, agent_id=agentId, device_mac=deviceMac
    )
    return {"list": items, "total": len(items)}


@router.get("/admin/command-triggers/meta", response_model=None)
async def admin_trigger_meta(
    db: AsyncSession = Depends(get_db),
    _user: CurrentUser = Depends(require_root),
) -> dict[str, Any]:
    return {
        "integrations": ["revel"],
        "matchingMethods": ["exact", "keyword", "ai_intent"],
        "commands": await approved_commands(db, "revel"),
        "laterIntegrations": ["homey", "plugs", "lighting", "bridgingcare", "mcp", "reminders"],
    }


@router.post("/admin/command-triggers", response_model=None)
async def admin_create_trigger(
    payload: TriggerIn,
    db: AsyncSession = Depends(get_db),
    _user: CurrentUser = Depends(require_root),
) -> dict[str, Any]:
    try:
        return await create_trigger(db, payload.model_dump())
    except ValueError as exc:
        raise _bad(exc) from exc


@router.put("/admin/command-triggers/{trigger_id}", response_model=None)
async def admin_update_trigger(
    trigger_id: int,
    payload: TriggerPatch,
    db: AsyncSession = Depends(get_db),
    _user: CurrentUser = Depends(require_root),
) -> dict[str, Any]:
    try:
        data = {k: v for k, v in payload.model_dump().items() if v is not None}
        return await update_trigger(db, trigger_id, data)
    except KeyError as exc:
        raise APIException(404, "trigger not found") from exc
    except ValueError as exc:
        raise _bad(exc) from exc


@router.delete("/admin/command-triggers/{trigger_id}", response_model=None)
async def admin_delete_trigger(
    trigger_id: int,
    db: AsyncSession = Depends(get_db),
    _user: CurrentUser = Depends(require_root),
) -> dict[str, Any]:
    try:
        await delete_trigger(db, trigger_id)
    except KeyError as exc:
        raise APIException(404, "trigger not found") from exc
    return {"deleted": True, "id": trigger_id}


@router.post("/admin/command-triggers/approved", response_model=None)
async def admin_approve_command(
    payload: ApproveIn,
    db: AsyncSession = Depends(get_db),
    _user: CurrentUser = Depends(require_root),
) -> dict[str, Any]:
    try:
        return await add_approved_command(db, payload.integration, payload.commandName)
    except ValueError as exc:
        raise _bad(exc) from exc


@router.post("/admin/command-triggers/test", response_model=None)
async def admin_test_trigger(
    payload: TestIn,
    db: AsyncSession = Depends(get_db),
    _user: CurrentUser = Depends(require_root),
) -> dict[str, Any]:
    if payload.triggerId:
        row = await get_trigger(db, payload.triggerId)
        if row is None:
            raise APIException(404, "trigger not found")
        item = public_trigger(row)
        payload_agent = item["agentId"]
        payload_mac = payload.deviceMac or item.get("deviceMac")
    else:
        payload_agent = payload.agentId
        payload_mac = payload.deviceMac
    return await evaluate_utterance(
        db,
        utterance=payload.utterance,
        agent_id=payload_agent,
        device_mac=payload_mac,
        source="admin_test",
        dry_run=payload.dryRun,
        execute=True,
    )


@router.get("/admin/command-triggers/history", response_model=None)
async def admin_trigger_history(
    limit: int = Query(default=50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    _user: CurrentUser = Depends(require_root),
) -> dict[str, Any]:
    items = await list_history(db, limit=limit)
    return {"list": items, "total": len(items)}


@router.post(
    "/internal/command-triggers/evaluate",
    response_model=None,
    dependencies=[Depends(require_internal_token)],
)
async def internal_evaluate_trigger(
    payload: VoiceIn,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    return await evaluate_utterance(
        db,
        utterance=payload.utterance,
        agent_id=payload.agentId,
        device_mac=payload.deviceMac,
        source="voice",
        dry_run=False,
        execute=True,
    )
