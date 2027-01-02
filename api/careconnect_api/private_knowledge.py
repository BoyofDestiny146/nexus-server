"""Private Client Knowledge V1.0.

One logically isolated library per care client. Retrieval is authorized on
the server before any search. Records never enter Master Knowledge Bases,
Qdrant, or shared knowledge sources. Companion retrieval is bounded and
returns only approved, companion-visible, active records.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .assessment_status import assessment_completed, concerns_list
from .client_profile import load_profile
from .models import (
    AiAgent,
    AiDevice,
    AiMedicalAssessment,
    CcAgentPrivateKnowledge,
    CcPrivateClientLibrary,
    CcPrivateKnowledgeRecord,
    CcVirtualAgentBinding,
)
from .watcher_device import get_watcher_device

log = logging.getLogger("private_knowledge")

CATEGORIES = (
    "Biography & Family",
    "Interests & Hobbies",
    "Personal Preferences",
    "Daily Routines",
    "Care & Wellness History",
    "Personal Milestones",
    "Caregiver Instructions",
)
SOURCE_TYPES = (
    "client_reported",
    "administrator_confirmed",
    "biography",
    "assessment_observation",
    "ai_inference",
)
REVIEW_STATUSES = ("unverified", "approved", "restricted")
VISIBILITIES = ("companion", "staff_only")
RECORD_STATUSES = ("active", "archived", "expired")
AGENT_KIND_SOLID = "solid"
AGENT_KIND_VIRTUAL = "virtual"

MAX_SCAN = 200
MAX_RESULTS = 3
MAX_CHARS = 1200
MAX_CONTENT = 512
MAX_TITLE = 160

_TOKEN = re.compile(r"[a-z0-9]{3,}")
_DIAGNOSIS = re.compile(
    r"\b(diagnos(?:is|ed)|dementia|alzheimer|depression disorder|has cancer)\b",
    re.I,
)
_FAILURE_MARKERS = ("parse_error", "llm_call_failed")


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _org(value: str | None) -> str:
    return (value or "").strip()


def _hash_text(*parts: str) -> str:
    blob = "\n".join(part.strip().lower() for part in parts)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _clip(value: str | None, limit: int) -> str:
    return (value or "").strip()[:limit]


def serialize_record(row: CcPrivateKnowledgeRecord) -> dict[str, Any]:
    provenance: Any = None
    if row.provenance_json:
        try:
            provenance = json.loads(row.provenance_json)
        except (TypeError, ValueError):
            provenance = None
    return {
        "knowledgeId": row.knowledge_id,
        "clientId": row.client_id,
        "organizationId": row.organization_id,
        "category": row.category,
        "title": row.title,
        "content": row.content,
        "sourceType": row.source_type,
        "sourceRef": row.source_ref,
        "observedAt": row.observed_at.isoformat() if row.observed_at else None,
        "createdAt": row.created_at.isoformat() if row.created_at else None,
        "updatedAt": row.updated_at.isoformat() if row.updated_at else None,
        "reviewStatus": row.review_status,
        "visibility": row.visibility,
        "status": row.status,
        "provenance": provenance,
        "companionAvailable": companion_available(row),
    }


def companion_available(row: CcPrivateKnowledgeRecord) -> bool:
    return (
        row.status == "active"
        and row.visibility == "companion"
        and row.review_status == "approved"
        and row.source_type != "ai_inference"
    )


def serialize_library(row: CcPrivateClientLibrary, *, awaiting_review: int = 0) -> dict[str, Any]:
    return {
        "clientId": row.client_id,
        "organizationId": row.organization_id,
        "enabled": bool(row.enabled),
        "compilationEnabled": bool(row.compilation_enabled),
        "awaitingReview": awaiting_review,
        "createdAt": row.created_at.isoformat() if row.created_at else None,
        "updatedAt": row.updated_at.isoformat() if row.updated_at else None,
    }


async def ensure_library(db: AsyncSession, client_id: str) -> CcPrivateClientLibrary:
    client = await db.get(AiAgent, client_id)
    if client is None:
        raise ValueError("client not found")
    row = await db.get(CcPrivateClientLibrary, client_id)
    if row is None:
        row = CcPrivateClientLibrary(
            client_id=client_id,
            organization_id=client.organization_id,
            enabled=0,
            compilation_enabled=0,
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


async def awaiting_review_count(db: AsyncSession, client_id: str) -> int:
    result = await db.execute(
        select(func.count())
        .select_from(CcPrivateKnowledgeRecord)
        .where(
            CcPrivateKnowledgeRecord.client_id == client_id,
            CcPrivateKnowledgeRecord.status == "active",
            CcPrivateKnowledgeRecord.review_status == "unverified",
        )
    )
    return int(result.scalar_one() or 0)


async def library_view(db: AsyncSession, client_id: str) -> dict[str, Any]:
    row = await ensure_library(db, client_id)
    return serialize_library(row, awaiting_review=await awaiting_review_count(db, client_id))


async def set_library_flags(
    db: AsyncSession,
    client_id: str,
    *,
    enabled: bool | None = None,
    compilation_enabled: bool | None = None,
) -> dict[str, Any]:
    row = await ensure_library(db, client_id)
    if enabled is not None:
        row.enabled = 1 if enabled else 0
        if enabled:
            await import_biography(db, client_id)
    if compilation_enabled is not None:
        row.compilation_enabled = 1 if compilation_enabled else 0
    row.updated_at = _now()
    await db.flush()
    return await library_view(db, client_id)


async def list_records(
    db: AsyncSession,
    client_id: str,
    *,
    category: str | None = None,
    query: str | None = None,
    companion_only: bool = False,
) -> list[dict[str, Any]]:
    await ensure_library(db, client_id)
    stmt = select(CcPrivateKnowledgeRecord).where(CcPrivateKnowledgeRecord.client_id == client_id)
    if category:
        stmt = stmt.where(CcPrivateKnowledgeRecord.category == category)
    rows = (await db.execute(stmt.order_by(CcPrivateKnowledgeRecord.updated_at.desc()))).scalars().all()
    needle = (query or "").strip().lower()
    out: list[dict[str, Any]] = []
    for row in rows:
        if companion_only and not companion_available(row):
            continue
        if needle and needle not in f"{row.title} {row.content} {row.category}".lower():
            continue
        out.append(serialize_record(row))
    return out


def _validate_record_fields(
    *,
    category: str,
    title: str,
    content: str,
    source_type: str,
    review_status: str,
    visibility: str,
    status: str,
) -> None:
    if category not in CATEGORIES:
        raise ValueError("invalid category")
    if source_type not in SOURCE_TYPES:
        raise ValueError("invalid source type")
    if review_status not in REVIEW_STATUSES:
        raise ValueError("invalid review status")
    if visibility not in VISIBILITIES:
        raise ValueError("invalid visibility")
    if status not in RECORD_STATUSES:
        raise ValueError("invalid status")
    if not title or not content:
        raise ValueError("title and content are required")
    if source_type == "ai_inference" and visibility == "companion" and review_status == "approved":
        raise ValueError("AI inferences cannot be approved as companion facts")


async def add_record(
    db: AsyncSession,
    client_id: str,
    *,
    category: str,
    title: str,
    content: str,
    source_type: str = "administrator_confirmed",
    source_ref: str | None = None,
    observed_at: datetime | None = None,
    review_status: str = "approved",
    visibility: str = "staff_only",
    provenance: dict[str, Any] | None = None,
) -> dict[str, Any]:
    library = await ensure_library(db, client_id)
    title = _clip(title, MAX_TITLE)
    content = _clip(content, MAX_CONTENT)
    source_ref = _clip(source_ref or f"admin:{uuid.uuid4()}", 128)
    _validate_record_fields(
        category=category,
        title=title,
        content=content,
        source_type=source_type,
        review_status=review_status,
        visibility=visibility,
        status="active",
    )
    existing = (
        await db.execute(
            select(CcPrivateKnowledgeRecord).where(
                CcPrivateKnowledgeRecord.client_id == client_id,
                CcPrivateKnowledgeRecord.source_type == source_type,
                CcPrivateKnowledgeRecord.source_ref == source_ref,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return serialize_record(existing)
    row = CcPrivateKnowledgeRecord(
        knowledge_id=str(uuid.uuid4()),
        client_id=client_id,
        organization_id=library.organization_id,
        category=category,
        title=title,
        content=content,
        source_type=source_type,
        source_ref=source_ref,
        observed_at=observed_at or _now(),
        created_at=_now(),
        updated_at=_now(),
        review_status=review_status,
        visibility=visibility,
        status="active",
        content_hash=_hash_text(title, content),
        provenance_json=json.dumps(provenance or {"sourceType": source_type, "sourceRef": source_ref}),
    )
    db.add(row)
    await db.flush()
    return serialize_record(row)


async def get_record(db: AsyncSession, client_id: str, knowledge_id: str) -> CcPrivateKnowledgeRecord:
    row = (
        await db.execute(
            select(CcPrivateKnowledgeRecord).where(
                CcPrivateKnowledgeRecord.client_id == client_id,
                CcPrivateKnowledgeRecord.knowledge_id == knowledge_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise ValueError("knowledge record not found")
    return row


async def update_record(
    db: AsyncSession,
    client_id: str,
    knowledge_id: str,
    patch: dict[str, Any],
) -> dict[str, Any]:
    row = await get_record(db, client_id, knowledge_id)
    category = str(patch.get("category") or row.category)
    title = _clip(str(patch.get("title") if "title" in patch else row.title), MAX_TITLE)
    content = _clip(str(patch.get("content") if "content" in patch else row.content), MAX_CONTENT)
    review_status = str(patch.get("reviewStatus") or row.review_status)
    visibility = str(patch.get("visibility") or row.visibility)
    status = str(patch.get("status") or row.status)
    _validate_record_fields(
        category=category,
        title=title,
        content=content,
        source_type=row.source_type,
        review_status=review_status,
        visibility=visibility,
        status=status,
    )
    previous = {"title": row.title, "content": row.content, "reviewStatus": row.review_status}
    row.category = category
    row.title = title
    row.content = content
    row.review_status = review_status
    row.visibility = visibility
    row.status = status
    row.content_hash = _hash_text(title, content)
    row.updated_at = _now()
    provenance = {}
    if row.provenance_json:
        try:
            loaded = json.loads(row.provenance_json)
            if isinstance(loaded, dict):
                provenance = loaded
        except (TypeError, ValueError):
            provenance = {}
    history = provenance.get("history")
    if not isinstance(history, list):
        history = []
    history.append({"at": _now().isoformat(), "previous": previous})
    provenance["history"] = history[-8:]
    row.provenance_json = json.dumps(provenance)
    await db.flush()
    return serialize_record(row)


async def delete_record(db: AsyncSession, client_id: str, knowledge_id: str) -> None:
    row = await get_record(db, client_id, knowledge_id)
    await db.delete(row)
    await db.flush()


async def import_biography(db: AsyncSession, client_id: str) -> int:
    client = await db.get(AiAgent, client_id)
    if client is None:
        return 0
    profile = load_profile(client.profile_json)
    created = 0
    seeds: list[tuple[str, str, str, str]] = []
    if client.agent_name:
        seeds.append(("Biography & Family", "Client name", f"The client's name is {client.agent_name}.", "biography:name"))
    if profile.get("condition"):
        seeds.append((
            "Care & Wellness History",
            "Recorded condition note",
            f"Administrator recorded this condition note: {profile['condition']}.",
            "biography:condition",
        ))
    tags = profile.get("tags") or []
    if tags:
        seeds.append((
            "Personal Preferences",
            "Profile tags",
            "Administrator profile tags: " + ", ".join(str(tag) for tag in tags[:8]) + ".",
            "biography:tags",
        ))
    for category, title, content, source_ref in seeds:
        before = (
            await db.execute(
                select(CcPrivateKnowledgeRecord.id).where(
                    CcPrivateKnowledgeRecord.client_id == client_id,
                    CcPrivateKnowledgeRecord.source_type == "biography",
                    CcPrivateKnowledgeRecord.source_ref == source_ref,
                )
            )
        ).scalar_one_or_none()
        if before is not None:
            continue
        await add_record(
            db,
            client_id,
            category=category,
            title=title,
            content=content,
            source_type="biography",
            source_ref=source_ref,
            review_status="approved",
            visibility="companion",
            provenance={"sourceType": "biography", "sourceRef": source_ref},
        )
        created += 1
    return created


def _category_for_observation(text: str) -> str:
    lowered = text.lower()
    if any(word in lowered for word in ("family", "visit", "daughter", "son", "wife", "husband")):
        return "Biography & Family"
    if any(word in lowered for word in ("garden", "hobby", "enjoy", "history", "music", "trivia")):
        return "Interests & Hobbies"
    if any(word in lowered for word in ("prefer", "likes", "favorite")):
        return "Personal Preferences"
    if any(word in lowered for word in ("sleep", "routine", "morning", "evening", "walk")):
        return "Daily Routines"
    if any(word in lowered for word in ("birthday", "anniversary", "milestone")):
        return "Personal Milestones"
    if any(word in lowered for word in ("caregiver", "instruction")):
        return "Caregiver Instructions"
    return "Care & Wellness History"


def _observation_lines(assessment: AiMedicalAssessment) -> list[str]:
    lines: list[str] = []
    for item in concerns_list(assessment.concerns_json) + concerns_list(assessment.recommendations_json):
        text = " ".join(str(item).split())
        if not text:
            continue
        if any(text == marker or text.startswith(marker) for marker in _FAILURE_MARKERS):
            continue
        if _DIAGNOSIS.search(text):
            text = f"Assessment noted a reported concern, not a diagnosis: {text}"
        if not text.lower().startswith("client "):
            text = f"Client reported or discussed: {text}"
        lines.append(text[:MAX_CONTENT])
    # Deduplicate while preserving order. Never copy the full report.
    seen: set[str] = set()
    unique: list[str] = []
    for line in lines:
        key = line.lower()
        if key in seen:
            continue
        seen.add(key)
        unique.append(line)
    return unique[:8]


async def compile_assessment(db: AsyncSession, assessment: AiMedicalAssessment) -> dict[str, Any]:
    """Compile concise observations after a successful assessment store.

    Failures are returned to the caller. This function does not raise into
    assessment persistence.
    """
    if assessment is None or not assessment_completed(assessment):
        return {"compiled": 0, "reason": "assessment_not_successful"}
    client_id = assessment.agent_id
    library = await ensure_library(db, client_id)
    if not library.enabled or not library.compilation_enabled:
        return {"compiled": 0, "reason": "compilation_disabled"}
    created = 0
    observed = assessment.generated_at or _now()
    for line in _observation_lines(assessment):
        source_ref = f"assessment:{assessment.id}:{_hash_text(line)[:16]}"
        existing = (
            await db.execute(
                select(CcPrivateKnowledgeRecord.id).where(
                    CcPrivateKnowledgeRecord.client_id == client_id,
                    CcPrivateKnowledgeRecord.source_type == "assessment_observation",
                    CcPrivateKnowledgeRecord.source_ref == source_ref,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            continue
        title = line[:80]
        await add_record(
            db,
            client_id,
            category=_category_for_observation(line),
            title=title,
            content=line,
            source_type="assessment_observation",
            source_ref=source_ref,
            observed_at=observed,
            review_status="unverified",
            visibility="staff_only",
            provenance={
                "sourceType": "assessment_observation",
                "assessmentId": assessment.id,
                "forDate": str(assessment.for_date),
                "observedAt": observed.isoformat() if observed else None,
            },
        )
        created += 1
    return {"compiled": created, "reason": "compiled"}


async def compile_assessment_best_effort(db: AsyncSession, assessment: AiMedicalAssessment) -> None:
    try:
        result = await compile_assessment(db, assessment)
        await db.commit()
        log.info(
            "private knowledge compilation client=%s assessment=%s compiled=%s reason=%s",
            assessment.agent_id,
            assessment.id,
            result.get("compiled"),
            result.get("reason"),
        )
    except Exception:
        await db.rollback()
        log.warning(
            "private knowledge compilation failed client=%s assessment=%s",
            getattr(assessment, "agent_id", None),
            getattr(assessment, "id", None),
        )


def solid_agent_key(device_id: str) -> str:
    return f"solid:{device_id}"


def virtual_agent_key(agent_id: str) -> str:
    return f"virtual:{agent_id}"


async def resolve_solid_assignment(db: AsyncSession, mac: str) -> tuple[AiDevice | None, AiAgent | None]:
    device = await get_watcher_device(db, mac)
    if device is None or not device.agent_id:
        return device, None
    client = await db.get(AiAgent, device.agent_id)
    return device, client


async def resolve_virtual_assignment(
    db: AsyncSession, virtual_agent_id: str
) -> tuple[CcVirtualAgentBinding | None, AiAgent | None, AiAgent | None]:
    binding = (
        await db.execute(
            select(CcVirtualAgentBinding).where(
                CcVirtualAgentBinding.virtual_agent_id == virtual_agent_id
            )
        )
    ).scalars().first()
    agent = await db.get(AiAgent, virtual_agent_id)
    if binding is None:
        return None, agent, None
    client = await db.get(AiAgent, binding.client_id)
    return binding, agent, client


async def get_agent_auth(db: AsyncSession, agent_key: str) -> CcAgentPrivateKnowledge | None:
    return await db.get(CcAgentPrivateKnowledge, agent_key)


async def revoke_agent_authorization(db: AsyncSession, agent_key: str) -> None:
    """Drop previous-client access immediately after unbind or reassignment."""
    row = await db.get(CcAgentPrivateKnowledge, agent_key)
    if row is None:
        return
    row.enabled = 0
    row.client_id = None
    row.updated_at = _now()
    await db.flush()


async def set_agent_authorization(
    db: AsyncSession,
    *,
    agent_key: str,
    agent_kind: str,
    client_id: str | None,
    enabled: bool,
    user_id: int | None,
) -> dict[str, Any]:
    row = await db.get(CcAgentPrivateKnowledge, agent_key)
    if row is None:
        row = CcAgentPrivateKnowledge(
            agent_key=agent_key,
            agent_kind=agent_kind,
            client_id=client_id,
            enabled=0,
        )
        db.add(row)
    row.agent_kind = agent_kind
    row.client_id = client_id
    row.enabled = 1 if enabled else 0
    row.authorized_by = user_id
    row.authorized_at = _now() if enabled else row.authorized_at
    row.updated_at = _now()
    await db.flush()
    return await agent_authorization_view(db, agent_key=agent_key, agent_kind=agent_kind, client_id=client_id)


async def agent_authorization_view(
    db: AsyncSession,
    *,
    agent_key: str,
    agent_kind: str,
    client_id: str | None,
) -> dict[str, Any]:
    row = await db.get(CcAgentPrivateKnowledge, agent_key)
    library = None
    companion_count = 0
    if client_id:
        library_row = await ensure_library(db, client_id)
        library = serialize_library(
            library_row, awaiting_review=await awaiting_review_count(db, client_id)
        )
        companion_count = len(await list_records(db, client_id, companion_only=True))
    assigned = bool(client_id)
    authorized = bool(row and row.enabled and row.client_id == client_id)
    return {
        "agentKey": agent_key,
        "agentKind": agent_kind,
        "assigned": assigned,
        "clientId": client_id,
        "enabled": authorized,
        "library": library,
        "companionAvailableCount": companion_count if authorized and library and library["enabled"] else 0,
    }


def _tokens(text: str) -> set[str]:
    return set(_TOKEN.findall((text or "").lower()))


def _score(query: str, row: CcPrivateKnowledgeRecord) -> int:
    q = _tokens(query)
    if not q:
        return 0
    hay = _tokens(f"{row.title} {row.content} {row.category}")
    return len(q & hay)


async def retrieve_companion_records(
    db: AsyncSession,
    *,
    client_id: str,
    organization_id: str | None,
    query: str,
    limit: int = MAX_RESULTS,
) -> list[dict[str, Any]]:
    library = await db.get(CcPrivateClientLibrary, client_id)
    if library is None or not library.enabled:
        return []
    if _org(library.organization_id) != _org(organization_id):
        return []
    rows = (
        await db.execute(
            select(CcPrivateKnowledgeRecord)
            .where(
                CcPrivateKnowledgeRecord.client_id == client_id,
                CcPrivateKnowledgeRecord.status == "active",
                CcPrivateKnowledgeRecord.visibility == "companion",
                CcPrivateKnowledgeRecord.review_status == "approved",
            )
            .limit(MAX_SCAN)
        )
    ).scalars().all()
    from .personal_profile_import import imported_profile_usable, is_imported_profile_record

    imported_usable = await imported_profile_usable(db, client_id, organization_id)
    ranked: list[tuple[int, CcPrivateKnowledgeRecord]] = []
    for row in rows:
        if _org(row.organization_id) != _org(organization_id):
            continue
        if row.source_type == "ai_inference":
            continue
        if is_imported_profile_record(row) and not imported_usable:
            continue
        score = _score(query, row)
        if score <= 0 and query.strip():
            # Keep a small fallback only when the query is a general personal prompt.
            if not re.search(r"\b(bored|hello|hi|today|talk|chat)\b", query, re.I):
                continue
            score = 1
            if row.category == "Interests & Hobbies":
                score = 2
        ranked.append((score, row))
    ranked.sort(key=lambda item: (-item[0], item[1].knowledge_id))
    cap = max(1, min(int(limit or MAX_RESULTS), MAX_RESULTS))
    selected = [serialize_record(row) for _, row in ranked[:cap]]
    # Bound payload size.
    bounded: list[dict[str, Any]] = []
    used = 0
    for item in selected:
        piece = f"{item['title']} {item['content']}"
        if used + len(piece) > MAX_CHARS:
            break
        bounded.append(item)
        used += len(piece)
    return bounded


async def retrieve_for_solid_device(
    db: AsyncSession, mac: str, query: str, limit: int = MAX_RESULTS
) -> dict[str, Any]:
    device, client = await resolve_solid_assignment(db, mac)
    if device is None:
        return {"allowed": False, "reason": "device_not_found", "results": []}
    if client is None:
        return {"allowed": False, "reason": "unassigned", "results": []}
    auth = await get_agent_auth(db, solid_agent_key(device.id))
    if auth is None or not auth.enabled or auth.client_id != client.id:
        return {"allowed": False, "reason": "agent_not_authorized", "clientId": client.id, "results": []}
    library = await db.get(CcPrivateClientLibrary, client.id)
    if library is None or not library.enabled:
        return {"allowed": False, "reason": "library_disabled", "clientId": client.id, "results": []}
    if _org(client.organization_id) != _org(library.organization_id):
        return {"allowed": False, "reason": "organization_mismatch", "clientId": client.id, "results": []}
    from .personal_profile_import import prepare_imported_knowledge

    await prepare_imported_knowledge(db, client.id, reason="solid_retrieval")
    results = await retrieve_companion_records(
        db,
        client_id=client.id,
        organization_id=client.organization_id,
        query=query,
        limit=limit,
    )
    return {
        "allowed": True,
        "reason": "retrieved",
        "clientId": client.id,
        "organizationId": client.organization_id,
        "results": results,
    }


async def retrieve_for_virtual_agent(
    db: AsyncSession, virtual_agent_id: str, query: str, limit: int = MAX_RESULTS
) -> dict[str, Any]:
    binding, agent, client = await resolve_virtual_assignment(db, virtual_agent_id)
    if agent is None:
        return {"allowed": False, "reason": "agent_not_found", "results": []}
    if binding is None or client is None:
        return {"allowed": False, "reason": "unassigned", "results": []}
    if _org(agent.organization_id) and _org(client.organization_id) and _org(agent.organization_id) != _org(client.organization_id):
        # Virtual agents often live in the Portal AI Agents organization.
        # Isolation is enforced on the client library and current binding.
        pass
    auth = await get_agent_auth(db, virtual_agent_key(virtual_agent_id))
    if auth is None or not auth.enabled or auth.client_id != client.id:
        return {"allowed": False, "reason": "agent_not_authorized", "clientId": client.id, "results": []}
    library = await db.get(CcPrivateClientLibrary, client.id)
    if library is None or not library.enabled:
        return {"allowed": False, "reason": "library_disabled", "clientId": client.id, "results": []}
    from .personal_profile_import import prepare_imported_knowledge

    await prepare_imported_knowledge(db, client.id, reason="virtual_retrieval")
    results = await retrieve_companion_records(
        db,
        client_id=client.id,
        organization_id=client.organization_id,
        query=query,
        limit=limit,
    )
    return {
        "allowed": True,
        "reason": "retrieved",
        "clientId": client.id,
        "organizationId": client.organization_id,
        "results": results,
    }


def format_grounding_section(results: list[dict[str, Any]]) -> str:
    if not results:
        return ""
    lines = [
        "Private client knowledge (authorized companion-visible records only):"
    ]
    used = 0
    for item in results[:MAX_RESULTS]:
        line = f"- [{item.get('category')}] {item.get('title')}: {item.get('content')}"
        if used + len(line) > MAX_CHARS:
            break
        lines.append(line)
        used += len(line)
    lines.append(
        "Use this only as personal context. Do not treat historical observations as current medical conditions. "
        "Do not provide medical reassurance from these notes. Do not present inferences as established facts. "
        "BridgingCare remains the source for recorded sensor measurements."
    )
    return "\n".join(lines)


async def delete_client_private_knowledge(db: AsyncSession, client_id: str) -> None:
    await db.execute(
        delete(CcPrivateKnowledgeRecord).where(CcPrivateKnowledgeRecord.client_id == client_id)
    )
    await db.execute(
        delete(CcAgentPrivateKnowledge).where(CcAgentPrivateKnowledge.client_id == client_id)
    )
    row = await db.get(CcPrivateClientLibrary, client_id)
    if row is not None:
        await db.delete(row)
    from .models import CcClientProfileImport

    import_row = await db.get(CcClientProfileImport, client_id)
    if import_row is not None:
        await db.delete(import_row)
    await db.flush()
