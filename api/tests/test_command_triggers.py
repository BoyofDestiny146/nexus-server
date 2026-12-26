"""Master trigger libraries, assignment, copy, isolation, and matching."""
from __future__ import annotations

import json

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from careconnect_api.auth import ROLE_ADMIN, ROLE_ROOT, hash_password, issue_token
from careconnect_api.command_trigger import _LAST_FIRE, evaluate_utterance
from careconnect_api.command_trigger_match import phrase_matches, select_trigger
from careconnect_api.models import AdminClientAccess, AiAgent, AiDevice, SysUser
from careconnect_api.revel_nexus import build_custom_command
from careconnect_api.revel_rest import RevelRestError

BETTY = "795e977e58784702a3b7e309889fbc61"
VIRTUAL = "aa11bb22cc33dd44ee55ff6677889900"
OTHER = "11223344556677889900aabbccddeeff"
MAC = "80:45:6B:4D:5D:74"
OTHER_MAC = "44:1B:F6:81:A6:84"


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
    db_session.add(AiAgent(id=BETTY, agent_name="Betty", bot_name="Ashley", chat_history_conf=0))
    db_session.add(AiAgent(id=VIRTUAL, agent_name="Portal VA", bot_name="Ashley", chat_history_conf=0))
    db_session.add(AiAgent(id=OTHER, agent_name="Other", bot_name="Ashley", chat_history_conf=0))
    db_session.add(AiDevice(id="dev-betty", mac_address=MAC, agent_id=BETTY))
    db_session.add(AiDevice(id="dev-other", mac_address=OTHER_MAC, agent_id=OTHER))
    await db_session.commit()
    token, _expire = issue_token(user.id, user.username, ROLE_ROOT)
    return token


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _item(**overrides):
    body = {
        "name": "Show video zone",
        "description": "Trivia zone",
        "phrases": ["Display video zone", "Show the video zone"],
        "matchingMethod": "exact",
        "integration": "revel",
        "commandName": "revel_show_ashely_video",
        "arguments": {},
        "spokenResponse": "Here's the video zone.",
        "priority": 10,
        "cooldownSeconds": 0,
        "enabled": True,
    }
    body.update(overrides)
    return body


async def _library_with_trigger(client: AsyncClient, token: str, library_name: str = "Revel zones", **item):
    created = await client.post(
        "/api/trigger-libraries",
        json={"name": library_name, "description": "Master library"},
        headers=_auth(token),
    )
    assert created.json()["code"] == 0, created.json()
    library_id = created.json()["data"]["id"]
    added = await client.post(
        f"/api/trigger-libraries/{library_id}/triggers",
        json=_item(**item),
        headers=_auth(token),
    )
    assert added.json()["code"] == 0, added.json()
    return library_id, added.json()["data"]["id"]


def test_normalize_and_exact_match():
    matched, negated = phrase_matches("Display video zone!", "display video zone", "exact")
    assert matched is True
    assert negated is False
    matched, _ = phrase_matches("Please display video zone", "display video zone", "exact")
    assert matched is False


def test_keyword_whole_word_and_negation():
    matched, negated = phrase_matches("Please start exercise now", "exercise", "keyword")
    assert matched is True and negated is False
    matched, negated = phrase_matches("I don't want to exercise", "exercise", "keyword")
    assert matched is True and negated is True
    matched, _ = phrase_matches("I exercisebike", "exercise", "keyword")
    assert matched is False


def test_negation_conflict_and_disabled():
    triggers = [
        {
            "id": 1,
            "name": "Exercise video",
            "enabled": True,
            "matchingMethod": "keyword",
            "phrases": ["exercise"],
            "priority": 5,
            "commandName": "revel_play_video",
            "arguments": {"mediaId": "vid-approved"},
        }
    ]
    denied = select_trigger("I don't want to exercise", triggers)
    assert denied["matched"] is False
    assert denied["reason"] == "negated"
    disabled = select_trigger("exercise", [{**triggers[0], "enabled": False}])
    assert disabled["matched"] is False
    conflict = select_trigger(
        "show zone",
        [
            {**triggers[0], "id": 1, "name": "A", "matchingMethod": "exact", "phrases": ["show zone"], "priority": 1, "commandName": "revel_show_ashely_video"},
            {**triggers[0], "id": 2, "name": "B", "matchingMethod": "exact", "phrases": ["show zone"], "priority": 1, "commandName": "revel_show_ashely_images"},
        ],
    )
    assert conflict["ambiguous"] is True
    assert conflict["matched"] is False


