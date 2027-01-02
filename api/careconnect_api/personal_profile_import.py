"""Client Profile Import V1.0.

Nexus pulls an authorized BridgingCare Getting to Know You profile into the
existing Private Client Knowledge library. Association identifiers come only
from the verified companion map. Live transfer stays disabled. Profile
content is never logged.
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from .bridgingcare_mapping import resolve_verified_portal_mapping
from .models import AiAgent, CcClientProfileImport, CcPrivateKnowledgeRecord
from .personal_profile_http import (
    build_personal_profile_request,
    fetch_personal_profile,
)
from .private_knowledge import (
    CATEGORIES,
    MAX_CONTENT,
    MAX_TITLE,
    SOURCE_TYPES,
    _clip,
    _hash_text,
    _now,
    _org,
    add_record,
    ensure_library,
)

log = logging.getLogger("personal_profile_import")

IMPORT_SOURCE_PREFIX = "gtk:"
IMPORT_ORIGIN = "bridgingcare_getting_to_know_you"
LOCK_SECONDS = 20
ALLOWED_CATEGORY_KEYS = {
    "aboutMe",
    "importantPeople",
    "interests",
    "dailyRoutines",
    "communication",
    "boundaries",
    "companionGoals",
}
FIELD_LABELS = {
    "preferredName": "Preferred name",
    "preferredLanguage": "Preferred language",
    "birthplace": "Birthplace",
    "childhoodHometown": "Childhood hometown",
    "previousOccupation": "Previous occupation",
    "education": "Education",
    "militaryService": "Military service",
    "placesLived": "Places lived",
    "personalAchievements": "Personal achievements",
    "lifeStories": "Personal life stories",
    "familyMembers": "Family members",
    "importantRelationships": "Important relationships",
    "childrenAndGrandchildren": "Children and grandchildren",
    "friends": "Friends",
    "pets": "Pets",
    "importantBirthdays": "Important birthdays",
    "anniversaries": "Anniversaries",
    "interests": "Interests",
    "otherInterests": "Other interests",
    "favoriteArtists": "Favorite artists",
    "favoriteAuthors": "Favorite authors",
    "favoriteSportsTeams": "Favorite sports teams",
    "favoritePrograms": "Favorite programs",
    "favoriteMovies": "Favorite movies",
    "favoriteSubjects": "Favorite subjects",
    "favoriteActivities": "Favorite activities",
    "wakeUpTime": "Preferred wake-up time",
    "quietTime": "Preferred quiet time",
    "morningRoutines": "Morning routines",
    "favoriteDailyActivities": "Favorite daily activities",
    "eveningRoutines": "Evening routines",
    "independentActivities": "Activities enjoyed independently",
    "assistedActivities": "Activities enjoyed with assistance",
    "conversationalStyle": "Preferred conversational style",
    "speakingPace": "Speaking pace",
    "extraResponseTime": "Allow extra response time",
    "simpleExplanations": "Keep explanations simple",
    "repeatWhenRequested": "Repeat information when requested",
    "useDisplay": "Use the display when available",
    "sensitiveSubjects": "Sensitive subjects",
    "topicsToAvoid": "Topics to avoid",
    "comfortingActivities": "Comforting activities",
    "culturalPreferences": "Cultural preferences",
    "religiousPreferences": "Religious or spiritual preferences",
    "topicsOnlyIfAsked": "Topics not to raise unless asked",
    "goals": "Companion goals",
}
STAFF_ONLY_KEYS = {"staffOnlyNotes", "staffOnlyCategories", "staff_only_notes"}
_LOCKS: dict[str, asyncio.Lock] = {}


def _lock_for(client_id: str) -> asyncio.Lock:
    lock = _LOCKS.get(client_id)
    if lock is None:
        lock = asyncio.Lock()
        _LOCKS[client_id] = lock
    return lock


def is_imported_profile_record(row: CcPrivateKnowledgeRecord) -> bool:
    if (row.source_ref or "").startswith(IMPORT_SOURCE_PREFIX):
        return True
    if not row.provenance_json:
        return False
    try:
        provenance = json.loads(row.provenance_json)
    except (TypeError, ValueError):
        return False
    return isinstance(provenance, dict) and provenance.get("origin") == IMPORT_ORIGIN


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def serialize_import_state(row: CcClientProfileImport | None, *, association: dict[str, Any] | None) -> dict[str, Any]:
    return {
        "clientAssociation": association,
        "importStatus": row.import_status if row else "not_imported",
        "importedRevision": row.imported_revision if row else None,
        "lastSynchronization": _iso(row.last_successful_sync_at) if row else None,
        "lastAuthorizationVerification": _iso(row.last_authorization_verified_at) if row else None,
        "firstEncounterStatus": (row.first_encounter_status if row else "pending"),
        "authorizationUsable": bool(row.authorization_usable) if row else False,
        "lastStatus": row.last_status if row else None,
    }


async def ensure_import_state(db: AsyncSession, client: AiAgent) -> CcClientProfileImport:
    row = await db.get(CcClientProfileImport, client.id)
    if row is None:
        row = CcClientProfileImport(
            client_id=client.id,
            organization_id=client.organization_id,
            import_status="not_imported",
            authorization_usable=0,
            first_encounter_status="pending",
            created_at=_now(),
            updated_at=_now(),
        )
        db.add(row)
        await db.flush()
    elif _org(row.organization_id) != _org(client.organization_id):
        row.organization_id = client.organization_id
        row.updated_at = _now()
        await db.flush()
    return row


async def resolve_client_association(db: AsyncSession, client_id: str) -> dict[str, Any] | None:
    mapping = await resolve_verified_portal_mapping(db, client_id)
    if mapping is None:
        return None
    return {
        "nexusClientId": mapping.agent_id,
        "companionId": mapping.companion_id,
        "accountId": mapping.account_id,
        "clientId": mapping.client_id,
        "verifiedAt": mapping.verified_at.isoformat(timespec="seconds") if mapping.verified_at else None,
        "source": "cc_bridgingcare_companion_map",
    }


async def imported_profile_usable(db: AsyncSession, client_id: str, organization_id: str | None) -> bool:
    row = await db.get(CcClientProfileImport, client_id)
    if row is None or not row.authorization_usable:
        return False
    if _org(row.organization_id) != _org(organization_id):
        return False
    return True


def _split_content(text: str) -> list[str]:
    remaining = " ".join((text or "").split())
    if not remaining:
        return []
    parts: list[str] = []
    while remaining:
        if len(remaining) <= MAX_CONTENT:
            parts.append(remaining)
            break
        cut = remaining.rfind(" ", 0, MAX_CONTENT)
        if cut < MAX_CONTENT // 2:
            cut = MAX_CONTENT
        parts.append(remaining[:cut].strip())
        remaining = remaining[cut:].strip()
    return parts


def _stringify_value(value: Any) -> str:
    if isinstance(value, bool):
        return "yes" if value else ""
    if isinstance(value, list):
        return ", ".join(str(item).replace("_", " ") for item in value if str(item).strip())
    if isinstance(value, str):
        return value.replace("_", " ") if value.islower() and "_" in value else value
    return ""


def project_profile_records(profile: dict[str, Any]) -> list[dict[str, Any]]:
    """Turn the contract allow-list projection into bounded knowledge records."""
    fields = profile.get("fields") if isinstance(profile.get("fields"), dict) else {}
    category_map = profile.get("categoryMap") if isinstance(profile.get("categoryMap"), dict) else {}
    provenance = profile.get("provenance") if isinstance(profile.get("provenance"), dict) else {}
    revision = int(profile.get("revision") or provenance.get("revision") or 0)
    source_type = str(provenance.get("nexusSourceType") or "biography")
    if source_type not in SOURCE_TYPES or source_type == "ai_inference":
        source_type = "biography"
    observed = None
    supplied_on = str(provenance.get("suppliedOn") or "")
    if supplied_on:
        try:
            observed = datetime.strptime(supplied_on, "%Y-%m-%d")
        except ValueError:
            observed = None
    records: list[dict[str, Any]] = []
    for category_key, answers in fields.items():
        if category_key in STAFF_ONLY_KEYS or category_key not in ALLOWED_CATEGORY_KEYS:
            continue
        if not isinstance(answers, dict):
            continue
        nexus_category = str(category_map.get(category_key) or "")
        if nexus_category not in CATEGORIES:
            continue
        for field_key, raw in answers.items():
            if field_key in STAFF_ONLY_KEYS or field_key not in FIELD_LABELS:
                continue
            text = _stringify_value(raw)
            if not text:
                continue
            label = FIELD_LABELS[field_key]
            chunks = _split_content(f"{label}: {text}")
            total = len(chunks)
            for index, chunk in enumerate(chunks, start=1):
                title = label if total == 1 else f"{label} ({index}/{total})"
                source_ref = f"{IMPORT_SOURCE_PREFIX}{revision}:{category_key}:{field_key}:{index}"
                records.append(
                    {
                        "category": nexus_category,
                        "title": _clip(title, MAX_TITLE),
                        "content": chunk,
                        "source_type": source_type,
                        "source_ref": _clip(source_ref, 128),
                        "observed_at": observed,
                        "provenance": {
                            "origin": IMPORT_ORIGIN,
                            "sourceType": source_type,
                            "sourceRef": source_ref,
                            "revision": revision,
                            "suppliedBy": provenance.get("suppliedBy"),
                            "source": provenance.get("source"),
                            "relationship": provenance.get("relationship"),
                            "suppliedOn": provenance.get("suppliedOn"),
                            "categoryKey": category_key,
                            "fieldKey": field_key,
                        },
                    }
                )
    return records


async def delete_imported_profile_records(db: AsyncSession, client_id: str) -> int:
    rows = (
        await db.execute(
            select(CcPrivateKnowledgeRecord).where(CcPrivateKnowledgeRecord.client_id == client_id)
        )
    ).scalars().all()
    removed = 0
    for row in rows:
        if is_imported_profile_record(row):
            await db.delete(row)
            removed += 1
    if removed:
        await db.flush()
    return removed


async def _replace_imported_records(
    db: AsyncSession, client_id: str, profile: dict[str, Any]
) -> int:
    await delete_imported_profile_records(db, client_id)
    created = 0
    for item in project_profile_records(profile):
        await add_record(
            db,
            client_id,
            category=item["category"],
            title=item["title"],
            content=item["content"],
            source_type=item["source_type"],
            source_ref=item["source_ref"],
            observed_at=item["observed_at"],
            review_status="approved",
            visibility="companion",
            provenance=item["provenance"],
        )
        created += 1
    return created


def _association_matches(association: dict[str, Any] | None, mapping: dict[str, Any]) -> bool:
    if not isinstance(association, dict):
        return False
    return (
        str(association.get("accountId") or "") == mapping["accountId"]
        and str(association.get("clientId") or "") == mapping["clientId"]
        and str(association.get("companionId") or "") == mapping["companionId"]
        and association.get("verified") is True
    )


async def _acquire_db_lock(db: AsyncSession, row: CcClientProfileImport, owner: str) -> bool:
    now = _now()
    if row.import_lock_until and row.import_lock_until > now and row.import_lock_owner != owner:
        return False
    row.import_lock_owner = owner
    row.import_lock_until = now + timedelta(seconds=LOCK_SECONDS)
    row.updated_at = now
    await db.flush()
    return True


async def _release_db_lock(row: CcClientProfileImport, owner: str) -> None:
    if row.import_lock_owner == owner:
        row.import_lock_owner = None
        row.import_lock_until = None
        row.updated_at = _now()


async def sync_client_profile(
    db: AsyncSession,
    client_id: str,
    *,
    reason: str = "conversation",
) -> dict[str, Any]:
    """Pull or re-verify the authorized profile. Never invents association ids."""
    client = await db.get(AiAgent, client_id)
    if client is None:
        return {"ok": False, "reason": "client_not_found", "usable": False}
    state = await ensure_import_state(db, client)
    association = await resolve_client_association(db, client_id)
    if association is None:
        state.import_status = "association_missing"
        state.authorization_usable = 0
        state.last_status = "association_missing"
        state.last_error_category = "missing_verified_mapping"
        state.companion_id = None
        state.account_id = None
        state.bridgingcare_client_id = None
        state.updated_at = _now()
        await db.flush()
        log.info("profile import skipped client=%s reason=association_missing trigger=%s", client_id, reason)
        return {
            "ok": False,
            "reason": "association_missing",
            "usable": False,
            "state": serialize_import_state(state, association=None),
        }

    if (
        state.companion_id
        and (
            state.companion_id != association["companionId"]
            or state.account_id != association["accountId"]
            or state.bridgingcare_client_id != association["clientId"]
        )
    ):
        await delete_imported_profile_records(db, client_id)
        state.imported_revision = None
        state.import_status = "not_imported"
        state.authorization_usable = 0
        state.first_encounter_status = "pending"
        state.first_encounter_updated_at = _now()
        state.introduction_queued_at = None
        state.introduction_delivered_at = None

    state.companion_id = association["companionId"]
    state.account_id = association["accountId"]
    state.bridgingcare_client_id = association["clientId"]
    owner = uuid4().hex
    lock = _lock_for(client_id)
    async with lock:
        if not await _acquire_db_lock(db, state, owner):
            log.info("profile import busy client=%s trigger=%s", client_id, reason)
            return {
                "ok": False,
                "reason": "import_in_progress",
                "usable": bool(state.authorization_usable),
                "state": serialize_import_state(state, association=association),
            }
        try:
            request = build_personal_profile_request(
                companion_id=association["companionId"],
                account_id=association["accountId"],
                client_id=association["clientId"],
                known_revision=state.imported_revision,
            )
            response = await fetch_personal_profile(request)
            result = await _apply_response(db, client, state, association, response)
            await db.flush()
            return result
        finally:
            await _release_db_lock(state, owner)
            await db.flush()


async def _apply_response(
    db: AsyncSession,
    client: AiAgent,
    state: CcClientProfileImport,
    association: dict[str, Any],
    response: dict[str, Any],
) -> dict[str, Any]:
    status = str(response.get("status") or "unavailable")
    http_status = int(response.get("httpStatus") or 0)
    now = _now()
    state.last_status = status
    state.updated_at = now

    if status in {"ok", "unchanged"} and not _association_matches(response.get("association"), association):
        await delete_imported_profile_records(db, client.id)
        state.authorization_usable = 0
        state.import_status = "association_refused"
        state.imported_revision = None
        state.last_error_category = "association_mismatch"
        log.info("profile import refused client=%s reason=association_mismatch", client.id)
        return {"ok": False, "reason": "association_mismatch", "usable": False, "state": serialize_import_state(state, association=association)}

    if status == "ok":
        profile = response.get("profile") if isinstance(response.get("profile"), dict) else {}
        permissions = profile.get("permissions") if isinstance(profile.get("permissions"), dict) else {}
        if permissions.get("shareWithCompanion") is not True or permissions.get("retainPersonalInformation") is not True:
            await delete_imported_profile_records(db, client.id)
            state.authorization_usable = 0
            state.import_status = "not_authorized"
            state.imported_revision = None
            state.last_error_category = "sharing_not_granted"
            return {"ok": False, "reason": "not_authorized", "usable": False, "state": serialize_import_state(state, association=association)}
        await ensure_library(db, client.id)
        created = await _replace_imported_records(db, client.id, profile)
        state.imported_revision = int(profile.get("revision") or 0) or None
        state.import_status = "imported"
        state.authorization_usable = 1
        state.last_successful_sync_at = now
        state.last_authorization_verified_at = now
        state.last_error_category = None
        log.info(
            "profile import ok client=%s revision=%s records=%s",
            client.id,
            state.imported_revision,
            created,
        )
        return {"ok": True, "reason": "imported", "usable": True, "created": created, "state": serialize_import_state(state, association=association)}

    if status == "unchanged":
        profile = response.get("profile") if isinstance(response.get("profile"), dict) else {}
        permissions = profile.get("permissions") if isinstance(profile.get("permissions"), dict) else {}
        if permissions and (
            permissions.get("shareWithCompanion") is not True
            or permissions.get("retainPersonalInformation") is not True
        ):
            await delete_imported_profile_records(db, client.id)
            state.authorization_usable = 0
            state.import_status = "not_authorized"
            state.imported_revision = None
            return {"ok": False, "reason": "not_authorized", "usable": False, "state": serialize_import_state(state, association=association)}
        state.import_status = "imported" if state.imported_revision else "not_imported"
        state.authorization_usable = 1 if state.imported_revision else 0
        state.last_successful_sync_at = now
        state.last_authorization_verified_at = now
        state.last_error_category = None
        log.info("profile import unchanged client=%s revision=%s", client.id, state.imported_revision)
        return {"ok": True, "reason": "unchanged", "usable": bool(state.authorization_usable), "state": serialize_import_state(state, association=association)}

    if status in {"not_found"}:
        await delete_imported_profile_records(db, client.id)
        state.imported_revision = None
        state.import_status = "missing_profile"
        state.authorization_usable = 0
        state.last_authorization_verified_at = now
        state.last_error_category = None
        return {"ok": True, "reason": "not_found", "usable": False, "state": serialize_import_state(state, association=association)}

    if status in {"not_authorized"}:
        await delete_imported_profile_records(db, client.id)
        state.imported_revision = None
        state.import_status = "sharing_disabled"
        state.authorization_usable = 0
        state.last_authorization_verified_at = now
        state.last_error_category = "sharing_not_granted"
        return {"ok": True, "reason": "not_authorized", "usable": False, "state": serialize_import_state(state, association=association)}

    if status in {"revoked"}:
        await delete_imported_profile_records(db, client.id)
        state.imported_revision = None
        state.import_status = "revoked"
        state.authorization_usable = 0
        state.last_authorization_verified_at = now
        state.last_error_category = "consent_revoked"
        return {"ok": True, "reason": "revoked", "usable": False, "state": serialize_import_state(state, association=association)}

    if status == "unauthorized" and http_status == 403:
        await delete_imported_profile_records(db, client.id)
        state.imported_revision = None
        state.import_status = "association_refused"
        state.authorization_usable = 0
        state.last_authorization_verified_at = now
        state.last_error_category = "unauthorized_association"
        return {"ok": False, "reason": "unauthorized", "usable": False, "state": serialize_import_state(state, association=association)}

    if status == "disabled":
        state.authorization_usable = 0
        if state.import_status == "not_imported":
            state.import_status = "disabled"
        state.last_error_category = "live_transfer_disabled"
        log.info("profile import skipped client=%s reason=disabled", client.id)
        return {"ok": False, "reason": "disabled", "usable": False, "state": serialize_import_state(state, association=association)}

    # Temporary failure, invalid/expired request, or unverified authorization:
    # keep any stored copy, but do not use it until verification succeeds.
    state.authorization_usable = 0
    state.last_error_category = status or "unavailable"
    if status in {"unavailable", "unauthorized", "invalid_request", "expired"}:
        state.import_status = "verification_failed" if state.imported_revision else state.import_status
    log.info("profile import unverified client=%s status=%s", client.id, status)
    return {"ok": False, "reason": status or "unavailable", "usable": False, "state": serialize_import_state(state, association=association)}


async def prepare_imported_knowledge(
    db: AsyncSession, client_id: str, *, reason: str
) -> dict[str, Any]:
    """Re-check authorization before imported knowledge is used."""
    return await sync_client_profile(db, client_id, reason=reason)


async def profile_import_status_for_client(db: AsyncSession, client_id: str) -> dict[str, Any]:
    client = await db.get(AiAgent, client_id)
    if client is None:
        raise ValueError("client not found")
    state = await ensure_import_state(db, client)
    association = await resolve_client_association(db, client_id)
    view = serialize_import_state(state, association=association)
    view["organizationId"] = client.organization_id
    view["nexusClientId"] = client.id
    if association is None:
        view["clientAssociation"] = None
        view["associationStatus"] = "missing"
    else:
        view["associationStatus"] = "verified"
    return view


async def delete_client_profile_import(db: AsyncSession, client_id: str) -> None:
    await delete_imported_profile_records(db, client_id)
    row = await db.get(CcClientProfileImport, client_id)
    if row is not None:
        await db.delete(row)
        await db.flush()
