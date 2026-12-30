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
from tests.portal_auth_helpers import enable_authorized_mock_portal
from careconnect_api.portal_information_request import (
    bridgingcare_request_payload,
    validate_portal_response,
)
from careconnect_api.portal_information_speech import (
    conversational_speech_from_validated_response,
    speech_from_validated_response,
)
from careconnect_api.resident_speech import SAFE_PROVIDER_FAILURE

SOLID = "795e977e58784702a3b7e309889fbc61"
VIRTUAL = "62d1a3a6575f4bb8a0f3814f3e29a1ea"
MAC = "80:45:6B:4D:5D:74"
ACCOUNT_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
CLIENT_A = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
OXYGEN_QUESTION = "What is my latest blood oxygen?"
WEEK_QUESTION = "How has my blood oxygen changed over the last week?"
EXPLAIN_QUESTION = "Can you explain my heart rate and oxygen together this week?"
CAREGIVER_QUESTION = "Who are my assigned caregivers?"
MISSING_QUESTION = "What is my latest calories reading?"
CONVERSATIONAL_CAREGIVER_SPEECH = "Assigned caregivers: Alex Rivera."
AI_INTERPRETATION_SPEECH = (
    "Your latest recorded heart rate is 72 beats per minute and blood oxygen is 97 percent."
)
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


@pytest_asyncio.fixture(autouse=True)
async def _authorized_mock_portal(
    client: AsyncClient, admin_token: str, monkeypatch
) -> None:
    await enable_authorized_mock_portal(
        client, admin_token, monkeypatch, [SOLID, VIRTUAL]
    )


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

    async def _capture(payload, transport=None, timeout_s=None):
        captured.update(payload)
        from careconnect_api.portal_information_mock import mock_portal_information

        return await mock_portal_information(payload)

    monkeypatch.setattr("careconnect_api.portal_information_request.post_portal_information", _capture)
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


FOURTEEN_DAY_QUESTION = "How has my blood oxygen changed over the last 14 days?"
COMPARISON_QUESTION = "How does my blood oxygen compare with last week?"
AI_TIMEOUT_SPEECH = "Your recorded blood oxygen over the last week stayed near 97 percent."


