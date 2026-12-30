"""Global Portal execution administrator setting. Synthetic requests only."""
from __future__ import annotations

from datetime import datetime

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from careconnect_api.auth import ROLE_ADMIN, ROLE_ROOT, hash_password, issue_token
from careconnect_api.command_trigger import _LAST_FIRE
from careconnect_api.conversation_triggers import evaluate_conversation_turn
from careconnect_api.models import (
    AiAgent,
    AiDevice,
    CcAgentPortalAuthorization,
    CcBridgingcareCompanionMap,
    CcPortalExecutionAudit,
    CcPortalExecutionSetting,
    CcVirtualAgentBinding,
    SysUser,
)
from careconnect_api.portal_execution_setting import SETTING_KEY, administrator_execution_enabled
from careconnect_api.portal_information_mock import reset_mock

SOLID = "795e977e58784702a3b7e309889fbc61"
VIRTUAL = "62d1a3a6575f4bb8a0f3814f3e29a1ea"
MAC = "80:45:6B:4D:5D:74"
ACCOUNT_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
CLIENT_A = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
HEART_SPEECH = "This measurement is outdated. Your latest recorded heart rate is 72 beats per minute, recorded December 28 at 3:30 PM UTC."
DUMMY_SECRET = "synthetic-portal-secret-not-for-live-use"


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


async def _assign_info_library(client: AsyncClient, token: str, agent_id: str) -> None:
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
async def test_missing_setting_defaults_off(client: AsyncClient, admin_token: str):
    viewed = await client.get("/api/settings/bridgingcare-portal-execution", headers=_auth(admin_token))
    assert viewed.json()["code"] == 0, viewed.json()
    data = viewed.json()["data"]
    assert data["administratorEnabled"] is False
    assert data["runtimeEnabled"] is False
    assert data["livePostReady"] is False
    assert data["authorizedAgentCount"] == 0
    assert data["updatedAt"] is None
    assert data["updatedBy"] is None
    assert "secret" not in data
    assert DUMMY_SECRET not in viewed.text


