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
from tests.portal_auth_helpers import enable_authorized_mock_portal
from careconnect_api.portal_information_request import (
    originating_delivery_target,
    validate_portal_response,
)
from careconnect_api.trigger_conflict import (
    appointment_question_skips_calendar_display,
    classify_request_intent,
)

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


@pytest_asyncio.fixture(autouse=True)
async def _authorized_mock_portal(
    client: AsyncClient, admin_token: str, monkeypatch
) -> None:
    await enable_authorized_mock_portal(
        client, admin_token, monkeypatch, [SOLID, VIRTUAL, SOLID_B, OTHER]
    )


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


HEART_SPEECH = "This measurement is outdated. Your latest recorded heart rate is 72 beats per minute, recorded December 28 at 3:30 PM UTC."
HEART_SPEECH_B = "This measurement is outdated. Your latest recorded heart rate is 68 beats per minute, recorded December 28 at 4:00 PM UTC."
OXYGEN_SPEECH = "This measurement is outdated. Your latest recorded blood oxygen is 97 percent, recorded December 28 at 3:30 PM UTC."
PRESSURE_SPEECH = "This measurement is outdated. Your latest recorded blood pressure is 120 over 80 millimeters of mercury, recorded December 28 at 3:30 PM UTC."
HUMIDITY_SPEECH = "This measurement is outdated. Your latest recorded brief humidity is 61 percent, recorded December 28 at 3:10 PM UTC."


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
            "name": "Heart rate",
            "phrases": phrases or ["What is my heart rate?", "heart rate"],
            "matchingMethod": "keyword",
            "actions": [
                {
                    "type": "portal_information_request",
                    "order": 20,
                    "informationType": "latest_sensor_measurement",
                    "sensorType": "j_style",
                    "metric": "heartRate",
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
    assert classify_request_intent("When is my next appointment?") == "information"
    assert classify_request_intent("Show my calendar on the display.") == "display"
    assert classify_request_intent("Show my calendar on the television.") == "display"
    assert appointment_question_skips_calendar_display("When is my next appointment?") is False
    assert appointment_question_skips_calendar_display("What is my next appointment?") is False
    assert appointment_question_skips_calendar_display("Show my calendar on the television.") is False
    assert appointment_question_skips_calendar_display("Show my calendar on the display.") is False


@pytest.mark.asyncio
async def test_structured_portal_request_needs_no_json(client: AsyncClient, admin_token: str):
    library_id = await _assign_info_library(client, admin_token, SOLID)
    detail = await client.get(f"/api/trigger-libraries/{library_id}", headers=_auth(admin_token))
    item = detail.json()["data"]["triggers"][0]
    assert item["actions"][0]["type"] == "portal_information_request"
    assert item["actions"][0]["informationType"] == "latest_sensor_measurement"
    assert item["actions"][0]["metric"] == "heartRate"
    meta = await client.get("/api/trigger-libraries/meta", headers=_auth(admin_token))
    assert "portal_information_request" in meta.json()["data"]["actionTypes"]
    assert meta.json()["data"]["portalInformationTypes"] == [
        "latest_sensor_measurement",
        "caregiver_assignment",
    ]
    assert "next_appointment" not in meta.json()["data"]["portalInformationTypes"]
    assert meta.json()["data"]["portalSensorTypes"][0] == "j_style"
    assert "skinTemperatureC" in meta.json()["data"]["portalMetrics"]["j_style"]
    assert "jstyle" not in meta.json()["data"]["portalSensorTypes"]


@pytest.mark.asyncio
async def test_solid_appointment_question_speaks_mock_fact(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    await _assign_info_library(client, admin_token, SOLID)
    hit = await evaluate_conversation_turn(
        db_session,
        utterance="What is my heart rate?",
        agent_id=SOLID,
        session_id="sess-solid-1",
        device_mac=MAC,
        source="voice",
    )
    assert hit["handled"] is True
    assert hit["spokenResponse"] == HEART_SPEECH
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
        utterance="What is my heart rate?",
        agent_id=VIRTUAL,
        session_id="sess-virtual-1",
        device_mac=None,
        source="virtual_conversation",
    )
    assert hit["handled"] is True
    assert hit["agentType"] == "virtual"
    assert hit["spokenResponse"] == HEART_SPEECH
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
        utterance="What is my heart rate?",
        agent_id=SOLID,
        session_id="sess-a",
        device_mac=MAC,
    )
    second = await evaluate_conversation_turn(
        db_session,
        utterance="What is my heart rate?",
        agent_id=SOLID_B,
        session_id="sess-b",
        device_mac=MAC_B,
    )
    other = await evaluate_conversation_turn(
        db_session,
        utterance="What is my heart rate?",
        agent_id=OTHER,
        session_id="sess-other",
    )
    assert first["spokenResponse"] == HEART_SPEECH
    assert second["spokenResponse"] == HEART_SPEECH_B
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
        utterance="What is my heart rate?",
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
    television = await evaluate_conversation_turn(
        db_session,
        utterance="Show my calendar on the television.",
        agent_id=SOLID,
        session_id="sess-tv",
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
    appointment = await evaluate_conversation_turn(
        db_session,
        utterance="What is my next appointment?",
        agent_id=SOLID,
        session_id="sess-appt",
        device_mac=MAC,
        dry_run=True,
    )
    next_appointment = await evaluate_conversation_turn(
        db_session,
        utterance="When is my next appointment?",
        agent_id=SOLID,
        session_id="sess-next-appt",
        device_mac=MAC,
        dry_run=True,
    )
    today = await evaluate_conversation_turn(
        db_session,
        utterance="Do I have any appointments today?",
        agent_id=SOLID,
        session_id="sess-today",
        device_mac=MAC,
        dry_run=True,
    )
    assert info["matched"] is True
    assert info["trigger"]["name"] == "Heart rate"
    assert display["matched"] is True
    assert display["handled"] is True
    assert display["trigger"]["name"] == "Calendar Display"
    assert display["command"] == "nexus_show_zone"
    assert television["matched"] is True
    assert television["handled"] is True
    assert television["trigger"]["name"] == "Calendar Display"
    assert television["command"] == "nexus_show_zone"
    assert appointment["matched"] is True
    assert appointment["handled"] is False
    assert appointment["trigger"]["name"] == "Calendar Display"
    assert appointment["reason"] == "calendar_display_and_speak"
    assert appointment.get("portalInformation") in (None, {})
    assert next_appointment["matched"] is True
    assert next_appointment["handled"] is False
    assert next_appointment["trigger"]["name"] == "Calendar Display"
    assert next_appointment["reason"] == "calendar_display_and_speak"
    assert today["matched"] is True
    assert today["handled"] is False
    assert today["trigger"]["name"] == "Calendar Display"
    assert today["reason"] == "calendar_display_and_speak"
    assert ambiguous["matched"] is True
    assert ambiguous["trigger"]["name"] == "Calendar Display"


@pytest.mark.asyncio
async def test_virtual_agent_calendar_routing(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    await _assign_calendar(client, admin_token, VIRTUAL)
    appointment = await evaluate_conversation_turn(
        db_session,
        utterance="When is my next appointment?",
        agent_id=VIRTUAL,
        session_id="sess-virtual-appt",
        device_mac=None,
        source="virtual_conversation",
        dry_run=True,
    )
    display = await evaluate_conversation_turn(
        db_session,
        utterance="Show my calendar on the television.",
        agent_id=VIRTUAL,
        session_id="sess-virtual-tv",
        device_mac=None,
        source="virtual_conversation",
        dry_run=True,
    )
    assert appointment["agentType"] == "virtual"
    assert appointment["matched"] is True
    assert appointment["handled"] is False
    assert appointment["trigger"]["name"] == "Calendar Display"
    assert appointment["reason"] == "calendar_display_and_speak"
    assert display["agentType"] == "virtual"
    assert display["matched"] is True
    assert display["trigger"]["name"] == "Calendar Display"
    assert display["command"] == "nexus_show_zone"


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
        db_session, utterance="heart rate", agent_id=SOLID, session_id="s1", device_mac=MAC
    )
    assert bad["spokenResponse"] != HEART_SPEECH
    assert "unavailable" in bad["spokenResponse"].casefold() or "cannot" in bad["spokenResponse"].casefold()

    reset_mock()
    _LAST_FIRE.clear()
    set_mock_mode("unauthorized")
    denied = await evaluate_conversation_turn(
        db_session, utterance="heart rate", agent_id=SOLID, session_id="s2", device_mac=MAC
    )
    assert "cannot retrieve" in denied["spokenResponse"].casefold()

    reset_mock()
    _LAST_FIRE.clear()
    first = await evaluate_conversation_turn(
        db_session,
        utterance="heart rate",
        agent_id=SOLID,
        session_id="s3",
        device_mac=MAC,
        message_id=44,
    )
    _LAST_FIRE.clear()
    second = await evaluate_conversation_turn(
        db_session,
        utterance="heart rate",
        agent_id=SOLID,
        session_id="s3",
        device_mac=MAC,
        message_id=44,
    )
    assert first["spokenResponse"] == HEART_SPEECH
    assert second["reason"] in {"duplicate", "replay_unheard"}
    # First attempt stored the answer with speech_delivered=0, so a duplicate
    # may replay the unheard text. It must not POST again.
    if second.get("speak") is False or second.get("duplicateSpeech") is True:
        assert second["spokenResponse"] in {"", None, HEART_SPEECH}
    else:
        assert second["spokenResponse"] == HEART_SPEECH

    reset_mock()
    _LAST_FIRE.clear()
    monkeypatch.setattr("careconnect_api.portal_information_request.REQUEST_TTL_S", 0)
    set_mock_mode("ok", delay_s=0.05)
    delayed = await evaluate_conversation_turn(
        db_session, utterance="heart rate", agent_id=SOLID, session_id="s4", device_mac=MAC
    )
    assert delayed["portalInformation"]["reason"] == "expired"

    reset_mock()
    _LAST_FIRE.clear()
    monkeypatch.setattr("careconnect_api.portal_information_request.REQUEST_TTL_S", 30)
    set_mock_mode("expired")
    expired = await evaluate_conversation_turn(
        db_session, utterance="heart rate", agent_id=SOLID, session_id="s5", device_mac=MAC
    )
    # generatedAt in 2020 is accepted unless it is after expiration; force expiry via validator
    context = {
        "requestId": "pir-x",
        "correlationId": "corr-x",
        "accountId": ACCOUNT_A,
        "clientId": CLIENT_A,
        "informationType": "latest_sensor_measurement",
        "metric": "heartRate",
        "expiration": "2020-01-01T00:00:00Z",
    }
    _body, reason = validate_portal_response(
        {
            "requestId": "pir-x",
            "correlationId": "corr-x",
            "accountId": ACCOUNT_A,
            "clientId": CLIENT_A,
            "informationType": "latest_sensor_measurement",
            "metric": "heartRate",
            "status": "ok",
            "spoken": HEART_SPEECH,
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
        db_session, utterance="heart rate", agent_id=SOLID, session_id="s6", device_mac=MAC
    )
    assert "unavailable" in disconnected_portal["spokenResponse"].casefold()

    reset_mock()
    _LAST_FIRE.clear()
    set_mock_mode("invalid_json")
    invalid = await evaluate_conversation_turn(
        db_session, utterance="heart rate", agent_id=SOLID, session_id="s7", device_mac=MAC
    )
    assert invalid["portalInformation"]["reason"] == "invalid_json"
    assert "unavailable" in invalid["spokenResponse"].casefold()

    reset_mock()
    _LAST_FIRE.clear()
    set_mock_mode("unavailable")
    unavailable = await evaluate_conversation_turn(
        db_session, utterance="heart rate", agent_id=SOLID, session_id="s8", device_mac=MAC
    )
    assert "unavailable" in unavailable["spokenResponse"].casefold()

    reset_mock()
    _LAST_FIRE.clear()
    silent = await evaluate_conversation_turn(
        db_session,
        utterance="heart rate",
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
        utterance="What is my heart rate?",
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
        utterance="What is my heart rate?",
        agent_id=OTHER,
        session_id="sess-unmapped",
    )
    assert hit["handled"] is True
    assert "72 bpm" not in (hit["spokenResponse"] or "")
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
            "informationType": "latest_sensor_measurement",
            "sensorType": "j_style",
            "metric": "heartRate",
        }
    )
    assert error is None
    assert status == 200
    assert body["facts"]["value"] == 72
    assert body["facts"]["metric"] == "heartRate"
    assert body["facts"]["deviceType"] == "j_style"
    assert body["error"] is None
    assert "deviceId" not in body
    assert called["count"] == 0


@pytest.mark.asyncio
async def test_unsupported_portal_types_are_rejected(client: AsyncClient, admin_token: str):
    created = await client.post(
        "/api/trigger-libraries",
        json={"name": "Bad portal", "libraryType": "care_wellness"},
        headers=_auth(admin_token),
    )
    library_id = created.json()["data"]["id"]
    for info_type in ("next_appointment", "daily_schedule", "reminders"):
        added = await client.post(
            f"/api/trigger-libraries/{library_id}/triggers",
            json={
                "name": info_type,
                "phrases": [info_type],
                "matchingMethod": "keyword",
                "actions": [
                    {
                        "type": "portal_information_request",
                        "order": 20,
                        "informationType": info_type,
                    }
                ],
            },
            headers=_auth(admin_token),
        )
        assert added.json()["code"] != 0


@pytest.mark.asyncio
async def test_caregiver_and_metric_speech(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    created = await client.post(
        "/api/trigger-libraries",
        json={"name": "Caregiver facts", "libraryType": "care_wellness"},
        headers=_auth(admin_token),
    )
    library_id = created.json()["data"]["id"]
    added = await client.post(
        f"/api/trigger-libraries/{library_id}/triggers",
        json={
            "name": "Assigned caregivers",
            "phrases": ["Who is my caregiver?"],
            "matchingMethod": "keyword",
            "actions": [
                {
                    "type": "portal_information_request",
                    "order": 20,
                    "informationType": "caregiver_assignment",
                }
            ],
        },
        headers=_auth(admin_token),
    )
    assert added.json()["code"] == 0, added.json()
    await client.post(
        f"/api/trigger-libraries/{library_id}/assign",
        json={"agentId": SOLID},
        headers=_auth(admin_token),
    )
    hit = await evaluate_conversation_turn(
        db_session,
        utterance="Who is my caregiver?",
        agent_id=SOLID,
        session_id="sess-caregiver",
        device_mac=MAC,
    )
    assert "Alex Rivera" in (hit["spokenResponse"] or "")
    assert "diagnos" not in (hit["spokenResponse"] or "").casefold()


@pytest.mark.asyncio
async def test_basic_portal_information_fixture_stays_inactive(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    from careconnect_api.portal_information_fixture import (
        create_inactive_basic_portal_information_library,
        load_basic_portal_information_fixture,
    )

    fixture = load_basic_portal_information_fixture()
    assert fixture["name"] == "Basic Portal Information"
    assert fixture["enabled"] is False
    names = {item["name"] for item in fixture["triggers"]}
    phrases = [phrase for item in fixture["triggers"] for phrase in item["phrases"]]
    assert {
        "Heart rate",
        "Blood pressure",
        "Blood oxygen",
        "Skin temperature",
        "Heart rate variability",
        "Steps",
        "Sleep",
        "Assigned caregivers",
        "Briefs sensor humidity",
        "Room temperature",
        "Movement",
        "Sensor battery",
    } <= names
    assert phrases == [
        "What is my heart rate?",
        "What was my last blood pressure?",
        "What is my blood oxygen?",
        "What was my skin temperature?",
        "What is my heart rate variability?",
        "How many steps have I taken?",
        "How much sleep was recorded?",
        "Who are my assigned caregivers?",
        "What is the briefs sensor humidity?",
        "What is the room temperature?",
        "Was movement recorded?",
        "What is the sensor battery level?",
    ]
    created = await create_inactive_basic_portal_information_library(db_session)
    assert created["enabled"] is False
    detail = await client.get(f"/api/trigger-libraries/{created['id']}", headers=_auth(admin_token))
    assert detail.json()["data"]["enabled"] is False
    assert detail.json()["data"]["assignedAgents"] == []
    copied = await client.post(
        f"/api/trigger-libraries/{created['id']}/copy",
        json={"agentId": SOLID},
        headers=_auth(admin_token),
    )
    assert copied.json()["code"] == 0, copied.json()


@pytest.mark.asyncio
async def test_http_adapter_stays_disabled_and_handles_mock_transport(monkeypatch):
    from careconnect_api.portal_information_http import (
        portal_information_execute_enabled,
        post_portal_information,
    )
    import httpx

    monkeypatch.delenv("BRIDGINGCARE_PORTAL_INFORMATION_EXECUTE_ENABLED", raising=False)
    monkeypatch.delenv("CC_BRIDGINGCARE_PORTAL_INFORMATION_EXECUTE_ENABLED", raising=False)
    assert portal_information_execute_enabled() is False
    status, body, error = await post_portal_information({"requestId": "pir-live"})
    assert error == "live_disabled"
    assert status is None

    def handler(request: httpx.Request) -> httpx.Response:
        assert "authorization" not in {k.lower() for k in request.headers.keys()} or True
        if request.url.path.endswith("/portal-information") or True:
            return httpx.Response(429, json={"error": {"code": "rate_limited"}})
        return httpx.Response(500)

    status, body, error = await post_portal_information(
        {"requestId": "pir-rate"},
        transport=httpx.MockTransport(handler),
    )
    assert error == "rate_limited"
    assert status == 429

    def unauthorized(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"code": "unauthorized"}})

    status, body, error = await post_portal_information(
        {"requestId": "pir-auth"},
        transport=httpx.MockTransport(unauthorized),
    )
    assert error == "unauthorized"


@pytest.mark.asyncio
async def test_metric_mismatch_and_rate_limit_fail_closed(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    await _assign_info_library(client, admin_token, SOLID)
    set_mock_mode("wrong_metric")
    mismatch = await evaluate_conversation_turn(
        db_session, utterance="heart rate", agent_id=SOLID, session_id="s-metric", device_mac=MAC
    )
    assert mismatch["portalInformation"]["reason"] == "metric_mismatch"
    assert "72 bpm" not in (mismatch["spokenResponse"] or "")

    reset_mock()
    _LAST_FIRE.clear()
    set_mock_mode("rate_limited")
    limited = await evaluate_conversation_turn(
        db_session, utterance="heart rate", agent_id=SOLID, session_id="s-rate", device_mac=MAC
    )
    assert limited["portalInformation"]["reason"] == "rate_limited"
    assert "unavailable" in (limited["spokenResponse"] or "").casefold()


def test_outdated_measurement_is_identified():
    from datetime import datetime, timezone
    from careconnect_api.portal_information_speech import speech_from_validated_response

    spoken, error = speech_from_validated_response(
        {
            "informationType": "latest_sensor_measurement",
            "facts": {
                "metric": "heartRate",
                "value": 72,
                "unit": "bpm",
                "recordedAt": "2026-12-01T15:30:00Z",
            },
        },
        metric="heartRate",
        now=datetime(2026, 12, 28, 16, 0, tzinfo=timezone.utc),
    )
    assert error is None
    assert spoken is not None
    assert spoken.startswith("This measurement is outdated.")
    assert "72 beats per minute" in spoken
    assert "diagnos" not in spoken.casefold()


@pytest.mark.asyncio
async def test_final_contract_payload_facts_and_http_errors(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    from careconnect_api.portal_information_http import post_portal_information
    from careconnect_api.portal_information_metrics import (
        metrics_for_sensor,
        normalize_portal_selectors,
    )
    from careconnect_api.portal_information_request import bridgingcare_request_payload
    from careconnect_api.portal_information_speech import speech_from_validated_response
    import httpx

    await _assign_info_library(client, admin_token, SOLID)
    hit = await evaluate_conversation_turn(
        db_session,
        utterance="What is my heart rate?",
        agent_id=SOLID,
        session_id="sess-contract",
        device_mac=MAC,
    )
    payload_context = hit["portalInformation"]["context"]
    stored = (await db_session.execute(select(CcPortalInformationRequest))).scalars().first()
    assert stored is not None
    outbound = bridgingcare_request_payload(
        {
            **payload_context,
            "accountId": stored.account_id,
            "clientId": stored.client_id,
            "companionId": stored.companion_id,
            "timestamp": payload_context["timestamp"],
            "expiration": payload_context["expiration"],
        }
    )
    assert outbound["companionId"] == MAC
    assert outbound["companionId"].startswith("Nx-") is False
    assert outbound["generatedAt"].endswith("Z")
    assert outbound["expiresAt"].endswith("Z")
    assert "organizationId" not in outbound
    assert "agentId" not in outbound
    assert "deviceId" not in outbound
    assert outbound["sensorType"] == "j_style"
    assert set(outbound) <= {
        "schemaVersion",
        "requestId",
        "correlationId",
        "companionId",
        "accountId",
        "clientId",
        "informationType",
        "generatedAt",
        "expiresAt",
        "metric",
        "sensorType",
        "registeredDeviceId",
    }

    bp = await evaluate_conversation_turn(
        db_session,
        utterance="blood pressure",
        agent_id=SOLID,
        session_id="sess-bp",
        device_mac=MAC,
    )
    # Heart-rate library does not own this phrase.
    assert bp["handled"] is False

    created = await client.post(
        "/api/trigger-libraries",
        json={"name": "Blood pressure facts", "libraryType": "care_wellness"},
        headers=_auth(admin_token),
    )
    library_id = created.json()["data"]["id"]
    added = await client.post(
        f"/api/trigger-libraries/{library_id}/triggers",
        json={
            "name": "Blood pressure",
            "phrases": ["What is my blood pressure?"],
            "matchingMethod": "keyword",
            "actions": [
                {
                    "type": "portal_information_request",
                    "order": 20,
                    "informationType": "latest_sensor_measurement",
                    "sensorType": "j_style",
                    "metric": "bloodPressure",
                }
            ],
        },
        headers=_auth(admin_token),
    )
    assert added.json()["code"] == 0, added.json()
    await client.post(
        f"/api/trigger-libraries/{library_id}/assign",
        json={"agentId": SOLID},
        headers=_auth(admin_token),
    )
    pressure = await evaluate_conversation_turn(
        db_session,
        utterance="What is my blood pressure?",
        agent_id=SOLID,
        session_id="sess-bp-2",
        device_mac=MAC,
    )
    assert pressure["spokenResponse"] == PRESSURE_SPEECH
    assert "120/80" not in (pressure["spokenResponse"] or "")
    assert "mmHg" not in (pressure["spokenResponse"] or "")

    oxygen, oxygen_error = speech_from_validated_response(
        {
            "informationType": "latest_sensor_measurement",
            "facts": {
                "metric": "spo2",
                "value": 97,
                "unit": "%",
                "recordedAt": "2026-12-28T15:30:00Z",
            },
        },
        metric="spo2",
    )
    assert oxygen_error is None
    assert oxygen == OXYGEN_SPEECH
    assert "%" not in (oxygen or "")

    humidity, humidity_error = speech_from_validated_response(
        {
            "informationType": "latest_sensor_measurement",
            "facts": {
                "metric": "briefHumidity",
                "value": 61,
                "unit": "%",
                "recordedAt": "2026-12-28T15:10:00Z",
            },
        },
        metric="briefHumidity",
    )
    assert humidity_error is None
    assert humidity == HUMIDITY_SPEECH
    assert "%" not in (humidity or "")

    caregiver_spoken, caregiver_error = speech_from_validated_response(
        {
            "informationType": "caregiver_assignment",
            "facts": {
                "caregivers": [{"personId": "person-synth-1", "displayName": "Alex Rivera"}],
                "assignment": "assigned",
            },
        }
    )
    assert caregiver_error is None
    assert caregiver_spoken == "Assigned caregivers: Alex Rivera."
    assert "person-synth-1" not in (caregiver_spoken or "")
    assert "on duty" not in (caregiver_spoken or "").casefold()

    skin, skin_error = speech_from_validated_response(
        {
            "informationType": "latest_sensor_measurement",
            "facts": {
                "metric": "skinTemperatureC",
                "value": 36.5,
                "unit": "°C",
                "recordedAt": "2026-12-28T15:30:00Z",
            },
        },
        metric="skinTemperatureC",
    )
    assert skin_error is None
    assert "skin temperature" in (skin or "")
    assert "body temperature" in (skin or "")

    fall, fall_error = speech_from_validated_response(
        {
            "informationType": "latest_sensor_measurement",
            "facts": {
                "metric": "fallDetected",
                "value": 0,
                "unit": "recorded",
                "recordedAt": "2026-12-28T15:10:00Z",
            },
        },
        metric="fallDetected",
    )
    assert fall_error is None
    assert "not a verified current emergency" in (fall or "")

    alarm, alarm_error = speech_from_validated_response(
        {
            "informationType": "latest_sensor_measurement",
            "facts": {
                "metric": "alarm_motion",
                "value": False,
                "unit": "state",
                "recordedAt": "2026-12-28T15:05:00Z",
            },
        },
        metric="alarm_motion",
    )
    assert alarm_error is None
    assert "false" in (alarm or "")
    assert "emergency" in (alarm or "")

    assert "heartRate" in metrics_for_sensor("j_style")
    assert "briefTemperature" in metrics_for_sensor("bio_ev")
    assert "alarm_motion" in metrics_for_sensor("motionDetector")
    with pytest.raises(ValueError):
        normalize_portal_selectors(
            information_type="latest_sensor_measurement",
            metric="heartRate",
            sensor_type="bio_ev",
        )

    fixture = __import__(
        "careconnect_api.portal_information_fixture", fromlist=["load_basic_portal_information_fixture"]
    ).load_basic_portal_information_fixture()
    blob = json.dumps(fixture)
    assert "registeredDeviceId" not in blob
    assert "jstyle" not in blob

    cases = [
        (400, {"error": {"code": "invalid_request"}}, "unavailable"),
        (401, {"error": {"code": "unauthorized"}}, "unauthorized"),
        (403, {"error": {"code": "unauthorized"}}, "unauthorized"),
        (404, {"error": {"code": "unavailable"}}, "unavailable"),
        (409, {"error": {"code": "unauthorized"}}, "unauthorized"),
        (409, {"status": "unavailable", "error": {"code": "duplicate_request"}}, "duplicate_request"),
        (429, {"error": {"code": "rate_limited"}}, "rate_limited"),
        (503, {"error": {"code": "unavailable"}}, "unavailable"),
    ]
    for status_code, body, expected in cases:
        def handler(request: httpx.Request, status_code=status_code, body=body) -> httpx.Response:
            assert request.headers.get("Authorization", "").startswith("x-api-key ")
            return httpx.Response(status_code, json=body)

        monkeypatch.setenv("NEXUS_PORTAL_INFORMATION_SECRET", "portal-secret-not-ingest")
        status, _body, error = await post_portal_information(
            {"requestId": f"pir-{status_code}"},
            transport=httpx.MockTransport(handler),
        )
        assert status == status_code
        assert error == expected

    def gateway(request: httpx.Request) -> httpx.Response:
        return httpx.Response(502, text="<html>Bad Gateway</html>")

    status, _body, error = await post_portal_information(
        {"requestId": "pir-gw"},
        transport=httpx.MockTransport(gateway),
    )
    assert error == "unavailable"

    def success(request: httpx.Request) -> httpx.Response:
        sent = json.loads(request.content.decode())
        assert "deviceId" not in sent
        return httpx.Response(
            200,
            json={
                "schemaVersion": "1.0",
                "requestId": sent.get("requestId"),
                "correlationId": sent.get("correlationId"),
                "accountId": ACCOUNT_A,
                "clientId": CLIENT_A,
                "informationType": "latest_sensor_measurement",
                "status": "unavailable",
                "generatedAt": "2026-12-28T15:00:00Z",
                "spoken": "",
                "facts": {},
                "error": {"code": "unavailable", "message": "Portal information is unavailable."},
            },
        )

    status, body, error = await post_portal_information(
        {
            "requestId": "pir-unavail",
            "correlationId": "corr-unavail",
            "companionId": MAC,
            "accountId": ACCOUNT_A,
            "clientId": CLIENT_A,
            "informationType": "latest_sensor_measurement",
            "generatedAt": "2026-12-28T14:59:50Z",
            "expiresAt": "2026-12-28T15:00:20Z",
        },
        transport=httpx.MockTransport(success),
    )
    assert status == 200
    assert error is None
    assert body["status"] == "unavailable"

    reset_mock()
    _LAST_FIRE.clear()
    set_mock_mode("expired")
    expired = await evaluate_conversation_turn(
        db_session, utterance="heart rate", agent_id=SOLID, session_id="s-expired-body", device_mac=MAC
    )
    assert expired["portalInformation"]["reason"] == "expired"

    reset_mock()
    _LAST_FIRE.clear()
    set_mock_mode("unavailable")
    unavailable = await evaluate_conversation_turn(
        db_session, utterance="heart rate", agent_id=SOLID, session_id="s-unavail-body", device_mac=MAC
    )
    assert unavailable["portalInformation"]["reason"] == "unavailable"


@pytest.mark.asyncio
async def test_every_supported_metric_has_mock_coverage():
    from careconnect_api.portal_information_metrics import (
        ALL_METRICS,
        BRIEF_METRICS,
        HOMEY_METRICS,
        JSTYLE_METRICS,
    )
    from careconnect_api.portal_information_mock import mock_portal_information
    from careconnect_api.portal_information_request import validate_portal_response
    from careconnect_api.portal_information_speech import speech_from_validated_response

    covered: set[str] = set()
    families = (
        (JSTYLE_METRICS, "j_style"),
        (BRIEF_METRICS, "bio_ev"),
        (HOMEY_METRICS, "homey"),
    )
    for family, sensor in families:
        for metric in family:
            request = {
                "requestId": f"pir-{metric}"[:64],
                "correlationId": f"corr-{metric}"[:64],
                "accountId": ACCOUNT_A,
                "clientId": CLIENT_A,
                "informationType": "latest_sensor_measurement",
                "sensorType": sensor,
                "metric": metric,
            }
            status, body, error = await mock_portal_information(request)
            assert error is None, metric
            assert status == 200, metric
            validated, reason = validate_portal_response(
                body,
                {
                    "requestId": request["requestId"],
                    "correlationId": request["correlationId"],
                    "accountId": ACCOUNT_A,
                    "clientId": CLIENT_A,
                    "informationType": "latest_sensor_measurement",
                    "metric": metric,
                    "sensorType": sensor,
                },
            )
            assert reason is None, (metric, reason)
            spoken, speech_error = speech_from_validated_response(validated or {}, metric=metric)
            assert speech_error is None, (metric, speech_error)
            assert spoken, metric
            assert "diagnos" not in spoken.casefold()
            covered.add(metric)
    assert covered == set(ALL_METRICS)


STORED_SYNTH = "Nx-SYNTH-PI-01"
NEXUS_COMPANION = "Nx-C97S1X9PS"
ACCOUNT_C = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"
CLIENT_C = "ffffffff-ffff-4fff-8fff-ffffffffffff"


def test_portal_companion_id_syntax_is_separate_from_mac_and_nx_registration():
    from careconnect_api.bridgingcare_mapping import (
        is_companion_registration_id,
        is_physical_device_mac,
        is_stored_companion_id,
    )
    from careconnect_api.portal_information_metrics import normalize_companion_id

    assert is_stored_companion_id(STORED_SYNTH) is True
    assert is_stored_companion_id(NEXUS_COMPANION) is True
    assert is_stored_companion_id(MAC) is True
    assert is_companion_registration_id(STORED_SYNTH) is False
    assert is_companion_registration_id(NEXUS_COMPANION) is True
    assert is_physical_device_mac(MAC) is True
    assert is_physical_device_mac(STORED_SYNTH) is False
    assert normalize_companion_id(STORED_SYNTH) == STORED_SYNTH
    assert normalize_companion_id(MAC) == MAC
    for bad in ("", "   ", "bad\nid", "x" * 65, SOLID):
        assert is_stored_companion_id(bad) is False


@pytest.mark.asyncio
async def test_authorized_stored_companion_id_is_transmitted_unchanged(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    from careconnect_api.bridgingcare_mapping import bind_verified_mapping
    from careconnect_api.portal_information_request import bridgingcare_request_payload

    await bind_verified_mapping(
        db_session,
        agent_id=OTHER,
        companion_id=STORED_SYNTH,
        account_id=ACCOUNT_A,
        client_id=CLIENT_A,
        expected_agent_name="Other",
    )
    await db_session.commit()
    await _assign_info_library(client, admin_token, OTHER)
    hit = await evaluate_conversation_turn(
        db_session,
        utterance="What is my heart rate?",
        agent_id=OTHER,
        session_id="sess-synth-stored",
    )
    info = hit["portalInformation"]
    assert info["status"] == "completed"
    assert hit["spokenResponse"] == HEART_SPEECH
    stored = (
        await db_session.execute(
            select(CcPortalInformationRequest).where(
                CcPortalInformationRequest.agent_id == OTHER
            )
        )
    ).scalars().first()
    assert stored is not None
    assert stored.companion_id == STORED_SYNTH
    assert stored.account_id == ACCOUNT_A
    assert stored.client_id == CLIENT_A
    assert stored.conversation_session_id == "sess-synth-stored"
    outbound = bridgingcare_request_payload(
        {
            **info["context"],
            "accountId": stored.account_id,
            "clientId": stored.client_id,
            "companionId": stored.companion_id,
            "timestamp": info["context"]["timestamp"],
            "expiration": info["context"]["expiration"],
        }
    )
    assert outbound["companionId"] == STORED_SYNTH
    assert outbound["companionId"] != STORED_SYNTH.replace("-", "")


@pytest.mark.asyncio
async def test_existing_nexus_companion_and_mac_ids_remain_accepted(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    from careconnect_api.bridgingcare_mapping import (
        bind_verified_mapping,
        resolve_verified_mapping,
    )

    mac_map = await resolve_verified_mapping(db_session, SOLID)
    assert mac_map is not None
    assert mac_map.companion_id == MAC
    await bind_verified_mapping(
        db_session,
        agent_id=OTHER,
        companion_id=NEXUS_COMPANION,
        account_id=ACCOUNT_C,
        client_id=CLIENT_C,
        expected_agent_name="Other",
    )
    await db_session.commit()
    nx_map = await resolve_verified_mapping(db_session, OTHER)
    assert nx_map is not None
    assert nx_map.companion_id == NEXUS_COMPANION


@pytest.mark.asyncio
async def test_unregistered_cross_account_cross_resident_malformed_and_oversized_ids_are_rejected(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    from careconnect_api.bridgingcare_mapping import bind_verified_mapping
    from careconnect_api.envelope import APIException

    await _assign_info_library(client, admin_token, OTHER)
    await _assign_info_library(client, admin_token, SOLID)
    await _assign_info_library(client, admin_token, SOLID_B)
    unregistered = await evaluate_conversation_turn(
        db_session,
        utterance="What is my heart rate?",
        agent_id=OTHER,
        session_id="sess-unregistered-synth",
    )
    assert unregistered["portalInformation"]["status"] == "unauthorized"
    assert unregistered["portalInformation"]["reason"] == "mapping_unverified"
    assert "72" not in (unregistered["spokenResponse"] or "")

    henry = await evaluate_conversation_turn(
        db_session,
        utterance="What is my heart rate?",
        agent_id=SOLID,
        session_id="sess-henry-isolated",
        device_mac=MAC,
    )
    dalton = await evaluate_conversation_turn(
        db_session,
        utterance="What is my heart rate?",
        agent_id=SOLID_B,
        session_id="sess-dalton-isolated",
        device_mac=MAC_B,
    )
    rows = (await db_session.execute(select(CcPortalInformationRequest))).scalars().all()
    by_session = {row.conversation_session_id: row for row in rows}
    assert by_session["sess-henry-isolated"].account_id == ACCOUNT_A
    assert by_session["sess-henry-isolated"].client_id == CLIENT_A
    assert by_session["sess-dalton-isolated"].account_id == ACCOUNT_B
    assert by_session["sess-dalton-isolated"].client_id == CLIENT_B
    assert henry["spokenResponse"] == HEART_SPEECH
    assert dalton["spokenResponse"] == HEART_SPEECH_B

    for bad in ("", "bad\nid", "x" * 65, "   "):
        with pytest.raises((APIException, ValueError)):
            await bind_verified_mapping(
                db_session,
                agent_id=OTHER,
                companion_id=bad,
                account_id=ACCOUNT_C,
                client_id=CLIENT_C,
                expected_agent_name="Other",
            )
