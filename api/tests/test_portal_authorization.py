"""Per-Agent Portal authorization and temporary synthetic association."""
from __future__ import annotations

from datetime import datetime, timedelta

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
from careconnect_api.portal_information_http import PORTAL_INFORMATION_STAGING_URL
from careconnect_api.portal_information_mock import reset_mock

SOLID = "795e977e58784702a3b7e309889fbc61"
VIRTUAL = "62d1a3a6575f4bb8a0f3814f3e29a1ea"
OTHER = "1c46373751d84d29a1aab382fd65501f"
SOLID_B = "ab08904bba964185b3c31c93dab0dc34"
MAC = "80:45:6B:4D:5D:74"
MAC_B = "44:1B:F6:81:A6:84"
ACCOUNT_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
CLIENT_A = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
ACCOUNT_B = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
CLIENT_B = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
SYNTH_COMPANION = "Nx-SYNTH-PI-01"
SYNTH_ACCOUNT = "0a0a0a0a-0a0a-40a0-80a0-0a0a0a0a0a01"
SYNTH_CLIENT = "0b0b0b0b-0b0b-40b0-80b0-0b0b0b0b0b01"
HEART_SPEECH = "This measurement is outdated. Your latest recorded heart rate is 72 beats per minute, recorded December 28 at 3:30 PM UTC."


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
            agent_id=OTHER,
            companion_id=SYNTH_COMPANION,
            account_id=SYNTH_ACCOUNT,
            client_id=SYNTH_CLIENT,
            expected_agent_name="Portal-US",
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


async def _assign_info_library(client: AsyncClient, token: str, agent_id: str) -> int:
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
            "phrases": ["What is my heart rate?", "heart rate"],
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


async def _enable_admin_global(client: AsyncClient, token: str) -> None:
    updated = await client.put(
        "/api/settings/bridgingcare-portal-execution",
        json={"enabled": True},
        headers=_auth(token),
    )
    assert updated.json()["code"] == 0, updated.json()


async def _authorize(client: AsyncClient, token: str, agent_id: str, enabled: bool = True) -> None:
    updated = await client.put(
        f"/api/agent/{agent_id}/portal-authorization",
        json={"enabled": enabled},
        headers=_auth(token),
    )
    assert updated.json()["code"] == 0, updated.json()


async def _associate_betty(client: AsyncClient, token: str, agent_id: str = SOLID) -> dict:
    created = await client.post(
        f"/api/agent/{agent_id}/portal-test-association",
        json={
            "companionId": SYNTH_COMPANION,
            "designatedDeviceMac": MAC if agent_id == SOLID else None,
            "authorized": True,
            "expiresAt": (datetime.utcnow() + timedelta(hours=2)).isoformat(),
        },
        headers=_auth(token),
    )
    assert created.json()["code"] == 0, created.json()
    return created.json()["data"]


def _live_body(payload: dict) -> dict:
    return {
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
            "registeredDeviceId": "SYNTH-PI-JSTYLE-1",
            "source": "recorded",
        },
    }


@pytest.mark.asyncio
async def test_library_bind_does_not_grant_authorization(
    client: AsyncClient, admin_token: str
):
    await _assign_info_library(client, admin_token, SOLID)
    status = await client.get(f"/api/agent/{SOLID}/portal-authorization", headers=_auth(admin_token))
    assert status.json()["data"]["enabled"] is False


