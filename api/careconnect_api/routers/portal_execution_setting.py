"""Root-only global Portal execution administration."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import CurrentUser, require_root
from ..db import get_db
from ..portal_execution_setting import bridgingcare_integration_view, set_administrator_execution

router = APIRouter(tags=["portal-execution-setting"])


class ExecutionSettingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool


@router.get("/settings/bridgingcare-portal-execution", response_model=None)
async def get_bridgingcare_portal_execution(
    db: AsyncSession = Depends(get_db),
    _root: CurrentUser = Depends(require_root),
):
    return await bridgingcare_integration_view(db)


@router.put("/settings/bridgingcare-portal-execution", response_model=None)
async def put_bridgingcare_portal_execution(
    payload: ExecutionSettingIn,
    db: AsyncSession = Depends(get_db),
    root: CurrentUser = Depends(require_root),
):
    await set_administrator_execution(
        db,
        enabled=payload.enabled,
        changed_by=root.id,
        changed_by_username=root.username,
    )
    await db.commit()
    return await bridgingcare_integration_view(db)
