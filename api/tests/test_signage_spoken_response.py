"""Digital signage spoken replies. Mocked Revel only. No live player commands."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from careconnect_api.auth import ROLE_ROOT, hash_password, issue_token
from careconnect_api.command_trigger import _LAST_FIRE, evaluate_utterance
from careconnect_api.conversation_triggers import evaluate_conversation_turn
from careconnect_api.models import AiAgent, AiDevice, CcVirtualAgentBinding, SysUser
from careconnect_api.signage_spoken_response import (
    build_signage_spoken_response,
    claims_confirmed_display,
    display_content,
    is_signage_trigger,
    personality_tone,
)

SOLID = "795e977e58784702a3b7e309889fbc61"
VIRTUAL = "62d1a3a6575f4bb8a0f3814f3e29a1ea"
MAC = "80:45:6B:4D:5D:74"


@pytest.fixture(autouse=True)
def _clear_cooldown():
    _LAST_FIRE.clear()
    yield
    _LAST_FIRE.clear()


@pytest_asyncio.fixture
async def admin_token(client: AsyncClient, db_session: AsyncSession) -> str:
    _ = client
    user = SysUser(
        id=1,
        username="admin1",
        password=hash_password("unused-in-these-tests"),
        super_admin=ROLE_ROOT,
        status=1,
    )
    db_session.add(user)
    db_session.add(
        AiAgent(
            id=SOLID,
            agent_name="Henry Morgan",
            bot_name="Betty",
            chat_history_conf=0,
            profile_json=json.dumps({"personalityId": "sys_care_resilient_mentor"}),
        )
    )
    db_session.add(
        AiAgent(
            id=VIRTUAL,
            agent_name="Sam",
            bot_name="Sam",
            chat_history_conf=0,
            profile_json=json.dumps({"personalityId": "sys_witty_tech_sidekick"}),
        )
    )
    db_session.add(AiDevice(id="dev-betty", mac_address=MAC, agent_id=SOLID))
    db_session.add(CcVirtualAgentBinding(client_id=SOLID, virtual_agent_id=VIRTUAL, created_by=1))
    await db_session.commit()
    token, _expire = issue_token(user.id, user.username, ROLE_ROOT)
    return token


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _assign_signage_library(client: AsyncClient, token: str, agent_id: str, spoken: str | None = None):
    created = await client.post(
        "/api/trigger-libraries",
        json={"name": "Digital Signage Triggers", "libraryType": "device_interaction"},
        headers=_auth(token),
    )
    assert created.json()["code"] == 0, created.json()
    library_id = created.json()["data"]["id"]
    items = [
        ("Weather Trigger", ["weather", "climate", "outside"], "Weather"),
        ("Trivia Game", ["trivia", "game", "entertainment"], "Trivia"),
        ("Calendar Display", ["laundry", "meeting", "meetings", "appointment"], "Calendar"),
    ]
    for name, phrases, zone in items:
        body = {
            "name": name,
            "phrases": phrases,
            "matchingMethod": "keyword",
            "zoneName": zone,
            "commandName": "nexus_show_zone",
        }
        if spoken:
            body["spokenResponse"] = spoken
        added = await client.post(
            f"/api/trigger-libraries/{library_id}/triggers",
            json=body,
            headers=_auth(token),
        )
        assert added.json()["code"] == 0, added.json()
    assigned = await client.post(
        f"/api/trigger-libraries/{library_id}/assign",
        json={"agentId": agent_id},
        headers=_auth(token),
    )
    assert assigned.json()["code"] == 0, assigned.json()
    return library_id


def _accepted_unconfirmed(zone: str) -> dict:
    return {
        "action": "nexus_show_zone",
        "apiAccepted": True,
        "playerExecuted": None,
        "executionEvidence": "screenshot_captured",
        "reason": "accepted_execution_unconfirmed",
        "dryRun": False,
        "command": {"name": "nexus_show_zone", "arg": json.dumps({"v": 1, "zone": zone})},
        "httpStatus": 204,
    }


def test_templates_distinguish_acceptance_from_confirmed_display():
    trigger = {
        "name": "Weather Trigger",
        "commandName": "nexus_show_zone",
        "arguments": {"v": 1, "zone": "Weather"},
        "libraryType": "device_interaction",
    }
    accepted = build_signage_spoken_response(
        utterance="what's the weather outside?",
        trigger=trigger,
        result=_accepted_unconfirmed("Weather"),
        tone="care",
    )
    confirmed = build_signage_spoken_response(
        utterance="what's the weather outside?",
        trigger=trigger,
        result={**_accepted_unconfirmed("Weather"), "playerExecuted": True, "reason": "ok"},
        tone="care",
    )
    failed = build_signage_spoken_response(
        utterance="what's the weather outside?",
        trigger=trigger,
        result={
            "apiAccepted": False,
            "playerExecuted": False,
            "reason": "execute_not_enabled",
            "dryRun": True,
        },
        tone="care",
        configured="The weather is on the display now.",
    )
    assert accepted == "Of course! I've sent the weather to the display."
    assert "can't confirm" not in accepted.casefold()
    assert "unconfirmed" not in accepted.casefold()
    assert "on the display now" not in accepted.casefold()
    assert "on the display now" in confirmed.casefold()
    assert "couldn't" in failed.casefold() or "could not" in failed.casefold()
    assert "on the display now" not in failed.casefold()
    assert "would show" not in failed.casefold()
    assert display_content(trigger) == "Weather"
    assert personality_tone("sys_care_resilient_mentor", "care") == "care"
    assert personality_tone("sys_witty_tech_sidekick", "system") == "playful"


def test_configured_template_expands_without_llm():
    trigger = {
        "name": "Trivia Game",
        "commandName": "nexus_show_zone",
        "arguments": {"v": 1, "zone": "Trivia"},
    }
    spoken = build_signage_spoken_response(
        utterance="show trivia",
        trigger=trigger,
        result=_accepted_unconfirmed("Trivia"),
        configured="Here's {content} for you.",
        tone="playful",
    )
    assert spoken == "Here's Trivia for you."
    assert claims_confirmed_display("Showing Weather now.") is True
    assert claims_confirmed_display("The weather is on the display now.") is True
    assert claims_confirmed_display("Weather shown now.") is True
    assert claims_confirmed_display("Weather is now on screen.") is True
    assert claims_confirmed_display("Here's Trivia for you.") is False
    assert claims_confirmed_display("Of course! I've sent your calendar to the display.") is False
    assert is_signage_trigger({"commandName": "nexus_show_zone", "libraryType": "device_interaction"}) is True
    assert is_signage_trigger({"commandName": "revel_get_status", "libraryType": "device_interaction"}) is False
    assert is_signage_trigger({"commandName": "revel_get_screenshot", "libraryType": "device_interaction"}) is False


def test_configured_confirmation_is_blocked_for_unconfirmed_outcomes():
    trigger = {
        "name": "Weather Trigger",
        "commandName": "nexus_show_zone",
        "arguments": {"v": 1, "zone": "Weather"},
        "libraryType": "device_interaction",
    }
    configured = "Showing {zone} now."
    accepted = build_signage_spoken_response(
        utterance="what's the weather",
        trigger=trigger,
        result=_accepted_unconfirmed("Weather"),
        configured=configured,
        tone="care",
    )
    dry = build_signage_spoken_response(
        utterance="what's the weather",
        trigger=trigger,
        result={"apiAccepted": False, "playerExecuted": False, "dryRun": True, "reason": "dry_run"},
        configured=configured,
        tone="care",
        dry_run=True,
    )
    duplicate = build_signage_spoken_response(
        utterance="what's the weather",
        trigger=trigger,
        result=_accepted_unconfirmed("Weather"),
        configured=configured,
        tone="care",
        reason="duplicate",
    )
    confirmed = build_signage_spoken_response(
        utterance="what's the weather",
        trigger=trigger,
        result={**_accepted_unconfirmed("Weather"), "playerExecuted": True, "reason": "ok"},
        configured=configured,
        tone="care",
    )
    shown_now = build_signage_spoken_response(
        utterance="what's the weather",
        trigger=trigger,
        result=_accepted_unconfirmed("Weather"),
        configured="Weather shown now.",
        tone="care",
    )
    now_on_screen = build_signage_spoken_response(
        utterance="what's the weather",
        trigger=trigger,
        result=_accepted_unconfirmed("Weather"),
        configured="Weather is now on screen.",
        tone="care",
    )
    blocked = build_signage_spoken_response(
        utterance="what's the weather",
        trigger=trigger,
        result={
            "apiAccepted": False,
            "playerExecuted": False,
            "reason": "execute_not_enabled",
            "dryRun": True,
        },
        tone="care",
    )
    assert accepted == "Of course! I've sent the weather to the display."
    assert shown_now == "Of course! I've sent the weather to the display."
    assert now_on_screen == "Of course! I've sent the weather to the display."
    assert "would show" not in blocked.casefold()
    assert "couldn't" in blocked.casefold() or "could not" in blocked.casefold()
    assert "showing weather now" not in dry.casefold()
    assert dry == "This would show the weather on the display."
    assert "showing weather now" not in duplicate.casefold()
    assert duplicate == "That display command was just used."
    assert confirmed == "Showing Weather now."


@pytest.mark.asyncio
async def test_existing_signage_triggers_speak_friendly_unconfirmed_reply(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    await _assign_signage_library(client, admin_token, SOLID)
    calls: list[str] = []

    async def fake_execute(command_name, arguments, *, mac, dry_run, approved=None):
        zone = str((arguments or {}).get("zone") or "")
        calls.append(zone)
        if dry_run:
            return {
                "action": command_name,
                "apiAccepted": False,
                "playerExecuted": False,
                "reason": "dry_run",
                "dryRun": True,
            }
        return _accepted_unconfirmed(zone)

    monkeypatch.setattr("careconnect_api.command_trigger.execute_revel_command", fake_execute)

    weather = await evaluate_utterance(
        db_session,
        utterance="what's the weather outside?",
        agent_id=SOLID,
        device_mac=MAC,
        source="voice",
        dry_run=False,
    )
    trivia = await evaluate_utterance(
        db_session,
        utterance="start the trivia game",
        agent_id=SOLID,
        device_mac=MAC,
        source="voice",
        dry_run=False,
    )
    calendar = await evaluate_utterance(
        db_session,
        utterance="show my appointment",
        agent_id=SOLID,
        device_mac=MAC,
        source="voice",
        dry_run=False,
    )
    assert calls == ["Weather", "Trivia", "Calendar"]
    for hit, zone in ((weather, "Weather"), (trivia, "Trivia"), (calendar, "Calendar")):
        spoken = str(hit.get("spokenResponse") or "")
        assert hit["matched"] is True
        assert hit["apiAccepted"] is True
        assert hit["playerExecuted"] is None
        assert spoken
        assert spoken.casefold() not in {"ok", "ok.", "okay", "okay."}
        assert "can't confirm" not in spoken.casefold()
        assert "unconfirmed" not in spoken.casefold()
        assert "on the display now" not in spoken.casefold()
        assert "I've sent" in spoken
        assert "display" in spoken.casefold()
        assert "Of course" in spoken
        if zone == "Calendar":
            assert spoken == "Of course! I've sent your calendar to the display."
        if zone == "Weather":
            assert spoken == "Of course! I've sent the weather to the display."


@pytest.mark.asyncio
async def test_failed_revel_command_does_not_claim_success(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    await _assign_signage_library(client, admin_token, SOLID, spoken="The weather is on the display now.")

    async def fake_execute(command_name, arguments, *, mac, dry_run, approved=None):
        return {
            "action": command_name,
            "apiAccepted": False,
            "playerExecuted": False,
            "reason": "revel_timeout",
            "dryRun": False,
        }

    monkeypatch.setattr("careconnect_api.command_trigger.execute_revel_command", fake_execute)
    hit = await evaluate_utterance(
        db_session,
        utterance="what's the weather",
        agent_id=SOLID,
        device_mac=MAC,
        source="voice",
        dry_run=False,
    )
    spoken = str(hit.get("spokenResponse") or "")
    assert hit["apiAccepted"] is False
    assert "on the display now" not in spoken.casefold()
    assert "couldn't" in spoken.casefold() or "could not" in spoken.casefold()


@pytest.mark.asyncio
async def test_configured_spoken_response_is_respected_after_acceptance(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    await _assign_signage_library(client, admin_token, SOLID, spoken="Showing {zone} now.")

    async def fake_execute(command_name, arguments, *, mac, dry_run, approved=None):
        return _accepted_unconfirmed(str((arguments or {}).get("zone") or ""))

    monkeypatch.setattr("careconnect_api.command_trigger.execute_revel_command", fake_execute)
    hit = await evaluate_utterance(
        db_session,
        utterance="what's the weather",
        agent_id=SOLID,
        device_mac=MAC,
        source="voice",
        dry_run=False,
    )
    spoken = str(hit.get("spokenResponse") or "")
    assert spoken != "Showing Weather now."
    assert "showing weather now" not in spoken.casefold()
    assert spoken == "Of course! I've sent the weather to the display."


@pytest.mark.asyncio
async def test_configured_confirmation_blocked_on_dry_run_and_duplicate(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    await _assign_signage_library(client, admin_token, SOLID, spoken="Showing {zone} now.")
    calls: list[bool] = []

    async def fake_execute(command_name, arguments, *, mac, dry_run, approved=None):
        calls.append(bool(dry_run))
        if dry_run:
            return {
                "action": command_name,
                "apiAccepted": False,
                "playerExecuted": False,
                "reason": "dry_run",
                "dryRun": True,
            }
        return _accepted_unconfirmed(str((arguments or {}).get("zone") or ""))

    monkeypatch.setattr("careconnect_api.command_trigger.execute_revel_command", fake_execute)
    dry = await evaluate_utterance(
        db_session,
        utterance="what's the weather",
        agent_id=SOLID,
        device_mac=MAC,
        source="voice",
        dry_run=True,
    )
    first = await evaluate_utterance(
        db_session,
        utterance="what's the weather",
        agent_id=SOLID,
        device_mac=MAC,
        source="voice",
        dry_run=False,
    )
    duplicate = await evaluate_utterance(
        db_session,
        utterance="what's the weather",
        agent_id=SOLID,
        device_mac=MAC,
        source="voice",
        dry_run=False,
    )
    assert calls == [True, False]
    assert "showing weather now" not in str(dry.get("spokenResponse") or "").casefold()
    assert dry.get("spokenResponse") == "This would show the weather on the display."
    assert first.get("spokenResponse") == "Of course! I've sent the weather to the display."
    assert duplicate.get("reason") in {"duplicate", "cooldown"}
    assert "showing weather now" not in str(duplicate.get("spokenResponse") or "").casefold()
    assert duplicate.get("spokenResponse") == "That display command was just used."


@pytest.mark.asyncio
async def test_virtual_and_solid_agents_share_signage_speech(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    await _assign_signage_library(client, admin_token, SOLID)
    await _assign_signage_library(client, admin_token, VIRTUAL)

    async def fake_execute(command_name, arguments, *, mac, dry_run, approved=None):
        return _accepted_unconfirmed(str((arguments or {}).get("zone") or ""))

    monkeypatch.setattr("careconnect_api.command_trigger.execute_revel_command", fake_execute)
    solid = await evaluate_conversation_turn(
        db_session,
        utterance="what's the weather outside?",
        agent_id=SOLID,
        session_id="solid-signage",
        device_mac=MAC,
    )
    virtual = await evaluate_conversation_turn(
        db_session,
        utterance="what's the weather outside?",
        agent_id=VIRTUAL,
        session_id="virtual-signage",
        source="virtual_conversation",
    )
    assert solid["agentType"] == "solid"
    assert virtual["agentType"] == "virtual"
    assert solid.get("spokenResponse") == "Of course! I've sent the weather to the display."
    assert virtual.get("spokenResponse") == "On it. I've sent the weather to the display."
    assert "can't confirm" not in str(solid.get("spokenResponse") or "").casefold()
    assert "can't confirm" not in str(virtual.get("spokenResponse") or "").casefold()


@pytest.mark.asyncio
async def test_signage_speech_does_not_call_an_llm(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    await _assign_signage_library(client, admin_token, SOLID)

    async def fake_execute(command_name, arguments, *, mac, dry_run, approved=None):
        return _accepted_unconfirmed("Weather")

    monkeypatch.setattr("careconnect_api.command_trigger.execute_revel_command", fake_execute)
    hit = await evaluate_utterance(
        db_session,
        utterance="what's the weather",
        agent_id=SOLID,
        device_mac=MAC,
        source="voice",
        dry_run=False,
    )
    assert hit["spokenResponse"]
    root = Path(__file__).resolve().parents[2]
    source = (root / "api" / "careconnect_api" / "signage_spoken_response.py").read_text(encoding="utf-8")
    assert "ollama" not in source.casefold()
    assert "openai" not in source.casefold()
    handle = (root / "xiaozhi-server" / "core" / "handle" / "receiveAudioHandle.py").read_text(encoding="utf-8")
    start = handle.split("async def startToChat(conn, text):", 1)[1].split("\nasync def ", 1)[0]
    assert start.index("post_command_trigger") < start.index("conn.chat")
    assert "speak_completed_trigger" in start
