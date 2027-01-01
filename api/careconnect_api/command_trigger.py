"""Command Trigger Library. Reuses the Revel connector and allowlists."""
from __future__ import annotations

import json
import logging
import re
import time
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .command_trigger_match import (
    MATCH_AI_INTENT,
    MATCH_METHODS,
    _trigger_is_portal_information,
    is_portal_connectivity_question,
    select_trigger,
)
from .models import CcCommandApproved, CcCommandTrigger, CcCommandTriggerHistory
from .revel_nexus import (
    ASHLEY_TOOLS,
    CUSTOM_COMMANDS,
    dispatch_command,
    execute_enabled,
    get_screenshot,
    get_status,
    normalize_mac,
    resolve_player_for_mac,
)
from .revel_rest import RevelRestError, send_device_commands

log = logging.getLogger("command_trigger")

INTEGRATION_REVEL = "revel"
SUPPORTED_INTEGRATIONS = (INTEGRATION_REVEL,)
# Later adapters (Homey, plugs, lighting, BridgingCare, MCP, reminders) register here.
INTEGRATION_ADAPTERS = {INTEGRATION_REVEL: "revel"}

_CUSTOM_NAME_RE = re.compile(r"^nexus_[a-z0-9_]{1,48}$")
_SAFE_RESULT_KEYS = {
    "action",
    "apiAccepted",
    "playerExecuted",
    "executionEvidence",
    "reason",
    "executeEnabled",
    "deviceId",
    "httpStatus",
    "dryRun",
    "command",
    "screenshot",
    "nexusMac",
}

_LAST_FIRE: dict[tuple[str, str], float] = {}
_LAST_QUESTION: dict[tuple[str, str], str] = {}
_LAST_RECOGNIZED: dict[tuple[str, str], str] = {}
_DUPLICATE_WINDOW_SECONDS = 2.0


def builtin_commands() -> list[str]:
    names = list(ASHLEY_TOOLS)
    for item in CUSTOM_COMMANDS:
        if item not in names:
            names.append(item)
    return names


def _json_list(raw: str | None) -> list[str]:
    try:
        payload = json.loads(raw or "[]")
    except json.JSONDecodeError:
        return []
    if not isinstance(payload, list):
        return []
    return [str(item).strip() for item in payload if str(item).strip()]


def _json_obj(raw: str | None) -> dict[str, Any]:
    try:
        payload = json.loads(raw or "{}")
    except json.JSONDecodeError as exc:
        raise ValueError("arguments must be valid JSON") from exc
    if not isinstance(payload, dict):
        raise ValueError("arguments must be a JSON object")
    return payload


def parse_arguments(raw: Any) -> dict[str, Any]:
    if raw is None or raw == "":
        return {}
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        return _json_obj(raw)
    raise ValueError("arguments must be a JSON object")


def public_trigger(row: CcCommandTrigger) -> dict[str, Any]:
    return {
        "id": row.id,
        "name": row.name,
        "description": row.description,
        "phrases": _json_list(row.phrases_json),
        "matchingMethod": row.matching_method,
        "integration": row.integration,
        "commandName": row.command_name,
        "arguments": _json_obj(row.arguments_json),
        "agentId": row.agent_id,
        "deviceMac": row.device_mac,
        "targetDisplay": row.target_display,
        "spokenResponse": row.spoken_response,
        "priority": row.priority,
        "cooldownSeconds": row.cooldown_seconds,
        "enabled": bool(row.enabled),
        "createdAt": row.created_at.isoformat() if row.created_at else None,
        "updatedAt": row.updated_at.isoformat() if row.updated_at else None,
    }


