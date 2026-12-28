"""Portal information request/response. Mock adapter only. No live Portal POST."""
from __future__ import annotations

import json
from datetime import datetime

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from careconnect_api.auth import ROLE_ROOT, hash_password, issue_token
from careconnect_api.bridgingcare_events import escalation_payload, trigger_payload
from careconnect_api.command_trigger import _LAST_FIRE, evaluate_utterance
from careconnect_api.conversation_triggers import evaluate_conversation_turn
from careconnect_api.models import (
    AiAgent,
    AiDevice,
    CcBridgingcareCompanionMap,
    CcPortalInformationRequest,
    CcTriggerEvent,
    CcVirtualAgentBinding,
    SysUser,
)
from careconnect_api.portal_information_mock import reset_mock, set_mock_mode
from careconnect_api.portal_information_request import (
    originating_delivery_target,
    validate_portal_response,
)
from careconnect_api.trigger_conflict import classify_request_intent

SOLID = "795e977e58784702a3b7e309889fbc61"
VIRTUAL = "62d1a3a6575f4bb8a0f3814f3e29a1ea"
OTHER = "11223344556677889900aabbccddeeff"
SOLID_B = "ab08904bba964185b3c31c93dab0dc34"
MAC = "80:45:6B:4D:5D:74"
MAC_B = "44:1B:F6:81:A6:84"
ACCOUNT_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
CLIENT_A = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
ACCOUNT_B = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
CLIENT_B = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"