@pytest.mark.asyncio
async def test_conversational_fourteen_day_question(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    captured: dict[str, object] = {}

    async def _capture(payload, transport=None, timeout_s=None):
        captured.update(payload)
        from careconnect_api.portal_information_mock import mock_portal_information

        return await mock_portal_information(payload)

    monkeypatch.setattr("careconnect_api.portal_information_request.post_portal_information", _capture)
    await _assign_library(
        client,
        admin_token,
        SOLID,
        name="Fourteen day oxygen",
        phrase=FOURTEEN_DAY_QUESTION,
        request_mode="conversational",
    )
    hit = await evaluate_conversation_turn(
        db_session,
        utterance=FOURTEEN_DAY_QUESTION,
        agent_id=SOLID,
        session_id="sess-14d",
        device_mac=MAC,
    )
    assert captured["question"] == FOURTEEN_DAY_QUESTION
    assert "period" not in captured
    assert "14 days" in (hit["spokenResponse"] or "")


@pytest.mark.asyncio
async def test_conversational_historical_comparison(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    captured: dict[str, object] = {}

    async def _capture(payload, transport=None, timeout_s=None):
        captured.update(payload)
        from careconnect_api.portal_information_mock import mock_portal_information

        return await mock_portal_information(payload)

    monkeypatch.setattr("careconnect_api.portal_information_request.post_portal_information", _capture)
    await _assign_library(
        client,
        admin_token,
        SOLID,
        name="Compare oxygen",
        phrase=COMPARISON_QUESTION,
        request_mode="conversational",
    )
    hit = await evaluate_conversation_turn(
        db_session,
        utterance=COMPARISON_QUESTION,
        agent_id=SOLID,
        session_id="sess-compare",
        device_mac=MAC,
    )
    assert captured["question"] == COMPARISON_QUESTION
    assert "previous week" in (hit["spokenResponse"] or "")


@pytest.mark.asyncio
async def test_conversational_question_length_limit(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    captured: list[dict[str, object]] = []

    async def _capture(payload, transport=None, timeout_s=None):
        captured.append(dict(payload))
        from careconnect_api.portal_information_mock import mock_portal_information

        return await mock_portal_information(payload)

    monkeypatch.setattr("careconnect_api.portal_information_request.post_portal_information", _capture)
    await _assign_library(
        client,
        admin_token,
        SOLID,
        name="Oxygen length",
        phrase=OXYGEN_QUESTION,
        request_mode="conversational",
    )
    allowed = OXYGEN_QUESTION + (" " + "please") * 80
    allowed = allowed[:500]
    assert len(allowed) == 500
    hit = await evaluate_conversation_turn(
        db_session,
        utterance=allowed,
        agent_id=SOLID,
        session_id="sess-len-500",
        device_mac=MAC,
    )
    assert captured[-1]["question"] == allowed
    assert hit["spokenResponse"] == CONVERSATIONAL_OXYGEN_SPEECH

    _LAST_FIRE.clear()
    too_long = allowed + "x"
    rejected = await evaluate_conversation_turn(
        db_session,
        utterance=too_long,
        agent_id=SOLID,
        session_id="sess-len-501",
        device_mac=MAC,
    )
    assert rejected["portalInformation"]["reason"] == "invalid_request"
    assert rejected["spokenResponse"] == "The portal information is unavailable right now."
    assert len(captured) == 1


@pytest.mark.asyncio
async def test_conversational_ai_timeout_fallback_is_spoken_once(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    calls = {"count": 0}

    async def _fallback(payload, transport=None, timeout_s=None):
        calls["count"] += 1
        from careconnect_api.portal_information_mock import build_success_response

        body = build_success_response(
            payload,
            {
                "requestMode": "conversational",
                "answerKind": "calculated",
                "interpretedIntent": "history",
                "aiInvoked": True,
                "aiUsed": False,
                "aiStatus": "timed_out",
                "measurements": [{"metric": "spo2", "value": 97, "registeredDeviceId": "SYNTH-JSTYLE-1"}],
            },
        )
        body["spoken"] = AI_TIMEOUT_SPEECH
        return 200, body, None

    monkeypatch.setattr("careconnect_api.portal_information_request.post_portal_information", _fallback)
    await _assign_library(
        client,
        admin_token,
        SOLID,
        name="AI timeout oxygen",
        phrase=WEEK_QUESTION,
        request_mode="conversational",
    )
    hit = await evaluate_conversation_turn(
        db_session,
        utterance=WEEK_QUESTION,
        agent_id=SOLID,
        session_id="sess-ai-timeout",
        device_mac=MAC,
    )
    assert calls["count"] == 1
    assert hit["spokenResponse"] == AI_TIMEOUT_SPEECH
    row = (await db_session.execute(select(CcPortalInformationRequest))).scalars().first()
    stored = json.loads(row.response_json or "{}")
    assert stored.get("facts", {}).get("aiStatus") == "timed_out"
    assert stored.get("facts", {}).get("aiUsed") is False


@pytest.mark.asyncio
async def test_conversational_multiple_phrases_send_one_request(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    calls = {"count": 0}

    async def _capture(payload, transport=None, timeout_s=None):
        calls["count"] += 1
        from careconnect_api.portal_information_mock import mock_portal_information

        return await mock_portal_information(payload)

    monkeypatch.setattr("careconnect_api.portal_information_request.post_portal_information", _capture)
    created = await client.post(
        "/api/trigger-libraries",
        json={"name": "Oxygen phrases", "libraryType": "care_wellness"},
        headers=_auth(admin_token),
    )
    library_id = created.json()["data"]["id"]
    added = await client.post(
        f"/api/trigger-libraries/{library_id}/triggers",
        json={
            "name": "Latest oxygen phrases",
            "phrases": [OXYGEN_QUESTION, "What is my current blood oxygen?"],
            "matchingMethod": "keyword",
            "actions": [
                {
                    "type": "portal_information_request",
                    "order": 20,
                    "requestMode": "conversational",
                    "informationType": "latest_sensor_measurement",
                }
            ],
        },
        headers=_auth(admin_token),
    )
    assert added.json()["code"] == 0, added.json()
    assigned = await client.post(
        f"/api/trigger-libraries/{library_id}/assign",
        json={"agentId": SOLID},
        headers=_auth(admin_token),
    )
    assert assigned.json()["code"] == 0, assigned.json()
    first = await evaluate_conversation_turn(
        db_session,
        utterance="What is my current blood oxygen?",
        agent_id=SOLID,
        session_id="sess-phrase-2",
        device_mac=MAC,
    )
    assert first["spokenResponse"] == CONVERSATIONAL_OXYGEN_SPEECH
    assert calls["count"] == 1


@pytest.mark.asyncio
async def test_conversational_caregiver_question(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    captured: dict[str, object] = {}

    async def _capture(payload, transport=None, timeout_s=None):
        captured.update(payload)
        from careconnect_api.portal_information_mock import mock_portal_information

        return await mock_portal_information(payload)

    monkeypatch.setattr("careconnect_api.portal_information_request.post_portal_information", _capture)
    await _assign_library(
        client,
        admin_token,
        SOLID,
        name="Assigned caregivers conversational",
        phrase=CAREGIVER_QUESTION,
        request_mode="conversational",
        information_type="caregiver_assignment",
    )
    hit = await evaluate_conversation_turn(
        db_session,
        utterance=CAREGIVER_QUESTION,
        agent_id=SOLID,
        session_id="sess-caregiver-conv",
        device_mac=MAC,
    )
    assert captured["requestMode"] == "conversational"
    assert captured["question"] == CAREGIVER_QUESTION
    assert captured["informationType"] == "caregiver_assignment"
    assert hit["spokenResponse"] == CONVERSATIONAL_CAREGIVER_SPEECH


def test_structured_spoken_limit_is_500():
    context = {
        "requestId": "pir-struct-limit",
        "correlationId": "corr-struct-limit",
        "accountId": ACCOUNT_A,
        "clientId": CLIENT_A,
        "informationType": "latest_sensor_measurement",
        "metric": "heartRate",
        "expiration": (datetime.now(timezone.utc) + timedelta(seconds=20)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "requestMode": "structured",
    }
    body = {
        "requestId": "pir-struct-limit",
        "correlationId": "corr-struct-limit",
        "accountId": ACCOUNT_A,
        "clientId": CLIENT_A,
        "informationType": "latest_sensor_measurement",
        "status": "ok",
        "generatedAt": datetime.now(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "spoken": "x" * 500,
        "facts": {
            "metric": "heartRate",
            "value": 72,
            "unit": "bpm",
            "recordedAt": "2026-12-28T15:30:00Z",
        },
        "error": None,
    }
    valid, reason = validate_portal_response(body, context)
    assert reason is None
    assert valid is not None
    too_long = dict(body)
    too_long["spoken"] = "x" * 501
    rejected, too_long_reason = validate_portal_response(too_long, context)
    assert rejected is None
    assert too_long_reason == "spoken_too_long"
    spoken, speech_error = speech_from_validated_response(
        {
            "informationType": "latest_sensor_measurement",
            "facts": {
                "metric": "heartRate",
                "value": 72,
                "unit": "bpm",
                "recordedAt": "2026-12-28T15:30:00Z",
            },
        },
        metric="heartRate",
        now=datetime(2026, 12, 28, 16, 0, tzinfo=timezone.utc),
    )
    assert speech_error is None
    assert spoken is not None
    assert len(spoken) <= 500


@pytest.mark.asyncio
async def test_conversational_ai_interpretation_response(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    async def _interpret(payload, transport=None, timeout_s=None):
        from careconnect_api.portal_information_mock import build_success_response

        body = build_success_response(
            payload,
            {
                "requestMode": "conversational",
                "answerKind": "ai_interpretation",
                "interpretedIntent": "explanation",
                "aiInvoked": True,
                "aiUsed": True,
                "aiStatus": "completed",
                "measurements": [
                    {"metric": "heartRate", "value": 72, "registeredDeviceId": "SYNTH-JSTYLE-1"},
                    {"metric": "spo2", "value": 97, "registeredDeviceId": "SYNTH-JSTYLE-1"},
                ],
            },
        )
        body["spoken"] = AI_INTERPRETATION_SPEECH
        return 200, body, None

    monkeypatch.setattr("careconnect_api.portal_information_request.post_portal_information", _interpret)
    await _assign_library(
        client,
        admin_token,
        SOLID,
        name="AI interpretation",
        phrase=EXPLAIN_QUESTION,
        request_mode="conversational",
    )
    hit = await evaluate_conversation_turn(
        db_session,
        utterance=EXPLAIN_QUESTION,
        agent_id=SOLID,
        session_id="sess-ai-interpret",
        device_mac=MAC,
    )
    assert hit["spokenResponse"] == AI_INTERPRETATION_SPEECH
    row = (await db_session.execute(select(CcPortalInformationRequest))).scalars().first()
    stored = json.loads(row.response_json or "{}")
    assert stored.get("facts", {}).get("answerKind") == "ai_interpretation"
    assert stored.get("facts", {}).get("aiUsed") is True
    assert stored.get("facts", {}).get("aiStatus") == "completed"


@pytest.mark.asyncio
async def test_conversational_missing_data_response(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    await _assign_library(
        client,
        admin_token,
        SOLID,
        name="Missing calories",
        phrase=MISSING_QUESTION,
        request_mode="conversational",
    )
    hit = await evaluate_conversation_turn(
        db_session,
        utterance=MISSING_QUESTION,
        agent_id=SOLID,
        session_id="sess-missing",
        device_mac=MAC,
    )
    assert hit["portalInformation"]["reason"] == "unavailable"
    assert hit["spokenResponse"] == "The portal information is unavailable right now."
    assert "340" not in (hit["spokenResponse"] or "")


@pytest.mark.asyncio
async def test_conversational_response_correlation_and_invalid_rejection(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    await _assign_library(
        client,
        admin_token,
        SOLID,
        name="Correlation oxygen",
        phrase=OXYGEN_QUESTION,
        request_mode="conversational",
    )
    set_mock_mode("bad_correlation")
    mismatched = await evaluate_conversation_turn(
        db_session,
        utterance=OXYGEN_QUESTION,
        agent_id=SOLID,
        session_id="sess-corr",
        device_mac=MAC,
    )
    assert mismatched["portalInformation"]["reason"] == "correlation_mismatch"
    assert mismatched["spokenResponse"] == "The portal information is unavailable right now."
    assert CONVERSATIONAL_OXYGEN_SPEECH not in (mismatched["spokenResponse"] or "")

    reset_mock()
    _LAST_FIRE.clear()
    set_mock_mode("invalid_json")
    invalid = await evaluate_conversation_turn(
        db_session,
        utterance=OXYGEN_QUESTION,
        agent_id=SOLID,
        session_id="sess-invalid-conv",
        device_mac=MAC,
    )
    assert invalid["portalInformation"]["reason"] == "invalid_json"
    assert invalid["spokenResponse"] == "The portal information is unavailable right now."

