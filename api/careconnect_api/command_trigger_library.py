"""Master trigger libraries, assignment, copy, and agent isolation."""
from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .command_trigger import (
    INTEGRATION_REVEL,
    _json_list,
    _json_obj,
    approved_commands,
    parse_arguments,
    validate_trigger_fields,
)
from .command_trigger_actions import (
    LIBRARY_CARE,
    LIBRARY_DEVICE,
    dump_actions,
    legacy_fields_from_actions,
    load_actions,
    normalize_actions,
    parse_library_type,
)
from .command_trigger_match import MATCH_METHODS
from .models import (
    AiAgent,
    AiDevice,
    CcAgentTrigger,
    CcTriggerAssignment,
    CcTriggerAssignmentHistory,
    CcTriggerLibrary,
    CcTriggerLibraryItem,
    CcTriggerLibraryRevision,
    CcTriggerOverride,
    CcVirtualAgentBinding,
)
from .revel_nexus import normalize_mac
from .trigger_zones import apply_zone_name, zone_from_arguments

SOURCE_ASSIGNED = "assigned"
SOURCE_COPIED = "copied"
SOURCE_AGENT = "agent"
_COMMAND_FIELDS = ("commandName", "arguments", "integration")


def _public_item(row: CcTriggerLibraryItem) -> dict[str, Any]:
    item = {
        "id": row.id,
        "libraryId": row.library_id,
        "name": row.name,
        "description": row.description,
        "phrases": _json_list(row.phrases_json),
        "matchingMethod": row.matching_method,
        "integration": row.integration,
        "commandName": row.command_name,
        "arguments": _json_obj(row.arguments_json),
        "spokenResponse": row.spoken_response,
        "priority": row.priority,
        "cooldownSeconds": row.cooldown_seconds,
        "enabled": bool(row.enabled),
        "actionsJson": row.actions_json,
        "zoneName": zone_from_arguments(_json_obj(row.arguments_json)),
    }
    item["actions"] = load_actions(row.actions_json, item)
    return item


def _public_agent_trigger(row: CcAgentTrigger) -> dict[str, Any]:
    item = {
        "id": row.id,
        "agentId": row.agent_id,
        "source": row.source,
        "sourceLibraryId": row.source_library_id,
        "sourceItemId": row.source_item_id,
        "name": row.name,
        "description": row.description,
        "phrases": _json_list(row.phrases_json),
        "matchingMethod": row.matching_method,
        "integration": row.integration,
        "commandName": row.command_name,
        "arguments": _json_obj(row.arguments_json),
        "spokenResponse": row.spoken_response,
        "priority": row.priority,
        "cooldownSeconds": row.cooldown_seconds,
        "enabled": bool(row.enabled),
        "actionsJson": row.actions_json,
        "zoneName": zone_from_arguments(_json_obj(row.arguments_json)),
    }
    item["actions"] = load_actions(row.actions_json, item)
    return item


async def _record(
    db: AsyncSession,
    *,
    action: str,
    library_id: int | None = None,
    agent_id: str | None = None,
    detail: dict[str, Any] | None = None,
) -> None:
    db.add(
        CcTriggerAssignmentHistory(
            library_id=library_id,
            agent_id=agent_id,
            action=action,
            detail_json=json.dumps(detail or {}, separators=(",", ":")),
        )
    )


async def _snapshot(db: AsyncSession, library: CcTriggerLibrary) -> None:
    items = await list_library_items(db, library.id)
    db.add(
        CcTriggerLibraryRevision(
            library_id=library.id,
            revision=library.revision,
            snapshot_json=json.dumps(
                {"name": library.name, "enabled": bool(library.enabled), "items": items},
                separators=(",", ":"),
            ),
        )
    )


async def assigned_agents(db: AsyncSession, library_id: int) -> list[dict[str, Any]]:
    rows = (
        await db.execute(
            select(CcTriggerAssignment).where(CcTriggerAssignment.library_id == library_id)
        )
    ).scalars().all()
    out = []
    for row in rows:
        agent = (
            await db.execute(select(AiAgent).where(AiAgent.id == row.agent_id))
        ).scalar_one_or_none()
        out.append(
            {
                "agentId": row.agent_id,
                "agentName": agent.agent_name if agent else row.agent_id,
                "enabled": bool(row.enabled),
                "pendingReview": bool(row.pending_review),
                "assignedRevision": row.assigned_revision,
            }
        )
    return out