def test_argument_validation_and_allowlist(monkeypatch, tmp_path):
    media = tmp_path / "media.json"
    media.write_text(json.dumps({"images": ["img-approved"], "videos": ["vid-approved"]}), encoding="utf-8")
    monkeypatch.setenv("REVEL_APPROVED_MEDIA_FILE", str(media))
    with pytest.raises(RevelRestError):
        build_custom_command("shell", {})
    with pytest.raises(RevelRestError):
        build_custom_command("revel_play_video", {"mediaId": "not-approved"})
    ok = build_custom_command("nexus_show_ashely_video", {})
    assert ok["name"] == "nexus_show_ashely_video"


@pytest.mark.asyncio
async def test_library_create_multiple_triggers_and_search(client: AsyncClient, admin_token: str):
    library_id, _ = await _library_with_trigger(client, admin_token)
    second = await client.post(
        f"/api/trigger-libraries/{library_id}/triggers",
        json=_item(name="Show images", phrases=["Display images"], commandName="revel_show_ashely_images"),
        headers=_auth(admin_token),
    )
    assert second.json()["code"] == 0
    listed = await client.get("/api/trigger-libraries?q=Revel", headers=_auth(admin_token))
    assert listed.json()["data"]["total"] == 1
    detail = await client.get(f"/api/trigger-libraries/{library_id}", headers=_auth(admin_token))
    assert len(detail.json()["data"]["triggers"]) == 2
    blocked = await client.post(
        f"/api/trigger-libraries/{library_id}/triggers",
        json=_item(deviceMac=MAC),
        headers=_auth(admin_token),
    )
    assert blocked.json()["code"] != 0


@pytest.mark.asyncio
async def test_assign_virtual_and_solid_multiple_libraries(client: AsyncClient, admin_token: str, db_session: AsyncSession):
    first, _ = await _library_with_trigger(client, admin_token, "Library A")
    second, _ = await _library_with_trigger(
        client,
        admin_token,
        "Library B",
        name="Show images",
        phrases=["Display images"],
        commandName="revel_show_ashely_images",
    )
    for agent in (BETTY, VIRTUAL):
        assigned = await client.post(f"/api/trigger-libraries/{first}/assign", json={"agentId": agent}, headers=_auth(admin_token))
        assert assigned.json()["code"] == 0, assigned.json()
        copied_lib = await client.post(f"/api/trigger-libraries/{second}/assign", json={"agentId": agent}, headers=_auth(admin_token))
        assert copied_lib.json()["code"] == 0
        section = await client.get(f"/api/agent/{agent}/triggers", headers=_auth(admin_token))
        assert len(section.json()["data"]["assigned"]) == 2
    detail = await client.get(f"/api/trigger-libraries/{first}", headers=_auth(admin_token))
    names = {row["agentId"] for row in detail.json()["data"]["assignedAgents"]}
    assert names == {BETTY, VIRTUAL}

    hit = await evaluate_utterance(db_session, utterance="Display video zone", agent_id=VIRTUAL, device_mac=None, source="voice", dry_run=True)
    assert hit["matched"] is True
    miss = await evaluate_utterance(db_session, utterance="How are you doing.", agent_id=BETTY, device_mac=MAC, source="voice", dry_run=True)
    assert miss["matched"] is False
    assert miss["handled"] is False