@pytest.mark.asyncio
async def test_global_off_blocks_live_post(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    posted = {"count": 0}

    async def _no_post(payload, transport=None, timeout_s=None):
        posted["count"] += 1
        return 200, _live_body(payload), None

    monkeypatch.setattr("careconnect_api.portal_information_request.post_portal_information", _no_post)
    await _assign_info_library(client, admin_token, SOLID)
    await _authorize(client, admin_token, SOLID, True)
    hit = await evaluate_conversation_turn(
        db_session, utterance="What is my heart rate?", agent_id=SOLID, session_id="s-global-off", device_mac=MAC
    )
    assert hit["portalInformation"]["adapter"] == "none"
    assert hit["portalInformation"]["posted"] is False
    assert posted["count"] == 0
    assert hit["portalInformation"]["reason"] == "execution_disabled"
    assert hit["spokenResponse"] == "The portal information is unavailable right now."
    assert HEART_SPEECH not in (hit["spokenResponse"] or "")


@pytest.mark.asyncio
async def test_individual_off_blocks_when_global_on(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    posted = {"count": 0}

    async def _no_post(payload, transport=None, timeout_s=None):
        posted["count"] += 1
        return 200, _live_body(payload), None

    monkeypatch.setenv("BRIDGINGCARE_PORTAL_INFORMATION_EXECUTE_ENABLED", "true")
    monkeypatch.setattr("careconnect_api.portal_information_request.post_portal_information", _no_post)
    await _enable_admin_global(client, admin_token)
    await _assign_info_library(client, admin_token, SOLID)
    hit = await evaluate_conversation_turn(
        db_session, utterance="What is my heart rate?", agent_id=SOLID, session_id="s-ind-off", device_mac=MAC
    )
    assert hit["portalInformation"]["reason"] == "individual_disabled"
    assert hit["portalInformation"]["posted"] is False
    assert posted["count"] == 0


@pytest.mark.asyncio
async def test_authorized_agent_can_execute_live(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    posted = {"payload": None}

    async def _post(payload, transport=None, timeout_s=None):
        posted["payload"] = payload
        return 200, _live_body(payload), None

    monkeypatch.setenv("BRIDGINGCARE_PORTAL_INFORMATION_EXECUTE_ENABLED", "true")
    monkeypatch.setattr("careconnect_api.portal_information_request.post_portal_information", _post)
    await _enable_admin_global(client, admin_token)
    await _assign_info_library(client, admin_token, SOLID)
    await _authorize(client, admin_token, SOLID, True)
    hit = await evaluate_conversation_turn(
        db_session, utterance="What is my heart rate?", agent_id=SOLID, session_id="s-live", device_mac=MAC
    )
    assert hit["portalInformation"]["adapter"] == "http"
    assert hit["portalInformation"]["posted"] is True
    assert posted["payload"]["accountId"] == ACCOUNT_A
    assert "67" in (hit["spokenResponse"] or "")


@pytest.mark.asyncio
async def test_unauthorized_agent_cannot_execute_live(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    posted = {"count": 0}

    async def _no_post(payload, transport=None, timeout_s=None):
        posted["count"] += 1
        return 200, _live_body(payload), None

    monkeypatch.setenv("BRIDGINGCARE_PORTAL_INFORMATION_EXECUTE_ENABLED", "true")
    monkeypatch.setattr("careconnect_api.portal_information_request.post_portal_information", _no_post)
    await _enable_admin_global(client, admin_token)
    await _assign_info_library(client, admin_token, SOLID)
    await _assign_info_library(client, admin_token, SOLID_B)
    await _authorize(client, admin_token, SOLID, True)
    other = await evaluate_conversation_turn(
        db_session, utterance="What is my heart rate?", agent_id=SOLID_B, session_id="s-unauth", device_mac=MAC_B
    )
    assert other["portalInformation"]["reason"] == "individual_disabled"
    assert posted["count"] == 0


@pytest.mark.asyncio
async def test_synthetic_association_isolated_and_map_unchanged(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, staging_url
):
    await _assign_info_library(client, admin_token, SOLID)
    before = (
        await db_session.execute(
            select(CcBridgingcareCompanionMap).where(CcBridgingcareCompanionMap.agent_id == SOLID)
        )
    ).scalar_one()
    original = (before.companion_id, before.account_id, before.client_id)
    created = await _associate_betty(client, admin_token)
    assert created["companionId"] == SYNTH_COMPANION
    hit = await evaluate_conversation_turn(
        db_session, utterance="What is my heart rate?", agent_id=SOLID, session_id="s-synth", device_mac=MAC
    )
    row = (await db_session.execute(select(CcPortalInformationRequest))).scalars().first()
    assert row is not None
    assert row.companion_id == SYNTH_COMPANION
    assert row.account_id == SYNTH_ACCOUNT
    assert row.client_id == SYNTH_CLIENT
    assert row.client_id != CLIENT_A
    after = (
        await db_session.execute(
            select(CcBridgingcareCompanionMap).where(CcBridgingcareCompanionMap.agent_id == SOLID)
        )
    ).scalar_one()
    assert (after.companion_id, after.account_id, after.client_id) == original
    other_map = (
        await db_session.execute(
            select(CcBridgingcareCompanionMap).where(CcBridgingcareCompanionMap.agent_id == OTHER)
        )
    ).scalar_one()
    assert other_map.companion_id == SYNTH_COMPANION
    removed = await client.delete(
        f"/api/agent/{SOLID}/portal-test-association", headers=_auth(admin_token)
    )
    assert removed.json()["code"] == 0
    restored = (
        await db_session.execute(
            select(CcBridgingcareCompanionMap).where(CcBridgingcareCompanionMap.agent_id == SOLID)
        )
    ).scalar_one()
    assert (restored.companion_id, restored.account_id, restored.client_id) == original
    _ = hit


@pytest.mark.asyncio
async def test_expired_association_rejected_without_fallback(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, staging_url
):
    from careconnect_api.models import CcPortalTestAssociation

    await _assign_info_library(client, admin_token, SOLID)
    await _associate_betty(client, admin_token)
    row = (
        await db_session.execute(
            select(CcPortalTestAssociation).where(CcPortalTestAssociation.agent_id == SOLID)
        )
    ).scalar_one()
    row.expires_at = datetime.utcnow() - timedelta(minutes=1)
    await db_session.commit()
    hit = await evaluate_conversation_turn(
        db_session, utterance="What is my heart rate?", agent_id=SOLID, session_id="s-expired", device_mac=MAC
    )
    assert hit["portalInformation"]["reason"] == "association_expired"
    stored = (await db_session.execute(select(CcPortalInformationRequest))).scalars().first()
    assert stored is not None
    assert stored.client_id != CLIENT_A
    assert stored.account_id != ACCOUNT_A


@pytest.mark.asyncio
async def test_virtual_and_solid_authorization_compatibility(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    posted = {"agents": []}

    async def _post(payload, transport=None, timeout_s=None):
        posted["agents"].append(payload["companionId"])
        return 200, _live_body(payload), None

    monkeypatch.setenv("BRIDGINGCARE_PORTAL_INFORMATION_EXECUTE_ENABLED", "true")
    monkeypatch.setattr("careconnect_api.portal_information_request.post_portal_information", _post)
    await _enable_admin_global(client, admin_token)
    await _assign_info_library(client, admin_token, SOLID)
    await _assign_info_library(client, admin_token, VIRTUAL)
    await _authorize(client, admin_token, SOLID, True)
    await _authorize(client, admin_token, VIRTUAL, True)
    solid = await evaluate_conversation_turn(
        db_session, utterance="What is my heart rate?", agent_id=SOLID, session_id="s-solid-live", device_mac=MAC
    )
    virtual = await evaluate_conversation_turn(
        db_session,
        utterance="What is my heart rate?",
        agent_id=VIRTUAL,
        session_id="s-virtual-live",
        source="virtual_conversation",
    )
    assert solid["portalInformation"]["posted"] is True
    assert virtual["portalInformation"]["posted"] is True
    assert virtual["agentType"] == "virtual"
    assert posted["agents"] == [MAC, MAC]


@pytest.mark.asyncio
async def test_normal_betty_conversation_intact(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    created = await client.post(
        "/api/trigger-libraries",
        json={"name": "Digital Signage", "libraryType": "device_interaction"},
        headers=_auth(admin_token),
    )
    library_id = created.json()["data"]["id"]
    added = await client.post(
        f"/api/trigger-libraries/{library_id}/triggers",
        json={
            "name": "Calendar Display",
            "phrases": ["calendar", "show my calendar"],
            "matchingMethod": "keyword",
            "zoneName": "Calendar",
            "commandName": "nexus_show_zone",
        },
        headers=_auth(admin_token),
    )
    assert added.json()["code"] == 0, added.json()
    assigned = await client.post(
        f"/api/trigger-libraries/{library_id}/assign",
        json={"agentId": SOLID},
        headers=_auth(admin_token),
    )
    assert assigned.json()["code"] == 0
    hit = await evaluate_conversation_turn(
        db_session,
        utterance="show my calendar",
        agent_id=SOLID,
        session_id="s-betty-normal",
        device_mac=MAC,
        source="voice",
    )
    assert hit["handled"] is True
    rows = (await db_session.execute(select(CcPortalInformationRequest))).scalars().all()
    assert rows == []


@pytest.mark.asyncio
async def test_portal_configuration_persists_and_uses_verified_map(
    client: AsyncClient, admin_token: str
):
    library_id = await _assign_info_library(client, admin_token, SOLID)
    before = await client.get(f"/api/agent/{SOLID}/portal-configuration", headers=_auth(admin_token))
    assert before.json()["code"] == 0, before.json()
    payload = before.json()["data"]
    assert payload["authorization"]["enabled"] is False
    assert payload["verifiedAssociation"]["companionId"] == MAC
    assert payload["verifiedAssociation"]["accountId"] == ACCOUNT_A
    assert payload["verifiedAssociation"]["clientId"] == CLIENT_A
    assert payload["verifiedAssociation"]["source"] == "resident_map"
    assert payload["temporaryAssociation"] is None
    assert payload["normalOperationSource"] == "resident_map"
    assert payload["integration"]["globalExecuteEnabled"] is False
    assert payload["integration"]["livePostReady"] is False
    assert isinstance(payload["integration"]["secretConfigured"], bool)
    assert "portalInformationSecret" not in payload
    assert "secret" not in payload["integration"]
    assert payload["assignedPortalLibraries"][0]["libraryId"] == library_id

    await _authorize(client, admin_token, SOLID, True)
    authorized = await client.get(f"/api/agent/{SOLID}/portal-configuration", headers=_auth(admin_token))
    assert authorized.json()["data"]["authorization"]["enabled"] is True
    reread = await client.get(f"/api/agent/{SOLID}/portal-configuration", headers=_auth(admin_token))
    assert reread.json()["data"]["authorization"]["enabled"] is True

    await _authorize(client, admin_token, SOLID, False)
    revoked = await client.get(f"/api/agent/{SOLID}/portal-configuration", headers=_auth(admin_token))
    assert revoked.json()["data"]["authorization"]["enabled"] is False


@pytest.mark.asyncio
async def test_portal_configuration_isolates_residents_and_virtual_binding(
    client: AsyncClient, admin_token: str
):
    henry = await client.get(f"/api/agent/{SOLID}/portal-configuration", headers=_auth(admin_token))
    other = await client.get(f"/api/agent/{SOLID_B}/portal-configuration", headers=_auth(admin_token))
    virtual = await client.get(f"/api/agent/{VIRTUAL}/portal-configuration", headers=_auth(admin_token))
    portal_us = await client.get(f"/api/agent/{OTHER}/portal-configuration", headers=_auth(admin_token))
    assert henry.json()["data"]["verifiedAssociation"]["accountId"] == ACCOUNT_A
    assert other.json()["data"]["verifiedAssociation"]["accountId"] == ACCOUNT_B
    assert other.json()["data"]["verifiedAssociation"]["companionId"] == MAC_B
    assert virtual.json()["data"]["verifiedAssociation"]["companionId"] == MAC
    assert virtual.json()["data"]["verifiedAssociation"]["accountId"] == ACCOUNT_A
    assert portal_us.json()["data"]["verifiedAssociation"]["companionId"] == SYNTH_COMPANION
    assert henry.json()["data"]["verifiedAssociation"]["companionId"] != SYNTH_COMPANION


@pytest.mark.asyncio
async def test_non_root_cannot_read_or_change_portal_configuration(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    from careconnect_api.auth import ROLE_ADMIN

    db_session.add(SysUser(id=2, username="scoped", password=hash_password("unused"), super_admin=ROLE_ADMIN, status=1))
    await db_session.commit()
    token, _expire = issue_token(2, "scoped", ROLE_ADMIN)
    denied = await client.get(f"/api/agent/{SOLID}/portal-configuration", headers=_auth(token))
    assert denied.json()["code"] in {401, 403}
    changed = await client.put(
        f"/api/agent/{SOLID}/portal-authorization",
        json={"enabled": True},
        headers=_auth(token),
    )
    assert changed.json()["code"] in {401, 403}
    still = await client.get(f"/api/agent/{SOLID}/portal-authorization", headers=_auth(admin_token))
    assert still.json()["data"]["enabled"] is False


@pytest.mark.asyncio
async def test_assigned_portal_trigger_can_be_disabled_for_one_agent(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    library_id = await _assign_info_library(client, admin_token, SOLID)
    section = await client.get(f"/api/agent/{SOLID}/triggers", headers=_auth(admin_token))
    assigned = section.json()["data"]["assigned"][0]
    item_id = assigned["triggers"][0]["id"]
    disabled = await client.put(
        f"/api/agent/{SOLID}/triggers/libraries/{library_id}/items/{item_id}",
        json={"enabled": False},
        headers=_auth(admin_token),
    )
    assert disabled.json()["code"] == 0, disabled.json()
    reread = await client.get(f"/api/agent/{SOLID}/triggers", headers=_auth(admin_token))
    assert reread.json()["data"]["assigned"][0]["triggers"][0]["enabled"] is False
    hit = await evaluate_conversation_turn(
        db_session,
        utterance="What is my heart rate?",
        agent_id=SOLID,
        session_id="s-disabled-item",
        device_mac=MAC,
    )
    assert hit.get("handled") is not True or hit.get("portalInformation") in (None, {})