@pytest.mark.asyncio
async def test_invalid_setting_fails_closed(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    db_session.add(CcPortalExecutionSetting(setting_key=SETTING_KEY, enabled=2))
    await db_session.commit()
    assert await administrator_execution_enabled(db_session) is False
    viewed = await client.get("/api/settings/bridgingcare-portal-execution", headers=_auth(admin_token))
    assert viewed.json()["data"]["administratorEnabled"] is False
    assert viewed.json()["data"]["runtimeEnabled"] is False


@pytest.mark.asyncio
async def test_non_root_cannot_read_or_change_global_execution(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    db_session.add(SysUser(id=2, username="scoped", password=hash_password("unused"), super_admin=ROLE_ADMIN, status=1))
    await db_session.commit()
    token, _expire = issue_token(2, "scoped", ROLE_ADMIN)
    denied = await client.get("/api/settings/bridgingcare-portal-execution", headers=_auth(token))
    assert denied.json()["code"] in {401, 403}
    changed = await client.put(
        "/api/settings/bridgingcare-portal-execution",
        json={"enabled": True},
        headers=_auth(token),
    )
    assert changed.json()["code"] in {401, 403}
    still = await client.get("/api/settings/bridgingcare-portal-execution", headers=_auth(admin_token))
    assert still.json()["data"]["administratorEnabled"] is False


@pytest.mark.asyncio
async def test_root_toggle_persists_without_restart_and_audits(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    monkeypatch.setenv("NEXUS_PORTAL_INFORMATION_SECRET", DUMMY_SECRET)
    enabled = await client.put(
        "/api/settings/bridgingcare-portal-execution",
        json={"enabled": True},
        headers=_auth(admin_token),
    )
    assert enabled.json()["code"] == 0, enabled.json()
    data = enabled.json()["data"]
    assert data["administratorEnabled"] is True
    assert data["updatedBy"] == "admin1"
    assert data["updatedAt"]
    assert data["credentialConfigured"] is True
    assert DUMMY_SECRET not in enabled.text
    reread = await client.get("/api/settings/bridgingcare-portal-execution", headers=_auth(admin_token))
    assert reread.json()["data"]["administratorEnabled"] is True
    disabled = await client.put(
        "/api/settings/bridgingcare-portal-execution",
        json={"enabled": False},
        headers=_auth(admin_token),
    )
    assert disabled.json()["data"]["administratorEnabled"] is False
    audits = (await db_session.execute(select(CcPortalExecutionAudit).order_by(CcPortalExecutionAudit.id))).scalars().all()
    assert [row.enabled for row in audits] == [1, 0]
    assert [row.changed_by_username for row in audits] == ["admin1", "admin1"]


@pytest.mark.asyncio
async def test_runtime_requires_environment_interlock_and_administrator_setting(
    client: AsyncClient, admin_token: str, monkeypatch
):
    await client.put(
        "/api/settings/bridgingcare-portal-execution",
        json={"enabled": True},
        headers=_auth(admin_token),
    )
    interlock_off = await client.get("/api/settings/bridgingcare-portal-execution", headers=_auth(admin_token))
    assert interlock_off.json()["data"]["administratorEnabled"] is True
    assert interlock_off.json()["data"]["environmentInterlockEnabled"] is False
    assert interlock_off.json()["data"]["runtimeEnabled"] is False
    monkeypatch.setenv("BRIDGINGCARE_PORTAL_INFORMATION_EXECUTE_ENABLED", "true")
    both_on = await client.get("/api/settings/bridgingcare-portal-execution", headers=_auth(admin_token))
    assert both_on.json()["data"]["runtimeEnabled"] is True
    agent = await client.get(f"/api/agent/{SOLID}/portal-configuration", headers=_auth(admin_token))
    assert agent.json()["data"]["integration"]["globalExecuteEnabled"] is True
    await client.put(
        "/api/settings/bridgingcare-portal-execution",
        json={"enabled": False},
        headers=_auth(admin_token),
    )
    agent_off = await client.get(f"/api/agent/{SOLID}/portal-configuration", headers=_auth(admin_token))
    assert agent_off.json()["data"]["integration"]["globalExecuteEnabled"] is False


@pytest.mark.asyncio
async def test_enabling_global_does_not_authorize_any_agent(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    monkeypatch.setenv("BRIDGINGCARE_PORTAL_INFORMATION_EXECUTE_ENABLED", "true")
    enabled = await client.put(
        "/api/settings/bridgingcare-portal-execution",
        json={"enabled": True},
        headers=_auth(admin_token),
    )
    assert enabled.json()["data"]["authorizedAgentCount"] == 0
    rows = (await db_session.execute(select(CcAgentPortalAuthorization))).scalars().all()
    assert rows == []
    henry = await client.get(f"/api/agent/{SOLID}/portal-authorization", headers=_auth(admin_token))
    betty_virtual = await client.get(f"/api/agent/{VIRTUAL}/portal-authorization", headers=_auth(admin_token))
    assert henry.json()["data"]["enabled"] is False
    assert betty_virtual.json()["data"]["enabled"] is False
    mapped = (
        await db_session.execute(
            select(CcBridgingcareCompanionMap).where(CcBridgingcareCompanionMap.agent_id == SOLID)
        )
    ).scalar_one()
    assert mapped.companion_id == MAC
    assert mapped.account_id == ACCOUNT_A
    assert mapped.client_id == CLIENT_A


@pytest.mark.asyncio
async def test_admin_off_blocks_live_even_when_environment_and_agent_are_on(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    posted = {"count": 0}

    async def _no_post(payload, transport=None, timeout_s=None):
        posted["count"] += 1
        return 200, _live_body(payload), None

    monkeypatch.setenv("BRIDGINGCARE_PORTAL_INFORMATION_EXECUTE_ENABLED", "true")
    monkeypatch.setattr("careconnect_api.portal_information_request.post_portal_information", _no_post)
    await _assign_info_library(client, admin_token, SOLID)
    await client.put(
        f"/api/agent/{SOLID}/portal-authorization",
        json={"enabled": True},
        headers=_auth(admin_token),
    )
    hit = await evaluate_conversation_turn(
        db_session, utterance="What is my heart rate?", agent_id=SOLID, session_id="s-admin-off", device_mac=MAC
    )
    assert hit["portalInformation"]["adapter"] == "none"
    assert hit["portalInformation"]["posted"] is False
    assert posted["count"] == 0
    assert hit["portalInformation"]["reason"] == "execution_disabled"
    assert hit["spokenResponse"] == "The portal information is unavailable right now."
    assert HEART_SPEECH not in (hit["spokenResponse"] or "")


@pytest.mark.asyncio
async def test_disable_blocks_new_live_requests_immediately(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    posted = {"count": 0}

    async def _post(payload, transport=None, timeout_s=None):
        posted["count"] += 1
        return 200, _live_body(payload), None

    monkeypatch.setenv("BRIDGINGCARE_PORTAL_INFORMATION_EXECUTE_ENABLED", "true")
    monkeypatch.setattr("careconnect_api.portal_information_request.post_portal_information", _post)
    await client.put(
        "/api/settings/bridgingcare-portal-execution",
        json={"enabled": True},
        headers=_auth(admin_token),
    )
    await _assign_info_library(client, admin_token, SOLID)
    await client.put(
        f"/api/agent/{SOLID}/portal-authorization",
        json={"enabled": True},
        headers=_auth(admin_token),
    )
    live = await evaluate_conversation_turn(
        db_session, utterance="What is my heart rate?", agent_id=SOLID, session_id="s-before-disable", device_mac=MAC
    )
    assert live["portalInformation"]["posted"] is True
    assert posted["count"] == 1
    _LAST_FIRE.clear()
    await client.put(
        "/api/settings/bridgingcare-portal-execution",
        json={"enabled": False},
        headers=_auth(admin_token),
    )
    blocked = await evaluate_conversation_turn(
        db_session, utterance="What is my heart rate?", agent_id=SOLID, session_id="s-after-disable", device_mac=MAC
    )
    assert blocked["portalInformation"]["adapter"] == "none"
    assert blocked["portalInformation"]["posted"] is False
    assert blocked["portalInformation"]["reason"] == "execution_disabled"
    assert blocked["spokenResponse"] == "The portal information is unavailable right now."
    assert posted["count"] == 1


@pytest.mark.asyncio
async def test_in_progress_recheck_blocks_post_if_disabled_before_send(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    posted = {"count": 0}
    checks = {"count": 0}

    async def _no_post(payload, transport=None, timeout_s=None):
        posted["count"] += 1
        return 200, _live_body(payload), None

    async def _runtime(_db):
        checks["count"] += 1
        return checks["count"] == 1

    monkeypatch.setenv("BRIDGINGCARE_PORTAL_INFORMATION_EXECUTE_ENABLED", "true")
    monkeypatch.setattr("careconnect_api.portal_information_request.post_portal_information", _no_post)
    monkeypatch.setattr("careconnect_api.portal_information_request.portal_execution_runtime_enabled", _runtime)
    monkeypatch.setattr("careconnect_api.portal_information_request.fresh_portal_execution_runtime_enabled", _runtime)
    await _assign_info_library(client, admin_token, SOLID)
    await client.put(
        f"/api/agent/{SOLID}/portal-authorization",
        json={"enabled": True},
        headers=_auth(admin_token),
    )
    hit = await evaluate_conversation_turn(
        db_session, utterance="What is my heart rate?", agent_id=SOLID, session_id="s-recheck", device_mac=MAC
    )
    assert checks["count"] >= 2
    assert hit["portalInformation"]["posted"] is False
    assert posted["count"] == 0


@pytest.mark.asyncio
async def test_connection_status_does_not_call_bridgingcare(
    client: AsyncClient, admin_token: str, monkeypatch
):
    def _blocked(*_args, **_kwargs):
        raise AssertionError("connection status must not call BridgingCare")

    monkeypatch.setattr("httpx.AsyncClient", _blocked)
    viewed = await client.get("/api/settings/bridgingcare-portal-execution", headers=_auth(admin_token))
    assert viewed.json()["code"] == 0, viewed.json()
    assert viewed.json()["data"]["connectionStatus"] in {"Configured", "Incomplete"}
    henry = await client.get(f"/api/agent/{SOLID}/portal-configuration", headers=_auth(admin_token))
    assert henry.json()["data"]["verifiedAssociation"]["companionId"] == MAC