@pytest.fixture(autouse=True)
def _reset_state():
    _LAST_FIRE.clear()
    reset_mock()
    yield
    _LAST_FIRE.clear()
    reset_mock()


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
    db_session.add(AiAgent(id=SOLID, agent_name="Henry Morgan", bot_name="Betty", chat_history_conf=0, organization_id="org-a"))
    db_session.add(AiAgent(id=VIRTUAL, agent_name="Sam", bot_name="Sam", chat_history_conf=0, organization_id="org-a"))
    db_session.add(AiAgent(id=OTHER, agent_name="Other", bot_name="Ashley", chat_history_conf=0, organization_id="org-a"))
    db_session.add(AiAgent(id=SOLID_B, agent_name="B Dalton", bot_name="Ashley", chat_history_conf=0, organization_id="org-b"))
    db_session.add(AiDevice(id="dev-betty", mac_address=MAC, agent_id=SOLID))
    db_session.add(AiDevice(id="dev-b", mac_address=MAC_B, agent_id=SOLID_B))
    db_session.add(CcVirtualAgentBinding(client_id=SOLID, virtual_agent_id=VIRTUAL, created_by=1))
    db_session.add(
        CcBridgingcareCompanionMap(
            agent_id=SOLID,
            companion_id=MAC,
            account_id=ACCOUNT_A,
            client_id=CLIENT_A,
            expected_agent_name="Henry Morgan",
            verified_at=datetime.now(),
        )
    )
    db_session.add(
        CcBridgingcareCompanionMap(
            agent_id=SOLID_B,
            companion_id=MAC_B,
            account_id=ACCOUNT_B,
            client_id=CLIENT_B,
            expected_agent_name="B Dalton",
            verified_at=datetime.now(),
        )
    )
    await db_session.commit()
    token, _expire = issue_token(user.id, user.username, ROLE_ROOT)
    return token


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _assign_info_library(client: AsyncClient, token: str, agent_id: str, phrases: list[str] | None = None) -> int:
    created = await client.post(
        "/api/trigger-libraries",
        json={"name": "Portal facts", "libraryType": "care_wellness"},
        headers=_auth(token),
    )
    assert created.json()["code"] == 0, created.json()
    library_id = created.json()["data"]["id"]
    added = await client.post(
        f"/api/trigger-libraries/{library_id}/triggers",
        json={
            "name": "Next appointment",
            "phrases": phrases or ["What is my next appointment?", "next appointment"],
            "matchingMethod": "keyword",
            "actions": [
                {
                    "type": "portal_information_request",
                    "order": 20,
                    "informationType": "next_appointment",
                }
            ],
        },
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


async def _assign_calendar(client: AsyncClient, token: str, agent_id: str) -> int:
    created = await client.post(
        "/api/trigger-libraries",
        json={"name": "Digital Signage", "libraryType": "device_interaction"},
        headers=_auth(token),
    )
    library_id = created.json()["data"]["id"]
    added = await client.post(
        f"/api/trigger-libraries/{library_id}/triggers",
        json={
            "name": "Calendar Display",
            "phrases": ["calendar", "appointment", "appointments", "show my calendar"],
            "matchingMethod": "keyword",
            "zoneName": "Calendar",
            "commandName": "nexus_show_zone",
        },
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


def test_existing_external_json_contracts_are_unchanged():
    escalation = escalation_payload(
        event_id="esc:1",
        companion_id=MAC,
        account_id=ACCOUNT_A,
        client_id=CLIENT_A,
        phrase="help",
        utterance="help",
    )
    report = trigger_payload(
        event_id="trg:1",
        companion_id=MAC,
        account_id=ACCOUNT_A,
        client_id=CLIENT_A,
        trigger_name="Bio-Watch",
        matched_phrase="heart",
        utterance="heart",
        library_type="care_wellness",
    )
    assert set(escalation) == {
        "schemaVersion",
        "eventId",
        "source",
        "kind",
        "companionId",
        "accountId",
        "clientId",
        "generatedAt",
        "phrase",
        "utterance",
        "callTree",
    }
    assert set(report) == {
        "schemaVersion",
        "eventId",
        "source",
        "kind",
        "companionId",
        "accountId",
        "clientId",
        "generatedAt",
        "triggerName",
        "matchedPhrase",
        "utterance",
        "libraryType",
    }
    assert "sessionId" not in report
    assert "organizationId" not in report


def test_intent_classification_for_conflict_examples():
    assert classify_request_intent("What is my next appointment?") == "information"
    assert classify_request_intent("Show my calendar on the display.") == "display"


@pytest.mark.asyncio
async def test_structured_portal_request_needs_no_json(client: AsyncClient, admin_token: str):
    library_id = await _assign_info_library(client, admin_token, SOLID)
    detail = await client.get(f"/api/trigger-libraries/{library_id}", headers=_auth(admin_token))
    item = detail.json()["data"]["triggers"][0]
    assert item["actions"][0]["type"] == "portal_information_request"
    assert item["actions"][0]["informationType"] == "next_appointment"
    meta = await client.get("/api/trigger-libraries/meta", headers=_auth(admin_token))
    assert "portal_information_request" in meta.json()["data"]["actionTypes"]
    assert meta.json()["data"]["portalInformationTypesProvisional"] is True


@pytest.mark.asyncio
async def test_solid_appointment_question_speaks_mock_fact(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    await _assign_info_library(client, admin_token, SOLID)
    hit = await evaluate_conversation_turn(
        db_session,
        utterance="What is my next appointment?",
        agent_id=SOLID,
        session_id="sess-solid-1",
        device_mac=MAC,
        source="voice",
    )
    assert hit["handled"] is True
    assert hit["spokenResponse"] == "Your next appointment is tomorrow at 10:30 AM."
    assert hit["agentType"] == "solid"
    row = (await db_session.execute(select(CcPortalInformationRequest))).scalars().first()
    assert row is not None
    assert row.agent_id == SOLID
    assert row.conversation_session_id == "sess-solid-1"
    assert row.authorized_resident_id == SOLID
    assert row.organization_id == "org-a"
    stored = json.loads(row.response_json or "{}")
    assert stored.get("clientId") == CLIENT_A


@pytest.mark.asyncio
async def test_virtual_agent_needs_no_mac(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    await _assign_info_library(client, admin_token, VIRTUAL)
    hit = await evaluate_conversation_turn(
        db_session,
        utterance="What is my next appointment?",
        agent_id=VIRTUAL,
        session_id="sess-virtual-1",
        device_mac=None,
        source="virtual_conversation",
    )
    assert hit["handled"] is True
    assert hit["agentType"] == "virtual"
    assert hit["spokenResponse"] == "Your next appointment is tomorrow at 10:30 AM."
    row = (await db_session.execute(select(CcPortalInformationRequest))).scalars().first()
    assert row.agent_id == VIRTUAL
    assert row.authorized_resident_id == SOLID
    assert row.conversation_session_id == "sess-virtual-1"


@pytest.mark.asyncio
async def test_simultaneous_agents_and_residents_stay_isolated(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    await _assign_info_library(client, admin_token, SOLID)
    await _assign_info_library(client, admin_token, SOLID_B)
    first = await evaluate_conversation_turn(
        db_session,
        utterance="What is my next appointment?",
        agent_id=SOLID,
        session_id="sess-a",
        device_mac=MAC,
    )
    second = await evaluate_conversation_turn(
        db_session,
        utterance="What is my next appointment?",
        agent_id=SOLID_B,
        session_id="sess-b",
        device_mac=MAC_B,
    )
    other = await evaluate_conversation_turn(
        db_session,
        utterance="What is my next appointment?",
        agent_id=OTHER,
        session_id="sess-other",
    )
    assert first["spokenResponse"] == "Your next appointment is tomorrow at 10:30 AM."
    assert second["spokenResponse"] == "Your next appointment is Wednesday at 2:00 PM."
    assert other["handled"] is False
    rows = (await db_session.execute(select(CcPortalInformationRequest))).scalars().all()
    by_agent = {row.agent_id: row for row in rows}
    assert by_agent[SOLID].organization_id == "org-a"
    assert by_agent[SOLID_B].organization_id == "org-b"
    assert by_agent[SOLID].client_id == CLIENT_A
    assert by_agent[SOLID_B].client_id == CLIENT_B


@pytest.mark.asyncio
async def test_calendar_display_conflict_resolution(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    await _assign_calendar(client, admin_token, SOLID)
    await _assign_info_library(client, admin_token, SOLID)
    info = await evaluate_conversation_turn(
        db_session,
        utterance="What is my next appointment?",
        agent_id=SOLID,
        session_id="sess-info",
        device_mac=MAC,
        dry_run=True,
    )
    display = await evaluate_conversation_turn(
        db_session,
        utterance="Show my calendar on the display.",
        agent_id=SOLID,
        session_id="sess-display",
        device_mac=MAC,
        dry_run=True,
    )
    ambiguous = await evaluate_conversation_turn(
        db_session,
        utterance="appointment",
        agent_id=SOLID,
        session_id="sess-amb",
        device_mac=MAC,
        dry_run=True,
    )
    assert info["matched"] is True
    assert info["trigger"]["name"] == "Next appointment"
    assert display["matched"] is True
    assert display["trigger"]["name"] == "Calendar Display"
    assert display["command"] == "nexus_show_zone"
    assert ambiguous["handled"] is True
    assert ambiguous["ambiguous"] is True
    assert "display" in (ambiguous["spokenResponse"] or "").casefold()


@pytest.mark.asyncio
async def test_existing_revel_weather_still_matches(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    created = await client.post(
        "/api/trigger-libraries",
        json={"name": "Weather lib", "libraryType": "device_interaction"},
        headers=_auth(admin_token),
    )
    library_id = created.json()["data"]["id"]
    added = await client.post(
        f"/api/trigger-libraries/{library_id}/triggers",
        json={
            "name": "Weather Trigger",
            "phrases": ["weather"],
            "matchingMethod": "keyword",
            "zoneName": "Weather",
            "commandName": "nexus_show_zone",
        },
        headers=_auth(admin_token),
    )
    assert added.json()["code"] == 0, added.json()
    await client.post(
        f"/api/trigger-libraries/{library_id}/assign",
        json={"agentId": SOLID},
        headers=_auth(admin_token),
    )
    hit = await evaluate_utterance(
        db_session,
        utterance="what's the weather",
        agent_id=SOLID,
        device_mac=MAC,
        source="voice",
        dry_run=True,
    )
    assert hit["matched"] is True
    assert hit["trigger"]["name"] == "Weather Trigger"


@pytest.mark.asyncio
async def test_existing_care_wellness_still_requires_assessment_path(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    created = await client.post(
        "/api/trigger-libraries",
        json={"name": "Health", "libraryType": "care_wellness"},
        headers=_auth(admin_token),
    )
    library_id = created.json()["data"]["id"]
    added = await client.post(
        f"/api/trigger-libraries/{library_id}/triggers",
        json={
            "name": "Bio-Watch",
            "phrases": ["heart"],
            "matchingMethod": "keyword",
            "actions": [{"type": "care_wellness_assessment", "order": 20}],
        },
        headers=_auth(admin_token),
    )
    assert added.json()["code"] == 0, added.json()
    await client.post(
        f"/api/trigger-libraries/{library_id}/assign",
        json={"agentId": SOLID},
        headers=_auth(admin_token),
    )
    hit = await evaluate_utterance(
        db_session,
        utterance="heart",
        agent_id=SOLID,
        device_mac=MAC,
        source="voice",
        dry_run=True,
    )
    assert hit["matched"] is True
    assert hit["trigger"]["name"] == "Bio-Watch"
    assert hit.get("portalInformation") in (None, {})


@pytest.mark.asyncio
async def test_normal_conversation_without_trigger(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    await _assign_info_library(client, admin_token, SOLID)
    miss = await evaluate_conversation_turn(
        db_session,
        utterance="How are you doing today?",
        agent_id=SOLID,
        session_id="sess-normal",
        device_mac=MAC,
    )
    assert miss["matched"] is False
    assert miss["handled"] is False


@pytest.mark.asyncio
async def test_bad_correlation_unauthorized_duplicate_delay_expiry_disconnect_invalid_unavailable(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    await _assign_info_library(client, admin_token, SOLID)

    set_mock_mode("bad_correlation")
    bad = await evaluate_conversation_turn(
        db_session, utterance="next appointment", agent_id=SOLID, session_id="s1", device_mac=MAC
    )
    assert bad["spokenResponse"] != "Your next appointment is tomorrow at 10:30 AM."
    assert "unavailable" in bad["spokenResponse"].casefold() or "cannot" in bad["spokenResponse"].casefold()

    reset_mock()
    _LAST_FIRE.clear()
    set_mock_mode("unauthorized")
    denied = await evaluate_conversation_turn(
        db_session, utterance="next appointment", agent_id=SOLID, session_id="s2", device_mac=MAC
    )
    assert "cannot retrieve" in denied["spokenResponse"].casefold()

    reset_mock()
    _LAST_FIRE.clear()
    first = await evaluate_conversation_turn(
        db_session,
        utterance="next appointment",
        agent_id=SOLID,
        session_id="s3",
        device_mac=MAC,
        message_id=44,
    )
    _LAST_FIRE.clear()
    second = await evaluate_conversation_turn(
        db_session,
        utterance="next appointment",
        agent_id=SOLID,
        session_id="s3",
        device_mac=MAC,
        message_id=44,
    )
    assert first["spokenResponse"] == "Your next appointment is tomorrow at 10:30 AM."
    assert second["reason"] == "duplicate"
    assert second["spokenResponse"] in {"", None}
    assert second.get("duplicateSpeech") is True

    reset_mock()
    _LAST_FIRE.clear()
    monkeypatch.setattr("careconnect_api.portal_information_request.REQUEST_TTL_S", 0)
    set_mock_mode("ok", delay_s=0.05)
    delayed = await evaluate_conversation_turn(
        db_session, utterance="next appointment", agent_id=SOLID, session_id="s4", device_mac=MAC
    )
    assert delayed["portalInformation"]["reason"] == "expired"

    reset_mock()
    _LAST_FIRE.clear()
    monkeypatch.setattr("careconnect_api.portal_information_request.REQUEST_TTL_S", 30)
    set_mock_mode("expired")
    expired = await evaluate_conversation_turn(
        db_session, utterance="next appointment", agent_id=SOLID, session_id="s5", device_mac=MAC
    )
    # generatedAt in 2020 is accepted unless it is after expiration; force expiry via validator
    context = {
        "requestId": "pir-x",
        "correlationId": "corr-x",
        "accountId": ACCOUNT_A,
        "clientId": CLIENT_A,
        "informationType": "next_appointment",
        "expiration": "2020-01-01T00:00:00Z",
    }
    _body, reason = validate_portal_response(
        {
            "requestId": "pir-x",
            "correlationId": "corr-x",
            "accountId": ACCOUNT_A,
            "clientId": CLIENT_A,
            "informationType": "next_appointment",
            "status": "ok",
            "spoken": "Your next appointment is tomorrow at 10:30 AM.",
            "generatedAt": "2020-01-01T00:00:00Z",
        },
        context,
    )
    assert reason == "expired"
    assert expired["handled"] is True

    reset_mock()
    _LAST_FIRE.clear()
    set_mock_mode("disconnect")
    disconnected_portal = await evaluate_conversation_turn(
        db_session, utterance="next appointment", agent_id=SOLID, session_id="s6", device_mac=MAC
    )
    assert "unavailable" in disconnected_portal["spokenResponse"].casefold()

    reset_mock()
    _LAST_FIRE.clear()
    set_mock_mode("invalid_json")
    invalid = await evaluate_conversation_turn(
        db_session, utterance="next appointment", agent_id=SOLID, session_id="s7", device_mac=MAC
    )
    assert invalid["portalInformation"]["reason"] == "invalid_json"
    assert "unavailable" in invalid["spokenResponse"].casefold()

    reset_mock()
    _LAST_FIRE.clear()
    set_mock_mode("unavailable")
    unavailable = await evaluate_conversation_turn(
        db_session, utterance="next appointment", agent_id=SOLID, session_id="s8", device_mac=MAC
    )
    assert "unavailable" in unavailable["spokenResponse"].casefold()

    reset_mock()
    _LAST_FIRE.clear()
    silent = await evaluate_conversation_turn(
        db_session,
        utterance="next appointment",
        agent_id=SOLID,
        session_id="s9",
        device_mac=MAC,
        session_connected=False,
    )
    assert silent["handled"] is True
    assert silent["spokenResponse"] in {"", None}
    assert silent.get("speak") is False


@pytest.mark.asyncio
async def test_wrong_agent_cannot_claim_another_request(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    await _assign_info_library(client, admin_token, SOLID)
    hit = await evaluate_conversation_turn(
        db_session,
        utterance="What is my next appointment?",
        agent_id=SOLID,
        session_id="sess-owner",
        device_mac=MAC,
    )
    request_id = hit["portalInformation"]["context"]["requestId"]
    stolen = await originating_delivery_target(
        db_session, request_id=request_id, agent_id=OTHER, session_id="sess-owner"
    )
    wrong_session = await originating_delivery_target(
        db_session, request_id=request_id, agent_id=SOLID, session_id="sess-other"
    )
    owner = await originating_delivery_target(
        db_session, request_id=request_id, agent_id=SOLID, session_id="sess-owner"
    )
    assert stolen["allowed"] is False
    assert wrong_session["allowed"] is False
    assert owner["allowed"] is True
    events = (await db_session.execute(select(CcTriggerEvent))).scalars().all()
    assert all(row.agent_id == SOLID for row in events)


@pytest.mark.asyncio
async def test_unmapped_agent_does_not_invent_portal_facts(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    await _assign_info_library(client, admin_token, OTHER)
    hit = await evaluate_conversation_turn(
        db_session,
        utterance="What is my next appointment?",
        agent_id=OTHER,
        session_id="sess-unmapped",
    )
    assert hit["handled"] is True
    assert "10:30" not in (hit["spokenResponse"] or "")
    assert "cannot retrieve" in (hit["spokenResponse"] or "").casefold()


@pytest.mark.asyncio
async def test_mock_adapter_never_opens_network(monkeypatch):
    called = {"count": 0}

    async def boom(*_args, **_kwargs):
        called["count"] += 1
        raise AssertionError("live Portal POST is forbidden")

    monkeypatch.setattr("httpx.AsyncClient.post", boom)
    from careconnect_api.portal_information_mock import mock_portal_information

    status, body, error = await mock_portal_information(
        {
            "requestId": "pir-1",
            "correlationId": "corr-1",
            "accountId": ACCOUNT_A,
            "clientId": CLIENT_A,
            "informationType": "next_appointment",
        }
    )
    assert error is None
    assert status == 200
    assert body["spoken"] == "Your next appointment is tomorrow at 10:30 AM."
    assert called["count"] == 0
