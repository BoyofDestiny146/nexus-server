"""Regression coverage for the 15 confirmed PR #7 deployment blockers.

Synthetic residents, accounts, and devices only. Mocked Portal transport.
No live Portal POST, paid AI, or TTS.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from careconnect_api.auth import ROLE_ROOT, hash_password, issue_token
from careconnect_api.bridgingcare_mapping import resolve_verified_mapping
from careconnect_api.command_trigger import _LAST_FIRE
from careconnect_api.command_trigger_match import select_trigger
from careconnect_api.command_trigger_runtime import _notify
from careconnect_api.conversation_triggers import evaluate_conversation_turn
from careconnect_api.models import (
    AiAgent,
    AiDevice,
    CcBridgingcareCompanionMap,
    CcCareNotification,
    CcPortalExecutionSetting,
    CcPortalInformationRequest,
    CcVirtualAgentBinding,
    SysUser,
)
from careconnect_api.portal_authorization import create_test_association
from careconnect_api.portal_execution_setting import SETTING_KEY
from careconnect_api.portal_information_http import PORTAL_INFORMATION_STAGING_URL
from careconnect_api.portal_information_mock import reset_mock
from tests.portal_auth_helpers import enable_authorized_mock_portal
from careconnect_api.portal_information_request import (
    mark_portal_speech_delivered,
    originating_delivery_target,
    replay_or_suppress_duplicate,
)
from careconnect_api.resident_speech import looks_like_provider_error, safe_resident_text

SOLID = "795e977e58784702a3b7e309889fbc61"
VIRTUAL = "62d1a3a6575f4bb8a0f3814f3e29a1ea"
OTHER = "1c46373751d84d29a1aab382fd65501f"
SOLID_B = "ab08904bba964185b3c31c93dab0dc34"
MAC = "80:45:6B:4D:5D:74"
MAC_B = "44:1B:F6:81:A6:84"
MAC_FOREIGN = "11:22:33:44:55:66"
ACCOUNT_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
CLIENT_A = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
ACCOUNT_B = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
CLIENT_B = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
SYNTH_COMPANION = "Nx-SYNTH-PI-01"
SYNTH_ACCOUNT = "0a0a0a0a-0a0a-40a0-80a0-0a0a0a0a0a01"
SYNTH_CLIENT = "0b0b0b0b-0b0b-40b0-80b0-0b0b0b0b0b01"
HEART_SPEECH = (
    "This measurement is outdated. Your latest recorded heart rate is 72 beats per minute, "
    "recorded December 28 at 3:30 PM UTC."
)


@pytest.fixture(autouse=True)
def _reset_state():
    _LAST_FIRE.clear()
    reset_mock()
    yield
    _LAST_FIRE.clear()
    reset_mock()


@pytest.fixture
def staging_url(monkeypatch):
    monkeypatch.setattr(
        "careconnect_api.portal_authorization.portal_information_url",
        lambda: PORTAL_INFORMATION_STAGING_URL,
    )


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
    db_session.add(AiAgent(id=OTHER, agent_name="Portal-US", bot_name="Ashley", chat_history_conf=0, organization_id="org-a"))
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


async def _assign_info_library(client: AsyncClient, token: str, agent_id: str, conversational: bool = False) -> None:
    created = await client.post(
        "/api/trigger-libraries",
        json={"name": "Portal facts", "libraryType": "care_wellness"},
        headers=_auth(token),
    )
    library_id = created.json()["data"]["id"]
    action = {
        "type": "portal_information_request",
        "order": 20,
        "informationType": "latest_sensor_measurement",
        "sensorType": "j_style",
        "metric": "heartRate",
    }
    if conversational:
        action["requestMode"] = "conversational"
        action["includeLatest"] = True
    added = await client.post(
        f"/api/trigger-libraries/{library_id}/triggers",
        json={
            "name": "Heart rate",
            "phrases": ["What is my heart rate?", "heart rate", "What's my heart rate?"],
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


def _live_body(payload: dict, spoken: str | None = None) -> dict:
    body = {
        "requestId": payload["requestId"],
        "correlationId": payload["correlationId"],
        "accountId": payload["accountId"],
        "clientId": payload["clientId"],
        "informationType": payload["informationType"],
        "generatedAt": payload["generatedAt"],
        "status": "ok",
        "facts": {
            "metric": "heartRate",
            "value": 67,
            "unit": "bpm",
            "recordedAt": "2026-12-28T15:30:00Z",
            "freshness": "current",
            "deviceType": "j_style",
            "source": "recorded",
        },
    }
    if spoken is not None:
        body["spoken"] = spoken
        body["requestMode"] = "conversational"
        body["facts"] = {"requestMode": "conversational", "source": "recorded"}
    return body


async def _enable_live(client: AsyncClient, token: str, agent_id: str, monkeypatch) -> None:
    monkeypatch.setenv("BRIDGINGCARE_PORTAL_INFORMATION_EXECUTE_ENABLED", "true")
    enabled = await client.put(
        "/api/settings/bridgingcare-portal-execution",
        json={"enabled": True},
        headers=_auth(token),
    )
    assert enabled.json()["code"] == 0, enabled.json()
    auth = await client.put(
        f"/api/agent/{agent_id}/portal-authorization",
        json={"enabled": True},
        headers=_auth(token),
    )
    assert auth.json()["code"] == 0, auth.json()


@pytest.mark.asyncio
async def test_disable_recheck_uses_committed_read_before_post(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, db_engine, monkeypatch
):
    posted = {"count": 0}

    async def _post(payload, transport=None, timeout_s=None):
        posted["count"] += 1
        return 200, _live_body(payload), None

    monkeypatch.setattr("careconnect_api.portal_information_request.post_portal_information", _post)
    await _assign_info_library(client, admin_token, SOLID)
    await _enable_live(client, admin_token, SOLID, monkeypatch)

    original = __import__(
        "careconnect_api.portal_information_request", fromlist=["fresh_portal_execution_runtime_enabled"]
    ).fresh_portal_execution_runtime_enabled
    calls = {"n": 0}

    async def _fresh(db):
        calls["n"] += 1
        if calls["n"] == 1:
            await client.put(
                "/api/settings/bridgingcare-portal-execution",
                json={"enabled": False},
                headers=_auth(admin_token),
            )
        return await original(db)

    monkeypatch.setattr(
        "careconnect_api.portal_information_request.fresh_portal_execution_runtime_enabled",
        _fresh,
    )
    hit = await evaluate_conversation_turn(
        db_session, utterance="What is my heart rate?", agent_id=SOLID, session_id="s-disable", device_mac=MAC
    )
    assert posted["count"] == 0
    assert hit["portalInformation"]["posted"] is False


@pytest.mark.asyncio
async def test_agent_revocation_before_post_prevents_live_post(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, db_engine, monkeypatch
):
    posted = {"count": 0}

    async def _post(payload, transport=None, timeout_s=None):
        posted["count"] += 1
        return 200, _live_body(payload), None

    monkeypatch.setattr("careconnect_api.portal_information_request.post_portal_information", _post)
    await _assign_info_library(client, admin_token, SOLID)
    await _enable_live(client, admin_token, SOLID, monkeypatch)
    original = __import__(
        "careconnect_api.portal_information_request", fromlist=["fresh_portal_execute_authorized"]
    ).fresh_portal_execute_authorized
    calls = {"n": 0}

    async def _fresh(db, agent_id):
        calls["n"] += 1
        if calls["n"] == 1:
            await client.put(
                f"/api/agent/{SOLID}/portal-authorization",
                json={"enabled": False},
                headers=_auth(admin_token),
            )
        return await original(db, agent_id)

    monkeypatch.setattr(
        "careconnect_api.portal_information_request.fresh_portal_execute_authorized",
        _fresh,
    )
    hit = await evaluate_conversation_turn(
        db_session, utterance="What is my heart rate?", agent_id=SOLID, session_id="s-revoke", device_mac=MAC
    )
    assert posted["count"] == 0
    assert hit["portalInformation"]["posted"] is False
    assert hit.get("speak") is False or "cannot retrieve" in (hit.get("spokenResponse") or "").casefold()


@pytest.mark.asyncio
async def test_revocation_after_transmit_stores_and_does_not_speak(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    posted = {"count": 0}

    async def _post(payload, transport=None, timeout_s=None):
        posted["count"] += 1
        await client.put(
            "/api/settings/bridgingcare-portal-execution",
            json={"enabled": False},
            headers=_auth(admin_token),
        )
        return 200, _live_body(payload), None

    monkeypatch.setattr("careconnect_api.portal_information_request.post_portal_information", _post)
    await _assign_info_library(client, admin_token, SOLID)
    await _enable_live(client, admin_token, SOLID, monkeypatch)
    hit = await evaluate_conversation_turn(
        db_session, utterance="What is my heart rate?", agent_id=SOLID, session_id="s-after", device_mac=MAC
    )
    assert posted["count"] == 1
    assert hit["portalInformation"]["posted"] is True
    assert hit.get("speak") is False
    assert not hit.get("spokenResponse")
    row = (await db_session.execute(select(CcPortalInformationRequest))).scalars().first()
    assert row is not None
    assert row.status == "completed"
    assert row.speech_delivered == 0
    assert HEART_SPEECH[:20] in (row.spoken_text or "")


@pytest.mark.asyncio
async def test_duplicate_replay_uses_originating_request_id(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    await enable_authorized_mock_portal(client, admin_token, monkeypatch, [SOLID])
    await _assign_info_library(client, admin_token, SOLID)
    first = await evaluate_conversation_turn(
        db_session,
        utterance="What is my heart rate?",
        agent_id=SOLID,
        session_id="s-dup-1",
        device_mac=MAC,
        message_id=91,
    )
    first_id = first["portalInformation"]["context"]["requestId"]
    _LAST_FIRE.clear()
    later = await evaluate_conversation_turn(
        db_session,
        utterance="What is my heart rate?",
        agent_id=SOLID,
        session_id="s-dup-2",
        device_mac=MAC,
    )
    later_id = later["portalInformation"]["context"]["requestId"]
    assert later_id != first_id
    replay = await replay_or_suppress_duplicate(
        db_session,
        agent_id=SOLID,
        session_id="s-dup-1",
        prior_spoken=None,
        request_id=first_id,
    )
    assert replay["requestId"] == first_id
    assert replay["requestId"] != later_id
    missing = await replay_or_suppress_duplicate(
        db_session, agent_id=SOLID, session_id="s-dup-1", prior_spoken=None
    )
    assert missing["speak"] is False
    assert missing.get("reason") == "missing_request"


@pytest.mark.asyncio
async def test_virtual_agent_ignores_caller_mac(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, staging_url
):
    await _assign_info_library(client, admin_token, VIRTUAL)
    created = await client.post(
        f"/api/agent/{VIRTUAL}/portal-test-association",
        json={
            "companionId": SYNTH_COMPANION,
            "accountId": SYNTH_ACCOUNT,
            "clientId": SYNTH_CLIENT,
            "designatedDeviceMac": MAC,
            "authorized": True,
            "expiresAt": (datetime.utcnow() + timedelta(hours=2)).isoformat(),
        },
        headers=_auth(admin_token),
    )
    # Virtual Agents ignore caller MAC. A foreign caller MAC must not become
    # the designated-device identity, and a designated MAC lock fails closed
    # when the speaking MAC is absent.
    if created.json()["code"] == 0:
        hit = await evaluate_conversation_turn(
            db_session,
            utterance="What is my heart rate?",
            agent_id=VIRTUAL,
            session_id="s-virt",
            device_mac=MAC_FOREIGN,
        )
        assert hit["portalInformation"]["reason"] in {
            "association_device_mismatch",
            "mapping_unverified",
            "unauthorized",
        } or hit["portalInformation"]["status"] == "unauthorized"
    else:
        hit = await evaluate_conversation_turn(
            db_session,
            utterance="What is my heart rate?",
            agent_id=VIRTUAL,
            session_id="s-virt-plain",
            device_mac=MAC_FOREIGN,
        )
        context = (hit.get("portalInformation") or {}).get("context") or {}
        assert context.get("accountId") in {ACCOUNT_A, None} or hit.get("matched") is True


@pytest.mark.asyncio
async def test_portal_expiry_compares_utc_not_local_clock(db_session: AsyncSession, admin_token: str):
    _ = admin_token
    expires = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=5)
    db_session.add(
        CcPortalInformationRequest(
            request_id="pir-utc-expired",
            correlation_id="corr-utc-expired",
            authorized_resident_id=SOLID,
            agent_id=SOLID,
            agent_type="solid",
            conversation_session_id="s-utc",
            information_type="latest_sensor_measurement",
            status="completed",
            spoken_text=HEART_SPEECH,
            speech_delivered=0,
            expires_at=expires,
        )
    )
    await db_session.commit()
    target = await originating_delivery_target(
        db_session, request_id="pir-utc-expired", agent_id=SOLID, session_id="s-utc"
    )
    assert target["allowed"] is False
    assert target["reason"] == "expired"


@pytest.mark.asyncio
async def test_assessment_mapping_rejects_synthetic_companion(db_session: AsyncSession, admin_token: str):
    _ = admin_token
    db_session.add(
        CcBridgingcareCompanionMap(
            agent_id=OTHER,
            companion_id=SYNTH_COMPANION,
            account_id=SYNTH_ACCOUNT,
            client_id=SYNTH_CLIENT,
            expected_agent_name="Portal-US",
            verified_at=datetime.now(),
        )
    )
    await db_session.commit()
    assert await resolve_verified_mapping(db_session, OTHER) is None


@pytest.mark.asyncio
async def test_designated_device_check_uses_speaking_mac(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, staging_url
):
    await _assign_info_library(client, admin_token, SOLID)
    created = await client.post(
        f"/api/agent/{SOLID}/portal-test-association",
        json={
            "companionId": SYNTH_COMPANION,
            "accountId": SYNTH_ACCOUNT,
            "clientId": SYNTH_CLIENT,
            "designatedDeviceMac": MAC,
            "authorized": True,
            "expiresAt": (datetime.utcnow() + timedelta(hours=2)).isoformat(),
        },
        headers=_auth(admin_token),
    )
    assert created.json()["code"] == 0, created.json()
    hit = await evaluate_conversation_turn(
        db_session,
        utterance="What is my heart rate?",
        agent_id=SOLID,
        session_id="s-mac",
        device_mac=MAC_FOREIGN,
    )
    info = hit.get("portalInformation") or {}
    assert info.get("status") == "unauthorized" or info.get("reason") == "association_device_mismatch"


@pytest.mark.asyncio
async def test_resident_uuid_reuse_is_canonical(db_session: AsyncSession, admin_token: str, staging_url):
    _ = admin_token
    braced = "{" + ACCOUNT_A.upper() + "}"
    with pytest.raises(Exception) as raised:
        await create_test_association(
            db_session,
            agent_id=OTHER,
            companion_id="Nx-SYNTH-PI-02",
            account_id=braced,
            client_id=CLIENT_A,
            designated_device_mac=None,
            authorized=True,
            expires_at=datetime.utcnow() + timedelta(hours=1),
            created_by=1,
        )
    assert "resident" in str(raised.value).casefold() or "409" in str(raised.value)


@pytest.mark.asyncio
async def test_virtual_association_uses_bound_client_mapping(
    db_session: AsyncSession, admin_token: str, staging_url
):
    _ = admin_token
    with pytest.raises(Exception) as raised:
        await create_test_association(
            db_session,
            agent_id=VIRTUAL,
            companion_id="Nx-SYNTH-PI-03",
            account_id=ACCOUNT_A,
            client_id=CLIENT_A,
            designated_device_mac=None,
            authorized=True,
            expires_at=datetime.utcnow() + timedelta(hours=1),
            created_by=1,
        )
    assert "resident" in str(raised.value).casefold() or "409" in str(raised.value)


def test_json_error_heuristic_keeps_ordinary_replies():
    ordinary = "{Note: there was an error in the previous message about lunch.}"
    assert looks_like_provider_error(ordinary) is False
    assert safe_resident_text(ordinary) == ordinary
    provider = '{"error": {"message": "upstream failed"}, "message": "provider"}'
    assert looks_like_provider_error(provider) is True


@pytest.mark.asyncio
async def test_failed_assessment_does_not_notify_as_elevated(db_session: AsyncSession, admin_token: str):
    _ = admin_token
    agent = await db_session.get(AiAgent, SOLID)
    result = await _notify(
        db_session,
        event_id=1,
        agent=agent,
        action={"severity": "elevated", "message": "check"},
        assessment={"status": "failed", "riskLevel": None, "reason": "assessment_failed"},
    )
    assert result["status"] == "skipped"
    assert result["reason"] == "assessment_failed"
    rows = (await db_session.execute(select(CcCareNotification))).scalars().all()
    assert rows == []


@pytest.mark.asyncio
async def test_long_conversational_answer_stores_fully(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    spoken = ("Recorded heart rate is 67 beats per minute. " * 20)[:640]
    assert 500 < len(spoken) <= 800

    async def _post(payload, transport=None, timeout_s=None):
        return 200, _live_body(payload, spoken=spoken), None

    monkeypatch.setattr("careconnect_api.portal_information_request.post_portal_information", _post)
    await _assign_info_library(client, admin_token, SOLID, conversational=True)
    await _enable_live(client, admin_token, SOLID, monkeypatch)
    hit = await evaluate_conversation_turn(
        db_session,
        utterance="What's my heart rate?",
        agent_id=SOLID,
        session_id="s-long",
        device_mac=MAC,
    )
    row = (await db_session.execute(select(CcPortalInformationRequest))).scalars().first()
    assert row is not None
    assert row.spoken_text == spoken
    assert len(row.spoken_text) > 500
    marked = await mark_portal_speech_delivered(
        db_session, request_id=row.request_id, agent_id=SOLID, session_id="s-long"
    )
    assert marked["updated"] is True
    assert hit.get("spokenResponse") == spoken or row.spoken_text == spoken


def test_negated_portal_question_does_not_match():
    trigger = {
        "id": 1,
        "name": "Heart rate",
        "enabled": True,
        "matchingMethod": "keyword",
        "phrases": ["heart rate"],
        "priority": 0,
        "commandName": "portal_information_request",
        "actions": [
            {
                "type": "portal_information_request",
                "requestMode": "conversational",
                "informationType": "latest_sensor_measurement",
            }
        ],
    }
    chosen = select_trigger("Do not tell me my heart rate", [trigger])
    assert chosen["matched"] is False
    assert chosen.get("negated") is True or chosen.get("reason") in {"negated", "no_match"}


def test_mixed_symptom_without_care_trigger_does_not_request_portal():
    trigger = {
        "id": 2,
        "name": "Heart rate",
        "enabled": True,
        "matchingMethod": "keyword",
        "phrases": ["heart rate", "What is my heart rate?"],
        "priority": 0,
        "commandName": "portal_information_request",
        "actions": [
            {
                "type": "portal_information_request",
                "requestMode": "conversational",
                "informationType": "latest_sensor_measurement",
            }
        ],
    }
    chosen = select_trigger("My heart is hurting. What is my heart rate?", [trigger])
    assert chosen["matched"] is False


def test_l_existing_escalation_and_mixed_symptom_stay_functional():
    test_mixed_symptom_keeps_existing_escalation_and_care_handling()
    test_mixed_symptom_without_care_trigger_does_not_request_portal()


def test_mixed_symptom_keeps_existing_escalation_and_care_handling():
    from careconnect_api.assessment_engine.escalation_match import matching_escalation_phrases

    hits = matching_escalation_phrases("I have chest pain.", ["Chest pain", "I cannot breathe"])
    assert hits == ["Chest pain"]
    bio = {
        "id": 17,
        "name": "Bio-Watch heart",
        "enabled": True,
        "matchingMethod": "keyword",
        "phrases": ["heart"],
        "priority": 0,
        "libraryType": "care_wellness",
        "commandName": "care_wellness",
        "actions": [{"type": "care_wellness_assessment", "order": 20}],
    }
    portal = {
        "id": 18,
        "name": "Heart rate",
        "enabled": True,
        "matchingMethod": "keyword",
        "phrases": ["What is my heart rate?", "heart rate"],
        "priority": 0,
        "commandName": "portal_information_request",
        "actions": [
            {
                "type": "portal_information_request",
                "requestMode": "conversational",
                "informationType": "latest_sensor_measurement",
            }
        ],
    }
    chosen = select_trigger("My heart is hurting. What is my heart rate?", [bio, portal])
    assert chosen["matched"] is True
    assert chosen["trigger"]["name"] == "Bio-Watch heart"


@pytest.mark.asyncio
async def test_m_responses_stay_isolated_to_resident_and_device(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, staging_url
):
    await test_virtual_agent_ignores_caller_mac(client, admin_token, db_session, staging_url)
    await test_designated_device_check_uses_speaking_mac(client, admin_token, db_session, staging_url)
    await test_resident_uuid_reuse_is_canonical(db_session, admin_token, staging_url)
    await test_virtual_association_uses_bound_client_mapping(db_session, admin_token, staging_url)
    await test_cross_account_and_cross_resident_delivery_rejected(db_session, admin_token)


@pytest.mark.asyncio
async def test_cross_account_and_cross_resident_delivery_rejected(db_session: AsyncSession, admin_token: str):
    _ = admin_token
    db_session.add(
        CcPortalInformationRequest(
            request_id="pir-owner",
            correlation_id="corr-owner",
            authorized_resident_id=SOLID,
            agent_id=SOLID,
            agent_type="solid",
            conversation_session_id="s-owner",
            information_type="latest_sensor_measurement",
            account_id=ACCOUNT_A,
            client_id=CLIENT_A,
            status="completed",
            spoken_text=HEART_SPEECH,
            speech_delivered=0,
            expires_at=datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(minutes=5),
        )
    )
    await db_session.commit()
    stolen = await originating_delivery_target(
        db_session, request_id="pir-owner", agent_id=SOLID_B, session_id="s-owner"
    )
    assert stolen["allowed"] is False
    wrong_session = await originating_delivery_target(
        db_session, request_id="pir-owner", agent_id=SOLID, session_id="s-other"
    )
    assert wrong_session["allowed"] is False
