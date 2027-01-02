"""First Encounter V1.0.

The companion starts an introduction during an eligible human interaction,
not when the device powers on. Speech generation or queueing does not mark
the introduction completed. Delivery Acknowledgement V1 remains the proof
that spoken audio reached the device.
"""
from __future__ import annotations

import logging
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import AiAgent, CcClientProfileImport, CcPrivateKnowledgeRecord
from .personal_profile_import import (
    ensure_import_state,
    imported_profile_usable,
    is_imported_profile_record,
    prepare_imported_knowledge,
    profile_import_status_for_client,
)
from .private_knowledge import _now, _org, companion_available

log = logging.getLogger("first_encounter")

STATUS_PENDING = "pending"
STATUS_IN_PROGRESS = "in_progress"
STATUS_COMPLETED = "completed"
STATUS_DECLINED = "declined"
FIRST_ENCOUNTER_STATUSES = (
    STATUS_PENDING,
    STATUS_IN_PROGRESS,
    STATUS_COMPLETED,
    STATUS_DECLINED,
)

_DECLINE = re.compile(
    r"\b(no thanks|not now|don't want to|do not want to|leave me alone|stop asking|i decline)\b",
    re.I,
)
_PAUSE = re.compile(
    r"\b(later|pause|not right now|another time|continue later|maybe later)\b",
    re.I,
)
_URGENT = re.compile(
    r"\b(help me|emergency|chest pain|can't breathe|cannot breathe|i fell|i'm bleeding|heart attack|stroke|suicid)\b",
    re.I,
)
_SYMPTOM = re.compile(
    r"\b(pain|dizzy|fever|vomit|short of breath|bleeding|fell down|can't walk|cannot walk)\b",
    re.I,
)


def classify_utterance(utterance: str) -> str:
    text = (utterance or "").strip()
    if not text:
        return "empty"
    if _URGENT.search(text) or _SYMPTOM.search(text):
        return "urgent"
    if _DECLINE.search(text):
        return "decline"
    if _PAUSE.search(text):
        return "pause"
    return "eligible"


def _display_status(value: str | None) -> str:
    raw = (value or STATUS_PENDING).strip().lower()
    return raw if raw in FIRST_ENCOUNTER_STATUSES else STATUS_PENDING


async def _known_facts(db: AsyncSession, client: AiAgent) -> list[str]:
    if not await imported_profile_usable(db, client.id, client.organization_id):
        return []
    rows = (
        await db.execute(
            select(CcPrivateKnowledgeRecord).where(
                CcPrivateKnowledgeRecord.client_id == client.id,
                CcPrivateKnowledgeRecord.status == "active",
            )
        )
    ).scalars().all()
    preferred: list[CcPrivateKnowledgeRecord] = []
    for row in rows:
        if _org(row.organization_id) != _org(client.organization_id):
            continue
        if not companion_available(row) or not is_imported_profile_record(row):
            continue
        preferred.append(row)
    preferred.sort(
        key=lambda row: (
            0 if row.category == "Interests & Hobbies" else 1,
            0 if "Preferred name" in (row.title or "") else 1,
            row.knowledge_id,
        )
    )
    facts: list[str] = []
    for row in preferred[:3]:
        title = (row.title or "").strip()
        content = (row.content or "").strip()
        if content:
            facts.append(f"{title}: {content}" if title else content)
    return facts


def build_first_encounter_instructions(
    *,
    companion_name: str,
    status: str,
    facts: list[str],
) -> str:
    name = (companion_name or "your AI companion").strip() or "your AI companion"
    lines = [
        "First Encounter guidance:",
        f"You are {name}. This is a getting-to-know-you conversation, not a questionnaire.",
        "Begin naturally, for example: "
        f"\"Hello! I'm {name}, your AI companion. I'd love to get to know you a little better.\"",
        "Ask at most one gentle follow-up. Do not repeat a question whose answer is already known.",
        "The client may decline, pause, or continue later. Respect that immediately.",
        "Do not interrupt urgent requests, health symptoms, or Care & Wellness trigger handling.",
        "Do not invent personal facts. Do not store this conversation automatically.",
        "Do not treat speech generation or queueing as a completed introduction.",
    ]
    if facts:
        lines.append("Authorized profile facts you may use:")
        lines.extend(f"- {fact}" for fact in facts[:3])
        lines.append(
            "Where appropriate, make one personal remark, such as asking about a known interest."
        )
    if status == STATUS_IN_PROGRESS:
        lines.append("The introduction is already in progress. Continue gently without restarting it.")
    return "\n".join(lines)


