"""Library types, structured actions, multi-action events, and simulated notifications."""
from __future__ import annotations

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from careconnect_api.auth import ROLE_ADMIN, ROLE_ROOT, hash_password, issue_token
from careconnect_api.command_trigger import _LAST_FIRE, evaluate_utterance
from careconnect_api.models import (
    AdminClientAccess,
    AiAgent,
    AiDevice,
    CcCareNotification,
    ClientKnowledgeBase,
    KnowledgeBase,
    SysUser,
)

BETTY = "795e977e58784702a3b7e309889fbc61"
OTHER = "11223344556677889900aabbccddeeff"
MAC = "80:45:6B:4D:5D:74"


@pytest.fixture(autouse=True)
def _clear_cooldown():
    _LAST_FIRE.clear()
    yield
    _LAST_FIRE.clear()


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
    db_session.add(AiAgent(id=BETTY, agent_name="Betty", bot_name="Ashley", chat_history_conf=0, organization_id="org-a"))
    db_session.add(AiAgent(id=OTHER, agent_name="Other", bot_name="Ashley", chat_history_conf=0, organization_id="org-b"))
    db_session.add(AiDevice(id="dev-betty", mac_address=MAC, agent_id=BETTY))
    await db_session.commit()
    token, _expire = issue_token(user.id, user.username, ROLE_ROOT)
    return token


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _care_item(**overrides):
    body = {
        "name": "Unwell",
        "phrases": ["I don't feel well"],
        "matchingMethod": "keyword",
        "spokenResponse": "I am checking on that.",
        "actions": [
            {"type": "spoken_response", "order": 10, "text": "I am checking on that."},
            {"type": "care_wellness_assessment", "order": 20},
            {
                "type": "caregiver_notification",
                "order": 40,
                "condition": "min_severity",
                "minSeverity": "elevated",
                "severity": "elevated",
                "message": "Resident reported feeling unwell.",
            },
        ],
    }
    body.update(overrides)
    return body


@pytest.mark.asyncio
async def test_library_type_is_chosen_at_creation(client: AsyncClient, admin_token: str):
    created = await client.post(
        "/api/trigger-libraries",
        json={"name": "Wellness", "libraryType": "care_wellness"},
        headers=_auth(admin_token),
    )
    assert created.json()["code"] == 0, created.json()
    assert created.json()["data"]["libraryType"] == "care_wellness"
    defaulted = await client.post(
        "/api/trigger-libraries",
        json={"name": "Signage"},
        headers=_auth(admin_token),
    )
    assert defaulted.json()["data"]["libraryType"] == "device_interaction"
    blocked = await client.put(
        f"/api/trigger-libraries/{created.json()['data']['id']}",
        json={"libraryType": "device_interaction"},
        headers=_auth(admin_token),
    )
    assert blocked.json()["code"] != 0


@pytest.mark.asyncio
async def test_structured_device_fields_generate_payload(client: AsyncClient, admin_token: str):
    created = await client.post(
        "/api/trigger-libraries",
        json={"name": "Messages", "libraryType": "device_interaction"},
        headers=_auth(admin_token),
    )
    library_id = created.json()["data"]["id"]
    added = await client.post(
        f"/api/trigger-libraries/{library_id}/triggers",
        json={
            "name": "Show message",
            "phrases": ["Show a message"],
            "matchingMethod": "exact",
            "commandName": "revel_show_message",
            "messageText": "Lunch is ready",
            "spokenResponse": "Showing the message.",
        },
        headers=_auth(admin_token),
    )
    assert added.json()["code"] == 0, added.json()
    item = added.json()["data"]
    assert item["arguments"]["text"] == "Lunch is ready"
    assert item["arguments"]["v"] == 1
    assert {action["type"] for action in item["actions"]} == {"spoken_response", "device_command"}


