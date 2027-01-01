"""Friendly digital-signage speech from templates. No extra LLM call.

Revel command execution stays on the existing path. This module only builds
the spoken reply after the command result is known. HTTP 204 / apiAccepted
means the command was accepted. playerExecuted is confirmed display only
when it is explicitly true.
"""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .client_profile import load_profile
from .command_trigger_match import _trigger_is_display
from .device_personality import client_personality_id, effective_device_personality_id
from .models import AiAgent, AiDevice, CcAgentPersonality
from .revel_nexus import normalize_mac
from .trigger_command_payload import STATUS_COMMANDS
from .trigger_zones import zone_from_arguments

MAX_SPOKEN = 240
_PLACEHOLDERS = ("question", "trigger", "content", "spoken_content", "spoken_content_cap", "zone", "command")

_TONE_BY_CATEGORY = {
    "care": "care",
    "sales": "upbeat",
    "custom": "friendly",
    "system": "friendly",
}
_TONE_BY_ID = {
    "sys_care_empathetic_guardian": "care",
    "sys_care_mindful_specialist": "care",
    "sys_care_resilient_mentor": "care",
    "sys_calming_zen_guide": "calm",
    "sys_pragmatic_strategist": "crisp",
    "sys_witty_tech_sidekick": "playful",
    "sys_sales_charismatic_relationship_builder": "upbeat",
    "sys_sales_high_energy_deal_maker": "upbeat",
    "sys_sales_trusted_authority": "crisp",
}


def is_signage_trigger(trigger: dict[str, Any] | None) -> bool:
    if not isinstance(trigger, dict):
        return False
    command = str(trigger.get("commandName") or "").strip()
    if command in STATUS_COMMANDS:
        return False
    return bool(_trigger_is_display(trigger))


_SPOKEN_CONTENT = {
    "calendar": "your calendar",
    "weather": "the weather",
    "trivia": "trivia",
}

_CONFIRMED_DISPLAY_MARKERS = (
    "is on the display",
    "is on the screen",
    "on the display now",
    "on the screen now",
    "is showing",
    "now showing",
    "showing now",
    "displayed now",
    "is displayed",
    "has been displayed",
    "appeared on the display",
    "appeared on the screen",
    "i've shown",
    "i have shown",
    "shown you",
)
_SHOWING_NOW = re.compile(r"\b(showing|shown)\b.+\bnow\b")
_NOW_ON_DISPLAY = re.compile(r"\bnow on (the )?(display|screen)\b")
_ON_DISPLAY = re.compile(r"\bon (the )?(display|screen)\b")
_DISPLAYED = re.compile(r"\b(is|has been|was|now) displayed\b|\bdisplayed now\b")
_APPEARED = re.compile(r"\b(appeared|has appeared|have appeared)\b")


def display_content(trigger: dict[str, Any] | None, arguments: dict[str, Any] | None = None) -> str:
    trigger = trigger or {}
    args = arguments if isinstance(arguments, dict) else (trigger.get("arguments") or {})
    if not isinstance(args, dict):
        args = {}
    zone = zone_from_arguments(args) or str(trigger.get("zoneName") or "").strip()
    if zone:
        return zone
    text = str(args.get("text") or "").strip()
    if text:
        return text[:80]
    media = str(args.get("mediaId") or "").strip()
    if media:
        return media[:80]
    name = str(trigger.get("name") or "").strip()
    if name:
        return name
    command = str(trigger.get("commandName") or "").strip()
    return command or "the display"


def spoken_content_phrase(content: str) -> str:
    raw = str(content or "").strip()
    return _SPOKEN_CONTENT.get(raw.casefold(), raw or "the display")


def _capitalize_spoken(text: str) -> str:
    value = str(text or "").strip()
    if not value:
        return "The display"
    return value[0].upper() + value[1:]


def claims_confirmed_display(text: str) -> bool:
    blob = " ".join(str(text or "").casefold().split())
    if any(marker in blob for marker in _CONFIRMED_DISPLAY_MARKERS):
        return True
    if _SHOWING_NOW.search(blob) or _NOW_ON_DISPLAY.search(blob):
        return True
    if _DISPLAYED.search(blob) or _APPEARED.search(blob):
        return True
    # "on the display" claims appearance unless the phrase is only a dry-run "would".
    if _ON_DISPLAY.search(blob) and "would" not in blob:
        return True
    if "currently showing" in blob or "is showing" in blob:
        return True
    return False


