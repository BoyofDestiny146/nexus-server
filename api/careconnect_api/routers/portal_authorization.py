"""Root-only Portal execution authorization and temporary synthetic association."""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import CurrentUser, require_root
from ..db import get_db
from ..envelope import APIException
from ..portal_authorization import (
    association_view,
    authorization_view,
    create_test_association,
    get_authorization_row,
    get_test_association,
    portal_configuration_view,
    remove_test_association,
    set_portal_execute_authorization,
)

router = APIRouter(tags=["portal-authorization"])


class AuthorizationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool


class AssociationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    companionId: str = Field(min_length=1, max_length=64)
    accountId: str | None = Field(default=None, max_length=64)
    clientId: str | None = Field(default=None, max_length=64)
    designatedDeviceMac: str | None = Field(default=None, max_length=50)
    authorized: bool
    expiresAt: datetime | None = None


@router.get("/agent/{agent_id}/portal-configuration", response_model=None)
async def get_portal_configuration(
    agent_id: str,
    db: AsyncSession = Depends(get_db),
    _root: CurrentUser = Depends(require_root),
):
    return await portal_configuration_view(db, agent_id)


@router.get("/agent/{agent_id}/portal-authorization", response_model=None)
async def get_portal_authorization(
    agent_id: str,
    db: AsyncSession = Depends(get_db),
    _root: CurrentUser = Depends(require_root),
):
    row = await get_authorization_row(db, agent_id)
    return authorization_view(agent_id, row)


@router.put("/agent/{agent_id}/portal-authorization", response_model=None)
async def put_portal_authorization(
    agent_id: str,
    payload: AuthorizationIn,
    db: AsyncSession = Depends(get_db),
    root: CurrentUser = Depends(require_root),
):
    row = await set_portal_execute_authorization(
        db, agent_id=agent_id, enabled=payload.enabled, authorized_by=root.id
    )
    await db.commit()
    return authorization_view(agent_id, row)


@router.get("/agent/{agent_id}/portal-test-association", response_model=None)
async def get_portal_test_association(
    agent_id: str,
    db: AsyncSession = Depends(get_db),
    _root: CurrentUser = Depends(require_root),
):
    return association_view(await get_test_association(db, agent_id))


@router.post("/agent/{agent_id}/portal-test-association", response_model=None)
async def post_portal_test_association(
    agent_id: str,
    payload: AssociationIn,
    db: AsyncSession = Depends(get_db),
    root: CurrentUser = Depends(require_root),
):
    row = await create_test_association(
        db,
        agent_id=agent_id,
        companion_id=payload.companionId,
        account_id=payload.accountId,
        client_id=payload.clientId,
        designated_device_mac=payload.designatedDeviceMac,
        authorized=payload.authorized,
        expires_at=payload.expiresAt,
        created_by=root.id,
    )
    await db.commit()
    return association_view(row)


@router.delete("/agent/{agent_id}/portal-test-association", response_model=None)
async def delete_portal_test_association(
    agent_id: str,
    db: AsyncSession = Depends(get_db),
    _root: CurrentUser = Depends(require_root),
):
    removed = await remove_test_association(db, agent_id)
    if not removed:
        raise APIException(404, "temporary synthetic association not found")
    await db.commit()
    return {"removed": True, "agentId": agent_id}
