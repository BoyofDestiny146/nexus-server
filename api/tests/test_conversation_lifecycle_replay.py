"""Duplicate Portal replay distinguishes stored answers from transmitted speech.

Synthetic residents and mocked Portal transport only. No live Portal POST,
paid AI, or TTS. speech_delivered is a transmission mark, not playback.
"""
from __future__ import annotations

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
    SysUser,
)
from careconnect_api.portal_information_mock import reset_mock
from tests.portal_auth_helpers import enable_authorized_mock_portal
from careconnect_api.portal_information_request import (
    mark_portal_speech_delivered,
    replay_or_suppress_duplicate,
)

SOLID = "795e977e58784702a3b7e309889fbc61"
OTHER = "1c46373751d84d29a1aab382fd65501f"
MAC = "80:45:6B:4D:5D:74"
ACCOUNT_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
CLIENT_A = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
HEART_SPEECH_PREFIX = "Your latest recorded heart rate"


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
    db_session.add(
        AiAgent(
            id=SOLID,
            agent_name="Henry Morgan",
            bot_name="Betty",
            chat_history_conf=0,
            organization_id="org-a",
        )
    )
    db_session.add(
        AiAgent(
            id=OTHER,
            agent_name="Portal-US",
            bot_name="Ashley",
            chat_history_conf=0,
            organization_id="org-a",
        )
    )
    db_session.add(AiDevice(id="dev-betty", mac_address=MAC, agent_id=SOLID))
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