async def prepare_first_encounter_turn(
    db: AsyncSession,
    *,
    client_id: str,
    utterance: str,
    companion_name: str = "",
    trigger_handled: bool = False,
    connection_only: bool = False,
) -> dict[str, Any]:
    """Advance First Encounter for one human turn. Never starts on connect."""
    client = await db.get(AiAgent, client_id)
    if client is None:
        return {"active": False, "reason": "client_not_found", "status": STATUS_PENDING}
    await prepare_imported_knowledge(db, client_id, reason="first_encounter")
    state = await ensure_import_state(db, client)
    status = _display_status(state.first_encounter_status)
    if connection_only:
        return {
            "active": False,
            "reason": "connection_does_not_start_encounter",
            "status": status,
            "instructions": "",
        }
    kind = classify_utterance(utterance)
    if trigger_handled:
        return {"active": False, "reason": "trigger_handled", "status": status, "instructions": ""}
    if kind == "urgent":
        return {"active": False, "reason": "urgent_or_symptom", "status": status, "instructions": ""}
    if status in {STATUS_COMPLETED, STATUS_DECLINED}:
        return {"active": False, "reason": status, "status": status, "instructions": ""}
    if kind == "decline":
        state.first_encounter_status = STATUS_DECLINED
        state.first_encounter_updated_at = _now()
        await db.flush()
        log.info("first encounter declined client=%s", client_id)
        return {"active": False, "reason": "declined", "status": STATUS_DECLINED, "instructions": ""}
    if kind == "pause":
        state.first_encounter_status = STATUS_PENDING
        state.first_encounter_updated_at = _now()
        await db.flush()
        log.info("first encounter paused client=%s", client_id)
        return {"active": False, "reason": "paused", "status": STATUS_PENDING, "instructions": ""}
    if kind != "eligible":
        return {"active": False, "reason": kind, "status": status, "instructions": ""}

    if status == STATUS_IN_PROGRESS and state.introduction_delivered_at is not None:
        state.first_encounter_status = STATUS_COMPLETED
        state.first_encounter_updated_at = _now()
        await db.flush()
        log.info("first encounter completed client=%s", client_id)
        return {"active": False, "reason": "completed", "status": STATUS_COMPLETED, "instructions": ""}

    if status == STATUS_PENDING:
        state.first_encounter_status = STATUS_IN_PROGRESS
        state.first_encounter_updated_at = _now()
        await db.flush()
        status = STATUS_IN_PROGRESS
        log.info("first encounter started client=%s", client_id)

    facts = await _known_facts(db, client)
    instructions = build_first_encounter_instructions(
        companion_name=companion_name,
        status=status,
        facts=facts,
    )
    return {
        "active": True,
        "reason": "in_progress",
        "status": status,
        "instructions": instructions,
        "usedImportedKnowledge": bool(facts),
    }


async def mark_introduction_queued(db: AsyncSession, client_id: str) -> dict[str, Any]:
    client = await db.get(AiAgent, client_id)
    if client is None:
        return {"status": STATUS_PENDING, "completed": False}
    state = await ensure_import_state(db, client)
    if _display_status(state.first_encounter_status) == STATUS_IN_PROGRESS:
        state.introduction_queued_at = _now()
        state.first_encounter_updated_at = _now()
        await db.flush()
    return {
        "status": _display_status(state.first_encounter_status),
        "completed": False,
        "queued": True,
    }


async def mark_introduction_delivered(db: AsyncSession, client_id: str) -> dict[str, Any]:
    """Record Delivery Acknowledgement. Delivery alone does not complete."""
    client = await db.get(AiAgent, client_id)
    if client is None:
        return {"status": STATUS_PENDING, "completed": False}
    state = await ensure_import_state(db, client)
    if _display_status(state.first_encounter_status) == STATUS_IN_PROGRESS:
        state.introduction_delivered_at = _now()
        state.first_encounter_updated_at = _now()
        await db.flush()
    return {
        "status": _display_status(state.first_encounter_status),
        "completed": False,
        "delivered": True,
    }


async def first_encounter_admin_view(db: AsyncSession, client_id: str) -> dict[str, Any]:
    view = await profile_import_status_for_client(db, client_id)
    view["firstEncounterStatus"] = _display_status(view.get("firstEncounterStatus"))
    return view
