"""Shared trigger evaluation for live Virtual Agent and Solid Agent conversations.

A MAC is not required for a Virtual Agent. Organization, resident, agent, and
session ids come from server-side records, never from the model or speech.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .command_trigger import evaluate_utterance
from .models import AiAgent, AiDevice, CcVirtualAgentBinding

AGENT_SOLID = "solid"
AGENT_VIRTUAL = "virtual"


async def resolve_agent_type(db: AsyncSession, agent_id: str) -> str:
    binding = (
        await db.execute(
            select(CcVirtualAgentBinding).where(CcVirtualAgentBinding.virtual_agent_id == agent_id)
        )
    ).scalars().first()
    if binding is not None:
        return AGENT_VIRTUAL
    device = (
        await db.execute(select(AiDevice.id).where(AiDevice.agent_id == agent_id))
    ).scalars().first()
    if device is not None:
        return AGENT_SOLID
    return AGENT_VIRTUAL


async def authorized_resident_id(db: AsyncSession, agent_id: str, agent_type: str) -> str | None:
    if agent_type == AGENT_VIRTUAL:
        binding = (
            await db.execute(
                select(CcVirtualAgentBinding).where(CcVirtualAgentBinding.virtual_agent_id == agent_id)
            )
        ).scalars().first()
        if binding is not None:
            return binding.client_id
    agent = await db.get(AiAgent, agent_id)
    return agent.id if agent is not None else None


async def evaluate_conversation_turn(
    db: AsyncSession,
    *,
    utterance: str,
    agent_id: str,
    session_id: str | None,
    device_mac: str | None = None,
    source: str = "voice",
    dry_run: bool = False,
    execute: bool = True,
    message_id: int | None = None,
    agent_type: str | None = None,
    session_connected: bool = True,
    preview_only: bool = False,
) -> dict[str, Any]:
    resolved_type = agent_type or await resolve_agent_type(db, agent_id)
    # Virtual Agent evaluation never requires a MAC. Solid Agents may omit a
    # MAC on admin/conversation tests; execution MAC is resolved later only
    # for display commands.
    mac = device_mac if resolved_type == AGENT_SOLID else None
    result = await evaluate_utterance(
        db,
        utterance=utterance,
        agent_id=agent_id,
        device_mac=mac if resolved_type == AGENT_SOLID else device_mac,
        source=source,
        dry_run=dry_run,
        execute=execute,
        message_id=message_id,
        session_id=session_id,
        agent_type=resolved_type,
        session_connected=session_connected,
        preview_only=preview_only,
    )
    result["agentType"] = resolved_type
    result["sessionId"] = session_id
    result["agentId"] = agent_id
    return result