def personality_tone(personality_id: str | None, category: str | None = None, name: str | None = None) -> str:
    pid = str(personality_id or "").strip()
    if pid in _TONE_BY_ID:
        return _TONE_BY_ID[pid]
    blob = f"{pid} {category or ''} {name or ''}".casefold()
    if "care" in blob or "empathetic" in blob or "mentor" in blob:
        return "care"
    if "zen" in blob or "calm" in blob:
        return "calm"
    if "witty" in blob or "playful" in blob:
        return "playful"
    if "pragmatic" in blob or "strategist" in blob:
        return "crisp"
    if "sales" in blob:
        return "upbeat"
    return _TONE_BY_CATEGORY.get(str(category or "").strip().lower(), "friendly")


def _clip(text: str) -> str:
    spoken = " ".join(str(text or "").split())
    if len(spoken) <= MAX_SPOKEN:
        return spoken
    clipped = spoken[: MAX_SPOKEN - 1].rstrip()
    if " " in clipped:
        clipped = clipped.rsplit(" ", 1)[0]
    return clipped.rstrip(".,;:") + "."


def expand_configured_template(template: str, values: dict[str, str]) -> str:
    spoken = str(template or "")
    for key in _PLACEHOLDERS:
        spoken = spoken.replace("{" + key + "}", values.get(key) or "")
    return _clip(spoken)


def _values(
    *,
    utterance: str,
    trigger: dict[str, Any],
    arguments: dict[str, Any] | None,
) -> dict[str, str]:
    args = arguments if isinstance(arguments, dict) else (trigger.get("arguments") or {})
    if not isinstance(args, dict):
        args = {}
    zone = zone_from_arguments(args) or str(trigger.get("zoneName") or "").strip()
    return {
        "question": str(utterance or "").strip(),
        "trigger": str(trigger.get("name") or "").strip(),
        "content": display_content(trigger, args),
        "spoken_content": spoken_content_phrase(display_content(trigger, args)),
        "spoken_content_cap": _capitalize_spoken(spoken_content_phrase(display_content(trigger, args))),
        "zone": zone,
        "command": str(trigger.get("commandName") or "").strip(),
    }


def _outcome(result: dict[str, Any] | None, *, dry_run: bool, reason: str | None) -> str:
    payload = result if isinstance(result, dict) else {}
    reason_text = str(reason or payload.get("reason") or "")
    if reason_text in {"cooldown", "duplicate"}:
        return reason_text
    # Live commands blocked by configuration still set dryRun. That is a failure, not a rehearsal.
    if reason_text in {"execute_not_enabled", "not_configured"}:
        return "failed"
    if dry_run or reason_text in {"dry_run", "matched_not_executed"}:
        return "dry_run"
    if payload.get("dryRun") and reason_text in {"", "dry_run"}:
        return "dry_run"
    player = payload.get("playerExecuted")
    accepted = bool(payload.get("apiAccepted"))
    if player is True:
        return "confirmed"
    if accepted:
        return "accepted"
    return "failed"


def _template(tone: str, outcome: str) -> str:
    content = "{spoken_content}"
    accepted = {
        "care": f"Of course! I've sent {content} to the display.",
        "calm": f"Alright. I've sent {content} to the display.",
        "playful": f"On it. I've sent {content} to the display.",
        "crisp": f"I've sent {content} to the display.",
        "upbeat": f"You got it. I've sent {content} to the display.",
        "friendly": f"I've sent {content} to the display.",
    }
    confirmed_content = "{spoken_content_cap}"
    confirmed = {
        "care": f"Of course! {confirmed_content} is on the display now.",
        "calm": f"Alright. {confirmed_content} is on the display now.",
        "playful": f"Done. {confirmed_content} is on the display.",
        "crisp": f"{confirmed_content} is on the display.",
        "upbeat": f"You got it. {confirmed_content} is on the display now.",
        "friendly": f"{confirmed_content} is on the display now.",
    }
    failed = {
        "care": f"I'm sorry. I couldn't send {content} to the display.",
        "calm": f"I couldn't send {content} to the display just now.",
        "playful": f"That didn't go through. I couldn't send {content} to the display.",
        "crisp": f"Could not send {content} to the display.",
        "upbeat": f"I couldn't send {content} to the display.",
        "friendly": f"I couldn't send {content} to the display.",
    }
    dry = {
        "care": f"This would show {content} on the display.",
        "calm": f"This would show {content} on the display.",
        "playful": f"This would put {content} on the display.",
        "crisp": f"Dry run: {content} would be sent to the display.",
        "upbeat": f"This would show {content} on the display.",
        "friendly": f"This would show {content} on the display.",
    }
    repeated = {
        "care": "That display command was just used.",
        "calm": "That display command was just used.",
        "playful": "That display command was just used.",
        "crisp": "That display command was just used.",
        "upbeat": "That display command was just used.",
        "friendly": "That display command was just used.",
    }
    table = {
        "accepted": accepted,
        "confirmed": confirmed,
        "failed": failed,
        "dry_run": dry,
        "cooldown": repeated,
        "duplicate": repeated,
    }
    chosen = table.get(outcome) or failed
    return chosen.get(tone) or chosen["friendly"]