@pytest.mark.asyncio
async def test_zone_name_builds_command_and_json(client: AsyncClient, admin_token: str):
    created = await client.post(
        "/api/trigger-libraries",
        json={"name": "Zones", "libraryType": "device_interaction"},
        headers=_auth(admin_token),
    )
    library_id = created.json()["data"]["id"]
    cases = (
        ("Ashely_Video", "nexus_show_ashely_video"),
        ("Ashely_Images", "nexus_show_ashely_images"),
        ("Default_Content", "nexus_show_default_content"),
    )
    for zone, command in cases:
        added = await client.post(
            f"/api/trigger-libraries/{library_id}/triggers",
            json={
                "name": zone,
                "description": f"Show {zone}",
                "phrases": [zone, f"show {zone}"],
                "matchingMethod": "keyword",
                "zoneName": zone,
            },
            headers=_auth(admin_token),
        )
        assert added.json()["code"] == 0, added.json()
        item = added.json()["data"]
        assert item["zoneName"] == zone
        assert item["commandName"] == command
        assert item["arguments"] == {"v": 1}
        assert item["description"] == f"Show {zone}"
    rejected = await client.post(
        f"/api/trigger-libraries/{library_id}/triggers",
        json={
            "name": "Unknown",
            "phrases": ["unknown"],
            "matchingMethod": "keyword",
            "zoneName": "Trivia",
        },
        headers=_auth(admin_token),
    )
    assert rejected.json()["code"] != 0
    meta = await client.get("/api/trigger-libraries/meta", headers=_auth(admin_token))
    assert meta.json()["data"]["zones"] == ["Ashely_Video", "Ashely_Images", "Default_Content"]


@pytest.mark.asyncio
async def test_care_library_does_not_require_json_or_revel_command(client: AsyncClient, admin_token: str):
    created = await client.post(
        "/api/trigger-libraries",
        json={"name": "Care", "libraryType": "care_wellness"},
        headers=_auth(admin_token),
    )
    library_id = created.json()["data"]["id"]
    added = await client.post(
        f"/api/trigger-libraries/{library_id}/triggers",
        json=_care_item(),
        headers=_auth(admin_token),
    )
    assert added.json()["code"] == 0, added.json()
    item = added.json()["data"]
    assert item["commandName"] == "care_wellness"
    assert item["arguments"] == {}
    revel = await client.post(
        f"/api/trigger-libraries/{library_id}/triggers",
        json={
            "name": "Wrong type",
            "phrases": ["show video"],
            "matchingMethod": "exact",
            "commandName": "revel_show_ashely_video",
            "arguments": {},
        },
        headers=_auth(admin_token),
    )
    assert revel.json()["code"] != 0
    future = await client.post(
        f"/api/trigger-libraries/{library_id}/triggers",
        json=_care_item(actions=[{"type": "external_integration", "order": 10}]),
        headers=_auth(admin_token),
    )
    assert future.json()["code"] != 0


