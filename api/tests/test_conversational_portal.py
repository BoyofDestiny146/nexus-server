"""Conversational Portal Information. Mock adapter only. No live Portal POST."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from careconnect_api.auth import ROLE_ROOT, hash_password, issue_token
from careconnect_api.command_trigger import _LAST_FIRE
from careconnect_api.conversation_triggers import evaluate_conversation_turn
from careconnect_api.models import (
    AiAgent,
    AiDevice,
    CcBridgingcareCompanionMap,
    CcPortalInformationRequest,
    CcVirtualAgentBinding,
    SysUser,
)
from careconnect_api.portal_information_fixture import (
    load_basic_portal_information_fixture,
    load_conversational_portal_information_fixture,
)
from careconnect_api.portal_information_mock import reset_mock, set_mock_mode
from careconnect_api.portal_information_request import (
    bridgingcare_request_payload,
    validate_portal_response,
)
from careconnect_api.portal_information_speech import conversational_speech_from_validated_response
from careconnect_api.resident_speech import SAFE_PROVIDER_FAILURE

SOLID = "795e977e58784702a3b7e309889fbc61"
VIRTUAL = "62d1a3a6575f4bb8a0f3814f3e29a1ea"
MAC = "80:45:6B:4D:5D:74"
ACCOUNT_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
CLIENT_A = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
OXYGEN_QUESTION = "What is my latest blood oxygen?"
WEEK_QUESTION = "How has my blood oxygen changed over the last week?"
EXPLAIN_QUESTION = "Can you explain my heart rate and oxygen together this week?"
CONVERSATIONAL_OXYGEN_SPEECH = (
    "Of course. Your most recent blood oxygen reading was 97 percent, recorded December 28 at 3:30 PM UTC."
)
STRUCTURED_HEART_SPEECH = (
    "This measurement is outdated. Your latest recorded heart rate is 72 beats per minute, recorded December 28 at 3:30 PM UTC."
)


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
    db_session.add(AiDevice(id="dev-betty", mac_address=MAC, agent_id=SOLID))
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
    await db_session.commit()
    token, _expire = issue_token(user.id, user.username, ROLE_ROOT)
    return token


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _assign_library(
    client: AsyncClient,
    token: str,
    agent_id: str,
    *,
    name: str,
    phrase: str,
    request_mode: str | None = None,
    information_type: str = "latest_sensor_measurement",
    metric: str | None = None,
) -> int:
    created = await client.post(
        "/api/trigger-libraries",
        json={"name": name, "libraryType": "care_wellness"},
        headers=_auth(token),
    )
    assert created.json()["code"] == 0, created.json()
    library_id = created.json()["data"]["id"]
    action = {
        "type": "portal_information_request",
        "order": 20,
        "informationType": information_type,
    }
    if request_mode:
        action["requestMode"] = request_mode
    if metric:
        action["sensorType"] = "j_style"
        action["metric"] = metric
    added = await client.post(
        f"/api/trigger-libraries/{library_id}/triggers",
        json={
            "name": name,
            "phrases": [phrase],
            "matchingMethod": "keyword",
            "actions": [action],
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


def test_existing_basic_portal_information_stays_structured():
    fixture = load_basic_portal_information_fixture()
    assert fixture["name"] == "Basic Portal Information"
    for item in fixture["triggers"]:
        for action in item["actions"]:
            assert action["type"] == "portal_information_request"
            assert "requestMode" not in action
            assert "question" not in action


def test_conversational_fixture_is_inactive_and_unassigned():
    fixture = load_conversational_portal_information_fixture()
    assert fixture["name"] == "Conversational Portal Information"
    assert fixture["enabled"] is False
    phrases = [phrase for item in fixture["triggers"] for phrase in item["phrases"]]
    assert OXYGEN_QUESTION in phrases
    assert WEEK_QUESTION in phrases
    assert EXPLAIN_QUESTION in phrases
    oxygen = next(item for item in fixture["triggers"] if item["name"] == "Latest blood oxygen")
    assert oxygen["actions"][0]["informationType"] == "latest_sensor_measurement"
    assert "metric" not in oxygen["actions"][0]
    assert "sensorType" not in oxygen["actions"][0]
    for item in fixture["triggers"]:
        assert item["actions"][0]["requestMode"] == "conversational"
        assert "metric" not in item["actions"][0]
        assert "sensorType" not in item["actions"][0]


def test_conversational_payload_omits_unconfigured_fields():
    now = datetime.now(timezone.utc).replace(microsecond=0)
    payload = bridgingcare_request_payload(
        {
            "requestId": "pir-synth-conv-1",
            "correlationId": "corr-synth-conv-1",
            "companionId": MAC,
            "accountId": ACCOUNT_A,
            "clientId": CLIENT_A,
            "informationType": "latest_sensor_measurement",
            "timestamp": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "expiration": (now + timedelta(seconds=25)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "requestMode": "conversational",
            "question": OXYGEN_QUESTION,
        }
    )
    assert payload["requestMode"] == "conversational"
    assert payload["question"] == OXYGEN_QUESTION
    assert "metricHint" not in payload
    assert "period" not in payload
    assert "periodFrom" not in payload
    assert "periodTo" not in payload
    assert "includeLatest" not in payload
    assert "conversationHistory" not in payload
    generated = datetime.fromisoformat(payload["generatedAt"].replace("Z", "+00:00"))
    expires = datetime.fromisoformat(payload["expiresAt"].replace("Z", "+00:00"))
    assert (expires - generated).total_seconds() <= 25


def test_conversational_speech_uses_bridgingcare_spoken_and_protects_provider_errors():
    spoken, error = conversational_speech_from_validated_response(
        {"spoken": CONVERSATIONAL_OXYGEN_SPEECH, "facts": {"measurements": []}}
    )
    assert error is None
    assert spoken == CONVERSATIONAL_OXYGEN_SPEECH
    safe, safe_error = conversational_speech_from_validated_response(
        {"spoken": "Traceback (most recent call last): boom", "facts": {}}
    )
    assert safe_error is None
    assert safe == SAFE_PROVIDER_FAILURE
    too_long, too_long_error = conversational_speech_from_validated_response({"spoken": "x" * 801})
    assert too_long is None
    assert too_long_error == "spoken_too_long"


@pytest.mark.asyncio
async def test_existing_structured_trigger_stays_structured(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    library_id = await _assign_library(
        client,
        admin_token,
        SOLID,
        name="Heart rate",
        phrase="What is my heart rate?",
        metric="heartRate",
    )
    detail = await client.get(f"/api/trigger-libraries/{library_id}", headers=_auth(admin_token))
    action = detail.json()["data"]["triggers"][0]["actions"][0]
    assert action.get("requestMode") in (None, "structured")
    hit = await evaluate_conversation_turn(
        db_session,
        utterance="What is my heart rate?",
        agent_id=SOLID,
        session_id="sess-structured",
        device_mac=MAC,
    )
    assert hit["spokenResponse"] == STRUCTURED_HEART_SPEECH
    assert hit["portalInformation"]["context"]["requestMode"] == "structured"


@pytest.mark.asyncio
async def test_solid_conversational_oxygen_speaks_bridgingcare_text(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    captured: dict[str, object] = {}

    async def _capture(payload):
        captured.update(payload)
        from careconnect_api.portal_information_mock import mock_portal_information

        return await mock_portal_information(payload)

    monkeypatch.setattr("careconnect_api.portal_information_request.mock_portal_information", _capture)
    await _assign_library(
        client,
        admin_token,
        SOLID,
        name="Latest oxygen",
        phrase=OXYGEN_QUESTION,
        request_mode="conversational",
    )
    hit = await evaluate_conversation_turn(
        db_session,
        utterance=OXYGEN_QUESTION,
        agent_id=SOLID,
        session_id="sess-conv-solid",
        device_mac=MAC,
    )
    assert hit["handled"] is True
    assert hit["spokenResponse"] == CONVERSATIONAL_OXYGEN_SPEECH
    assert captured["requestMode"] == "conversational"
    assert captured["question"] == OXYGEN_QUESTION
    assert "metricHint" not in captured
    assert "period" not in captured
    assert "conversationHistory" not in captured
    row = (await db_session.execute(select(CcPortalInformationRequest))).scalars().first()
    assert row is not None
    stored = json.loads(row.response_json or "{}")
    assert stored.get("facts", {}).get("requestMode") == "conversational"


@pytest.mark.asyncio
async def test_virtual_agent_conversational_needs_no_mac(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    await _assign_library(
        client,
        admin_token,
        VIRTUAL,
        name="Latest oxygen virtual",
        phrase=OXYGEN_QUESTION,
        request_mode="conversational",
    )
    hit = await evaluate_conversation_turn(
        db_session,
        utterance=OXYGEN_QUESTION,
        agent_id=VIRTUAL,
        session_id="sess-conv-virtual",
    )
    assert hit["agentType"] == "virtual"
    assert hit["spokenResponse"] == CONVERSATIONAL_OXYGEN_SPEECH


@pytest.mark.asyncio
async def test_conversational_week_and_explain_questions(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    await _assign_library(
        client,
        admin_token,
        SOLID,
        name="Week oxygen",
        phrase=WEEK_QUESTION,
        request_mode="conversational",
    )
    week = await evaluate_conversation_turn(
        db_session,
        utterance=WEEK_QUESTION,
        agent_id=SOLID,
        session_id="sess-week",
        device_mac=MAC,
    )
    assert "97 percent" in (week["spokenResponse"] or "")
    _LAST_FIRE.clear()
    await _assign_library(
        client,
        admin_token,
        SOLID,
        name="Explain week",
        phrase=EXPLAIN_QUESTION,
        request_mode="conversational",
    )
    explained = await evaluate_conversation_turn(
        db_session,
        utterance=EXPLAIN_QUESTION,
        agent_id=SOLID,
        session_id="sess-explain",
        device_mac=MAC,
    )
    assert "heart rate" in (explained["spokenResponse"] or "").casefold()
    assert "oxygen" in (explained["spokenResponse"] or "").casefold()


@pytest.mark.asyncio
async def test_conversational_unavailable_unauthorized_and_expired(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    await _assign_library(
        client,
        admin_token,
        SOLID,
        name="Latest oxygen errors",
        phrase=OXYGEN_QUESTION,
        request_mode="conversational",
    )
    set_mock_mode("unavailable")
    unavailable = await evaluate_conversation_turn(
        db_session,
        utterance=OXYGEN_QUESTION,
        agent_id=SOLID,
        session_id="sess-unavail",
        device_mac=MAC,
    )
    assert unavailable["spokenResponse"] == "The portal information is unavailable right now."
    _LAST_FIRE.clear()
    reset_mock()
    set_mock_mode("unauthorized")
    unauthorized = await evaluate_conversation_turn(
        db_session,
        utterance=OXYGEN_QUESTION,
        agent_id=SOLID,
        session_id="sess-unauth",
        device_mac=MAC,
    )
    assert unauthorized["spokenResponse"] == "I cannot retrieve that portal information."
    _LAST_FIRE.clear()
    reset_mock()
    set_mock_mode("expired")
    expired = await evaluate_conversation_turn(
        db_session,
        utterance=OXYGEN_QUESTION,
        agent_id=SOLID,
        session_id="sess-expired",
        device_mac=MAC,
    )
    assert expired["spokenResponse"] == "That portal request expired before the answer arrived."


@pytest.mark.asyncio
async def test_inactive_conversational_library_is_not_assigned(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    from careconnect_api.portal_information_fixture import (
        create_inactive_conversational_portal_information_library,
    )

    created = await create_inactive_conversational_portal_information_library(db_session)
    assert created["enabled"] is False
    detail = await client.get(f"/api/trigger-libraries/{created['id']}", headers=_auth(admin_token))
    assert detail.json()["data"]["enabled"] is False
    assert detail.json()["data"]["assignedAgents"] == []
    basic = load_basic_portal_information_fixture()
    assert basic["name"] == "Basic Portal Information"


def test_conversational_metric_hint_does_not_override_question():
    context = {
        "requestId": "pir-1",
        "correlationId": "corr-1",
        "accountId": ACCOUNT_A,
        "clientId": CLIENT_A,
        "informationType": "latest_sensor_measurement",
        "expiration": (datetime.now(timezone.utc) + timedelta(seconds=20)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "requestMode": "conversational",
        "metric": "heartRate",
    }
    body = {
        "requestId": "pir-1",
        "correlationId": "corr-1",
        "accountId": ACCOUNT_A,
        "clientId": CLIENT_A,
        "informationType": "latest_sensor_measurement",
        "status": "ok",
        "generatedAt": datetime.now(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "spoken": CONVERSATIONAL_OXYGEN_SPEECH,
        "facts": {
            "requestMode": "conversational",
            "measurements": [{"metric": "spo2", "value": 97, "registeredDeviceId": "SYNTH-JSTYLE-1"}],
        },
        "error": None,
    }
    valid, reason = validate_portal_response(body, context)
    assert reason is None
    assert valid is not None
