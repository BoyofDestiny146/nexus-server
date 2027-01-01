"""Device endpoints — port of the inherited Java DeviceController.

Mounted at /api by main.py; routes here own their /device/... or
/admin/device/... prefix individually because the dashboard splits between
the two namespaces.

Note: the W1-B bridge (SenseCAP Path E) has been removed. The
/device/unbound-recent endpoint that read careconnect-bridge.service journal
logs is gone. Device discovery is now handled via the watcher heartbeat API
under /api/v1/watcher/* (W1-A/XiaoZhi path only).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import CurrentUser, get_current_user, require_root
from ..db import get_db
from ..envelope import APIException
from ..device_personality import assign_device_personality, assignment_view
from ..device_registration import (
    DEVICE_CATEGORIES,
    category_label,
    display_companion_name,
    normalize_agent_name,
    normalize_category,
)
from ..models import AiAgent, AiDevice
from ..rbac import assert_can_access_agent
from ..watcher_device import get_watcher_device


router = APIRouter(tags=["device"])


# ---------- helpers ----------

def _last_connected_iso(value: datetime | str | None) -> str | None:
    """Serialize this MAC's last_connected_at as UTC with an explicit zone.

    XiaoZhi and the watcher heartbeat path store naive UTC. Emitting that
    value without ``Z`` makes the dashboard treat 13:22 UTC as 13:22 local,
    which shows a recent check-in as hours in the future.
    """
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        value = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    else:
        value = value.astimezone(timezone.utc)
    return value.isoformat().replace("+00:00", "Z")


def _device_row(
    dev: AiDevice,
    *,
    agent_name: str | None = None,
) -> dict[str, Any]:
    """Map an AiDevice ORM row to the camelCase shape the Vue dashboard
    expects (see dashboard/src/api/types.ts:DeviceRow). lastConnectedAt is
    this MAC's own last_connected_at, not another device's chat on the same
    client."""
    row: dict[str, Any] = {
        "id": dev.id,
        "macAddress": dev.mac_address,
        "clientDeviceId": dev.client_device_id,
        "agentId": dev.agent_id,
        "alias": dev.alias,
        "requestedName": getattr(dev, "requested_name", None),
        "companionName": display_companion_name(
            dev.alias, getattr(dev, "requested_name", None)
        ),
        "deviceCategory": getattr(dev, "device_category", None),
        "deviceCategoryLabel": category_label(getattr(dev, "device_category", None)),
        "categoryLocked": bool(getattr(dev, "category_locked", 0) or 0),
        "assigned": bool(dev.agent_id),
        "board": dev.board,
        "deviceType": dev.device_type,
        "firmwareType": dev.firmware_type,
        "lastConnectedAt": _last_connected_iso(dev.last_connected_at),
        "appVersion": dev.app_version,
        "autoUpdate": dev.auto_update,
    }
    if agent_name is not None:
        row["agentName"] = agent_name
    return row


# ---------- 1. GET /device/bind/{agentId} — list bound devices ----------

@router.get("/device/bind/{agent_id}", response_model=None)
async def list_devices_for_agent(
    agent_id: str,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    """List devices bound to the given agent. RBAC-scoped: admins see only
    agents granted via cc_admin_client_access; root sees all."""
    await assert_can_access_agent(db, user, agent_id)

    # MariaDB doesn't support `NULLS LAST` syntax — emulate with `IS NULL` first.
    rows = (
        await db.execute(
            select(AiDevice)
            .where(AiDevice.agent_id == agent_id)
            .order_by(
                AiDevice.last_connected_at.is_(None),
                AiDevice.last_connected_at.desc(),
            )
        )
    ).scalars().all()

    return [_device_row(d) for d in rows]


# ---------- 1b. GET /device/by-client-id/{client_device_id} — resolve by external id ----------

@router.get("/device/by-client-id/{client_device_id}", response_model=None)
async def get_device_by_client_id(
    client_device_id: str,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Resolve a device (and its bound patient) by the client's own external
    device id. RBAC-scoped: a non-root admin may only resolve devices bound to
    an agent they can access; an unbound device is root-only. The row is
    augmented with the bound agent's display name (left join on ai_agent)."""
    row = (
        await db.execute(
            select(AiDevice, AiAgent.agent_name)
            .select_from(AiDevice)
            .outerjoin(AiAgent, AiAgent.id == AiDevice.agent_id)
            .where(AiDevice.client_device_id == client_device_id)
        )
    ).first()

    if row is None:
        raise APIException(404, f"no device with clientDeviceId {client_device_id!r}")

    dev, agent_name = row
    if dev.agent_id:
        await assert_can_access_agent(db, user, dev.agent_id)
    elif not user.is_root:
        # Unbound device — only root may see devices not scoped to any agent.
        raise APIException(404, f"no device with clientDeviceId {client_device_id!r}")

    return _device_row(dev, agent_name=agent_name)