@pytest.mark.asyncio
async def test_multiple_actions_wait_for_assessment_and_simulate_notification(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    created = await client.post(
        "/api/trigger-libraries",
        json={"name": "Care", "libraryType": "care_wellness"},
        headers=_auth(admin_token),
    )
    library_id = created.json()["data"]["id"]
    added = await client.post(
        f"/api/trigger-libraries/{library_id}/triggers",
        json=_care_item(),
        headers=_auth(admin_token),
    )
    assert added.json()["code"] == 0, added.json()
    await client.post(
        f"/api/trigger-libraries/{library_id}/assign",
        json={"agentId": BETTY},
        headers=_auth(admin_token),
    )

    async def fake_assessment(db, agent_id, message_id):
        _ = (db, agent_id, message_id)
        return {"status": "completed", "assessmentId": 9, "riskLevel": "elevated", "reason": "assessment_completed"}

    monkeypatch.setattr("careconnect_api.command_trigger_runtime._run_assessment", fake_assessment)
    hit = await evaluate_utterance(
        db_session,
        utterance="I don't feel well today",
        agent_id=BETTY,
        device_mac=MAC,
        source="voice",
        dry_run=False,
        message_id=44,
    )
    assert hit["matched"] is True
    assert hit["handled"] is True
    types = [row["type"] for row in hit["actions"]]
    assert types == ["spoken_response", "care_wellness_assessment", "caregiver_notification"]
    notify = hit["actions"][2]["result"]
    assert notify["deliveryConfirmed"] is False
    assert notify["status"] in {"simulated", "unavailable"}
    assert notify["status"] != "delivered"
    rows = (await db_session.execute(select(CcCareNotification))).scalars().all()
    assert len(rows) == 1
    assert rows[0].delivery_confirmed == 0
    assert rows[0].status != "delivered"

    duplicate = await evaluate_utterance(
        db_session,
        utterance="I don't feel well today",
        agent_id=BETTY,
        device_mac=MAC,
        source="voice",
        dry_run=False,
        message_id=44,
    )
    assert duplicate["reason"] in {"duplicate", "cooldown"}
    again = (await db_session.execute(select(CcCareNotification))).scalars().all()
    assert len(again) == 1


@pytest.mark.asyncio
async def test_notification_skips_when_assessment_is_below_severity(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    created = await client.post(
        "/api/trigger-libraries",
        json={"name": "Care low", "libraryType": "care_wellness"},
        headers=_auth(admin_token),
    )
    library_id = created.json()["data"]["id"]
    await client.post(
        f"/api/trigger-libraries/{library_id}/triggers",
        json=_care_item(),
        headers=_auth(admin_token),
    )
    await client.post(
        f"/api/trigger-libraries/{library_id}/assign",
        json={"agentId": BETTY},
        headers=_auth(admin_token),
    )

    async def fake_assessment(db, agent_id, message_id):
        _ = (db, agent_id, message_id)
        return {"status": "completed", "assessmentId": 3, "riskLevel": "low", "reason": "assessment_completed"}

    monkeypatch.setattr("careconnect_api.command_trigger_runtime._run_assessment", fake_assessment)
    hit = await evaluate_utterance(
        db_session,
        utterance="I don't feel well",
        agent_id=BETTY,
        device_mac=MAC,
        source="voice",
        dry_run=False,
        message_id=51,
    )
    notify = next(row for row in hit["actions"] if row["type"] == "caregiver_notification")
    assert notify["status"] == "skipped"
    assert notify["result"]["reason"] == "below_severity"
    rows = (await db_session.execute(select(CcCareNotification))).scalars().all()
    assert rows == []


@pytest.mark.asyncio
async def test_notification_is_simulated_when_endpoint_is_configured(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    from careconnect_api.settings import settings

    monkeypatch.setattr(settings, "bridgingcare_ingest_url", "https://example.invalid/ingest")
    created = await client.post(
        "/api/trigger-libraries",
        json={"name": "Care sim", "libraryType": "care_wellness"},
        headers=_auth(admin_token),
    )
    library_id = created.json()["data"]["id"]
    await client.post(
        f"/api/trigger-libraries/{library_id}/triggers",
        json=_care_item(),
        headers=_auth(admin_token),
    )
    await client.post(
        f"/api/trigger-libraries/{library_id}/assign",
        json={"agentId": BETTY},
        headers=_auth(admin_token),
    )

    async def fake_assessment(db, agent_id, message_id):
        _ = (db, agent_id, message_id)
        return {"status": "completed", "riskLevel": "urgent", "reason": "assessment_completed"}

    monkeypatch.setattr("careconnect_api.command_trigger_runtime._run_assessment", fake_assessment)
    hit = await evaluate_utterance(
        db_session,
        utterance="I don't feel well",
        agent_id=BETTY,
        device_mac=MAC,
        source="admin_test",
        dry_run=False,
        message_id=61,
    )
    notify = next(row for row in hit["actions"] if row["type"] == "caregiver_notification")
    assert notify["result"]["status"] == "simulated"
    assert notify["result"]["deliveryConfirmed"] is False


@pytest.mark.asyncio
async def test_bind_and_copy_do_not_grant_knowledge_or_cross_agent_portal(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    betty_kb = KnowledgeBase(name="Betty notes", slug="betty-notes", enabled=1)
    other_kb = KnowledgeBase(name="Other notes", slug="other-notes", enabled=1)
    db_session.add_all([betty_kb, other_kb])
    await db_session.flush()
    db_session.add(ClientKnowledgeBase(agent_id=BETTY, knowledge_base_id=betty_kb.id, enabled=1))
    db_session.add(ClientKnowledgeBase(agent_id=OTHER, knowledge_base_id=other_kb.id, enabled=1))
    await db_session.commit()

    created = await client.post(
        "/api/trigger-libraries",
        json={"name": "Care portal", "libraryType": "care_wellness"},
        headers=_auth(admin_token),
    )
    library_id = created.json()["data"]["id"]
    added = await client.post(
        f"/api/trigger-libraries/{library_id}/triggers",
        json=_care_item(
            actions=[
                {"type": "care_wellness_assessment", "order": 20},
                {
                    "type": "portal_information",
                    "order": 30,
                    "knowledgeBaseIds": [other_kb.id],
                    "question": "What should I know?",
                },
            ]
        ),
        headers=_auth(admin_token),
    )
    assert added.json()["code"] == 0, added.json()
    before = (await db_session.execute(select(ClientKnowledgeBase))).scalars().all()
    await client.post(
        f"/api/trigger-libraries/{library_id}/assign",
        json={"agentId": BETTY},
        headers=_auth(admin_token),
    )
    copied = await client.post(
        f"/api/trigger-libraries/{library_id}/copy",
        json={"agentId": OTHER},
        headers=_auth(admin_token),
    )
    assert copied.json()["code"] == 0
    after = (await db_session.execute(select(ClientKnowledgeBase))).scalars().all()
    assert {(row.agent_id, row.knowledge_base_id) for row in after} == {
        (row.agent_id, row.knowledge_base_id) for row in before
    }

    searched = {"ids": None}

    async def fake_search(db, *, knowledge_base_ids, query, limit=5, enabled_only=True):
        _ = (db, query, limit, enabled_only)
        searched["ids"] = list(knowledge_base_ids)
        return {"results": [{"knowledgeBaseId": knowledge_base_ids[0], "title": "Scoped"}]}

    monkeypatch.setattr("careconnect_api.knowledge_retrieval.semantic_search", fake_search)

    async def fake_assessment(db, agent_id, message_id):
        _ = (db, agent_id, message_id)
        return {"status": "completed", "riskLevel": "elevated", "reason": "assessment_completed"}

    monkeypatch.setattr("careconnect_api.command_trigger_runtime._run_assessment", fake_assessment)
    betty = await evaluate_utterance(
        db_session,
        utterance="I don't feel well",
        agent_id=BETTY,
        device_mac=MAC,
        source="voice",
        dry_run=False,
        message_id=71,
    )
    portal = next(row for row in betty["actions"] if row["type"] == "portal_information")
    assert portal["status"] == "denied"
    assert searched["ids"] is None

    other = await evaluate_utterance(
        db_session,
        utterance="I don't feel well",
        agent_id=OTHER,
        device_mac=None,
        source="voice",
        dry_run=False,
        message_id=72,
    )
    other_portal = next(row for row in other["actions"] if row["type"] == "portal_information")
    assert other_portal["status"] == "completed"
    assert searched["ids"] == [other_kb.id]


@pytest.mark.asyncio
async def test_copy_keeps_care_actions_and_account_scope(client: AsyncClient, admin_token: str, db_session: AsyncSession):
    created = await client.post(
        "/api/trigger-libraries",
        json={"name": "Care copy", "libraryType": "care_wellness"},
        headers=_auth(admin_token),
    )
    library_id = created.json()["data"]["id"]
    await client.post(
        f"/api/trigger-libraries/{library_id}/triggers",
        json=_care_item(),
        headers=_auth(admin_token),
    )
    copied = await client.post(
        f"/api/trigger-libraries/{library_id}/copy",
        json={"agentId": BETTY},
        headers=_auth(admin_token),
    )
    assert copied.json()["code"] == 0
    section = await client.get(f"/api/agent/{BETTY}/triggers", headers=_auth(admin_token))
    owned = section.json()["data"]["owned"][0]
    assert owned["source"] == "copied"
    assert any(action["type"] == "care_wellness_assessment" for action in owned["actions"])

    user = SysUser(id=2, username="scoped", password=hash_password("x"), super_admin=ROLE_ADMIN, status=1)
    db_session.add(user)
    db_session.add(AdminClientAccess(admin_user_id=2, agent_id=OTHER, granted_by=1))
    await db_session.commit()
    token, _ = issue_token(user.id, user.username, ROLE_ADMIN)
    denied = await client.get(f"/api/agent/{BETTY}/triggers", headers=_auth(token))
    assert denied.json()["code"] == 403
    isolated = await evaluate_utterance(
        db_session,
        utterance="I don't feel well",
        agent_id=OTHER,
        device_mac=None,
        source="voice",
        dry_run=True,
    )
    assert isolated["matched"] is False
