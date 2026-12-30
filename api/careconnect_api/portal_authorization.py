"""Per-Agent Portal execution authorization and temporary synthetic association.

The global execute switch remains the master safety control. Runtime live
execution is ON only when the deployment interlock and the administrator
setting are both true. Live POST also requires an explicit per-Agent
authorization. Trigger Library bind or copy never grants that authorization.

A temporary synthetic association does not overwrite the resident companion
map. If the association is present and invalid, Portal requests fail closed
and never fall back to real resident data.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .bridgingcare_events import portal_mapping_for_agent
from .bridgingcare_mapping import canonical_uuid, is_stored_companion_id, is_uuid
from .envelope import APIException
from .models import (
    AiAgent,
    AiDevice,
    CcAgentPortalAuthorization,
    CcBridgingcareCompanionMap,
    CcPortalTestAssociation,
    CcVirtualAgentBinding,
)
from .portal_execution_setting import portal_execution_runtime_enabled
from .portal_information_http import (
    portal_information_secret,
    portal_information_url,
)

SYNTHETIC_COMPANION_PREFIX = "Nx-SYNTH-"
ASSOCIATION_MAX_TTL = timedelta(hours=24)
STAGING_MARKERS = ("/staging", "staging.")


@dataclass(frozen=True)
class PortalMappingView:
    companion_id: str
    account_id: str
    client_id: str
    source: str


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _normalize_mac(value: str | None) -> str | None:
    raw = str(value or "").strip().upper()
    return raw or None


def is_synthetic_companion_id(value: str | None) -> bool:
    raw = str(value or "").strip()
    return raw.startswith(SYNTHETIC_COMPANION_PREFIX) and is_stored_companion_id(raw)


def portal_url_is_staging(url: str | None = None) -> bool:
    dest = (url if url is not None else portal_information_url()).strip().lower()
    if not dest:
        return False
    return any(marker in dest for marker in STAGING_MARKERS)


async def portal_execute_authorized(
    db: AsyncSession, agent_id: str, *, refresh: bool = False
) -> bool:
    stmt = select(CcAgentPortalAuthorization).where(CcAgentPortalAuthorization.agent_id == agent_id)
    if refresh:
        stmt = stmt.execution_options(populate_existing=True)
    row = (await db.execute(stmt)).scalar_one_or_none()
    return bool(row is not None and int(row.enabled or 0) == 1)


async def fresh_portal_execute_authorized(db: AsyncSession, agent_id: str) -> bool:
    from .portal_execution_setting import fresh_session_bind

    bind = fresh_session_bind(db)
    if bind is None:
        return await portal_execute_authorized(db, agent_id, refresh=True)
    from sqlalchemy.ext.asyncio import async_sessionmaker

    factory = async_sessionmaker(bind, expire_on_commit=True, class_=AsyncSession)
    async with factory() as fresh:
        return await portal_execute_authorized(fresh, agent_id)


async def fresh_resolve_portal_mapping(
    db: AsyncSession,
    agent_id: str,
    *,
    device_mac: str | None = None,
) -> tuple[PortalMappingView | None, str | None]:
    from .portal_execution_setting import fresh_session_bind

    bind = fresh_session_bind(db)
    if bind is None:
        return await resolve_portal_mapping(db, agent_id, device_mac=device_mac, refresh=True)
    from sqlalchemy.ext.asyncio import async_sessionmaker

    factory = async_sessionmaker(bind, expire_on_commit=True, class_=AsyncSession)
    async with factory() as fresh:
        return await resolve_portal_mapping(fresh, agent_id, device_mac=device_mac)


async def set_portal_execute_authorization(
    db: AsyncSession,
    *,
    agent_id: str,
    enabled: bool,
    authorized_by: int | None,
) -> CcAgentPortalAuthorization:
    agent = await db.get(AiAgent, agent_id)
    if agent is None:
        raise APIException(404, "agent not found")
    row = (
        await db.execute(
            select(CcAgentPortalAuthorization).where(CcAgentPortalAuthorization.agent_id == agent_id)
        )
    ).scalar_one_or_none()
    now = _now()
    if row is None:
        row = CcAgentPortalAuthorization(
            agent_id=agent_id,
            enabled=1 if enabled else 0,
            authorized_by=authorized_by,
            authorized_at=now if enabled else None,
            updated_at=now,
        )
        db.add(row)
    else:
        row.enabled = 1 if enabled else 0
        row.authorized_by = authorized_by
        row.authorized_at = now if enabled else row.authorized_at
        row.updated_at = now
    await db.flush()
    return row


def authorization_view(agent_id: str, row: CcAgentPortalAuthorization | None) -> dict[str, Any]:
    return {
        "agentId": agent_id,
        "enabled": bool(row is not None and int(row.enabled or 0) == 1),
        "authorizedAt": row.authorized_at.isoformat() if row and row.authorized_at else None,
    }


async def get_authorization_row(db: AsyncSession, agent_id: str) -> CcAgentPortalAuthorization | None:
    return (
        await db.execute(
            select(CcAgentPortalAuthorization).where(CcAgentPortalAuthorization.agent_id == agent_id)
        )
    ).scalar_one_or_none()


async def get_test_association(
    db: AsyncSession, agent_id: str, *, refresh: bool = False
) -> CcPortalTestAssociation | None:
    stmt = select(CcPortalTestAssociation).where(CcPortalTestAssociation.agent_id == agent_id)
    if refresh:
        stmt = stmt.execution_options(populate_existing=True)
    return (await db.execute(stmt)).scalar_one_or_none()


async def get_test_association_by_companion(
    db: AsyncSession, companion_id: str
) -> CcPortalTestAssociation | None:
    return (
        await db.execute(
            select(CcPortalTestAssociation).where(CcPortalTestAssociation.companion_id == companion_id)
        )
    ).scalar_one_or_none()


def association_view(row: CcPortalTestAssociation | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "agentId": row.agent_id,
        "companionId": row.companion_id,
        "accountId": row.account_id,
        "clientId": row.client_id,
        "designatedDeviceMac": row.designated_device_mac,
        "authorized": bool(int(row.authorized or 0) == 1),
        "stagingOnly": bool(int(row.staging_only or 0) == 1),
        "expiresAt": row.expires_at.isoformat() if row.expires_at else None,
        "expired": bool(row.expires_at is not None and _now() > row.expires_at),
    }


async def _resident_ids_in_use(db: AsyncSession) -> set[tuple[str, str]]:
    rows = (await db.execute(select(CcBridgingcareCompanionMap))).scalars().all()
    used: set[tuple[str, str]] = set()
    for row in rows:
        if is_synthetic_companion_id(row.companion_id):
            continue
        account = canonical_uuid(row.account_id) or str(row.account_id or "")
        client = canonical_uuid(row.client_id) or str(row.client_id or "")
        used.add((account, client))
    return used


async def create_test_association(
    db: AsyncSession,
    *,
    agent_id: str,
    companion_id: str,
    account_id: str | None,
    client_id: str | None,
    designated_device_mac: str | None,
    authorized: bool,
    expires_at: datetime | None,
    created_by: int | None,
) -> CcPortalTestAssociation:
    if not authorized:
        raise APIException(400, "temporary synthetic association must be explicitly authorized")
    agent = await db.get(AiAgent, agent_id)
    if agent is None:
        raise APIException(404, "agent not found")
    companion = str(companion_id or "").strip()
    if not is_synthetic_companion_id(companion):
        raise APIException(400, "temporary association requires a synthetic companion id")
    now = _now()
    expiry = expires_at.replace(tzinfo=None) if expires_at and expires_at.tzinfo else expires_at
    if expiry is None:
        expiry = now + timedelta(hours=4)
    if expiry <= now:
        raise APIException(400, "temporary association expiry must be in the future")
    if expiry > now + ASSOCIATION_MAX_TTL:
        raise APIException(400, "temporary association cannot last longer than 24 hours")

    existing_agent = await get_test_association(db, agent_id)
    if existing_agent is not None:
        raise APIException(409, "agent already has a temporary synthetic association")
    existing_companion = await get_test_association_by_companion(db, companion)
    if existing_companion is not None:
        raise APIException(409, "synthetic companion already has a temporary owner")

    resident = await portal_mapping_for_agent(db, agent_id)
    mapped_companion = (
        await db.execute(
            select(CcBridgingcareCompanionMap).where(CcBridgingcareCompanionMap.companion_id == companion)
        )
    ).scalar_one_or_none()
    resolved_account = str(account_id or "").strip()
    resolved_client = str(client_id or "").strip()
    if mapped_companion is not None:
        if not is_synthetic_companion_id(mapped_companion.companion_id):
            raise APIException(409, "companion is not a synthetic staging companion")
        if resolved_account and resolved_account != mapped_companion.account_id:
            raise APIException(409, "synthetic account does not match the verified companion map")
        if resolved_client and resolved_client != mapped_companion.client_id:
            raise APIException(409, "synthetic client does not match the verified companion map")
        resolved_account = mapped_companion.account_id
        resolved_client = mapped_companion.client_id
    if not is_uuid(resolved_account) or not is_uuid(resolved_client):
        raise APIException(400, "synthetic account and client ids are required")
    resolved_account = canonical_uuid(resolved_account) or resolved_account
    resolved_client = canonical_uuid(resolved_client) or resolved_client
    resident_account = canonical_uuid(getattr(resident, "account_id", None)) if resident is not None else None
    resident_client = canonical_uuid(getattr(resident, "client_id", None)) if resident is not None else None
    if resident is not None and (
        resident_account == resolved_account or resident_client == resolved_client
    ):
        raise APIException(409, "synthetic association cannot reuse the resident mapping")
    if (resolved_account, resolved_client) in await _resident_ids_in_use(db):
        raise APIException(409, "synthetic association cannot use a real resident account")

    mac = _normalize_mac(designated_device_mac)
    if mac:
        bound = (
            await db.execute(
                select(AiDevice.mac_address).where(AiDevice.agent_id == agent_id)
            )
        ).scalars().all()
        bound_macs = {_normalize_mac(item) for item in bound if item}
        if mac not in bound_macs:
            raise APIException(400, "designated device is not bound to the Agent")

    row = CcPortalTestAssociation(
        agent_id=agent_id,
        companion_id=companion,
        account_id=resolved_account,
        client_id=resolved_client,
        designated_device_mac=mac,
        authorized=1,
        staging_only=1,
        expires_at=expiry,
        created_by=created_by,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    await db.flush()
    return row


async def remove_test_association(db: AsyncSession, agent_id: str) -> bool:
    row = await get_test_association(db, agent_id)
    if row is None:
        return False
    await db.delete(row)
    await db.flush()
    return True


def _association_failure(
    row: CcPortalTestAssociation,
    *,
    device_mac: str | None,
) -> str | None:
    if int(row.authorized or 0) != 1:
        return "association_unauthorized"
    if row.expires_at is None or _now() > row.expires_at:
        return "association_expired"
    if int(row.staging_only or 0) == 1 and not portal_url_is_staging():
        return "association_not_staging"
    if not is_synthetic_companion_id(row.companion_id):
        return "association_invalid"
    required_mac = _normalize_mac(row.designated_device_mac)
    if required_mac and _normalize_mac(device_mac) != required_mac:
        return "association_device_mismatch"
    return None


async def resolve_portal_mapping(
    db: AsyncSession,
    agent_id: str,
    *,
    device_mac: str | None = None,
    refresh: bool = False,
) -> tuple[PortalMappingView | None, str | None]:
    """Resolve Portal identity. A present test association never falls back."""
    association = await get_test_association(db, agent_id, refresh=refresh)
    if association is not None:
        reason = _association_failure(association, device_mac=device_mac)
        if reason:
            return None, reason
        return (
            PortalMappingView(
                companion_id=association.companion_id,
                account_id=association.account_id,
                client_id=association.client_id,
                source="test_association",
            ),
            None,
        )

    binding_stmt = select(CcVirtualAgentBinding).where(CcVirtualAgentBinding.virtual_agent_id == agent_id)
    if refresh:
        binding_stmt = binding_stmt.execution_options(populate_existing=True)
    binding = (await db.execute(binding_stmt)).scalars().first()
    if binding is not None:
        client_association = await get_test_association(db, binding.client_id, refresh=refresh)
        if client_association is not None:
            return None, "association_restricted"

    mapped = await portal_mapping_for_agent(db, agent_id, refresh=refresh)
    if mapped is None:
        return None, "mapping_unverified"
    held = await get_test_association_by_companion(db, mapped.companion_id)
    if held is not None and held.agent_id != agent_id:
        if _association_failure(held, device_mac=held.designated_device_mac) is None:
            return None, "companion_held"
    return (
        PortalMappingView(
            companion_id=mapped.companion_id,
            account_id=mapped.account_id,
            client_id=mapped.client_id,
            source="resident_map",
        ),
        None,
    )


def _library_has_portal_request(items: list[dict[str, Any]]) -> bool:
    for item in items:
        for action in item.get("actions") or []:
            if isinstance(action, dict) and action.get("type") == "portal_information_request":
                return True
    return False


async def portal_configuration_view(db: AsyncSession, agent_id: str) -> dict[str, Any]:
    """Administrator view of persistent Portal information configuration.

    Normal operation uses the verified resident association. Temporary
    synthetic associations are reported separately and are never copied
    onto the resident map. The secret value is never returned.
    """
    agent = await db.get(AiAgent, agent_id)
    if agent is None:
        raise APIException(404, "agent not found")

    auth = authorization_view(agent_id, await get_authorization_row(db, agent_id))
    mapped = await portal_mapping_for_agent(db, agent_id)
    verified = None
    mapping_reason = None
    if mapped is None:
        mapping_reason = "mapping_unverified"
    else:
        verified = {
            "companionId": mapped.companion_id,
            "accountId": mapped.account_id,
            "clientId": mapped.client_id,
            "source": "resident_map",
            "verifiedAt": mapped.verified_at.isoformat() if getattr(mapped, "verified_at", None) else None,
        }

    temporary = association_view(await get_test_association(db, agent_id))
    from .command_trigger_library import agent_trigger_section

    section = await agent_trigger_section(db, agent_id)
    assigned_portal = []
    for row in section.get("assigned") or []:
        triggers = row.get("triggers") or []
        if _library_has_portal_request(triggers):
            assigned_portal.append(
                {
                    "libraryId": row["libraryId"],
                    "name": row["name"],
                    "enabled": bool(row.get("enabled")),
                    "pendingReview": bool(row.get("pendingReview")),
                    "triggerCount": len(triggers),
                }
            )

    global_enabled = await portal_execution_runtime_enabled(db)
    url = portal_information_url()
    secret_configured = bool(portal_information_secret())
    individual_enabled = bool(auth["enabled"])
    mapped_ok = verified is not None
    return {
        "agentId": agent_id,
        "authorization": auth,
        "verifiedAssociation": verified,
        "mappingReason": mapping_reason,
        "temporaryAssociation": temporary,
        "normalOperationSource": "resident_map",
        "assignedPortalLibraries": assigned_portal,
        "integration": {
            "globalExecuteEnabled": global_enabled,
            "individualAuthorizationEnabled": individual_enabled,
            "urlConfigured": bool(url),
            "portalInformationUrl": url or None,
            "secretConfigured": secret_configured,
            "stagingUrl": portal_url_is_staging(url),
            "livePostReady": bool(
                global_enabled and individual_enabled and mapped_ok and secret_configured and url
            ),
        },
    }