def public_library(row: CcTriggerLibrary, *, agents: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {
        "id": row.id,
        "name": row.name,
        "description": row.description,
        "enabled": bool(row.enabled),
        "revision": row.revision,
        "libraryType": row.library_type or LIBRARY_DEVICE,
        "assignedAgents": agents or [],
        "assignedCount": len(agents or []),
    }


async def list_libraries(db: AsyncSession, query: str | None = None) -> list[dict[str, Any]]:
    rows = (
        await db.execute(select(CcTriggerLibrary).order_by(CcTriggerLibrary.id.desc()))
    ).scalars().all()
    needle = (query or "").strip().casefold()
    out = []
    for row in rows:
        if needle and needle not in f"{row.name} {row.description or ''}".casefold():
            continue
        agents = await assigned_agents(db, row.id)
        item = public_library(row, agents=agents)
        item["triggers"] = await list_library_items(db, row.id)
        out.append(item)
    return out


async def get_library(db: AsyncSession, library_id: int) -> CcTriggerLibrary | None:
    return (
        await db.execute(select(CcTriggerLibrary).where(CcTriggerLibrary.id == library_id))
    ).scalar_one_or_none()


async def list_library_items(db: AsyncSession, library_id: int) -> list[dict[str, Any]]:
    rows = (
        await db.execute(
            select(CcTriggerLibraryItem)
            .where(CcTriggerLibraryItem.library_id == library_id)
            .order_by(CcTriggerLibraryItem.priority.desc(), CcTriggerLibraryItem.id.asc())
        )
    ).scalars().all()
    return [_public_item(row) for row in rows]


async def create_library(db: AsyncSession, payload: dict[str, Any]) -> dict[str, Any]:
    name = str(payload.get("name") or "").strip()
    if not name:
        raise ValueError("name is required")
    library_type = parse_library_type(payload.get("libraryType"))
    row = CcTriggerLibrary(
        name=name[:128],
        description=(str(payload.get("description") or "").strip() or None),
        enabled=1 if payload.get("enabled", True) else 0,
        revision=1,
        library_type=library_type,
    )
    db.add(row)
    await db.flush()
    await _snapshot(db, row)
    await _record(db, action="create_library", library_id=row.id, detail={"name": row.name})
    await db.commit()
    await db.refresh(row)
    return public_library(row, agents=[])


async def update_library(db: AsyncSession, library_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    row = await get_library(db, library_id)
    if row is None:
        raise KeyError("library not found")
    if payload.get("name"):
        row.name = str(payload["name"]).strip()[:128]
    if "description" in payload:
        row.description = str(payload.get("description") or "").strip() or None
    if "enabled" in payload and payload["enabled"] is not None:
        row.enabled = 1 if payload["enabled"] else 0
    if payload.get("libraryType") and parse_library_type(payload.get("libraryType")) != (row.library_type or LIBRARY_DEVICE):
        raise ValueError("library type is chosen at creation and cannot be changed")
    row.revision = int(row.revision or 1) + 1
    await _snapshot(db, row)
    await _record(db, action="update_library", library_id=row.id)
    await db.commit()
    await db.refresh(row)
    return public_library(row, agents=await assigned_agents(db, row.id))


async def duplicate_library(db: AsyncSession, library_id: int, name: str | None = None) -> dict[str, Any]:
    row = await get_library(db, library_id)
    if row is None:
        raise KeyError("library not found")
    copy = await create_library(
        db,
        {
            "name": name or f"Copy of {row.name}",
            "description": row.description,
            "enabled": bool(row.enabled),
            "libraryType": row.library_type or LIBRARY_DEVICE,
        },
    )
    for item in await list_library_items(db, library_id):
        await create_library_item(db, copy["id"], item)
    return await library_detail(db, copy["id"])


async def delete_library(db: AsyncSession, library_id: int, *, confirm: bool = False) -> dict[str, Any]:
    row = await get_library(db, library_id)
    if row is None:
        raise KeyError("library not found")
    agents = await assigned_agents(db, library_id)
    if agents and not confirm:
        raise ValueError("library is assigned; review affected agents before deleting")
    if agents:
        raise ValueError("remove assignments before deleting an active library")
    items = (
        await db.execute(select(CcTriggerLibraryItem).where(CcTriggerLibraryItem.library_id == library_id))
    ).scalars().all()
    for item in items:
        await db.delete(item)
    await db.delete(row)
    await _record(db, action="delete_library", library_id=library_id, detail={"name": row.name})
    await db.commit()
    return {"deleted": True, "id": library_id, "affectedAgents": agents}


async def library_detail(db: AsyncSession, library_id: int) -> dict[str, Any]:
    row = await get_library(db, library_id)
    if row is None:
        raise KeyError("library not found")
    agents = await assigned_agents(db, library_id)
    detail = public_library(row, agents=agents)
    detail["triggers"] = await list_library_items(db, library_id)
    detail["revisions"] = await list_revisions(db, library_id)
    detail["history"] = await list_assignment_history(db, library_id=library_id)
    return detail


async def list_revisions(db: AsyncSession, library_id: int) -> list[dict[str, Any]]:
    rows = (
        await db.execute(
            select(CcTriggerLibraryRevision)
            .where(CcTriggerLibraryRevision.library_id == library_id)
            .order_by(CcTriggerLibraryRevision.revision.desc())
        )
    ).scalars().all()
    return [
        {"id": row.id, "revision": row.revision, "createdAt": row.created_at.isoformat() if row.created_at else None}
        for row in rows
    ]


async def list_assignment_history(
    db: AsyncSession, *, library_id: int | None = None, agent_id: str | None = None
) -> list[dict[str, Any]]:
    stmt = select(CcTriggerAssignmentHistory).order_by(CcTriggerAssignmentHistory.id.desc()).limit(50)
    rows = (await db.execute(stmt)).scalars().all()
    out = []
    for row in rows:
        if library_id and row.library_id != library_id:
            continue
        if agent_id and row.agent_id != agent_id:
            continue
        detail = {}
        if row.detail_json:
            try:
                parsed = json.loads(row.detail_json)
                if isinstance(parsed, dict):
                    detail = parsed
            except json.JSONDecodeError:
                detail = {}
        out.append(
            {
                "id": row.id,
                "libraryId": row.library_id,
                "agentId": row.agent_id,
                "action": row.action,
                "detail": detail,
                "createdAt": row.created_at.isoformat() if row.created_at else None,
            }
        )
    return out


def _reject_master_device_fields(payload: dict[str, Any]) -> None:
    blob = json.dumps(payload).casefold()
    if any(token in blob for token in ("apikey", "api_key", "registration", "password", "secret")):
        raise ValueError("master libraries cannot embed credentials")
    if payload.get("deviceMac") or payload.get("targetDisplay"):
        raise ValueError("master libraries cannot embed a device or display id")


def _validate_care_fields(payload: dict[str, Any]) -> dict[str, Any]:
    name = str(payload.get("name") or "").strip()
    if not name:
        raise ValueError("name is required")
    method = str(payload.get("matchingMethod") or "keyword").strip() or "keyword"
    if method not in MATCH_METHODS:
        raise ValueError("matching method must be exact, keyword, or ai_intent")
    phrases = payload.get("phrases") or []
    if isinstance(phrases, str):
        phrases = [part.strip() for part in phrases.split("\n") if part.strip()]
    if not isinstance(phrases, list) or not [str(p).strip() for p in phrases if str(p).strip()]:
        raise ValueError("at least one phrase is required")
    spoken = str(payload.get("spokenResponse") or "").strip() or None
    if spoken and len(spoken) > 240:
        raise ValueError("spoken response is too long")
    return {
        "name": name[:128],
        "description": (str(payload.get("description") or "").strip() or None),
        "phrases": [str(p).strip()[:200] for p in phrases if str(p).strip()],
        "matching_method": method,
        "integration": LIBRARY_CARE,
        "command_name": "care_wellness",
        "arguments": {},
        "spoken_response": spoken,
        "priority": int(payload.get("priority") or 0),
        "cooldown_seconds": max(0, int(payload.get("cooldownSeconds") or 0)),
        "enabled": 1 if payload.get("enabled", True) else 0,
    }


async def _prepare_item_fields(
    db: AsyncSession,
    payload: dict[str, Any],
    *,
    library_type: str,
    require_agent: bool,
) -> dict[str, Any]:
    library_type = parse_library_type(library_type)
    if library_type == LIBRARY_DEVICE:
        payload = apply_zone_name(payload)
    allowed = await approved_commands(db, INTEGRATION_REVEL)
    actions = normalize_actions(
        payload.get("actions"),
        library_type=library_type,
        legacy=payload,
        allowed_commands=allowed,
    )
    legacy = legacy_fields_from_actions(actions, library_type)
    merged = {
        **payload,
        "integration": legacy["integration"],
        "commandName": legacy["commandName"],
        "arguments": legacy["arguments"],
        "spokenResponse": legacy["spokenResponse"] or payload.get("spokenResponse"),
    }
    if library_type == LIBRARY_CARE:
        fields = _validate_care_fields(merged)
    else:
        fields = validate_trigger_fields(
            merged,
            allowed,
            require_agent=require_agent,
            allow_device=False,
        )
    fields["actions"] = actions
    fields["actions_json"] = dump_actions(actions)
    return fields


def _actions_payload_for_update(library_type: str, current: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    merged = {**current, **payload}
    if payload.get("actions"):
        return merged
    if parse_library_type(library_type) == LIBRARY_CARE:
        actions = [dict(action) for action in (current.get("actions") or [])]
        if "spokenResponse" in payload:
            spoken = str(payload.get("spokenResponse") or "").strip()
            actions = [action for action in actions if action.get("type") != "spoken_response"]
            if spoken:
                actions.append({"type": "spoken_response", "order": 10, "condition": "always", "text": spoken})
        merged["actions"] = actions
        return merged
    merged.pop("actions", None)
    return merged


async def create_library_item(db: AsyncSession, library_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    library = await get_library(db, library_id)
    if library is None:
        raise KeyError("library not found")
    _reject_master_device_fields(payload)
    fields = await _prepare_item_fields(
        db,
        payload,
        library_type=library.library_type or LIBRARY_DEVICE,
        require_agent=False,
    )
    row = CcTriggerLibraryItem(
        library_id=library_id,
        name=fields["name"],
        description=fields["description"],
        phrases_json=json.dumps(fields["phrases"]),
        matching_method=fields["matching_method"],
        integration=fields["integration"],
        command_name=fields["command_name"],
        arguments_json=json.dumps(fields["arguments"], separators=(",", ":")),
        spoken_response=fields["spoken_response"],
        priority=fields["priority"],
        cooldown_seconds=fields["cooldown_seconds"],
        enabled=fields["enabled"],
        actions_json=fields["actions_json"],
    )
    db.add(row)
    library.revision = int(library.revision or 1) + 1
    await db.flush()
    await _snapshot(db, library)
    await _record(db, action="create_item", library_id=library_id, detail={"name": row.name})
    await db.commit()
    await db.refresh(row)
    return _public_item(row)


async def update_library_item(
    db: AsyncSession, library_id: int, item_id: int, payload: dict[str, Any]
) -> dict[str, Any]:
    library = await get_library(db, library_id)
    if library is None:
        raise KeyError("library not found")
    row = (
        await db.execute(
            select(CcTriggerLibraryItem).where(
                CcTriggerLibraryItem.id == item_id,
                CcTriggerLibraryItem.library_id == library_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise KeyError("trigger not found")
    _reject_master_device_fields(payload)
    current = _public_item(row)
    library_type = library.library_type or LIBRARY_DEVICE
    merged = _actions_payload_for_update(library_type, current, payload)
    if "zoneName" not in payload:
        merged.pop("zoneName", None)
    fields = await _prepare_item_fields(db, merged, library_type=library_type, require_agent=False)
    command_changed = (
        current.get("commandName") != fields["command_name"]
        or current.get("arguments") != fields["arguments"]
        or current.get("integration") != fields["integration"]
        or (bool(payload.get("actions")) and current.get("actions") != fields["actions"])
    )
    row.name = fields["name"]
    row.description = fields["description"]
    row.phrases_json = json.dumps(fields["phrases"])
    row.matching_method = fields["matching_method"]
    row.integration = fields["integration"]
    row.command_name = fields["command_name"]
    row.arguments_json = json.dumps(fields["arguments"], separators=(",", ":"))
    row.spoken_response = fields["spoken_response"]
    row.priority = fields["priority"]
    row.cooldown_seconds = fields["cooldown_seconds"]
    row.enabled = fields["enabled"]
    row.actions_json = fields["actions_json"]
    library.revision = int(library.revision or 1) + 1
    if command_changed:
        assignments = (
            await db.execute(
                select(CcTriggerAssignment).where(CcTriggerAssignment.library_id == library_id)
            )
        ).scalars().all()
        for assignment in assignments:
            assignment.pending_review = 1
    await _snapshot(db, library)
    await _record(
        db,
        action="update_item",
        library_id=library_id,
        detail={"itemId": item_id, "commandChanged": command_changed},
    )
    await db.commit()
    await db.refresh(row)
    return _public_item(row)


async def delete_library_item(db: AsyncSession, library_id: int, item_id: int) -> None:
    row = (
        await db.execute(
            select(CcTriggerLibraryItem).where(
                CcTriggerLibraryItem.id == item_id,
                CcTriggerLibraryItem.library_id == library_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise KeyError("trigger not found")
    await db.delete(row)
    library = await get_library(db, library_id)
    if library:
        library.revision = int(library.revision or 1) + 1
        await _snapshot(db, library)
    await _record(db, action="delete_item", library_id=library_id, detail={"itemId": item_id})
    await db.commit()


async def assign_library(db: AsyncSession, library_id: int, agent_id: str) -> dict[str, Any]:
    library = await get_library(db, library_id)
    if library is None:
        raise KeyError("library not found")
    agent = (await db.execute(select(AiAgent).where(AiAgent.id == agent_id))).scalar_one_or_none()
    if agent is None:
        raise ValueError("agent not found")
    existing = (
        await db.execute(
            select(CcTriggerAssignment).where(
                CcTriggerAssignment.library_id == library_id,
                CcTriggerAssignment.agent_id == agent_id,
            )
        )
    ).scalar_one_or_none()
    if existing is None:
        existing = CcTriggerAssignment(
            library_id=library_id,
            agent_id=agent_id,
            enabled=1,
            assigned_revision=library.revision,
            pending_review=0,
        )
        db.add(existing)
    else:
        existing.enabled = 1
        existing.assigned_revision = library.revision
        existing.pending_review = 0
    await _record(db, action="assign", library_id=library_id, agent_id=agent_id)
    await db.commit()
    return {"libraryId": library_id, "agentId": agent_id, "source": SOURCE_ASSIGNED}


async def copy_library(db: AsyncSession, library_id: int, agent_id: str) -> dict[str, Any]:
    library = await get_library(db, library_id)
    if library is None:
        raise KeyError("library not found")
    agent = (await db.execute(select(AiAgent).where(AiAgent.id == agent_id))).scalar_one_or_none()
    if agent is None:
        raise ValueError("agent not found")
    created = []
    for item in await list_library_items(db, library_id):
        row = CcAgentTrigger(
            agent_id=agent_id,
            source=SOURCE_COPIED,
            source_library_id=library_id,
            source_item_id=item["id"],
            name=item["name"],
            description=item.get("description"),
            phrases_json=json.dumps(item["phrases"]),
            matching_method=item["matchingMethod"],
            integration=item["integration"],
            command_name=item["commandName"],
            arguments_json=json.dumps(item["arguments"], separators=(",", ":")),
            spoken_response=item.get("spokenResponse"),
            priority=item["priority"],
            cooldown_seconds=item["cooldownSeconds"],
            enabled=1 if item["enabled"] else 0,
            actions_json=item.get("actionsJson") or dump_actions(item.get("actions") or []),
        )
        db.add(row)
        created.append(item["name"])
    await _record(
        db,
        action="copy",
        library_id=library_id,
        agent_id=agent_id,
        detail={"copied": created, "sourceLibrary": library.name},
    )
    await db.commit()
    return {"libraryId": library_id, "agentId": agent_id, "source": SOURCE_COPIED, "copied": len(created)}


async def unassign_library(db: AsyncSession, library_id: int, agent_id: str) -> dict[str, Any]:
    row = (
        await db.execute(
            select(CcTriggerAssignment).where(
                CcTriggerAssignment.library_id == library_id,
                CcTriggerAssignment.agent_id == agent_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise KeyError("assignment not found")
    overrides = (
        await db.execute(select(CcTriggerOverride).where(CcTriggerOverride.assignment_id == row.id))
    ).scalars().all()
    for override in overrides:
        await db.delete(override)
    await db.delete(row)
    await _record(db, action="unassign", library_id=library_id, agent_id=agent_id)
    await db.commit()
    return {"removed": True, "libraryId": library_id, "agentId": agent_id}


async def review_assignment(db: AsyncSession, library_id: int, agent_id: str) -> dict[str, Any]:
    library = await get_library(db, library_id)
    row = (
        await db.execute(
            select(CcTriggerAssignment).where(
                CcTriggerAssignment.library_id == library_id,
                CcTriggerAssignment.agent_id == agent_id,
            )
        )
    ).scalar_one_or_none()
    if library is None or row is None:
        raise KeyError("assignment not found")
    row.pending_review = 0
    row.assigned_revision = library.revision
    overrides = (
        await db.execute(select(CcTriggerOverride).where(CcTriggerOverride.assignment_id == row.id))
    ).scalars().all()
    for override in overrides:
        override.pending_review = 0
    await _record(db, action="review", library_id=library_id, agent_id=agent_id)
    await db.commit()
    return {"libraryId": library_id, "agentId": agent_id, "pendingReview": False}


async def set_assignment_enabled(
    db: AsyncSession, library_id: int, agent_id: str, enabled: bool
) -> dict[str, Any]:
    row = (
        await db.execute(
            select(CcTriggerAssignment).where(
                CcTriggerAssignment.library_id == library_id,
                CcTriggerAssignment.agent_id == agent_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise KeyError("assignment not found")
    row.enabled = 1 if enabled else 0
    await _record(
        db,
        action="assignment_enabled" if enabled else "assignment_disabled",
        library_id=library_id,
        agent_id=agent_id,
    )
    await db.commit()
    return {"libraryId": library_id, "agentId": agent_id, "enabled": enabled}


async def save_override(
    db: AsyncSession, agent_id: str, library_id: int, item_id: int, payload: dict[str, Any]
) -> dict[str, Any]:
    assignment = (
        await db.execute(
            select(CcTriggerAssignment).where(
                CcTriggerAssignment.library_id == library_id,
                CcTriggerAssignment.agent_id == agent_id,
            )
        )
    ).scalar_one_or_none()
    if assignment is None:
        raise KeyError("assignment not found")
    row = (
        await db.execute(
            select(CcTriggerOverride).where(
                CcTriggerOverride.assignment_id == assignment.id,
                CcTriggerOverride.library_item_id == item_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        row = CcTriggerOverride(assignment_id=assignment.id, library_item_id=item_id)
        db.add(row)
    command_changed = False
    if "enabled" in payload and payload["enabled"] is not None:
        row.enabled = 1 if payload["enabled"] else 0
    if payload.get("commandName"):
        allowed = await approved_commands(db, INTEGRATION_REVEL)
        if payload["commandName"] not in allowed:
            raise ValueError("command is not on the approved list")
        command_changed = row.command_name != payload["commandName"]
        row.command_name = str(payload["commandName"])
    if "arguments" in payload:
        arguments = parse_arguments(payload.get("arguments"))
        command_changed = True
        row.arguments_json = json.dumps(arguments, separators=(",", ":"))
    if payload.get("phrases"):
        phrases = payload["phrases"]
        if isinstance(phrases, str):
            phrases = [part.strip() for part in phrases.split("\n") if part.strip()]
        row.phrases_json = json.dumps(phrases)
    if "spokenResponse" in payload:
        row.spoken_response = str(payload.get("spokenResponse") or "").strip() or None
    if payload.get("priority") is not None:
        row.priority = int(payload["priority"])
    if command_changed:
        row.pending_review = 1
        assignment.pending_review = 1
    await _record(
        db,
        action="override",
        library_id=library_id,
        agent_id=agent_id,
        detail={"itemId": item_id, "commandChanged": command_changed},
    )
    await db.commit()
    return {"agentId": agent_id, "libraryId": library_id, "itemId": item_id, "pendingReview": bool(row.pending_review)}


async def create_agent_trigger(db: AsyncSession, agent_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    library_type = parse_library_type(payload.get("libraryType") or LIBRARY_DEVICE)
    if any(isinstance(action, dict) and action.get("type") == "care_wellness_assessment" for action in (payload.get("actions") or [])):
        library_type = LIBRARY_CARE
    fields = await _prepare_item_fields(
        db,
        {**payload, "agentId": agent_id},
        library_type=library_type,
        require_agent=True,
    )
    row = CcAgentTrigger(
        agent_id=agent_id,
        source=SOURCE_AGENT,
        name=fields["name"],
        description=fields["description"],
        phrases_json=json.dumps(fields["phrases"]),
        matching_method=fields["matching_method"],
        integration=fields["integration"],
        command_name=fields["command_name"],
        arguments_json=json.dumps(fields["arguments"], separators=(",", ":")),
        spoken_response=fields["spoken_response"],
        priority=fields["priority"],
        cooldown_seconds=fields["cooldown_seconds"],
        enabled=fields["enabled"],
        actions_json=fields["actions_json"],
    )
    db.add(row)
    await _record(db, action="create_agent_trigger", agent_id=agent_id, detail={"name": row.name})
    await db.commit()
    await db.refresh(row)
    return _public_agent_trigger(row)


async def update_agent_trigger(
    db: AsyncSession, agent_id: str, trigger_id: int, payload: dict[str, Any]
) -> dict[str, Any]:
    row = (
        await db.execute(
            select(CcAgentTrigger).where(CcAgentTrigger.id == trigger_id, CcAgentTrigger.agent_id == agent_id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise KeyError("trigger not found")
    current = _public_agent_trigger(row)
    library_type = LIBRARY_CARE if current.get("integration") == LIBRARY_CARE else LIBRARY_DEVICE
    merged = _actions_payload_for_update(library_type, current, {**payload, "agentId": agent_id})
    if "zoneName" not in payload:
        merged.pop("zoneName", None)
    fields = await _prepare_item_fields(db, merged, library_type=library_type, require_agent=True)
    row.name = fields["name"]
    row.description = fields["description"]
    row.phrases_json = json.dumps(fields["phrases"])
    row.matching_method = fields["matching_method"]
    row.integration = fields["integration"]
    row.command_name = fields["command_name"]
    row.arguments_json = json.dumps(fields["arguments"], separators=(",", ":"))
    row.spoken_response = fields["spoken_response"]
    row.priority = fields["priority"]
    row.cooldown_seconds = fields["cooldown_seconds"]
    row.enabled = fields["enabled"]
    row.actions_json = fields["actions_json"]
    await db.commit()
    await db.refresh(row)
    return _public_agent_trigger(row)


async def delete_agent_trigger(db: AsyncSession, agent_id: str, trigger_id: int) -> None:
    row = (
        await db.execute(
            select(CcAgentTrigger).where(CcAgentTrigger.id == trigger_id, CcAgentTrigger.agent_id == agent_id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise KeyError("trigger not found")
    await db.delete(row)
    await db.commit()


def _apply_override(item: dict[str, Any], override: CcTriggerOverride | None) -> dict[str, Any]:
    if override is None:
        return item
    out = dict(item)
    if override.enabled is not None:
        out["enabled"] = bool(override.enabled)
    if override.command_name:
        out["commandName"] = override.command_name
    if override.arguments_json:
        out["arguments"] = _json_obj(override.arguments_json)
    if override.phrases_json:
        out["phrases"] = _json_list(override.phrases_json)
    if override.spoken_response is not None:
        out["spokenResponse"] = override.spoken_response
    if override.priority is not None:
        out["priority"] = override.priority
    actions = [dict(action) for action in (out.get("actions") or [])]
    for action in actions:
        if action.get("type") == "device_command":
            if override.command_name:
                action["commandName"] = override.command_name
            if override.arguments_json:
                action["arguments"] = out.get("arguments") or {}
        if action.get("type") == "spoken_response" and override.spoken_response is not None:
            action["text"] = override.spoken_response
    if actions:
        out["actions"] = actions
        out["actionsJson"] = dump_actions(actions)
    out["overridden"] = True
    out["pendingReview"] = bool(override.pending_review)
    return out


async def effective_triggers_for_agent(db: AsyncSession, agent_id: str) -> list[dict[str, Any]]:
    """Load only this agent's assigned, copied, and own triggers."""
    owned = (
        await db.execute(select(CcAgentTrigger).where(CcAgentTrigger.agent_id == agent_id))
    ).scalars().all()
    effective = []
    for row in owned:
        item = _public_agent_trigger(row)
        item["source"] = row.source
        item["agentId"] = agent_id
        item["libraryType"] = LIBRARY_CARE if item.get("integration") == LIBRARY_CARE else LIBRARY_DEVICE
        effective.append(item)

    assignments = (
        await db.execute(
            select(CcTriggerAssignment).where(CcTriggerAssignment.agent_id == agent_id)
        )
    ).scalars().all()
    for assignment in assignments:
        if not assignment.enabled:
            continue
        library = await get_library(db, assignment.library_id)
        if library is None or not library.enabled:
            continue
        overrides = {
            row.library_item_id: row
            for row in (
                await db.execute(
                    select(CcTriggerOverride).where(CcTriggerOverride.assignment_id == assignment.id)
                )
            ).scalars().all()
        }
        for item in await list_library_items(db, assignment.library_id):
            merged = _apply_override(item, overrides.get(item["id"]))
            pending = bool(assignment.pending_review) or bool(merged.get("pendingReview"))
            merged.update(
                {
                    "id": f"lib-{assignment.library_id}-{item['id']}",
                    "agentId": agent_id,
                    "source": SOURCE_ASSIGNED,
                    "sourceLibraryId": assignment.library_id,
                    "sourceItemId": item["id"],
                    "pendingReview": pending,
                    "enabled": bool(merged.get("enabled")) and not pending,
                    "libraryType": library.library_type or LIBRARY_DEVICE,
                }
            )
            effective.append(merged)
    return effective


async def agent_trigger_section(db: AsyncSession, agent_id: str) -> dict[str, Any]:
    assignments = (
        await db.execute(
            select(CcTriggerAssignment).where(CcTriggerAssignment.agent_id == agent_id)
        )
    ).scalars().all()
    assigned = []
    for assignment in assignments:
        library = await get_library(db, assignment.library_id)
        triggers: list[dict[str, Any]] = []
        if library is not None:
            overrides = {
                row.library_item_id: row
                for row in (
                    await db.execute(
                        select(CcTriggerOverride).where(CcTriggerOverride.assignment_id == assignment.id)
                    )
                ).scalars().all()
            }
            for item in await list_library_items(db, assignment.library_id):
                triggers.append(_apply_override(item, overrides.get(item["id"])))
        assigned.append(
            {
                "libraryId": assignment.library_id,
                "name": library.name if library else str(assignment.library_id),
                "enabled": bool(assignment.enabled),
                "pendingReview": bool(assignment.pending_review),
                "source": SOURCE_ASSIGNED,
                "triggers": triggers,
            }
        )
    owned = (
        await db.execute(select(CcAgentTrigger).where(CcAgentTrigger.agent_id == agent_id))
    ).scalars().all()
    return {
        "agentId": agent_id,
        "assigned": assigned,
        "owned": [_public_agent_trigger(row) for row in owned],
        "effective": await effective_triggers_for_agent(db, agent_id),
        "history": await list_assignment_history(db, agent_id=agent_id),
    }


async def resolve_execution_mac(
    db: AsyncSession, agent_id: str, device_mac: str | None
) -> str | None:
    """Resolve a Nexus MAC from the speaking device or the agent's bindings.

    Virtual agents do not need their own MAC. The bound care client's Watcher
    is used when present. Master libraries never supply the MAC.
    """
    incoming = normalize_mac(device_mac) if device_mac else None
    agent_macs = [
        normalize_mac(raw)
        for raw in (
            await db.execute(select(AiDevice.mac_address).where(AiDevice.agent_id == agent_id))
        ).scalars().all()
    ]
    agent_macs = [mac for mac in agent_macs if mac]
    if incoming and (not agent_macs or incoming in agent_macs):
        return incoming
    if agent_macs:
        return agent_macs[0]
    binding = (
        await db.execute(
            select(CcVirtualAgentBinding).where(CcVirtualAgentBinding.virtual_agent_id == agent_id)
        )
    ).scalars().first()
    if binding is None:
        return incoming
    client_macs = [
        normalize_mac(raw)
        for raw in (
            await db.execute(select(AiDevice.mac_address).where(AiDevice.agent_id == binding.client_id))
        ).scalars().all()
    ]
    client_macs = [mac for mac in client_macs if mac]
    if incoming and incoming in client_macs:
        return incoming
    return client_macs[0] if client_macs else incoming