@pytest.mark.asyncio
async def test_copy_is_independent_and_keeps_source(client: AsyncClient, admin_token: str, db_session: AsyncSession):
    library_id, item_id = await _library_with_trigger(client, admin_token)
    copied = await client.post(f"/api/trigger-libraries/{library_id}/copy", json={"agentId": BETTY}, headers=_auth(admin_token))
    assert copied.json()["code"] == 0
    await client.put(
        f"/api/trigger-libraries/{library_id}/triggers/{item_id}",
        json={"phrases": ["Show trivia later"]},
        headers=_auth(admin_token),
    )
    section = await client.get(f"/api/agent/{BETTY}/triggers", headers=_auth(admin_token))
    owned = section.json()["data"]["owned"]
    assert owned[0]["source"] == "copied"
    assert owned[0]["sourceLibraryId"] == library_id
    assert owned[0]["phrases"] == ["Display video zone", "Show the video zone"]
    hit = await evaluate_utterance(db_session, utterance="Display video zone", agent_id=BETTY, device_mac=MAC, source="voice", dry_run=True)
    assert hit["matched"] is True


@pytest.mark.asyncio
async def test_master_update_and_override_review(client: AsyncClient, admin_token: str, db_session: AsyncSession):
    library_id, item_id = await _library_with_trigger(client, admin_token)
    await client.post(f"/api/trigger-libraries/{library_id}/assign", json={"agentId": BETTY}, headers=_auth(admin_token))
    await client.put(
        f"/api/trigger-libraries/{library_id}/triggers/{item_id}",
        json={"phrases": ["Display video zone", "Show trivia"]},
        headers=_auth(admin_token),
    )
    updated = await evaluate_utterance(db_session, utterance="Show trivia", agent_id=BETTY, device_mac=MAC, source="voice", dry_run=True)
    assert updated["matched"] is True

    await client.put(
        f"/api/trigger-libraries/{library_id}/triggers/{item_id}",
        json={"commandName": "revel_show_ashely_images"},
        headers=_auth(admin_token),
    )
    pending = await evaluate_utterance(db_session, utterance="Show trivia", agent_id=BETTY, device_mac=MAC, source="voice", dry_run=True)
    assert pending["matched"] is False
    reviewed = await client.post(f"/api/trigger-libraries/{library_id}/review", json={"agentId": BETTY}, headers=_auth(admin_token))
    assert reviewed.json()["code"] == 0
    after = await evaluate_utterance(db_session, utterance="Show trivia", agent_id=BETTY, device_mac=MAC, source="voice", dry_run=True)
    assert after["matched"] is True
    assert after["command"] == "revel_show_ashely_images"

    master = await client.get(f"/api/trigger-libraries/{library_id}", headers=_auth(admin_token))
    await client.put(
        f"/api/agent/{BETTY}/triggers/libraries/{library_id}/items/{item_id}",
        json={"commandName": "revel_show_default_content"},
        headers=_auth(admin_token),
    )
    still_master = await client.get(f"/api/trigger-libraries/{library_id}", headers=_auth(admin_token))
    assert still_master.json()["data"]["triggers"][0]["commandName"] == master.json()["data"]["triggers"][0]["commandName"]
    blocked = await evaluate_utterance(db_session, utterance="Show trivia", agent_id=BETTY, device_mac=MAC, source="voice", dry_run=True)
    assert blocked["matched"] is False
    await client.post(f"/api/trigger-libraries/{library_id}/review", json={"agentId": BETTY}, headers=_auth(admin_token))
    overridden = await evaluate_utterance(db_session, utterance="Show trivia", agent_id=BETTY, device_mac=MAC, source="voice", dry_run=True)
    assert overridden["command"] == "revel_show_default_content"


