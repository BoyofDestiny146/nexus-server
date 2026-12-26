"""Command Trigger Library: matching, admin CRUD, Revel reuse, dry-run."""
from __future__ import annotations

import json

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from careconnect_api.auth import ROLE_ROOT, hash_password, issue_token
from careconnect_api.command_trigger import _LAST_FIRE, evaluate_utterance
from careconnect_api.command_trigger_match import phrase_matches, select_trigger
from careconnect_api.models import SysUser
from careconnect_api.revel_nexus import build_custom_command
from careconnect_api.revel_rest import RevelRestError

BETTY = "795e977e58784702a3b7e309889fbc61"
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
    await db_session.commit()
    token, _expire = issue_token(user.id, user.username, ROLE_ROOT)
    return token


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _trigger(**overrides):
    body = {
        "name": "Show video zone",
        "description": "Trivia zone",
        "phrases": ["Display video zone", "Show the video zone"],
        "matchingMethod": "exact",
        "integration": "revel",
        "commandName": "revel_show_ashely_video",
        "arguments": {},
        "agentId": BETTY,
        "deviceMac": MAC,
        "targetDisplay": "JRO9FmWuiyzGzdHfuQkn-w",
        "spokenResponse": "Here's the video zone.",
        "priority": 10,
        "cooldownSeconds": 0,
        "enabled": True,
    }
    body.update(overrides)
    return body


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


def test_ai_intent_does_not_deterministic_match():
    result = select_trigger(
        "could you put the trivia on",
        [
            {
                "id": 3,
                "name": "AI video",
                "enabled": True,
                "matchingMethod": "ai_intent",
                "phrases": ["trivia"],
                "priority": 1,
                "commandName": "revel_show_ashely_video",
                "arguments": {},
            }
        ],
    )
    assert result["matched"] is False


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
async def test_admin_create_edit_search_filter(client: AsyncClient, admin_token: str):
    created = await client.post("/api/admin/command-triggers", json=_trigger(), headers=_auth(admin_token))
    assert created.json()["code"] == 0, created.json()
    trigger_id = created.json()["data"]["id"]

    listed = await client.get("/api/admin/command-triggers?q=video&integration=revel&agentId=" + BETTY, headers=_auth(admin_token))
    assert listed.json()["data"]["total"] == 1

    edited = await client.put(
        f"/api/admin/command-triggers/{trigger_id}",
        json={"name": "Show trivia zone", "phrases": ["Display video zone", "Show trivia"]},
        headers=_auth(admin_token),
    )
    assert edited.json()["data"]["name"] == "Show trivia zone"

    disabled = await client.put(
        f"/api/admin/command-triggers/{trigger_id}",
        json={"enabled": False},
        headers=_auth(admin_token),
    )
    assert disabled.json()["data"]["enabled"] is False

    deleted = await client.delete(f"/api/admin/command-triggers/{trigger_id}", headers=_auth(admin_token))
    assert deleted.json()["data"]["deleted"] is True


@pytest.mark.asyncio
async def test_admin_rejects_unapproved_command_and_bad_json(client: AsyncClient, admin_token: str):
    bad = await client.post(
        "/api/admin/command-triggers",
        json=_trigger(commandName="rm -rf /"),
        headers=_auth(admin_token),
    )
    assert bad.json()["code"] != 0

    bad_json = await client.post(
        "/api/admin/command-triggers",
        json=_trigger(arguments="{not-json"),
        headers=_auth(admin_token),
    )
    assert bad_json.json()["code"] != 0


@pytest.mark.asyncio
async def test_dry_run_match_and_normal_conversation(client: AsyncClient, admin_token: str, db_session: AsyncSession):
    await client.post("/api/admin/command-triggers", json=_trigger(), headers=_auth(admin_token))
    hit = await client.post(
        "/api/admin/command-triggers/test",
        json={"utterance": "Display video zone.", "agentId": BETTY, "deviceMac": MAC, "dryRun": True},
        headers=_auth(admin_token),
    )
    data = hit.json()["data"]
    assert data["matched"] is True
    assert data["matchingMethod"] == "exact"
    assert data["command"] == "revel_show_ashely_video"
    assert data["dryRun"] is True
    assert data["apiAccepted"] is False
    assert data["playerExecuted"] is False

    miss = await evaluate_utterance(
        db_session,
        utterance="How are you doing.",
        agent_id=BETTY,
        device_mac=MAC,
        source="voice",
        dry_run=True,
    )
    assert miss["matched"] is False
    assert miss["handled"] is False


@pytest.mark.asyncio
async def test_device_authorization_and_duplicate_prevention(db_session: AsyncSession, client: AsyncClient, admin_token: str):
    created = await client.post(
        "/api/admin/command-triggers",
        json=_trigger(cooldownSeconds=30),
        headers=_auth(admin_token),
    )
    assert created.json()["code"] == 0
    wrong = await evaluate_utterance(
        db_session,
        utterance="Display video zone",
        agent_id=BETTY,
        device_mac="00:11:22:33:44:55",
        source="voice",
        dry_run=True,
    )
    assert wrong["matched"] is False

    first = await evaluate_utterance(
        db_session,
        utterance="Display video zone",
        agent_id=BETTY,
        device_mac=MAC,
        source="voice",
        dry_run=False,
    )
    assert first["matched"] is True
    second = await evaluate_utterance(
        db_session,
        utterance="Display video zone",
        agent_id=BETTY,
        device_mac=MAC,
        source="voice",
        dry_run=False,
    )
    assert second["reason"] == "cooldown"
    assert second["executed"] is False


@pytest.mark.asyncio
async def test_history_has_no_utterance(client: AsyncClient, admin_token: str):
    await client.post("/api/admin/command-triggers", json=_trigger(), headers=_auth(admin_token))
    await client.post(
        "/api/admin/command-triggers/test",
        json={"utterance": "Display video zone", "agentId": BETTY, "deviceMac": MAC, "dryRun": True},
        headers=_auth(admin_token),
    )
    hist = await client.get("/api/admin/command-triggers/history", headers=_auth(admin_token))
    rows = hist.json()["data"]["list"]
    assert rows
    blob = json.dumps(rows)
    assert "Display video zone" not in blob
    assert "apiKey" not in blob
    assert rows[0]["command"] == "revel_show_ashely_video"


@pytest.mark.asyncio
async def test_approved_custom_command_without_source_change(client: AsyncClient, admin_token: str):
    added = await client.post(
        "/api/admin/command-triggers/approved",
        json={"integration": "revel", "commandName": "nexus_custom_banner"},
        headers=_auth(admin_token),
    )
    assert added.json()["code"] == 0
    created = await client.post(
        "/api/admin/command-triggers",
        json=_trigger(name="Banner", commandName="nexus_custom_banner", phrases=["Show banner"]),
        headers=_auth(admin_token),
    )
    assert created.json()["code"] == 0


@pytest.mark.asyncio
async def test_non_root_cannot_list(client: AsyncClient, db_session: AsyncSession):
    user = SysUser(id=2, username="viewer", password=hash_password("x"), super_admin=0, status=1)
    db_session.add(user)
    await db_session.commit()
    token, _ = issue_token(user.id, user.username, 0)
    resp = await client.get("/api/admin/command-triggers", headers=_auth(token))
    assert resp.json()["code"] == 403
