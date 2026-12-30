"""Portal execution authorization. Mocked providers and transport only.

No live Portal POST, paid AI, or TTS. Isolated mock adapter tests call the
mock module directly. Live conversation tests never treat execution OFF as
permission to speak synthetic resident facts.
"""
from __future__ import annotations

from datetime import datetime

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
from careconnect_api.portal_information_mock import (
    ACCOUNT_A,
    ACCOUNT_B,
    CLIENT_A,
    CLIENT_B,
    mock_portal_information,
    reset_mock,
)
from careconnect_api.portal_information_request import replay_or_suppress_duplicate
from tests.portal_auth_helpers import (
    UNAUTHORIZED_SPEECH,
    UNAVAILABLE_SPEECH,
    enable_authorized_mock_portal,
)

SOLID = "795e977e58784702a3b7e309889fbc61"
VIRTUAL = "62d1a3a6575f4bb8a0f3814f3e29a1ea"
SOLID_B = "ab08904bba964185b3c31c93dab0dc34"
MAC = "80:45:6B:4D:5D:74"
MAC_B = "44:1B:F6:81:A6:84"
UNKNOWN_ACCOUNT = "11111111-1111-4111-8111-111111111111"
UNKNOWN_CLIENT = "22222222-2222-4222-8222-222222222222"
CAREGIVER_QUESTION = "Who are my assigned caregivers?"
HEART_QUESTION = "What is my heart rate?"
STRUCTURED_HEART_A = (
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
    db_session.add(AiAgent(id=SOLID, agent_name="Resident A", bot_name="Agent A", chat_history_conf=0, organization_id="org-a"))
    db_session.add(AiAgent(id=VIRTUAL, agent_name="Virtual A", bot_name="Virtual A", chat_history_conf=0, organization_id="org-a"))
    db_session.add(AiAgent(id=SOLID_B, agent_name="Resident B", bot_name="Agent B", chat_history_conf=0, organization_id="org-b"))
    db_session.add(AiDevice(id="dev-a", mac_address=MAC, agent_id=SOLID))
    db_session.add(AiDevice(id="dev-b", mac_address=MAC_B, agent_id=SOLID_B))
    db_session.add(CcVirtualAgentBinding(client_id=SOLID, virtual_agent_id=VIRTUAL, created_by=1))
    db_session.add(
        CcBridgingcareCompanionMap(
            agent_id=SOLID,
            companion_id=MAC,
            account_id=ACCOUNT_A,
            client_id=CLIENT_A,
            expected_agent_name="Resident A",
            verified_at=datetime.now(),
        )
    )
    db_session.add(
        CcBridgingcareCompanionMap(
            agent_id=SOLID_B,
            companion_id=MAC_B,
            account_id=ACCOUNT_B,
            client_id=CLIENT_B,
            expected_agent_name="Resident B",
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
    information_type: str,
    request_mode: str | None = None,
    metric: str | None = None,
) -> None:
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


async def _authorize(client: AsyncClient, token: str, agent_id: str, enabled: bool = True) -> None:
    updated = await client.put(
        f"/api/agent/{agent_id}/portal-authorization",
        json={"enabled": enabled},
        headers=_auth(token),
    )
    assert updated.json()["code"] == 0, updated.json()


def _assert_no_resident_facts(hit: dict) -> None:
    spoken = hit.get("spokenResponse") or ""
    assert "Alex Rivera" not in spoken
    assert "Jordan Lee" not in spoken
    assert "72" not in spoken
    assert "68" not in spoken
    info = hit.get("portalInformation") or {}
    assert info.get("posted") is False
    facts = info.get("facts") or {}
    assert not facts.get("caregivers")
    assert facts.get("value") is None


@pytest.mark.asyncio
async def test_isolated_mock_caregiver_speech_uses_catalog_names():
    status_a, body_a, error_a = await mock_portal_information(
        {
            "requestId": "pir-iso-a",
            "correlationId": "corr-iso-a",
            "accountId": ACCOUNT_A,
            "clientId": CLIENT_A,
            "informationType": "caregiver_assignment",
            "requestMode": "conversational",
            "question": CAREGIVER_QUESTION,
        }
    )
    status_b, body_b, error_b = await mock_portal_information(
        {
            "requestId": "pir-iso-b",
            "correlationId": "corr-iso-b",
            "accountId": ACCOUNT_B,
            "clientId": CLIENT_B,
            "informationType": "caregiver_assignment",
            "requestMode": "conversational",
            "question": CAREGIVER_QUESTION,
        }
    )
    status_u, body_u, error_u = await mock_portal_information(
        {
            "requestId": "pir-iso-u",
            "correlationId": "corr-iso-u",
            "accountId": UNKNOWN_ACCOUNT,
            "clientId": UNKNOWN_CLIENT,
            "informationType": "caregiver_assignment",
            "requestMode": "conversational",
            "question": CAREGIVER_QUESTION,
        }
    )
    assert error_a is None and status_a == 200
    assert body_a["spoken"] == "Assigned caregivers: Alex Rivera."
    assert body_a["facts"]["caregivers"][0]["displayName"] == "Alex Rivera"
    assert error_b is None and status_b == 200
    assert body_b["spoken"] == "Assigned caregivers: Jordan Lee."
    assert "Alex Rivera" not in body_b["spoken"]
    assert body_b["facts"]["caregivers"][0]["displayName"] == "Jordan Lee"
    assert error_u is None and status_u == 200
    assert body_u["status"] == "unavailable"
    assert "Alex Rivera" not in str(body_u.get("spoken") or "")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "agent_id,device_mac,request_mode,phrase,information_type,metric",
    [
        (SOLID, MAC, None, HEART_QUESTION, "latest_sensor_measurement", "heartRate"),
        (SOLID, MAC, "conversational", CAREGIVER_QUESTION, "caregiver_assignment", None),
        (VIRTUAL, None, None, HEART_QUESTION, "latest_sensor_measurement", "heartRate"),
        (VIRTUAL, None, "conversational", CAREGIVER_QUESTION, "caregiver_assignment", None),
    ],
)
async def test_global_execution_off_speaks_unavailable_without_mock_facts(
    client: AsyncClient,
    admin_token: str,
    db_session: AsyncSession,
    monkeypatch,
    agent_id: str,
    device_mac: str | None,
    request_mode: str | None,
    phrase: str,
    information_type: str,
    metric: str | None,
):
    posted = {"count": 0}

    async def _no_post(payload, transport=None, timeout_s=None):
        posted["count"] += 1
        raise AssertionError("live Portal POST is forbidden while execution is OFF")

    monkeypatch.setattr("careconnect_api.portal_information_request.post_portal_information", _no_post)
    await _authorize(client, admin_token, agent_id, True)
    await _assign_library(
        client,
        admin_token,
        agent_id,
        name=f"off-{agent_id}-{request_mode or 'structured'}",
        phrase=phrase,
        information_type=information_type,
        request_mode=request_mode,
        metric=metric,
    )
    kwargs = {
        "utterance": phrase,
        "agent_id": agent_id,
        "session_id": f"s-off-{agent_id}-{request_mode or 'structured'}",
    }
    if device_mac:
        kwargs["device_mac"] = device_mac
    hit = await evaluate_conversation_turn(db_session, **kwargs)
    assert hit["spokenResponse"] == UNAVAILABLE_SPEECH
    assert hit["portalInformation"]["reason"] == "execution_disabled"
    assert hit["portalInformation"]["adapter"] == "none"
    _assert_no_resident_facts(hit)
    assert posted["count"] == 0
    row = (await db_session.execute(select(CcPortalInformationRequest))).scalars().first()
    assert row is not None
    assert row.status == "unavailable"
    stored = row.response_json or ""
    assert "Alex Rivera" not in stored
    assert "Jordan Lee" not in stored
    assert '"value":72' not in stored.replace(" ", "")


@pytest.mark.asyncio
async def test_individual_authorization_off_blocks_facts_when_global_off_or_on(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    posted = {"count": 0}

    async def _no_post(payload, transport=None, timeout_s=None):
        posted["count"] += 1
        raise AssertionError("unauthorized Agent must not POST")

    monkeypatch.setattr("careconnect_api.portal_information_request.post_portal_information", _no_post)
    await _assign_library(
        client,
        admin_token,
        SOLID,
        name="Caregivers structured",
        phrase=CAREGIVER_QUESTION,
        information_type="caregiver_assignment",
    )
    off = await evaluate_conversation_turn(
        db_session,
        utterance=CAREGIVER_QUESTION,
        agent_id=SOLID,
        session_id="s-ind-off-global-off",
        device_mac=MAC,
    )
    assert off["spokenResponse"] == UNAVAILABLE_SPEECH
    _assert_no_resident_facts(off)

    monkeypatch.setenv("BRIDGINGCARE_PORTAL_INFORMATION_EXECUTE_ENABLED", "true")
    enabled = await client.put(
        "/api/settings/bridgingcare-portal-execution",
        json={"enabled": True},
        headers=_auth(admin_token),
    )
    assert enabled.json()["code"] == 0
    _LAST_FIRE.clear()
    global_on = await evaluate_conversation_turn(
        db_session,
        utterance=CAREGIVER_QUESTION,
        agent_id=SOLID,
        session_id="s-ind-off-global-on",
        device_mac=MAC,
    )
    assert global_on["portalInformation"]["reason"] == "individual_disabled"
    assert global_on["spokenResponse"] == UNAUTHORIZED_SPEECH
    _assert_no_resident_facts(global_on)
    assert posted["count"] == 0


@pytest.mark.asyncio
async def test_both_authorizations_on_speak_mapped_resident_facts(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    await enable_authorized_mock_portal(client, admin_token, monkeypatch, [SOLID, VIRTUAL, SOLID_B])
    await _assign_library(
        client,
        admin_token,
        SOLID,
        name="Heart structured A",
        phrase=HEART_QUESTION,
        information_type="latest_sensor_measurement",
        metric="heartRate",
    )
    structured = await evaluate_conversation_turn(
        db_session,
        utterance=HEART_QUESTION,
        agent_id=SOLID,
        session_id="s-both-structured",
        device_mac=MAC,
    )
    assert structured["spokenResponse"] == STRUCTURED_HEART_A
    assert structured["portalInformation"]["posted"] is True
    assert structured["portalInformation"]["adapter"] == "http"

    await _assign_library(
        client,
        admin_token,
        SOLID_B,
        name="Caregivers conversational B",
        phrase=CAREGIVER_QUESTION,
        information_type="caregiver_assignment",
        request_mode="conversational",
    )
    caregiver_b = await evaluate_conversation_turn(
        db_session,
        utterance=CAREGIVER_QUESTION,
        agent_id=SOLID_B,
        session_id="s-both-caregiver-b",
        device_mac=MAC_B,
    )
    assert caregiver_b["spokenResponse"] == "Assigned caregivers: Jordan Lee."
    assert "Alex Rivera" not in (caregiver_b["spokenResponse"] or "")

    await _assign_library(
        client,
        admin_token,
        VIRTUAL,
        name="Caregivers conversational virtual",
        phrase=CAREGIVER_QUESTION,
        information_type="caregiver_assignment",
        request_mode="conversational",
    )
    virtual = await evaluate_conversation_turn(
        db_session,
        utterance=CAREGIVER_QUESTION,
        agent_id=VIRTUAL,
        session_id="s-both-virtual",
    )
    assert virtual["agentType"] == "virtual"
    assert virtual["spokenResponse"] == "Assigned caregivers: Alex Rivera."


@pytest.mark.asyncio
async def test_cached_completed_answer_does_not_bypass_execution_off(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    await enable_authorized_mock_portal(client, admin_token, monkeypatch, [SOLID])
    await _assign_library(
        client,
        admin_token,
        SOLID,
        name="Heart cache",
        phrase=HEART_QUESTION,
        information_type="latest_sensor_measurement",
        metric="heartRate",
    )
    first = await evaluate_conversation_turn(
        db_session,
        utterance=HEART_QUESTION,
        agent_id=SOLID,
        session_id="s-cache",
        device_mac=MAC,
        message_id=501,
    )
    request_id = first["portalInformation"]["context"]["requestId"]
    assert first["spokenResponse"] == STRUCTURED_HEART_A
    disabled = await client.put(
        "/api/settings/bridgingcare-portal-execution",
        json={"enabled": False},
        headers=_auth(admin_token),
    )
    assert disabled.json()["code"] == 0
    replay = await replay_or_suppress_duplicate(
        db_session,
        agent_id=SOLID,
        session_id="s-cache",
        prior_spoken=None,
        request_id=request_id,
        device_mac=MAC,
    )
    assert replay["speak"] is False
    assert "72" not in (replay.get("message") or "")
    _LAST_FIRE.clear()
    later = await evaluate_conversation_turn(
        db_session,
        utterance=HEART_QUESTION,
        agent_id=SOLID,
        session_id="s-cache-later",
        device_mac=MAC,
    )
    assert later["spokenResponse"] == UNAVAILABLE_SPEECH
    _assert_no_resident_facts(later)


@pytest.mark.asyncio
async def test_authorization_revoked_during_request_does_not_speak_facts(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    await enable_authorized_mock_portal(client, admin_token, monkeypatch, [SOLID])
    original = __import__(
        "careconnect_api.portal_information_request", fromlist=["fresh_portal_execute_authorized"]
    ).fresh_portal_execute_authorized
    calls = {"n": 0}

    async def _fresh(db, agent_id):
        calls["n"] += 1
        if calls["n"] == 1:
            await _authorize(client, admin_token, SOLID, False)
        return await original(db, agent_id)

    monkeypatch.setattr(
        "careconnect_api.portal_information_request.fresh_portal_execute_authorized",
        _fresh,
    )
    await _assign_library(
        client,
        admin_token,
        SOLID,
        name="Heart revoke",
        phrase=HEART_QUESTION,
        information_type="latest_sensor_measurement",
        metric="heartRate",
    )
    hit = await evaluate_conversation_turn(
        db_session,
        utterance=HEART_QUESTION,
        agent_id=SOLID,
        session_id="s-revoke",
        device_mac=MAC,
    )
    spoken = hit.get("spokenResponse") or ""
    assert "72" not in spoken
    assert STRUCTURED_HEART_A not in spoken
    assert hit["portalInformation"]["posted"] is False
    assert hit.get("speak") is not True or spoken in {"", UNAUTHORIZED_SPEECH, UNAVAILABLE_SPEECH}