def _safe_result(result: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(result, dict):
        return {}
    out = {key: result[key] for key in _SAFE_RESULT_KEYS if key in result}
    screenshot = out.get("screenshot")
    if isinstance(screenshot, dict):
        out["screenshot"] = {
            "byteLength": screenshot.get("byteLength"),
            "contentType": screenshot.get("contentType") or "image/jpeg",
        }
    command = out.get("command")
    if isinstance(command, dict):
        out["command"] = {"name": command.get("name"), "arg": command.get("arg")}
    return out


async def approved_commands(db: AsyncSession, integration: str = INTEGRATION_REVEL) -> list[str]:
    names = builtin_commands() if integration == INTEGRATION_REVEL else []
    rows = (
        await db.execute(
            select(CcCommandApproved).where(CcCommandApproved.integration == integration)
        )
    ).scalars().all()
    for row in rows:
        if row.command_name not in names:
            names.append(row.command_name)
    return names


async def add_approved_command(db: AsyncSession, integration: str, command_name: str) -> dict[str, Any]:
    if integration not in SUPPORTED_INTEGRATIONS:
        raise ValueError("integration is not available yet")
    name = (command_name or "").strip()
    if name in builtin_commands():
        return {"integration": integration, "commandName": name, "builtin": True}
    if not _CUSTOM_NAME_RE.match(name):
        raise ValueError("custom command names must look like nexus_example")
    existing = (
        await db.execute(
            select(CcCommandApproved).where(
                CcCommandApproved.integration == integration,
                CcCommandApproved.command_name == name,
            )
        )
    ).scalar_one_or_none()
    if existing is None:
        db.add(CcCommandApproved(integration=integration, command_name=name))
        await db.commit()
    return {"integration": integration, "commandName": name, "builtin": False}


def validate_trigger_fields(
    payload: dict[str, Any],
    allowed_commands: list[str],
    *,
    require_agent: bool = True,
    allow_device: bool = True,
) -> dict[str, Any]:
    name = str(payload.get("name") or "").strip()
    if not name:
        raise ValueError("name is required")
    method = str(payload.get("matchingMethod") or "").strip()
    if method not in MATCH_METHODS:
        raise ValueError("matching method must be exact, keyword, or ai_intent")
    integration = str(payload.get("integration") or "").strip()
    if integration not in SUPPORTED_INTEGRATIONS:
        raise ValueError("only the Revel integration is available")
    command = str(payload.get("commandName") or "").strip()
    if command not in allowed_commands:
        raise ValueError("command is not on the approved list")
    phrases = payload.get("phrases") or []
    if isinstance(phrases, str):
        phrases = [part.strip() for part in phrases.split("\n") if part.strip()]
    if not isinstance(phrases, list) or not [str(p).strip() for p in phrases if str(p).strip()]:
        raise ValueError("at least one phrase is required")
    clean_phrases = [str(p).strip()[:200] for p in phrases if str(p).strip()]
    arguments = parse_arguments(payload.get("arguments"))
    _reject_unsafe_args(arguments)
    if command not in {"revel_get_status", "revel_get_screenshot", "status", "screenshot"}:
        if command in builtin_commands():
            from .revel_nexus import build_custom_command

            try:
                build_custom_command(command, arguments)
            except RevelRestError as exc:
                raise ValueError(str(exc)) from exc
    agent_id = str(payload.get("agentId") or "").strip()
    if require_agent and not agent_id:
        raise ValueError("assigned agent is required")
    if not allow_device and (payload.get("deviceMac") or payload.get("targetDisplay")):
        raise ValueError("master libraries cannot embed a device or display id")
    device_mac = normalize_mac(payload.get("deviceMac")) if allow_device and payload.get("deviceMac") else None
    if allow_device and payload.get("deviceMac") and not device_mac:
        raise ValueError("device MAC is invalid")
    spoken = str(payload.get("spokenResponse") or "").strip() or None
    if spoken and len(spoken) > 240:
        raise ValueError("spoken response is too long")
    return {
        "name": name[:128],
        "description": (str(payload.get("description") or "").strip() or None),
        "phrases": clean_phrases,
        "matching_method": method,
        "integration": integration,
        "command_name": command,
        "arguments": arguments,
        "agent_id": agent_id[:32] if agent_id else None,
        "device_mac": device_mac,
        "target_display": (
            (str(payload.get("targetDisplay") or "").strip() or None) if allow_device else None
        ),
        "spoken_response": spoken,
        "priority": int(payload.get("priority") or 0),
        "cooldown_seconds": max(0, int(payload.get("cooldownSeconds") or 0)),
        "enabled": 1 if payload.get("enabled", True) else 0,
    }


async def list_triggers(
    db: AsyncSession,
    *,
    query: str | None = None,
    integration: str | None = None,
    agent_id: str | None = None,
    device_mac: str | None = None,
) -> list[dict[str, Any]]:
    stmt = select(CcCommandTrigger).order_by(CcCommandTrigger.priority.desc(), CcCommandTrigger.id.desc())
    rows = (await db.execute(stmt)).scalars().all()
    out = []
    needle = (query or "").strip().casefold()
    mac = normalize_mac(device_mac) if device_mac else None
    for row in rows:
        item = public_trigger(row)
        if integration and item["integration"] != integration:
            continue
        if agent_id and item["agentId"] != agent_id:
            continue
        if mac and item["deviceMac"] not in {None, mac}:
            continue
        if needle:
            blob = " ".join(
                [
                    item["name"],
                    item.get("description") or "",
                    " ".join(item["phrases"]),
                    item["commandName"],
                ]
            ).casefold()
            if needle not in blob:
                continue
        out.append(item)
    return out


async def get_trigger(db: AsyncSession, trigger_id: int) -> CcCommandTrigger | None:
    return (
        await db.execute(select(CcCommandTrigger).where(CcCommandTrigger.id == trigger_id))
    ).scalar_one_or_none()


async def create_trigger(db: AsyncSession, payload: dict[str, Any]) -> dict[str, Any]:
    allowed = await approved_commands(db, str(payload.get("integration") or INTEGRATION_REVEL))
    fields = validate_trigger_fields(payload, allowed)
    row = CcCommandTrigger(
        name=fields["name"],
        description=fields["description"],
        phrases_json=json.dumps(fields["phrases"]),
        matching_method=fields["matching_method"],
        integration=fields["integration"],
        command_name=fields["command_name"],
        arguments_json=json.dumps(fields["arguments"], separators=(",", ":")),
        agent_id=fields["agent_id"],
        device_mac=fields["device_mac"],
        target_display=fields["target_display"],
        spoken_response=fields["spoken_response"],
        priority=fields["priority"],
        cooldown_seconds=fields["cooldown_seconds"],
        enabled=fields["enabled"],
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return public_trigger(row)


async def update_trigger(db: AsyncSession, trigger_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    row = await get_trigger(db, trigger_id)
    if row is None:
        raise KeyError("trigger not found")
    current = public_trigger(row)
    merged = {**current, **payload}
    allowed = await approved_commands(db, str(merged.get("integration") or INTEGRATION_REVEL))
    fields = validate_trigger_fields(merged, allowed)
    row.name = fields["name"]
    row.description = fields["description"]
    row.phrases_json = json.dumps(fields["phrases"])
    row.matching_method = fields["matching_method"]
    row.integration = fields["integration"]
    row.command_name = fields["command_name"]
    row.arguments_json = json.dumps(fields["arguments"], separators=(",", ":"))
    row.agent_id = fields["agent_id"]
    row.device_mac = fields["device_mac"]
    row.target_display = fields["target_display"]
    row.spoken_response = fields["spoken_response"]
    row.priority = fields["priority"]
    row.cooldown_seconds = fields["cooldown_seconds"]
    row.enabled = fields["enabled"]
    await db.commit()
    await db.refresh(row)
    return public_trigger(row)


async def delete_trigger(db: AsyncSession, trigger_id: int) -> None:
    row = await get_trigger(db, trigger_id)
    if row is None:
        raise KeyError("trigger not found")
    await db.delete(row)
    await db.commit()


async def list_history(db: AsyncSession, limit: int = 50) -> list[dict[str, Any]]:
    rows = (
        await db.execute(
            select(CcCommandTriggerHistory)
            .order_by(CcCommandTriggerHistory.id.desc())
            .limit(max(1, min(limit, 200)))
        )
    ).scalars().all()
    out = []
    for row in rows:
        result = {}
        if row.result_json:
            try:
                parsed = json.loads(row.result_json)
                if isinstance(parsed, dict):
                    result = parsed
            except json.JSONDecodeError:
                result = {}
        out.append(
            {
                "id": row.id,
                "createdAt": row.created_at.isoformat() if row.created_at else None,
                "triggerId": row.trigger_id,
                "triggerName": row.trigger_name,
                "source": row.source,
                "target": row.target,
                "command": row.command_name,
                "matchingMethod": row.matching_method,
                "result": result,
                "durationMs": row.duration_ms,
                "agentId": row.agent_id,
                "deviceMac": row.device_mac,
            }
        )
    return out


def _history_trigger_id(trigger: dict[str, Any] | None) -> int | None:
    if not trigger:
        return None
    raw = trigger.get("sourceItemId") or trigger.get("id")
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


async def _record_history(
    db: AsyncSession,
    *,
    trigger: dict[str, Any] | None,
    source: str,
    target: str | None,
    command: str | None,
    method: str | None,
    result: dict[str, Any],
    duration_ms: int,
    agent_id: str | None,
    device_mac: str | None,
) -> None:
    db.add(
        CcCommandTriggerHistory(
            trigger_id=_history_trigger_id(trigger),
            trigger_name=trigger.get("name") if trigger else None,
            source=source,
            target=target,
            command_name=command,
            matching_method=method,
            result_json=json.dumps(_safe_result(result), separators=(",", ":")),
            duration_ms=duration_ms,
            agent_id=agent_id,
            device_mac=device_mac,
        )
    )
    await db.commit()


def _fire_key(trigger: dict[str, Any], agent_id: str | None) -> tuple[str, str]:
    return (str(trigger.get("id") or ""), agent_id or "")


def _cooldown_hit(
    trigger: dict[str, Any],
    agent_id: str | None,
    utterance: str | None = None,
    recognized: str | None = None,
) -> bool:
    if not trigger.get("id"):
        return False
    seconds = max(int(trigger.get("cooldownSeconds") or 0), _DUPLICATE_WINDOW_SECONDS)
    key = _fire_key(trigger, agent_id)
    last = _LAST_FIRE.get(key)
    if last is None:
        return False
    if (time.time() - last) >= seconds:
        return False
    # A follow-up resolves to a new Portal question. The duplicate window must
    # not block that retrieval just because the same trigger answered earlier.
    previous = _LAST_QUESTION.get(key)
    conversational = any(
        isinstance(item, dict)
        and item.get("type") == "portal_information_request"
        and str(item.get("requestMode") or "").strip().lower() == "conversational"
        for item in (trigger.get("actions") or [])
    )
    if conversational and utterance and previous and utterance.strip() != previous:
        return False
    previous_recognized = _LAST_RECOGNIZED.get(key)
    return True


def _mark_fire(
    trigger: dict[str, Any],
    agent_id: str | None,
    utterance: str | None = None,
    recognized: str | None = None,
) -> None:
    if trigger.get("id"):
        key = _fire_key(trigger, agent_id)
        _LAST_FIRE[key] = time.time()
        if utterance:
            _LAST_QUESTION[key] = utterance.strip()
        if recognized:
            _LAST_RECOGNIZED[key] = recognized.strip()


def _reject_unsafe_args(arguments: dict[str, Any]) -> None:
    blob = json.dumps(arguments).casefold()
    if "http://" in blob or "https://" in blob or "://" in blob:
        raise ValueError("external URLs are not allowed")
    for key in arguments:
        if str(key).casefold() in {"shell", "code", "script", "url", "graphql", "apikey", "api_key"}:
            raise ValueError("argument is not allowed")


async def execute_revel_command(
    command_name: str,
    arguments: dict[str, Any],
    *,
    mac: str | None,
    dry_run: bool,
    approved: list[str] | None = None,
) -> dict[str, Any]:
    if command_name in {"revel_get_status", "status"}:
        if dry_run:
            return {
                "action": "revel_get_status",
                "apiAccepted": False,
                "playerExecuted": None,
                "reason": "dry_run",
                "dryRun": True,
            }
        return await get_status(mac)
    if command_name in {"revel_get_screenshot", "screenshot"}:
        if dry_run:
            return {
                "action": "revel_get_screenshot",
                "apiAccepted": False,
                "playerExecuted": None,
                "reason": "dry_run",
                "dryRun": True,
            }
        result = await get_screenshot(mac)
        screenshot = result.get("screenshot")
        if isinstance(screenshot, dict):
            screenshot.pop("imageBase64", None)
        return result
    allowed = approved or builtin_commands()
    if command_name not in allowed:
        raise ValueError("command is not on the approved list")
    _reject_unsafe_args(arguments)
    if command_name in builtin_commands():
        if dry_run:
            from .revel_nexus import build_custom_command

            preview = build_custom_command(command_name, arguments)
            return {
                "action": command_name,
                "apiAccepted": False,
                "playerExecuted": False,
                "executionEvidence": "none",
                "reason": "dry_run",
                "dryRun": True,
                "command": preview,
            }
        return await dispatch_command(command_name, arguments, mac=mac)

    preview = {
        "name": command_name,
        "arg": json.dumps({"v": 1, **arguments}, separators=(",", ":")),
    }
    if dry_run or not execute_enabled():
        return {
            "action": command_name,
            "apiAccepted": False,
            "playerExecuted": False,
            "executionEvidence": "none",
            "reason": "dry_run" if dry_run else "execute_not_enabled",
            "dryRun": True,
            "command": preview,
        }
    player = resolve_player_for_mac(mac)
    accepted = await send_device_commands(player, [preview])
    return {
        "action": command_name,
        "apiAccepted": bool(accepted.get("apiAccepted")),
        "playerExecuted": None,
        "executionEvidence": "api_204",
        "reason": "accepted_execution_unconfirmed",
        "deviceId": player,
        "command": preview,
        "httpStatus": accepted.get("httpStatus"),
    }


def prefer_trigger_decision(owned_decision: dict[str, Any], assigned_decision: dict[str, Any]) -> dict[str, Any]:
    """Owned matches and ordinary owned conflicts win. A spoken owned clarification
    yields only to an assigned Portal trigger that can answer the question.
    """
    if owned_decision.get("matched") or owned_decision.get("negated"):
        return owned_decision
    if owned_decision.get("ambiguous") and not owned_decision.get("spokenResponse"):
        return owned_decision
    if owned_decision.get("ambiguous") and owned_decision.get("spokenResponse"):
        assigned_trigger = assigned_decision.get("trigger") or {}
        if assigned_decision.get("matched") and _trigger_is_portal_information(assigned_trigger):
            return assigned_decision
        return owned_decision
    if assigned_decision.get("matched") or assigned_decision.get("ambiguous") or assigned_decision.get("negated"):
        return assigned_decision
    return owned_decision if owned_decision.get("reason") != "no_match" else assigned_decision


async def evaluate_utterance(
    db: AsyncSession,
    *,
    utterance: str,
    agent_id: str,
    device_mac: str | None,
    source: str,
    dry_run: bool = False,
    execute: bool = True,
    message_id: int | None = None,
    session_id: str | None = None,
    agent_type: str | None = None,
    session_connected: bool = True,
    preview_only: bool = False,
) -> dict[str, Any]:
    started = time.perf_counter()
    if preview_only:
        execute = False
        dry_run = True
    from .command_trigger_library import effective_triggers_for_agent, resolve_execution_mac
    from .trigger_conflict import resolve_calendar_information_conflict

    speaking_mac = normalize_mac(device_mac) if device_mac else None
    recognized_utterance = utterance
    from .conversation_context import (
        CLARIFY_COMPARISON_SPEECH,
        CLARIFY_FOLLOWUP_SPEECH,
        clear_portal_context,
        comparison_needs_clarification,
        is_contextual_followup,
        load_conversation_context,
        remember_pending_clarification,
        remember_portal_context,
        remember_trivia_context,
        resolve_followup_question,
        trivia_context_active,
    )
    from .command_trigger_match import is_trivia_request
    from .conversation_triggers import authorized_resident_id, resolve_agent_type
    from .models import AiAgent
    from .portal_information_request import UNAUTHORIZED_SPEECH

    prior = await load_conversation_context(
        db,
        agent_id=agent_id,
        session_id=session_id,
        agent_type=agent_type,
    )
    if prior and prior.get("pendingClarification") and not prior.get("measurement"):
        from .command_trigger_match import _mentioned_portal_metrics, tokenize

        from .command_trigger_match import (
            is_display_request,
            is_symptom_statement,
            mentioned_time_period,
            _contains_negation_before,
            _utterance_refused,
        )

        # Symptom recognition runs before any clarification rewrite.
        symptom_turn = is_symptom_statement(utterance)
        tokens = tokenize(utterance)
        named = set() if symptom_turn else _mentioned_portal_metrics(tokens) - {"caregivers"}
        if not symptom_turn and "distance" in tokens and "steps" not in tokens and "to" not in tokens:
            named.add("distance")
        pending_text = " ".join(tokenize(str(prior.get("pendingClarification") or "")))
        if not symptom_turn and not named and "pressure" in tokens and "blood pressure" in pending_text:
            named.add("blood pressure")
        refused = _utterance_refused(tokens)
        if not refused and len(named) == 1:
            metric_at = next(
                (
                    index
                    for index, token in enumerate(tokens)
                    if token
                    in {
                        "heart",
                        "pulse",
                        "pressure",
                        "oxygen",
                        "o2",
                        "spo2",
                        "steps",
                        "step",
                        "sleep",
                        "blood",
                        "pressure",
                        "distance",
                        "temperature",
                        "hrv",
                        "activity",
                        "briefs",
                        "movement",
                        "battery",
                    }
                ),
                None,
            )
            if metric_at is not None and _contains_negation_before(tokens, metric_at):
                # A leading "no" can choose the named measurement. "Not" declines it.
                window = tokens[:metric_at]
                choosing = bool(window) and window[0] == "no" and "not" not in window
                refused = not choosing
        if (
            len(named) == 1
            and not refused
            and not is_symptom_statement(utterance)
            and not is_display_request(utterance)
        ):
            metric = next(iter(named))
            period_source = utterance if mentioned_time_period(utterance) else str(prior.get("pendingClarification") or "")
            period = mentioned_time_period(period_source)
            period_text = " ".join(tokenize(period_source))
            if metric == "distance":
                if period == "today":
                    utterance = "How far have I walked today?"
                elif period == "yesterday":
                    utterance = "How far have I walked yesterday?"
                elif period == "3d":
                    utterance = "How far have I walked in the last three days?"
                elif period == "14d":
                    utterance = "How far have I walked in the last two weeks?"
                elif " this week " in f" {period_text} ":
                    utterance = "How far have I walked this week?"
                elif period == "7d":
                    utterance = "How far have I walked last week?"
                else:
                    utterance = "How far have I walked?"
            elif period == "today":
                utterance = f"What is my {metric} today?"
            elif period == "yesterday":
                utterance = f"What is my {metric} yesterday?"
            elif period == "3d":
                utterance = f"What is my {metric} over the last three days?"
            elif period == "14d":
                utterance = f"What is my {metric} over the last two weeks?"
            elif " this week " in f" {period_text} ":
                utterance = f"What is my {metric} this week?"
            elif period == "7d":
                utterance = f"What is my {metric} last week?"
            else:
                utterance = f"What is my {metric}?"
            prior = None
    followup = is_contextual_followup(
        utterance,
        allow_wellness=bool(prior and prior.get("measurement")),
    )
    if followup:
        if prior is None or not prior.get("measurement"):
            from .portal_authorization import portal_execute_authorized
            from .portal_execution_setting import portal_execution_runtime_enabled

            authorized = await portal_execution_runtime_enabled(db) and await portal_execute_authorized(db, agent_id)
            spoken = CLARIFY_FOLLOWUP_SPEECH if authorized else UNAUTHORIZED_SPEECH
            # A follow-up with no usable context must not reuse another session
            # or invent a measurement.
            return {
                "matched": False,
                "ambiguous": True,
                "negated": False,
                "reason": "followup_needs_context",
                "matchingMethod": None,
                "trigger": None,
                "target": None,
                "command": None,
                "arguments": None,
                "spokenResponse": spoken,
                "handled": True,
                "executed": False,
                "apiAccepted": False,
                "playerExecuted": None,
                "dryRun": dry_run,
                "result": None,
                "recognizedUtterance": recognized_utterance,
            }
        if comparison_needs_clarification(utterance):
            # Keep the comparison. Do not drop it or invent the other reading.
            return {
                "matched": False,
                "ambiguous": True,
                "negated": False,
                "reason": "comparison_needs_clarification",
                "matchingMethod": None,
                "trigger": None,
                "target": None,
                "command": None,
                "arguments": None,
                "spokenResponse": CLARIFY_COMPARISON_SPEECH,
                "handled": True,
                "executed": False,
                "apiAccepted": False,
                "playerExecuted": None,
                "dryRun": dry_run,
                "result": None,
                "recognizedUtterance": recognized_utterance,
            }
        utterance = resolve_followup_question(utterance, prior)
    mac = await resolve_execution_mac(db, agent_id, device_mac)
    # Isolation: only this agent's assigned, copied, and own triggers.
    scoped = await effective_triggers_for_agent(db, agent_id)
    owned = [item for item in scoped if item.get("source") in {"agent", "copied"}]
    assigned = [item for item in scoped if item.get("source") == "assigned"]
    trivia_context = trivia_context_active(agent_id, session_id)
    owned_decision = select_trigger(
        utterance,
        owned,
        allow_ai_intent=dry_run or source == "admin_test",
        trivia_context=trivia_context,
    )
    assigned_decision = select_trigger(
        utterance,
        assigned,
        allow_ai_intent=dry_run or source == "admin_test",
        trivia_context=trivia_context,
    )
    decision = prefer_trigger_decision(owned_decision, assigned_decision)
    decision = resolve_calendar_information_conflict(utterance, scoped, decision)
    base = {
        "matched": bool(decision.get("matched")),
        "ambiguous": bool(decision.get("ambiguous")),
        "negated": bool(decision.get("negated")),
        "reason": decision.get("reason"),
        "matchingMethod": None,
        "trigger": None,
        "target": None,
        "command": None,
        "arguments": None,
        "spokenResponse": None,
        "handled": False,
        "executed": False,
        "apiAccepted": False,
        "playerExecuted": None,
        "dryRun": dry_run,
        "result": None,
    }
    trigger = decision.get("trigger")
    if not trigger:
        if decision.get("ambiguous") and decision.get("spokenResponse"):
            base["handled"] = True
            base["ambiguous"] = True
            base["reason"] = decision.get("reason") or "ambiguous"
            base["spokenResponse"] = decision.get("spokenResponse")
            resolved_type = agent_type or await resolve_agent_type(db, agent_id)
            agent_row = await db.get(AiAgent, agent_id)
            remember_pending_clarification(
                agent_id=agent_id,
                session_id=session_id,
                resident_id=await authorized_resident_id(db, agent_id, resolved_type),
                organization_id=agent_row.organization_id if agent_row is not None else None,
                utterance=recognized_utterance,
            )
            return base
        if decision.get("handled") and decision.get("spokenResponse"):
            base["handled"] = True
            base["ambiguous"] = True
            base["reason"] = decision.get("reason") or "ambiguous"
            base["spokenResponse"] = decision.get("spokenResponse")
            return base
        if is_portal_connectivity_question(utterance):
            from .portal_connectivity import portal_connectivity_status

            status = await portal_connectivity_status(db, agent_id, device_mac=speaking_mac)
            base["handled"] = True
            base["reason"] = "portal_connectivity"
            base["spokenResponse"] = status["spokenResponse"]
            base["portalConnectivity"] = {
                "authorized": status["authorized"],
                "mapped": status["mapped"],
                "configured": status["configured"],
                "administratorEnabled": status["administratorEnabled"],
                "interlockEnabled": status["interlockEnabled"],
                "runtimeEnabled": status["runtimeEnabled"],
                "retrieved": False,
            }
        return base

    base.update(
        {
            "matchingMethod": trigger.get("matchingMethod"),
            "trigger": {
                "id": trigger.get("id"),
                "name": trigger.get("name"),
                "matchedPhrase": trigger.get("matchedPhrase"),
            },
            "target": trigger.get("targetDisplay") or trigger.get("deviceMac") or trigger.get("agentId"),
            "command": trigger.get("commandName"),
            "arguments": trigger.get("arguments") or {},
            "spokenResponse": trigger.get("spokenResponse"),
        }
    )
    actions = trigger.get("actions") or []
    base["conversationalPortal"] = any(
        isinstance(item, dict)
        and item.get("type") == "portal_information_request"
        and str(item.get("requestMode") or "").strip().lower() == "conversational"
        for item in (actions if isinstance(actions, list) else [])
    )

    if trigger.get("matchingMethod") == MATCH_AI_INTENT:
        base["reason"] = "deferred_to_function_call"
        base["handled"] = False
        return base

    if trigger.get("pendingReview"):
        base["reason"] = "pending_review"
        return base

    if _cooldown_hit(trigger, agent_id, utterance, recognized_utterance):
        if decision.get("continueConversation"):
            # The display command is still cooling down. Spoken schedule
            # retrieval must continue.
            base["handled"] = False
            base["spokenResponse"] = None
            base["speak"] = False
            base["reason"] = "calendar_display_and_speak"
            return base
        base["reason"] = "cooldown"
        base["handled"] = True
        base["spokenResponse"] = trigger.get("spokenResponse") or "That command was just used."
        from .signage_spoken_response import apply_signage_spoken_response

        return await apply_signage_spoken_response(
            db,
            base,
            trigger=trigger,
            utterance=utterance,
            agent_id=agent_id,
            device_mac=speaking_mac,
        )

    if not execute:
        base["reason"] = "matched_not_executed"
        return base

    approved = await approved_commands(db, INTEGRATION_REVEL)

    async def _execute_device(action: dict[str, Any], *, mac: str | None, dry_run: bool) -> dict[str, Any]:
        try:
            return await execute_revel_command(
                str(action.get("commandName") or trigger.get("commandName")),
                dict(action.get("arguments") or trigger.get("arguments") or {}),
                mac=mac,
                dry_run=dry_run,
                approved=approved,
            )
        except (RevelRestError, ValueError) as exc:
            return {
                "action": action.get("commandName") or trigger.get("commandName"),
                "apiAccepted": False,
                "playerExecuted": False,
                "reason": str(exc),
                "dryRun": dry_run,
            }

    from .command_trigger_runtime import run_trigger_actions

    try:
        ran = await run_trigger_actions(
            db,
            trigger=trigger,
            agent_id=agent_id,
            utterance=utterance,
            source=source,
            dry_run=dry_run,
            execute_device=_execute_device,
            mac=mac,
            message_id=message_id,
            session_id=session_id,
            agent_type=agent_type,
            session_connected=session_connected,
            speaking_mac=speaking_mac,
        )
    except (RevelRestError, ValueError) as exc:
        ran = {
            "duplicate": False,
            "actions": [],
            "device": {
                "action": trigger.get("commandName"),
                "apiAccepted": False,
                "playerExecuted": False,
                "reason": str(exc),
                "dryRun": dry_run,
            },
            "spokenResponse": trigger.get("spokenResponse"),
        }

    if ran.get("duplicate"):
        base["reason"] = "duplicate"
        base["handled"] = True
        base["executed"] = False
        base["eventId"] = ran.get("eventId")
        base["actions"] = ran.get("actions") or []
        portal_dup = any(
            str(item.get("type")) == "portal_information_request" for item in (ran.get("actions") or [])
        )
        if portal_dup:
            from .portal_information_request import replay_or_suppress_duplicate

            portal_result = next(
                (
                    item.get("result")
                    for item in (ran.get("actions") or [])
                    if str(item.get("type")) == "portal_information_request"
                ),
                None,
            )
            request_id = None
            if isinstance(portal_result, dict):
                context = portal_result.get("context") if isinstance(portal_result.get("context"), dict) else {}
                request_id = context.get("requestId") or portal_result.get("requestId")
            replay = await replay_or_suppress_duplicate(
                db,
                agent_id=agent_id,
                session_id=session_id,
                prior_spoken=None,
                request_id=request_id,
                device_mac=speaking_mac,
            )
            await db.commit()
            speak = bool(replay.get("speak")) and bool(replay.get("message")) and session_connected
            spoken = replay.get("message") or ""
            if not session_connected:
                spoken = ""
                speak = False
            base["spokenResponse"] = spoken
            base["duplicateSpeech"] = not speak
            base["speak"] = speak
            if not speak:
                base["reason"] = (
                    "disconnected" if not session_connected else str(replay.get("reason") or "duplicate")
                )
        else:
            base["spokenResponse"] = trigger.get("spokenResponse") or "That command was just used."
            from .signage_spoken_response import apply_signage_spoken_response

            return await apply_signage_spoken_response(
                db,
                base,
                trigger=trigger,
                utterance=utterance,
                agent_id=agent_id,
                device_mac=speaking_mac,
            )
        return base

    result = ran.get("device") or {
        "action": trigger.get("commandName"),
        "apiAccepted": False,
        "playerExecuted": None,
        "reason": "ok",
        "dryRun": dry_run,
    }
    duration_ms = int((time.perf_counter() - started) * 1000)
    safe = _safe_result(result if isinstance(result, dict) else {})
    base["result"] = safe
    base["apiAccepted"] = bool(safe.get("apiAccepted"))
    base["playerExecuted"] = safe.get("playerExecuted")
    base["executed"] = bool(safe.get("apiAccepted")) and not dry_run
    base["handled"] = True
    base["reason"] = str(safe.get("reason") or "ok")
    spoken = ran.get("spokenResponse") or trigger.get("spokenResponse")
    portal_request = next(
        (
            item.get("result")
            for item in (ran.get("actions") or [])
            if str(item.get("type")) == "portal_information_request"
        ),
        None,
    )
    if isinstance(portal_request, dict):
        if portal_request.get("speak") is False:
            spoken = ""
        elif portal_request.get("message"):
            spoken = portal_request.get("message")
        base["portalInformation"] = portal_request
        base["recognizedUtterance"] = recognized_utterance
        base["resolvedQuestion"] = utterance
        if portal_request.get("status") == "completed" and portal_request.get("message"):
            resolved_type = agent_type or await resolve_agent_type(db, agent_id)
            agent_row = await db.get(AiAgent, agent_id)
            remember_portal_context(
                agent_id=agent_id,
                session_id=session_id,
                resident_id=await authorized_resident_id(db, agent_id, resolved_type),
                organization_id=agent_row.organization_id if agent_row is not None else None,
                question=utterance,
                spoken=str(portal_request.get("message") or ""),
                portal_result=portal_request,
            )
        else:
            # A failed or incomplete retrieval must not leave the previous measurement
            # available for a later follow-up.
            clear_portal_context(agent_id, session_id)
        base["speak"] = bool(portal_request.get("speak")) and session_connected
        if portal_request.get("acknowledgement"):
            base["acknowledgement"] = portal_request.get("acknowledgement")
        if not session_connected:
            spoken = ""
            base["speak"] = False
            base["reason"] = "disconnected"
    base["spokenResponse"] = spoken
    if not isinstance(portal_request, dict):
        from .signage_spoken_response import apply_signage_spoken_response

        await apply_signage_spoken_response(
            db,
            base,
            trigger=trigger,
            utterance=utterance,
            agent_id=agent_id,
            device_mac=speaking_mac,
            dry_run=dry_run,
        )
    base["eventId"] = ran.get("eventId")
    base["actions"] = ran.get("actions") or []
    base["assessment"] = ran.get("assessment")
    base["portalReport"] = ran.get("portalReport")
    base["sessionId"] = session_id
    base["agentType"] = agent_type
    trigger_name = str((trigger or {}).get("name") or "").casefold()
    trigger_zone = str(((trigger or {}).get("arguments") or {}).get("zone") or "").casefold()
    if (
        is_trivia_request(recognized_utterance, trivia_context=trivia_context)
        or trigger_name == "trivia game"
        or trigger_zone == "trivia"
    ):
        remember_trivia_context(agent_id, session_id)
    if not isinstance(portal_request, dict) and agent_id and session_id:
        clear_portal_context(agent_id, session_id)
    if decision.get("continueConversation"):
        # Calendar was displayed when authorized. Spoken schedule retrieval
        # continues through Google Calendar grounding.
        base["handled"] = False
        base["spokenResponse"] = None
        base["speak"] = False
        base["reason"] = "calendar_display_and_speak"
    if not dry_run:
        _mark_fire(trigger, agent_id, utterance, recognized_utterance)
    await _record_history(
        db,
        trigger=trigger,
        source=source,
        target=base["target"],
        command=base["command"],
        method=base["matchingMethod"],
        result=safe,
        duration_ms=duration_ms,
        agent_id=agent_id,
        device_mac=mac,
    )
    return base
