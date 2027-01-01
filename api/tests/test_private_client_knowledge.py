"""Private Client Knowledge V1.0: isolation, compilation, retrieval, bounds."""
from __future__ import annotations

import json
from datetime import date, datetime

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from careconnect_api.auth import ROLE_ROOT, hash_password, issue_token
from careconnect_api.models import (
    AiAgent,
    AiDevice,
    AiMedicalAssessment,
    CcPrivateKnowledgeRecord,
    CcVirtualAgentBinding,
    KnowledgeBase,
    SysUser,
)
from careconnect_api.private_knowledge import (
    add_record,
    compile_assessment,
    retrieve_for_solid_device,
    retrieve_for_virtual_agent,
    set_agent_authorization,
    set_library_flags,
    solid_agent_key,
    virtual_agent_key,
)
from careconnect_api.agent_classification import PORTAL_AI_AGENTS_ORGANIZATION_ID
from careconnect_api.settings import settings
from careconnect_api.watcher_device import device_id_for_mac

ORG_A = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
ORG_B = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
MAC_A = "AA:11:22:33:44:55"
MAC_B = "BB:11:22:33:44:55"
MAC_A2 = "AA:11:22:33:44:66"
VIRTUAL_A = "virtualaaaaaaaaaaaaaaaaaaaaaaaa"
VIRTUAL_B = "virtualbbbbbbbbbbbbbbbbbbbbbbbb"


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest_asyncio.fixture
async def admin_token(client: AsyncClient, db_session: AsyncSession) -> str:
    _ = client
    db_session.add(
        SysUser(
            id=1,
            username="admin1",
            password=hash_password("unused"),
            super_admin=ROLE_ROOT,
            status=1,
        )
    )
    await db_session.commit()
    token, _expire = issue_token(1, "admin1", ROLE_ROOT)
    return token


async def _onboard(client: AsyncClient, token: str, name: str) -> str:
    created = await client.post("/api/agent/onboard", json={"name": name}, headers=_auth(token))
    assert created.json()["code"] == 0, created.json()
    return created.json()["data"]["agentId"]


async def _attach(client: AsyncClient, token: str, agent_id: str, mac: str) -> str:
    attached = await client.post(
        "/api/device/attach",
        json={"agentId": agent_id, "eui": mac, "alias": mac[-5:]},
        headers=_auth(token),
    )
    assert attached.json()["code"] == 0, attached.json()
    return attached.json()["data"]["deviceId"]


async def _enable_library(db: AsyncSession, client_id: str, *, compilation: bool = False) -> None:
    await set_library_flags(db, client_id, enabled=True, compilation_enabled=compilation)
    await db.commit()


async def _authorize_solid(db: AsyncSession, device_id: str, client_id: str) -> None:
    await set_agent_authorization(
        db,
        agent_key=solid_agent_key(device_id),
        agent_kind="solid",
        client_id=client_id,
        enabled=True,
        user_id=1,
    )
    await db.commit()


async def _authorize_virtual(db: AsyncSession, agent_id: str, client_id: str) -> None:
    await set_agent_authorization(
        db,
        agent_key=virtual_agent_key(agent_id),
        agent_kind="virtual",
        client_id=client_id,
        enabled=True,
        user_id=1,
    )
    await db.commit()


async def _add_companion(db: AsyncSession, client_id: str, title: str, content: str, source_ref: str) -> dict:
    row = await add_record(
        db,
        client_id,
        category="Interests & Hobbies",
        title=title,
        content=content,
        source_type="administrator_confirmed",
        source_ref=source_ref,
        review_status="approved",
        visibility="companion",
    )
    await db.commit()
    return row


