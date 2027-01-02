"""Administrator and internal Private Client Knowledge routes."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import CurrentUser, get_current_user
from ..db import get_db
from ..envelope import APIException
from ..models import AiDevice
from ..private_knowledge import (
    CATEGORIES,
    add_record,
    agent_authorization_view,
    delete_record,
    library_view,
    list_records,
    resolve_virtual_assignment,
    retrieve_for_solid_device,
    retrieve_for_virtual_agent,
    set_agent_authorization,
    set_library_flags,
    solid_agent_key,
    update_record,
    virtual_agent_key,
    AGENT_KIND_SOLID,
    AGENT_KIND_VIRTUAL,
)
from ..rbac import assert_can_access_agent
from .internal import require_internal_token

router = APIRouter(tags=["private-knowledge"])


class LibraryPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    compilationEnabled: bool | None = None


class RecordIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=160)
    content: str = Field(min_length=1, max_length=512)
    sourceType: str = Field(default="administrator_confirmed", max_length=64)
    sourceRef: str | None = Field(default=None, max_length=128)
    observedAt: datetime | None = None
    reviewStatus: str = Field(default="approved", max_length=32)
    visibility: str = Field(default="staff_only", max_length=32)


class RecordPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: str | None = Field(default=None, max_length=64)
    title: str | None = Field(default=None, max_length=160)
    content: str | None = Field(default=None, max_length=512)
    reviewStatus: str | None = Field(default=None, max_length=32)
    visibility: str | None = Field(default=None, max_length=32)
    status: str | None = Field(default=None, max_length=16)


class AuthorizationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool


class SearchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=2000)
    limit: int = Field(default=3, ge=1, le=3)


async def _require_admin_client(db: AsyncSession, user: CurrentUser, client_id: str) -> None:
    if not user.is_admin:
        raise APIException(403, "administrator required")
    await assert_can_access_agent(db, user, client_id)


@router.get("/agent/{client_id}/private-knowledge", response_model=None)
async def get_private_library(
    client_id: str,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    await _require_admin_client(db, user, client_id)
    try:
        library = await library_view(db, client_id)
    except ValueError as exc:
        raise APIException(404, str(exc)) from exc
    await db.commit()
    return {"library": library, "categories": list(CATEGORIES)}


@router.put("/agent/{client_id}/private-knowledge", response_model=None)
async def put_private_library(
    client_id: str,
    payload: LibraryPatch,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    await _require_admin_client(db, user, client_id)
    try:
        library = await set_library_flags(
            db,
            client_id,
            enabled=payload.enabled,
            compilation_enabled=payload.compilationEnabled,
        )
    except ValueError as exc:
        raise APIException(404, str(exc)) from exc
    await db.commit()
    return {"library": library, "categories": list(CATEGORIES)}


@router.get("/agent/{client_id}/private-knowledge/records", response_model=None)
async def get_private_records(
    client_id: str,
    category: str | None = Query(default=None),
    q: str | None = Query(default=None),
    companionOnly: bool = Query(default=False),
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    await _require_admin_client(db, user, client_id)
    records = await list_records(
        db, client_id, category=category, query=q, companion_only=companionOnly
    )
    library = await library_view(db, client_id)
    await db.commit()
    return {"library": library, "records": records, "categories": list(CATEGORIES)}


@router.post("/agent/{client_id}/private-knowledge/records", response_model=None)
async def post_private_record(
    client_id: str,
    payload: RecordIn,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    await _require_admin_client(db, user, client_id)
    try:
        record = await add_record(
            db,
            client_id,
            category=payload.category,
            title=payload.title,
            content=payload.content,
            source_type=payload.sourceType,
            source_ref=payload.sourceRef,
            observed_at=payload.observedAt,
            review_status=payload.reviewStatus,
            visibility=payload.visibility,
        )
    except ValueError as exc:
        raise APIException(400, str(exc)) from exc
    await db.commit()
    return record


@router.patch("/agent/{client_id}/private-knowledge/records/{knowledge_id}", response_model=None)
async def patch_private_record(
    client_id: str,
    knowledge_id: str,
    payload: RecordPatch,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    await _require_admin_client(db, user, client_id)
    patch = {key: value for key, value in payload.model_dump().items() if value is not None}
    try:
        record = await update_record(db, client_id, knowledge_id, patch)
    except ValueError as exc:
        raise APIException(400, str(exc)) from exc
    await db.commit()
    return record


@router.delete("/agent/{client_id}/private-knowledge/records/{knowledge_id}", response_model=None)
async def remove_private_record(
    client_id: str,
    knowledge_id: str,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    await _require_admin_client(db, user, client_id)
    try:
        await delete_record(db, client_id, knowledge_id)
    except ValueError as exc:
        raise APIException(404, str(exc)) from exc
    await db.commit()
    return {"deleted": True, "knowledgeId": knowledge_id}


@router.get("/device/{device_id}/private-knowledge-authorization", response_model=None)
async def get_solid_authorization(
    device_id: str,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    if not user.is_admin:
        raise APIException(403, "administrator required")
    device = await db.get(AiDevice, device_id)
    if device is None:
        raise APIException(404, "device not found")
    if device.agent_id:
        await assert_can_access_agent(db, user, device.agent_id)
    view = await agent_authorization_view(
        db,
        agent_key=solid_agent_key(device.id),
        agent_kind=AGENT_KIND_SOLID,
        client_id=device.agent_id,
    )
    await db.commit()
    return view


@router.put("/device/{device_id}/private-knowledge-authorization", response_model=None)
async def put_solid_authorization(
    device_id: str,
    payload: AuthorizationIn,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    if not user.is_admin:
        raise APIException(403, "administrator required")
    device = await db.get(AiDevice, device_id)
    if device is None:
        raise APIException(404, "device not found")
    if not device.agent_id:
        raise APIException(400, "unassigned Agents cannot use private client knowledge")
    await assert_can_access_agent(db, user, device.agent_id)
    view = await set_agent_authorization(
        db,
        agent_key=solid_agent_key(device.id),
        agent_kind=AGENT_KIND_SOLID,
        client_id=device.agent_id,
        enabled=payload.enabled,
        user_id=user.id,
    )
    await db.commit()
    return view


@router.get("/agent/{agent_id}/private-knowledge-authorization", response_model=None)
async def get_virtual_authorization(
    agent_id: str,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    if not user.is_admin:
        raise APIException(403, "administrator required")
    binding, _agent, client = await resolve_virtual_assignment(db, agent_id)
    client_id = client.id if client is not None else None
    if client_id:
        await assert_can_access_agent(db, user, client_id)
    else:
        await assert_can_access_agent(db, user, agent_id)
    view = await agent_authorization_view(
        db,
        agent_key=virtual_agent_key(agent_id),
        agent_kind=AGENT_KIND_VIRTUAL,
        client_id=client_id,
    )
    view["assigned"] = binding is not None
    await db.commit()
    return view


@router.put("/agent/{agent_id}/private-knowledge-authorization", response_model=None)
async def put_virtual_authorization(
    agent_id: str,
    payload: AuthorizationIn,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    if not user.is_admin:
        raise APIException(403, "administrator required")
    binding, _agent, client = await resolve_virtual_assignment(db, agent_id)
    if binding is None or client is None:
        raise APIException(400, "unassigned Agents cannot use private client knowledge")
    await assert_can_access_agent(db, user, client.id)
    view = await set_agent_authorization(
        db,
        agent_key=virtual_agent_key(agent_id),
        agent_kind=AGENT_KIND_VIRTUAL,
        client_id=client.id,
        enabled=payload.enabled,
        user_id=user.id,
    )
    await db.commit()
    return view


@router.post(
    "/internal/device/{mac}/private-knowledge-search",
    response_model=None,
    dependencies=[Depends(require_internal_token)],
)
async def internal_solid_private_search(
    mac: str,
    payload: SearchIn,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    result = await retrieve_for_solid_device(db, mac, payload.query, payload.limit)
    await db.commit()
    return {
        "allowed": result.get("allowed"),
        "reason": result.get("reason"),
        "clientId": result.get("clientId"),
        "resultCount": len(result.get("results") or []),
        "results": result.get("results") or [],
    }


@router.post(
    "/internal/agent/{agent_id}/private-knowledge-search",
    response_model=None,
    dependencies=[Depends(require_internal_token)],
)
async def internal_virtual_private_search(
    agent_id: str,
    payload: SearchIn,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    result = await retrieve_for_virtual_agent(db, agent_id, payload.query, payload.limit)
    await db.commit()
    return {
        "allowed": result.get("allowed"),
        "reason": result.get("reason"),
        "clientId": result.get("clientId"),
        "resultCount": len(result.get("results") or []),
        "results": result.get("results") or [],
    }