# ---------- 1c. PATCH /device/{device_id}/client-id — edit external id ----------

class ClientDeviceIdUpdate(BaseModel):
    # None or blank clears the id; column is VARCHAR(64).
    clientDeviceId: str | None = Field(None, max_length=64)


@router.patch("/device/{device_id}/client-id", response_model=None)
async def set_device_client_id(
    device_id: str,
    payload: ClientDeviceIdUpdate,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Set, change, or clear a device's client-supplied external id.
    RBAC-scoped like /device/by-client-id: a non-root admin may only edit
    devices bound to an agent they can access; unbound devices are root-only
    (masked as 404). A value already used by another device is a 409 — the
    by-client-id lookups assume the id resolves to a single device."""
    dev = (
        await db.execute(select(AiDevice).where(AiDevice.id == device_id))
    ).scalar_one_or_none()
    if dev is None:
        raise APIException(404, f"device {device_id} not found")

    if dev.agent_id:
        await assert_can_access_agent(db, user, dev.agent_id)
    elif not user.is_root:
        raise APIException(404, f"device {device_id} not found")

    value = (payload.clientDeviceId or "").strip() or None

    if value is not None:
        conflict = (
            await db.execute(
                select(AiDevice.id, AiDevice.mac_address)
                .where(
                    AiDevice.client_device_id == value,
                    AiDevice.id != device_id,
                )
            )
        ).first()
        if conflict is not None:
            raise APIException(
                409,
                f"clientDeviceId {value!r} is already assigned to device "
                f"{conflict.mac_address}",
                data={"deviceId": conflict.id, "macAddress": conflict.mac_address},
            )

    dev.client_device_id = value
    dev.updater = user.id
    dev.update_date = func.now()
    await db.commit()
    await db.refresh(dev)

    return _device_row(dev)


class DeviceIdentityUpdate(BaseModel):
    alias: str | None = Field(None, max_length=64)
    deviceCategory: str | None = Field(None, max_length=32)


@router.patch("/admin/device/{device_id}/identity", response_model=None)
async def set_device_identity(
    device_id: str,
    payload: DeviceIdentityUpdate,
    user: CurrentUser = Depends(require_root),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Administrator correction of companion display name and hardware category.

    ``alias`` is the assigned display name and is preserved across later
    device check-ins. Setting ``deviceCategory`` locks the category so
    registration metadata cannot silently change it. Does not bind an
    agent or grant Portal capabilities.
    """
    dev = (
        await db.execute(select(AiDevice).where(AiDevice.id == device_id))
    ).scalar_one_or_none()
    if dev is None:
        raise APIException(404, f"device {device_id} not found")

    if payload.alias is not None:
        raw = payload.alias.strip()
        current = (dev.alias or "").strip()
        if raw != current:
            if raw:
                name = normalize_agent_name(raw)
                if name is None:
                    raise APIException(400, "invalid device name")
                dev.alias = name
            else:
                dev.alias = None

    if payload.deviceCategory is not None:
        category = normalize_category(payload.deviceCategory)
        if category is None:
            raise APIException(
                400,
                "invalid device category",
                data={"supported": sorted(DEVICE_CATEGORIES)},
            )
        current_category = (dev.device_category or "").strip()
        if category != current_category or not dev.category_locked:
            dev.device_category = category
            dev.category_locked = 1

    dev.updater = user.id
    dev.update_date = func.now()
    await db.commit()
    await db.refresh(dev)
    return _device_row(dev)


# ---------- 1d. GET /device/unbound — Watchers not bound to any client ----------

@router.get("/device/unbound", response_model=None)
async def list_unbound_devices(
    _user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    """Return Watchers whose ``agent_id`` is NULL.

    The server applies this filter — callers must not assume the UI already
    dropped bound devices. Used by the client "Attach a Watcher" dropdown.
    The Devices page continues to list every Watcher via ``/admin/device/all``.
    """
    rows = (
        await db.execute(
            select(AiDevice)
            .where(AiDevice.agent_id.is_(None))
            .order_by(
                AiDevice.last_connected_at.is_(None),
                AiDevice.last_connected_at.desc(),
            )
            .limit(200)
        )
    ).scalars().all()
    return [_device_row(d) for d in rows]


# ---------- 2. GET /admin/device/all — root-only paged list ----------

@router.get("/admin/device/all", response_model=None)
async def list_all_devices(
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=200),
    keywords: str | None = Query(None),
    category: str | None = Query(None),
    _user: CurrentUser = Depends(require_root),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Root-only paged list across every device. `keywords` filters by
    mac_address LIKE OR alias LIKE OR requested_name LIKE. `category`
    filters stored hardware category. NULL historical categories match
    ``unknown``. Each row is augmented with the bound agent's display name
    via a left join on ai_agent."""
    base = select(AiDevice, AiAgent.agent_name).select_from(AiDevice).outerjoin(
        AiAgent, AiAgent.id == AiDevice.agent_id
    )
    count_base = select(func.count()).select_from(AiDevice)

    if keywords:
        like = f"%{keywords}%"
        cond = or_(
            AiDevice.mac_address.like(like),
            AiDevice.alias.like(like),
            AiDevice.requested_name.like(like),
        )
        base = base.where(cond)
        count_base = count_base.where(cond)

    category_key = None
    if category and category.strip():
        category_key = normalize_category(category)
        if category_key is None:
            raise APIException(
                400,
                "invalid device category",
                data={"supported": sorted(DEVICE_CATEGORIES)},
            )
    if category_key == "unknown":
        unknown_cond = or_(
            AiDevice.device_category.is_(None),
            AiDevice.device_category == "",
            AiDevice.device_category == "unknown",
        )
        base = base.where(unknown_cond)
        count_base = count_base.where(unknown_cond)
    elif category_key:
        base = base.where(AiDevice.device_category == category_key)
        count_base = count_base.where(AiDevice.device_category == category_key)

    total = (await db.execute(count_base)).scalar_one()

    offset = (page - 1) * limit
    rows = (
        await db.execute(
            base.order_by(
                AiDevice.last_connected_at.is_(None),
                AiDevice.last_connected_at.desc(),
            )
            .offset(offset)
            .limit(limit)
        )
    ).all()

    items = [
        _device_row(dev, agent_name=agent_name)
        for (dev, agent_name) in rows
    ]

    return {"list": items, "total": total, "page": page, "limit": limit}


# Note: GET /device/unbound-recent (bridge journal log scraper) was removed
# when the W1-B SenseCAP bridge was dropped. Device discovery now happens via
# the watcher heartbeat API (/api/v1/watcher/*) which uses the W1-A XiaoZhi
# path.


class DevicePersonalityUpdate(BaseModel):
    personalityId: str | None = None


async def _authorize_device_row(
    db: AsyncSession, user: CurrentUser, mac: str
) -> AiDevice:
    """Same RBAC as voice: bound device is scoped to its client; unbound is root-only."""
    if not user.is_root:
        dev = await get_watcher_device(db, mac)
        if dev is not None and dev.agent_id:
            await assert_can_access_agent(db, user, dev.agent_id)
        else:
            raise APIException(403, "not permitted for this device")
    dev = await get_watcher_device(db, mac)
    if dev is None:
        raise APIException(404, "device not found")
    return dev


@router.get("/device/{mac}/personality", response_model=None)
async def get_device_personality(
    mac: str,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Return this Watcher's Agent Personality assignment.

    ``personalityId`` is the device override when the library row is active.
    NULL means inherit the bound client's personality. Stored on ``ai_device``,
    never in ``voice_config.json``.
    """
    device = await _authorize_device_row(db, user, mac)
    return await assignment_view(db, device)


@router.put("/device/{mac}/personality", response_model=None)
async def set_device_personality(
    mac: str,
    payload: DevicePersonalityUpdate,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Set or clear a per-device Agent Personality override.

    Empty / null ``personalityId`` inherits the client. Does not write voice
    settings. Applies on the next XiaoZhi conversation session.
    """
    device = await _authorize_device_row(db, user, mac)
    return await assign_device_personality(db, device, payload.personalityId)