async def _assign_info_library(client: AsyncClient, token: str) -> None:
    created = await client.post(
        "/api/trigger-libraries",
        json={"name": "Portal facts", "libraryType": "care_wellness"},
        headers=_auth(token),
    )
    library_id = created.json()["data"]["id"]
    added = await client.post(
        f"/api/trigger-libraries/{library_id}/triggers",
        json={
            "name": "Heart rate",
            "phrases": ["What is my heart rate?", "heart rate", "What's my heart rate?"],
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
        json={"agentId": SOLID},
        headers=_auth(token),
    )
    assert assigned.json()["code"] == 0, assigned.json()


@pytest.mark.asyncio
async def test_duplicate_replay_speaks_unheard_stored_answer(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    await enable_authorized_mock_portal(client, admin_token, monkeypatch, [SOLID])
    await _assign_info_library(client, admin_token)
    first = await evaluate_conversation_turn(
        db_session,
        utterance="What is my heart rate?",
        agent_id=SOLID,
        session_id="s-unheard",
        device_mac=MAC,
        message_id=201,
    )
    request_id = first["portalInformation"]["context"]["requestId"]
    row = (
        await db_session.execute(
            select(CcPortalInformationRequest).where(
                CcPortalInformationRequest.request_id == request_id
            )
        )
    ).scalar_one()
    assert row.speech_delivered == 0
    assert (row.spoken_text or "").strip()
    replay = await replay_or_suppress_duplicate(
        db_session,
        agent_id=SOLID,
        session_id="s-unheard",
        prior_spoken=None,
        request_id=request_id,
    )
    assert replay["speak"] is True
    assert replay["speechDelivered"] is False
    assert replay["reason"] == "replay_unheard"
    assert "heart rate" in (replay["message"] or "").casefold()
    _LAST_FIRE.clear()
    second = await evaluate_conversation_turn(
        db_session,
        utterance="What is my heart rate?",
        agent_id=SOLID,
        session_id="s-unheard",
        device_mac=MAC,
        message_id=201,
    )
    assert second.get("speak") is True
    assert second.get("spokenResponse")
    assert second.get("duplicateSpeech") is not True


@pytest.mark.asyncio
async def test_duplicate_replay_suppresses_transmitted_answer(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    await enable_authorized_mock_portal(client, admin_token, monkeypatch, [SOLID])
    await _assign_info_library(client, admin_token)
    first = await evaluate_conversation_turn(
        db_session,
        utterance="What is my heart rate?",
        agent_id=SOLID,
        session_id="s-heard",
        device_mac=MAC,
        message_id=202,
    )
    request_id = first["portalInformation"]["context"]["requestId"]
    marked = await mark_portal_speech_delivered(
        db_session, request_id=request_id, agent_id=SOLID, session_id="s-heard"
    )
    assert marked["updated"] is True
    replay = await replay_or_suppress_duplicate(
        db_session,
        agent_id=SOLID,
        session_id="s-heard",
        prior_spoken=None,
        request_id=request_id,
    )
    assert replay["speak"] is False
    assert replay["reason"] == "already_spoken"
    assert replay["speechDelivered"] is True


@pytest.mark.asyncio
async def test_cancelled_unheard_answer_is_not_suppressed_by_spoken_text(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    await enable_authorized_mock_portal(client, admin_token, monkeypatch, [SOLID])
    await _assign_info_library(client, admin_token)
    first = await evaluate_conversation_turn(
        db_session,
        utterance="What is my heart rate?",
        agent_id=SOLID,
        session_id="s-cancel",
        device_mac=MAC,
    )
    request_id = first["portalInformation"]["context"]["requestId"]
    row = (
        await db_session.execute(
            select(CcPortalInformationRequest).where(
                CcPortalInformationRequest.request_id == request_id
            )
        )
    ).scalar_one()
    row.speech_delivered = 0
    await db_session.commit()
    replay = await replay_or_suppress_duplicate(
        db_session,
        agent_id=SOLID,
        session_id="s-cancel",
        prior_spoken=None,
        request_id=request_id,
    )
    assert replay["speak"] is True
    assert replay["message"] == row.spoken_text


@pytest.mark.asyncio
async def test_replay_rejects_wrong_agent_and_session(
    db_session: AsyncSession, admin_token: str
):
    _ = admin_token
    db_session.add(
        CcPortalInformationRequest(
            request_id="pir-unheard",
            correlation_id="corr-unheard",
            authorized_resident_id=SOLID,
            agent_id=SOLID,
            agent_type="solid",
            conversation_session_id="s-owner",
            information_type="latest_sensor_measurement",
            account_id=ACCOUNT_A,
            client_id=CLIENT_A,
            companion_id=MAC,
            status="completed",
            spoken_text="Your latest recorded heart rate is 72 beats per minute.",
            speech_delivered=0,
            expires_at=datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(minutes=5),
            response_json='{"_nexusAdapter":"mock"}',
        )
    )
    await db_session.commit()
    stolen = await replay_or_suppress_duplicate(
        db_session,
        agent_id=OTHER,
        session_id="s-owner",
        prior_spoken=None,
        request_id="pir-unheard",
    )
    assert stolen["speak"] is False
    wrong_session = await replay_or_suppress_duplicate(
        db_session,
        agent_id=SOLID,
        session_id="s-other",
        prior_spoken=None,
        request_id="pir-unheard",
    )
    assert wrong_session["speak"] is False
    assert wrong_session.get("reason") == "session_mismatch"


@pytest.mark.asyncio
async def test_live_unheard_replay_stops_after_execution_disable(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    monkeypatch.setenv("BRIDGINGCARE_PORTAL_INFORMATION_EXECUTE_ENABLED", "true")
    enabled = await client.put(
        "/api/settings/bridgingcare-portal-execution",
        json={"enabled": True},
        headers=_auth(admin_token),
    )
    assert enabled.json()["code"] == 0
    auth = await client.put(
        f"/api/agent/{SOLID}/portal-authorization",
        json={"enabled": True},
        headers=_auth(admin_token),
    )
    assert auth.json()["code"] == 0

    async def _post(payload, transport=None, timeout_s=None):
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
        return 200, body, None

    monkeypatch.setattr(
        "careconnect_api.portal_information_request.post_portal_information", _post
    )
    await _assign_info_library(client, admin_token)
    first = await evaluate_conversation_turn(
        db_session,
        utterance="What is my heart rate?",
        agent_id=SOLID,
        session_id="s-live",
        device_mac=MAC,
    )
    request_id = first["portalInformation"]["context"]["requestId"]
    disabled = await client.put(
        "/api/settings/bridgingcare-portal-execution",
        json={"enabled": False},
        headers=_auth(admin_token),
    )
    assert disabled.json()["code"] == 0
    replay = await replay_or_suppress_duplicate(
        db_session,
        agent_id=SOLID,
        session_id="s-live",
        prior_spoken=None,
        request_id=request_id,
        device_mac=MAC,
    )
    assert replay["speak"] is False
    assert replay.get("reason") == "authorization_changed"


@pytest.mark.asyncio
async def test_missing_adapter_marker_does_not_skip_live_replay_checks(
    db_session: AsyncSession, admin_token: str, monkeypatch
):
    _ = admin_token
    monkeypatch.setenv("BRIDGINGCARE_PORTAL_INFORMATION_EXECUTE_ENABLED", "true")
    db_session.add(
        CcPortalInformationRequest(
            request_id="pir-unmarked",
            correlation_id="corr-unmarked",
            authorized_resident_id=SOLID,
            agent_id=SOLID,
            agent_type="solid",
            conversation_session_id="s-unmarked",
            information_type="latest_sensor_measurement",
            account_id=ACCOUNT_A,
            client_id=CLIENT_A,
            companion_id=MAC,
            status="completed",
            spoken_text="Your latest recorded heart rate is 72 beats per minute.",
            speech_delivered=0,
            expires_at=datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(minutes=5),
            response_json='{"status":"ok"}',
        )
    )
    await db_session.commit()
    replay = await replay_or_suppress_duplicate(
        db_session,
        agent_id=SOLID,
        session_id="s-unmarked",
        prior_spoken=None,
        request_id="pir-unmarked",
        device_mac=MAC,
    )
    assert replay["speak"] is False
    assert replay.get("reason") == "authorization_changed"


@pytest.mark.asyncio
async def test_designated_device_replay_uses_speaking_mac(
    client: AsyncClient, db_session: AsyncSession, admin_token: str, monkeypatch
):
    await enable_authorized_mock_portal(client, admin_token, monkeypatch, [SOLID])

    class _Mapped:
        account_id = ACCOUNT_A
        client_id = CLIENT_A
        companion_id = MAC

    async def _resolve(db, agent_id, device_mac=None):
        if device_mac != MAC:
            return None, "association_device_mismatch"
        return _Mapped(), None

    monkeypatch.setattr(
        "careconnect_api.portal_information_request.fresh_resolve_portal_mapping",
        _resolve,
    )
    db_session.add(
        CcPortalInformationRequest(
            request_id="pir-designated",
            correlation_id="corr-designated",
            authorized_resident_id=SOLID,
            agent_id=SOLID,
            agent_type="solid",
            conversation_session_id="s-designated",
            information_type="latest_sensor_measurement",
            account_id=ACCOUNT_A,
            client_id=CLIENT_A,
            companion_id=MAC,
            status="completed",
            spoken_text="Your latest recorded heart rate is 72 beats per minute.",
            speech_delivered=0,
            expires_at=datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(minutes=5),
            response_json='{"_nexusAdapter":"mock"}',
        )
    )
    await db_session.commit()
    missing_mac = await replay_or_suppress_duplicate(
        db_session,
        agent_id=SOLID,
        session_id="s-designated",
        prior_spoken=None,
        request_id="pir-designated",
    )
    assert missing_mac["speak"] is False
    replay = await replay_or_suppress_duplicate(
        db_session,
        agent_id=SOLID,
        session_id="s-designated",
        prior_spoken=None,
        request_id="pir-designated",
        device_mac=MAC,
    )
    assert replay["speak"] is True
    assert replay["reason"] == "replay_unheard"


@pytest.mark.asyncio
async def test_disconnected_duplicate_does_not_request_speech(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    await enable_authorized_mock_portal(client, admin_token, monkeypatch, [SOLID])
    await _assign_info_library(client, admin_token)
    first = await evaluate_conversation_turn(
        db_session,
        utterance="What is my heart rate?",
        agent_id=SOLID,
        session_id="s-disc",
        device_mac=MAC,
        message_id=301,
    )
    assert first.get("speak") is True
    _LAST_FIRE.clear()
    duplicate = await evaluate_conversation_turn(
        db_session,
        utterance="What is my heart rate?",
        agent_id=SOLID,
        session_id="s-disc",
        device_mac=MAC,
        message_id=301,
        session_connected=False,
    )
    assert duplicate.get("speak") is False
    assert duplicate.get("reason") == "disconnected"
    assert not duplicate.get("spokenResponse")