def build_signage_spoken_response(
    *,
    utterance: str,
    trigger: dict[str, Any],
    result: dict[str, Any] | None = None,
    configured: str | None = None,
    tone: str = "friendly",
    dry_run: bool = False,
    reason: str | None = None,
    arguments: dict[str, Any] | None = None,
) -> str:
    values = _values(utterance=utterance, trigger=trigger, arguments=arguments)
    outcome = _outcome(result, dry_run=dry_run, reason=reason)
    configured_text = str(configured or "").strip()
    fallback = expand_configured_template(_template(tone, outcome), values)
    if not configured_text or outcome == "failed":
        return fallback
    expanded = expand_configured_template(configured_text, values)
    # Accepted-only, dry-run, and duplicate outcomes are not confirmed display.
    if outcome != "confirmed" and claims_confirmed_display(expanded):
        return fallback
    return expanded


async def resolve_signage_personality(
    db: AsyncSession,
    *,
    agent_id: str,
    device_mac: str | None,
) -> tuple[str | None, str]:
    personality_id = None
    mac = normalize_mac(device_mac) if device_mac else None
    if mac:
        device = (
            await db.execute(select(AiDevice).where(AiDevice.mac_address == mac))
        ).scalar_one_or_none()
        if device is not None:
            personality_id = await effective_device_personality_id(db, device)
    agent = await db.get(AiAgent, agent_id)
    if not personality_id:
        personality_id = client_personality_id(agent)
        if not personality_id and agent is not None:
            personality_id = str(load_profile(agent.profile_json).get("personalityId") or "").strip() or None
    category = None
    name = None
    if personality_id:
        row = await db.get(CcAgentPersonality, personality_id)
        if row is not None and row.is_active:
            category = row.category
            name = row.name
        else:
            personality_id = None
    return personality_id, personality_tone(personality_id, category, name)


async def apply_signage_spoken_response(
    db: AsyncSession,
    base: dict[str, Any],
    *,
    trigger: dict[str, Any] | None,
    utterance: str,
    agent_id: str,
    device_mac: str | None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Fill spokenResponse for display triggers after command execution."""
    if not is_signage_trigger(trigger):
        return base
    if base.get("portalInformation"):
        return base
    _, tone = await resolve_signage_personality(db, agent_id=agent_id, device_mac=device_mac)
    configured = None
    if trigger:
        configured = trigger.get("spokenResponse")
    if not configured:
        configured = base.get("spokenResponse")
    spoken = build_signage_spoken_response(
        utterance=utterance,
        trigger=trigger or {},
        result=base.get("result") if isinstance(base.get("result"), dict) else {
            "apiAccepted": base.get("apiAccepted"),
            "playerExecuted": base.get("playerExecuted"),
            "dryRun": dry_run or base.get("dryRun"),
            "reason": base.get("reason"),
        },
        configured=str(configured).strip() if configured else None,
        tone=tone,
        dry_run=dry_run or bool(base.get("dryRun")),
        reason=str(base.get("reason") or "") or None,
        arguments=base.get("arguments") if isinstance(base.get("arguments"), dict) else None,
    )
    if spoken:
        base["spokenResponse"] = spoken
    return base
