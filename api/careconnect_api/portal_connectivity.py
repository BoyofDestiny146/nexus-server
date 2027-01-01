"""Deterministic Portal connectivity answers. No LLM. No live POST."""
from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from .portal_authorization import authorization_view, get_authorization_row, resolve_portal_mapping
from .portal_execution_setting import (
    administrator_execution_enabled,
    environment_interlock_enabled,
    portal_execution_runtime_enabled,
)
from .portal_information_http import portal_information_secret, portal_information_url


def connectivity_speech(
    *,
    authorized: bool,
    mapped: bool,
    configured: bool,
    administrator_enabled: bool,
    interlock_enabled: bool,
    runtime_enabled: bool,
) -> str:
    if not configured:
        return (
            "Portal information is not configured on this Nexus install. "
            "I have not retrieved a Portal reading."
        )
    if not authorized:
        return (
            "This Agent is not authorized for Portal information. "
            "I have not retrieved a Portal reading."
        )
    if not mapped:
        return (
            "This Agent is authorized, but the resident mapping is not verified. "
            "I have not retrieved a Portal reading."
        )
    if not runtime_enabled:
        if not administrator_enabled:
            return (
                "Portal access is configured for this Agent, but live Portal retrieval is turned off. "
                "I have not retrieved a Portal reading."
            )
        if not interlock_enabled:
            return (
                "Portal access is configured for this Agent, but the deployment interlock is off. "
                "I have not retrieved a Portal reading."
            )
        return (
            "Portal access is configured for this Agent, but live retrieval is not available right now. "
            "I have not retrieved a Portal reading."
        )
    return (
        "Portal access is configured for this Agent and live retrieval is enabled. "
        "I have not retrieved a Portal reading on this question."
    )


async def portal_connectivity_status(
    db: AsyncSession,
    agent_id: str,
    *,
    device_mac: str | None = None,
) -> dict[str, Any]:
    auth = authorization_view(agent_id, await get_authorization_row(db, agent_id))
    mapped, _mapping_reason = await resolve_portal_mapping(db, agent_id, device_mac=device_mac)
    configured = bool(portal_information_url()) and bool(portal_information_secret())
    administrator_enabled = await administrator_execution_enabled(db)
    interlock_enabled = environment_interlock_enabled()
    runtime_enabled = await portal_execution_runtime_enabled(db)
    authorized = bool(auth.get("enabled"))
    mapped_ok = mapped is not None
    speech = connectivity_speech(
        authorized=authorized,
        mapped=mapped_ok,
        configured=configured,
        administrator_enabled=administrator_enabled,
        interlock_enabled=interlock_enabled,
        runtime_enabled=runtime_enabled,
    )
    return {
        "authorized": authorized,
        "mapped": mapped_ok,
        "configured": configured,
        "administratorEnabled": administrator_enabled,
        "interlockEnabled": interlock_enabled,
        "runtimeEnabled": runtime_enabled,
        "retrieved": False,
        "spokenResponse": speech,
    }
