"""Map the server-side Revel file config onto the client Integration page.

The Revel Integration drawer reads ``cc_client_integration``. The live Nexus
connector uses ``/run/secrets/revel-api-key`` and the MAC association file.
When an agent owns an associated Watcher, the page must report that setup.
Secrets are never returned.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import AiDevice
from .revel_config import empty_meta, public_meta
from .revel_nexus import (
    configuration_status,
    list_authorized_devices,
    load_device_map,
    normalize_mac,
)
from .revel_status import device_key_for


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


async def associated_player_for_agent(db: AsyncSession, agent_id: str) -> dict[str, str] | None:
    mapping = load_device_map()
    if not mapping:
        return None
    rows = (
        await db.execute(select(AiDevice.mac_address).where(AiDevice.agent_id == agent_id))
    ).scalars().all()
    for raw in rows:
        mac = normalize_mac(raw)
        if mac and mac in mapping:
            return {"nexusMac": mac, "revelDeviceId": mapping[mac]}
    return None


async def file_revel_overlay_for_agent(
    db: AsyncSession, agent_id: str
) -> dict[str, Any] | None:
    """Public Integration payload from the file-based connector, or None."""
    cfg = configuration_status()
    if not cfg.get("apiKeyConfigured") or not cfg.get("authorizedPlayerConfigured"):
        return None
    association = await associated_player_for_agent(db, agent_id)
    if association is None:
        return None
    player_id = association["revelDeviceId"]
    if player_id != cfg.get("authorizedPlayerId"):
        return None

    devices: list[dict[str, Any]] = []
    device_name = player_id
    online: bool | None = None
    last_ok: str | None = None
    try:
        listed = await list_authorized_devices()
        devices = listed
        last_ok = _now_iso()
        for item in listed:
            if item.get("id") == player_id:
                device_name = str(item.get("name") or player_id)
                if isinstance(item.get("isOnline"), bool):
                    online = item["isOnline"]
                break
    except Exception:
        devices = []

    meta = empty_meta()
    meta["deviceId"] = player_id
    meta["deviceName"] = device_name
    meta["discoveredDevices"] = devices
    meta["lastDiscoverAt"] = last_ok
    public = public_meta(meta)
    public["executeEnabled"] = bool(cfg.get("executeEnabled"))
    return {
        "provider": "revel",
        "label": "Revel",
        "status": "connected",
        "connected": True,
        "apiKeyConfigured": True,
        "secretHint": None,
        "maskedKey": None,
        "createdAt": None,
        "updatedAt": last_ok,
        "nexusMac": association["nexusMac"],
        "deviceOnline": online,
        **public,
    }


async def apply_file_revel_status(
    db: AsyncSession, agent_id: str, payload: dict[str, Any]
) -> dict[str, Any]:
    """Fill mapped-player fields on discussion status from the file association."""
    if payload.get("device"):
        return payload
    overlay = await file_revel_overlay_for_agent(db, agent_id)
    if overlay is None:
        return payload
    device_id = overlay.get("deviceId")
    device_name = overlay.get("deviceName")
    online = overlay.get("deviceOnline")
    status = "online" if online is True else "offline" if online is False else "unknown"
    payload = dict(payload)
    payload["device"] = {"id": device_id, "name": device_name, "status": status}
    payload["deviceKey"] = device_key_for(device_name, device_id)
    payload["revelExecuteEnabled"] = bool(overlay.get("executeEnabled"))
    return payload