@pytest.mark.asyncio
async def test_duplicate_phrases_isolation_and_targets(client: AsyncClient, admin_token: str, db_session: AsyncSession):
    first, _ = await _library_with_trigger(client, admin_token, "One")
    second, _ = await _library_with_trigger(
        client, admin_token, "Two", commandName="revel_show_ashely_images"
    )
    await client.post(f"/api/trigger-libraries/{first}/assign", json={"agentId": BETTY}, headers=_auth(admin_token))
    await client.post(f"/api/trigger-libraries/{second}/assign", json={"agentId": BETTY}, headers=_auth(admin_token))
    conflict = await evaluate_utterance(db_session, utterance="Display video zone", agent_id=BETTY, device_mac=MAC, source="voice", dry_run=True)
    assert conflict["ambiguous"] is True
    assert conflict["matched"] is False

    await client.post(f"/api/trigger-libraries/{first}/assign", json={"agentId": OTHER}, headers=_auth(admin_token))
    betty = await evaluate_utterance(db_session, utterance="Display video zone", agent_id=OTHER, device_mac=OTHER_MAC, source="voice", dry_run=True)
    assert betty["matched"] is True
    isolated = await evaluate_utterance(db_session, utterance="Display video zone", agent_id=VIRTUAL, device_mac=None, source="voice", dry_run=True)
    assert isolated["matched"] is False

    from careconnect_api.command_trigger_library import resolve_execution_mac

    assert await resolve_execution_mac(db_session, BETTY, None) == MAC
    assert await resolve_execution_mac(db_session, OTHER, None) == OTHER_MAC
    assert await resolve_execution_mac(db_session, VIRTUAL, None) is None


@pytest.mark.asyncio
async def test_delete_assigned_library_and_history(client: AsyncClient, admin_token: str):
    library_id, _ = await _library_with_trigger(client, admin_token)
    await client.post(f"/api/trigger-libraries/{library_id}/assign", json={"agentId": BETTY}, headers=_auth(admin_token))
    blocked = await client.delete(f"/api/trigger-libraries/{library_id}", headers=_auth(admin_token))
    assert blocked.json()["code"] != 0
    detail = await client.get(f"/api/trigger-libraries/{library_id}", headers=_auth(admin_token))
    assert detail.json()["data"]["assignedAgents"]
    assert detail.json()["data"]["history"]
    blob = json.dumps(detail.json())
    assert "apiKey" not in blob
    assert "registration" not in blob.casefold()


@pytest.mark.asyncio
async def test_account_isolation(client: AsyncClient, admin_token: str, db_session: AsyncSession):
    library_id, _ = await _library_with_trigger(client, admin_token)
    await client.post(f"/api/trigger-libraries/{library_id}/assign", json={"agentId": BETTY}, headers=_auth(admin_token))
    user = SysUser(id=2, username="scoped", password=hash_password("x"), super_admin=ROLE_ADMIN, status=1)
    db_session.add(user)
    db_session.add(AdminClientAccess(admin_user_id=2, agent_id=OTHER, granted_by=1))
    await db_session.commit()
    token, _ = issue_token(user.id, user.username, ROLE_ADMIN)
    denied = await client.get(f"/api/agent/{BETTY}/triggers", headers=_auth(token))
    assert denied.json()["code"] == 403
    allowed = await client.get(f"/api/agent/{OTHER}/triggers", headers=_auth(token))
    assert allowed.json()["code"] == 0


@pytest.mark.asyncio
async def test_agent_specific_dry_run_and_duplicate_prevention(client: AsyncClient, admin_token: str, db_session: AsyncSession):
    created = await client.post(
        f"/api/agent/{BETTY}/triggers",
        json=_item(cooldownSeconds=30),
        headers=_auth(admin_token),
    )
    assert created.json()["code"] == 0, created.json()
    dry = await client.post(
        f"/api/agent/{BETTY}/triggers/test",
        json={"utterance": "Display video zone.", "agentId": BETTY, "deviceMac": MAC, "dryRun": True},
        headers=_auth(admin_token),
    )
    data = dry.json()["data"]
    assert data["matched"] is True
    assert data["dryRun"] is True
    assert data["apiAccepted"] is False
    first = await evaluate_utterance(db_session, utterance="Display video zone", agent_id=BETTY, device_mac=MAC, source="voice", dry_run=False)
    assert first["matched"] is True
    second = await evaluate_utterance(db_session, utterance="Display video zone", agent_id=BETTY, device_mac=MAC, source="voice", dry_run=False)
    assert second["reason"] == "cooldown"
    assert second["executed"] is False
