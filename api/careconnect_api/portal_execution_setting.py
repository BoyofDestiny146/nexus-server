"""Persistent administrator setting for global Portal information execution.

The environment variable BRIDGINGCARE_PORTAL_INFORMATION_EXECUTE_ENABLED is the
deployment-level safety interlock. The administrator setting is the runtime
control. Live execution is ON only when both are true. Missing or invalid
administrator configuration fails closed.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import CcAgentPortalAuthorization, CcPortalExecutionAudit, CcPortalExecutionSetting
from .portal_information_http import (
    portal_information_execute_enabled,
    portal_information_secret,
    portal_information_url,
)

SETTING_KEY = "portal_information_execute"


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def environment_interlock_enabled() -> bool:
    """Deployment-level safety interlock. Missing or invalid values are OFF."""
    return bool(portal_information_execute_enabled())


def _row_enabled(row: CcPortalExecutionSetting | None) -> bool:
    if row is None:
        return False
    try:
        value = int(row.enabled)
    except (TypeError, ValueError):
        return False
    return value == 1


async def get_execution_setting(db: AsyncSession) -> CcPortalExecutionSetting | None:
    return (
        await db.execute(
            select(CcPortalExecutionSetting).where(CcPortalExecutionSetting.setting_key == SETTING_KEY)
        )
    ).scalar_one_or_none()


async def administrator_execution_enabled(db: AsyncSession) -> bool:
    return _row_enabled(await get_execution_setting(db))


async def portal_execution_runtime_enabled(db: AsyncSession) -> bool:
    """Actual runtime switch. Read on every request so changes need no restart."""
    return environment_interlock_enabled() and await administrator_execution_enabled(db)


def _async_bind(db: AsyncSession):
    bind = getattr(db, "bind", None)
    if bind is not None and hasattr(bind, "sync_engine"):
        return bind
    bind = db.get_bind()
    if hasattr(bind, "sync_engine"):
        return bind
    return None


def fresh_session_bind(db: AsyncSession):
    """Return an AsyncEngine that can open a second connection.

    SQLite StaticPool shares one connection. A nested session on that pool
    commits or rolls back the caller's transaction. Production MariaDB uses a
    pool of connections, so a separate session is the REPEATABLE READ recheck.
    """
    bind = _async_bind(db)
    if bind is None:
        return None
    pool = getattr(bind, "pool", None)
    if pool is None:
        pool = getattr(getattr(bind, "sync_engine", None), "pool", None)
    if pool is not None and pool.__class__.__name__ == "StaticPool":
        return None
    return bind


async def fresh_administrator_execution_enabled(db: AsyncSession) -> bool:
    """Committed read of the administrator setting.

    expire_on_commit=False and REPEATABLE READ can hide a concurrent disable
    from the request session. A separate session sees the latest committed row.
    """
    bind = fresh_session_bind(db)
    if bind is None:
        row = (
            await db.execute(
                select(CcPortalExecutionSetting)
                .where(CcPortalExecutionSetting.setting_key == SETTING_KEY)
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        return _row_enabled(row)
    from sqlalchemy.ext.asyncio import async_sessionmaker

    factory = async_sessionmaker(bind, expire_on_commit=True, class_=AsyncSession)
    async with factory() as fresh:
        return await administrator_execution_enabled(fresh)


async def fresh_portal_execution_runtime_enabled(db: AsyncSession) -> bool:
    return environment_interlock_enabled() and await fresh_administrator_execution_enabled(db)


async def set_administrator_execution(
    db: AsyncSession,
    *,
    enabled: bool,
    changed_by: int | None,
    changed_by_username: str | None,
) -> CcPortalExecutionSetting:
    row = await get_execution_setting(db)
    now = _now()
    flag = 1 if enabled else 0
    if row is None:
        row = CcPortalExecutionSetting(
            setting_key=SETTING_KEY,
            enabled=flag,
            updated_by=changed_by,
            updated_by_username=changed_by_username,
            updated_at=now,
        )
        db.add(row)
    else:
        row.enabled = flag
        row.updated_by = changed_by
        row.updated_by_username = changed_by_username
        row.updated_at = now
    db.add(
        CcPortalExecutionAudit(
            enabled=flag,
            changed_by=changed_by,
            changed_by_username=changed_by_username,
            created_at=now,
        )
    )
    await db.flush()
    return row


async def authorized_agent_count(db: AsyncSession) -> int:
    count = (
        await db.execute(
            select(func.count()).select_from(CcAgentPortalAuthorization).where(
                CcAgentPortalAuthorization.enabled == 1
            )
        )
    ).scalar_one()
    return int(count or 0)


async def bridgingcare_integration_view(db: AsyncSession) -> dict[str, Any]:
    """Settings view. Never returns credential values or resident information."""
    row = await get_execution_setting(db)
    administrator_enabled = _row_enabled(row)
    interlock = environment_interlock_enabled()
    runtime = interlock and administrator_enabled
    url = portal_information_url()
    credential_configured = bool(portal_information_secret())
    url_configured = bool(url)
    connection_status = "Configured" if url_configured and credential_configured else "Incomplete"
    authorized = await authorized_agent_count(db)
    return {
        "administratorEnabled": administrator_enabled,
        "environmentInterlockEnabled": interlock,
        "runtimeEnabled": runtime,
        "connectionStatus": connection_status,
        "urlConfigured": url_configured,
        "portalInformationUrl": url or None,
        "credentialConfigured": credential_configured,
        "livePostReady": bool(runtime and url_configured and credential_configured and authorized > 0),
        "authorizedAgentCount": authorized,
        "updatedAt": row.updated_at.isoformat() if row is not None and row.updated_at else None,
        "updatedBy": row.updated_by_username if row is not None else None,
        "inProgressPolicy": (
            "A live POST already sent may finish. New live requests are blocked "
            "as soon as runtime execution is OFF."
        ),
    }