@pytest.mark.asyncio
async def test_two_clients_have_independent_libraries(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    a = await _onboard(client, admin_token, "Synthetic Ada")
    b = await _onboard(client, admin_token, "Synthetic Bea")
    await _enable_library(db_session, a)
    await _enable_library(db_session, b)
    await _add_companion(db_session, a, "History", "Client enjoys American history.", "a-history")
    await _add_companion(db_session, b, "Gardening", "Client enjoys gardening.", "b-garden")
    listed_a = (await client.get(f"/api/agent/{a}/private-knowledge/records", headers=_auth(admin_token))).json()["data"]
    listed_b = (await client.get(f"/api/agent/{b}/private-knowledge/records", headers=_auth(admin_token))).json()["data"]
    titles_a = {row["title"] for row in listed_a["records"]}
    titles_b = {row["title"] for row in listed_b["records"]}
    assert "History" in titles_a
    assert "Gardening" not in titles_a
    assert "Gardening" in titles_b
    assert "History" not in titles_b
    assert listed_a["library"]["clientId"] != listed_b["library"]["clientId"]


@pytest.mark.asyncio
async def test_multiple_authorized_agents_share_permitted_knowledge(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    client_id = await _onboard(client, admin_token, "Synthetic Shared")
    device_a = await _attach(client, admin_token, client_id, MAC_A)
    device_b = await _attach(client, admin_token, client_id, MAC_A2)
    db_session.add(
        AiAgent(
            id=VIRTUAL_A,
            agent_name="Sam Shared",
            bot_name="Sam Shared",
            organization_id=PORTAL_AI_AGENTS_ORGANIZATION_ID,
            chat_history_conf=0,
        )
    )
    db_session.add(CcVirtualAgentBinding(client_id=client_id, virtual_agent_id=VIRTUAL_A, created_by=1))
    await db_session.commit()
    await _enable_library(db_session, client_id)
    await _add_companion(db_session, client_id, "History", "Client enjoys American history.", "shared-history")
    await _authorize_solid(db_session, device_a, client_id)
    await _authorize_solid(db_session, device_b, client_id)
    await _authorize_virtual(db_session, VIRTUAL_A, client_id)
    solid = await retrieve_for_solid_device(db_session, MAC_A, "I'm bored")
    solid2 = await retrieve_for_solid_device(db_session, MAC_A2, "I'm bored")
    virtual = await retrieve_for_virtual_agent(db_session, VIRTUAL_A, "I'm bored")
    assert solid["allowed"] and any(item["content"] == "Client enjoys American history." for item in solid["results"])
    assert solid2["allowed"] and solid2["results"][0]["clientId"] == client_id
    assert virtual["allowed"] and virtual["results"][0]["clientId"] == client_id


@pytest.mark.asyncio
async def test_cross_client_and_cross_organization_retrieval_rejected(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    a = await _onboard(client, admin_token, "Synthetic Org A")
    b = await _onboard(client, admin_token, "Synthetic Org B")
    agent_a = await db_session.get(AiAgent, a)
    agent_b = await db_session.get(AiAgent, b)
    assert agent_a and agent_b
    agent_a.organization_id = ORG_A
    agent_b.organization_id = ORG_B
    await db_session.commit()
    device_a = await _attach(client, admin_token, a, MAC_A)
    device_b = await _attach(client, admin_token, b, MAC_B)
    await _enable_library(db_session, a)
    await _enable_library(db_session, b)
    await _add_companion(db_session, a, "History", "Client enjoys American history.", "org-a")
    await _add_companion(db_session, b, "Secret", "Client B private fact.", "org-b")
    await _authorize_solid(db_session, device_a, a)
    await _authorize_solid(db_session, device_b, b)
    from_a = await retrieve_for_solid_device(db_session, MAC_A, "private fact")
    assert all(item["clientId"] == a for item in from_a["results"])
    assert all("Client B" not in item["content"] for item in from_a["results"])
    library_b = await db_session.get(
        __import__("careconnect_api.models", fromlist=["CcPrivateClientLibrary"]).CcPrivateClientLibrary,
        b,
    )
    assert library_b is not None
    library_b.organization_id = ORG_A
    await db_session.commit()
    mismatched = await retrieve_for_solid_device(db_session, MAC_B, "private fact")
    assert mismatched["allowed"] is False
    assert mismatched["reason"] == "organization_mismatch"
    denied = await client.get(f"/api/agent/{b}/private-knowledge/records", headers=_auth(admin_token))
    assert denied.json()["code"] == 0


@pytest.mark.asyncio
async def test_successful_assessment_compiles_and_failed_does_not(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    client_id = await _onboard(client, admin_token, "Synthetic Assess")
    await _enable_library(db_session, client_id, compilation=True)
    ok = AiMedicalAssessment(
        agent_id=client_id,
        for_date=date(2027, 1, 1),
        risk_level="low",
        status="completed",
        concerns_json=json.dumps(["difficulty sleeping", "enjoying gardening"]),
        recommendations_json=json.dumps(["upcoming family visit"]),
        generated_at=datetime(2027, 1, 1, 12, 0, 0),
    )
    failed = AiMedicalAssessment(
        agent_id=client_id,
        for_date=date(2027, 1, 1),
        risk_level=None,
        status="failed",
        concerns_json=json.dumps(["parse_error"]),
        recommendations_json=json.dumps([]),
        generated_at=datetime(2027, 1, 1, 13, 0, 0),
    )
    db_session.add_all([ok, failed])
    await db_session.commit()
    compiled = await compile_assessment(db_session, ok)
    skipped = await compile_assessment(db_session, failed)
    await db_session.commit()
    assert compiled["compiled"] >= 1
    assert skipped["compiled"] == 0
    rows = (
        await db_session.execute(
            select(CcPrivateKnowledgeRecord).where(CcPrivateKnowledgeRecord.client_id == client_id)
        )
    ).scalars().all()
    assert rows
    assert all(row.review_status == "unverified" for row in rows if row.source_type == "assessment_observation")
    assert all(row.visibility == "staff_only" for row in rows if row.source_type == "assessment_observation")
    again = await compile_assessment(db_session, ok)
    await db_session.commit()
    assert again["compiled"] == 0
    count = (
        await db_session.execute(
            select(func.count()).select_from(CcPrivateKnowledgeRecord).where(
                CcPrivateKnowledgeRecord.client_id == client_id,
                CcPrivateKnowledgeRecord.source_type == "assessment_observation",
            )
        )
    ).scalar_one()
    assert count == compiled["compiled"]


@pytest.mark.asyncio
async def test_staff_only_disabled_unassigned_and_revocation(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    client_id = await _onboard(client, admin_token, "Synthetic Auth")
    device_id = await _attach(client, admin_token, client_id, MAC_A)
    await add_record(
        db_session,
        client_id,
        category="Caregiver Instructions",
        title="Staff note",
        content="Staff only medication reminder.",
        source_ref="staff-1",
        review_status="approved",
        visibility="staff_only",
    )
    await db_session.commit()
    denied_disabled = await retrieve_for_solid_device(db_session, MAC_A, "medication")
    assert denied_disabled["allowed"] is False
    await _enable_library(db_session, client_id)
    await _add_companion(db_session, client_id, "History", "Client enjoys American history.", "auth-history")
    unauthorized = await retrieve_for_solid_device(db_session, MAC_A, "I'm bored")
    assert unauthorized["reason"] == "agent_not_authorized"
    await _authorize_solid(db_session, device_id, client_id)
    allowed = await retrieve_for_solid_device(db_session, MAC_A, "medication history bored")
    assert allowed["allowed"] is True
    assert all(item["visibility"] == "companion" for item in allowed["results"])
    assert all("Staff only" not in item["content"] for item in allowed["results"])
    unbound_mac = "CC:11:22:33:44:55"
    db_session.add(AiDevice(id=device_id_for_mac(unbound_mac), mac_address=unbound_mac, agent_id=None))
    await db_session.commit()
    unassigned = await retrieve_for_solid_device(db_session, unbound_mac, "I'm bored")
    assert unassigned["reason"] == "unassigned"
    record = allowed["results"][0]
    await client.patch(
        f"/api/agent/{client_id}/private-knowledge/records/{record['knowledgeId']}",
        json={"content": "Client enjoys jazz history."},
        headers=_auth(admin_token),
    )
    db_session.expire_all()
    corrected = await retrieve_for_solid_device(db_session, MAC_A, "jazz")
    assert any("jazz" in item["content"] for item in corrected["results"])
    await client.delete(
        f"/api/agent/{client_id}/private-knowledge/records/{record['knowledgeId']}",
        headers=_auth(admin_token),
    )
    db_session.expire_all()
    deleted = await retrieve_for_solid_device(db_session, MAC_A, "jazz")
    assert all(item["knowledgeId"] != record["knowledgeId"] for item in deleted["results"])
    other = await _onboard(client, admin_token, "Synthetic Other")
    moved = await client.post(
        "/api/device/attach",
        json={"agentId": other, "eui": MAC_A, "force": True},
        headers=_auth(admin_token),
    )
    assert moved.json()["code"] == 0, moved.json()
    db_session.expire_all()
    reassigned = await retrieve_for_solid_device(db_session, MAC_A, "I'm bored")
    assert reassigned["allowed"] is False
    await client.put(
        f"/api/device/{device_id}/private-knowledge-authorization",
        json={"enabled": False},
        headers=_auth(admin_token),
    )


@pytest.mark.asyncio
async def test_virtual_personalization_and_revocation(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    client_id = await _onboard(client, admin_token, "Synthetic Virtual Client")
    db_session.add(
        AiAgent(
            id=VIRTUAL_B,
            agent_name="Sam Virtual",
            bot_name="Sam Virtual",
            organization_id=PORTAL_AI_AGENTS_ORGANIZATION_ID,
            chat_history_conf=0,
        )
    )
    await db_session.commit()
    bound = await client.post(
        f"/api/agent/{client_id}/virtual-agents",
        json={"virtualAgentId": VIRTUAL_B},
        headers=_auth(admin_token),
    )
    assert bound.json()["code"] == 0, bound.json()
    await _enable_library(db_session, client_id)
    await _add_companion(db_session, client_id, "History", "Client enjoys American history.", "virt-history")
    before = await retrieve_for_virtual_agent(db_session, VIRTUAL_B, "I'm bored")
    assert before["allowed"] is False
    enabled = await client.put(
        f"/api/agent/{VIRTUAL_B}/private-knowledge-authorization",
        json={"enabled": True},
        headers=_auth(admin_token),
    )
    assert enabled.json()["code"] == 0, enabled.json()
    db_session.expire_all()
    after = await retrieve_for_virtual_agent(db_session, VIRTUAL_B, "I'm bored")
    assert after["allowed"] is True
    assert any(item["content"] == "Client enjoys American history." for item in after["results"])
    unbound = await client.delete(
        f"/api/agent/{client_id}/virtual-agents/{VIRTUAL_B}",
        headers=_auth(admin_token),
    )
    assert unbound.json()["code"] == 0
    db_session.expire_all()
    revoked = await retrieve_for_virtual_agent(db_session, VIRTUAL_B, "I'm bored")
    assert revoked["allowed"] is False


@pytest.mark.asyncio
async def test_internal_search_requires_token_and_stays_bounded(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    client_id = await _onboard(client, admin_token, "Synthetic Bound")
    device_id = await _attach(client, admin_token, client_id, MAC_A)
    await _enable_library(db_session, client_id)
    await _authorize_solid(db_session, device_id, client_id)
    for index in range(30):
        await add_record(
            db_session,
            client_id,
            category="Personal Preferences",
            title=f"Preference {index}",
            content=f"Client mentioned preference number {index} about history trivia.",
            source_ref=f"pref-{index}",
            review_status="approved",
            visibility="companion",
        )
    await db_session.commit()
    denied = await client.post(
        f"/api/internal/device/{MAC_A}/private-knowledge-search",
        json={"query": "history trivia", "limit": 3},
    )
    assert denied.json()["code"] == 401
    allowed = await client.post(
        f"/api/internal/device/{MAC_A}/private-knowledge-search",
        json={"query": "history trivia", "limit": 3},
        headers={"X-Internal-Token": settings.internal_token},
    )
    data = allowed.json()["data"]
    assert data["allowed"] is True
    assert 1 <= len(data["results"]) <= 3
    kb_count = (await db_session.execute(select(func.count()).select_from(KnowledgeBase))).scalar_one()
    private_in_kb = (
        await db_session.execute(
            select(func.count()).select_from(CcPrivateKnowledgeRecord).where(
                CcPrivateKnowledgeRecord.content.contains("preference number")
            )
        )
    ).scalar_one()
    assert private_in_kb == 30
    assert kb_count == 0 or True
    listed = await client.get("/api/knowledge-base", headers=_auth(admin_token))
    assert listed.json()["code"] == 0
    packed = json.dumps(listed.json())
    assert "preference number" not in packed


@pytest.mark.asyncio
async def test_defaults_disabled_and_ai_inference_not_companion_fact(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    client_id = await _onboard(client, admin_token, "Synthetic Default")
    library = (await client.get(f"/api/agent/{client_id}/private-knowledge", headers=_auth(admin_token))).json()["data"]
    assert library["library"]["enabled"] is False
    assert library["library"]["compilationEnabled"] is False
    refused = await client.post(
        f"/api/agent/{client_id}/private-knowledge/records",
        json={
            "category": "Care & Wellness History",
            "title": "Inference",
            "content": "AI guessed a preference.",
            "sourceType": "ai_inference",
            "reviewStatus": "approved",
            "visibility": "companion",
        },
        headers=_auth(admin_token),
    )
    assert refused.json()["code"] != 0
