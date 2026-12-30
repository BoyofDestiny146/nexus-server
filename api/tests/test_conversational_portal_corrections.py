"""Targeted conversational timeout and trigger-conflict corrections. Mock only."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from careconnect_api.assessment_engine.escalation_match import matching_escalation_phrases
from careconnect_api.command_trigger import _LAST_FIRE
from careconnect_api.command_trigger_match import select_trigger
from careconnect_api.conversation_triggers import evaluate_conversation_turn
from careconnect_api.models import (
    AiAgent,
    AiDevice,
    CcBridgingcareCompanionMap,
    CcVirtualAgentBinding,
    SysUser,
)
from careconnect_api.auth import ROLE_ROOT, hash_password, issue_token
from careconnect_api.portal_information_deadline import conversational_http_timeout_s
from careconnect_api.portal_information_fixture import load_conversational_portal_information_fixture
from careconnect_api.portal_information_metrics import (
    CHECKING_READINGS_SPEECH,
    CONVERSATIONAL_TTL_S,
    CONVERSATIONAL_WAIT_S,
    REQUEST_TTL_S,
)
from careconnect_api.portal_information_mock import reset_mock, set_mock_mode
from tests.portal_auth_helpers import enable_authorized_mock_portal
from careconnect_api.settings import settings

SOLID = "795e977e58784702a3b7e309889fbc61"
VIRTUAL = "62d1a3a6575f4bb8a0f3814f3e29a1ea"
MAC = "80:45:6B:4D:5D:74"
ACCOUNT_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
CLIENT_A = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
OXYGEN_SPEECH = (
    "Of course. Your most recent blood oxygen reading was 97 percent, recorded December 28 at 3:30 PM UTC."
)
SECTION4 = (
    "What's my oxygen level?",
    "What is my blood oxygen?",
    "What's my heart rate?",
    "What was my last heart rate?",
    "How has my heart rate been over the last two weeks?",
    "How has my oxygen been this week?",
    "Compare my heart rate and oxygen.",
    "Compare my oxygen this week to last week.",
    "Who are my assigned caregivers?",
)


def _bio_watch() -> dict:
    return {
        "id": "bio-heart",
        "name": "Bio-Watch heart",
        "enabled": True,
        "matchingMethod": "keyword",
        "phrases": ["heart"],
        "priority": 0,
        "libraryType": "care_wellness",
        "commandName": "care_wellness",
        "actions": [{"type": "care_wellness_assessment", "order": 20}],
    }


def _conversational_triggers() -> list[dict]:
    fixture = load_conversational_portal_information_fixture()
    out = []
    for index, item in enumerate(fixture["triggers"], start=1):
        out.append(
            {
                "id": f"conv-{index}",
                "name": item["name"],
                "enabled": True,
                "matchingMethod": item["matchingMethod"],
                "phrases": item["phrases"],
                "priority": 0,
                "libraryType": "care_wellness",
                "commandName": "care_wellness",
                "actions": item["actions"],
            }
        )
    return out


def _display_trigger() -> dict:
    return {
        "id": "display-hr",
        "name": "Heart rate display",
        "enabled": True,
        "matchingMethod": "keyword",
        "phrases": ["show my heart rate on the display", "heart rate"],
        "priority": 0,
        "libraryType": "device_interaction",
        "commandName": "nexus_show_zone",
        "actions": [{"type": "device_command", "order": 20, "commandName": "nexus_show_zone"}],
    }


def _structured_heart() -> dict:
    return {
        "id": "structured-hr",
        "name": "Structured heart rate",
        "enabled": True,
        "matchingMethod": "keyword",
        "phrases": ["What is my heart rate?"],
        "priority": 0,
        "libraryType": "care_wellness",
        "commandName": "care_wellness",
        "actions": [
            {
                "type": "portal_information_request",
                "order": 20,
                "informationType": "latest_sensor_measurement",
                "metric": "heartRate",
            }
        ],
    }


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


async def _assign_conversational(client: AsyncClient, token: str, agent_id: str) -> int:
    fixture = load_conversational_portal_information_fixture()
    created = await client.post(
        "/api/trigger-libraries",
        json={"name": fixture["name"], "libraryType": "care_wellness", "enabled": True},
        headers=_auth(token),
    )
    assert created.json()["code"] == 0, created.json()
    library_id = created.json()["data"]["id"]
    for item in fixture["triggers"]:
        added = await client.post(
            f"/api/trigger-libraries/{library_id}/triggers",
            json={
                "name": item["name"],
                "phrases": item["phrases"],
                "matchingMethod": item["matchingMethod"],
                "actions": item["actions"],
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


async def _assign_bio_watch(client: AsyncClient, token: str, agent_id: str) -> int:
    created = await client.post(
        "/api/trigger-libraries",
        json={"name": "Health Status from Portal", "libraryType": "care_wellness"},
        headers=_auth(token),
    )
    library_id = created.json()["data"]["id"]
    added = await client.post(
        f"/api/trigger-libraries/{library_id}/triggers",
        json={
            "name": "Bio-Watch heart",
            "phrases": ["heart"],
            "matchingMethod": "keyword",
            "actions": [{"type": "care_wellness_assessment", "order": 20}],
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


def test_fixture_stays_inactive_and_covers_natural_variations():
    fixture = load_conversational_portal_information_fixture()
    assert fixture["enabled"] is False
    phrases = [phrase for item in fixture["triggers"] for phrase in item["phrases"]]
    for example in SECTION4:
        assert example in phrases
    joined = " ".join(phrases).casefold()
    for needle in (
        "blood pressure",
        "hrv",
        "temperature",
        "steps",
        "activity",
        "sleep",
        "caregiver",
        "what's",
        "compare",
    ):
        assert needle in joined
    for item in fixture["triggers"]:
        assert item["actions"][0]["requestMode"] == "conversational"
        assert "metric" not in item["actions"][0]


@pytest.mark.parametrize("utterance", SECTION4)
def test_section4_information_examples_prefer_conversational(utterance: str):
    chosen = select_trigger(utterance, [_bio_watch(), *_conversational_triggers(), _display_trigger()])
    assert chosen["matched"] is True
    assert chosen["trigger"]["actions"][0]["requestMode"] == "conversational"
    assert chosen["trigger"]["name"] != "Bio-Watch heart"


def test_display_request_prefers_configured_digital_signage():
    chosen = select_trigger(
        "Show my heart rate on the display.",
        [_bio_watch(), *_conversational_triggers(), _display_trigger()],
    )
    assert chosen["matched"] is True
    assert chosen["trigger"]["name"] == "Heart rate display"


def test_symptom_and_mixed_keep_bio_watch():
    hurting = select_trigger("My heart is hurting.", [_bio_watch(), *_conversational_triggers()])
    assert hurting["matched"] is True
    assert hurting["trigger"]["name"] == "Bio-Watch heart"
    mixed = select_trigger(
        "My heart is hurting. What is my heart rate?",
        [_bio_watch(), *_conversational_triggers()],
    )
    assert mixed["matched"] is True
    assert mixed["trigger"]["name"] == "Bio-Watch heart"


def test_chest_pain_still_matches_existing_escalation_phrase():
    hits = matching_escalation_phrases("I have chest pain.", ["Chest pain", "I cannot breathe"])
    assert hits == ["Chest pain"]
    mixed = matching_escalation_phrases(
        "My heart is hurting. I have chest pain.",
        ["Chest pain"],
    )
    assert mixed == ["Chest pain"]


def test_overlapping_structured_and_conversational_prefers_conversational():
    chosen = select_trigger(
        "What's my heart rate?",
        [_structured_heart(), *_conversational_triggers(), _bio_watch()],
    )
    assert chosen["matched"] is True
    assert chosen["trigger"]["actions"][0]["requestMode"] == "conversational"


def test_shared_deadline_covers_conversational_window_only():
    now = datetime.now(timezone.utc)
    expires = now + timedelta(seconds=25)
    timeout = conversational_http_timeout_s(expires, now=now)
    assert 24.0 <= timeout <= 25.0
    assert CONVERSATIONAL_TTL_S == 25
    assert CONVERSATIONAL_WAIT_S >= 25
    assert REQUEST_TTL_S == 30
    assert float(getattr(settings, "bridgingcare_timeout_s", 5.0) or 5.0) == 5.0
    source = Path(__file__).resolve().parents[2] / "xiaozhi-server" / "config" / "careconnect_db.py"
    text = source.read_text()
    assert "timeout=12.0" not in text.split("def post_command_trigger", 1)[1].split("def post_revel_command", 1)[0]
    assert "28.0" in text.split("def post_command_trigger", 1)[1].split("def post_revel_command", 1)[0]
    revel = Path(__file__).resolve().parents[2] / "xiaozhi-server" / "plugins_func" / "functions" / "revel_ashley.py"
    assert "timeout=12.0" in revel.read_text()
    speech = Path(__file__).resolve().parents[2] / "xiaozhi-server" / "core" / "handle" / "receiveAudioHandle.py"
    handle = speech.read_text()
    assert CHECKING_READINGS_SPEECH in handle
    assert "preview_only=True" in handle
    assert "acknowledgement_spoken" in handle


@pytest.mark.asyncio
@pytest.mark.parametrize("delay_s", [5.0, 12.0, 20.0, 24.0])
async def test_conversational_accepts_response_before_expiry(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, delay_s: float
):
    await _assign_conversational(client, admin_token, SOLID)
    set_mock_mode("ok", delay_s=delay_s)
    hit = await evaluate_conversation_turn(
        db_session,
        utterance="What's my oxygen level?",
        agent_id=SOLID,
        session_id=f"sess-delay-{int(delay_s)}",
        device_mac=MAC,
    )
    assert hit["spokenResponse"] == OXYGEN_SPEECH
    assert hit["portalInformation"]["status"] == "completed"
    assert hit["portalInformation"]["acknowledgement"] == CHECKING_READINGS_SPEECH
    assert hit.get("duplicateSpeech") is not True


@pytest.mark.asyncio
async def test_conversational_rejects_response_after_expiry(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    await _assign_conversational(client, admin_token, SOLID)
    set_mock_mode("ok", delay_s=26.0)
    hit = await evaluate_conversation_turn(
        db_session,
        utterance="What's my oxygen level?",
        agent_id=SOLID,
        session_id="sess-expired-late",
        device_mac=MAC,
    )
    assert hit["portalInformation"]["status"] == "expired"
    assert hit["spokenResponse"] == "That portal request expired before the answer arrived."


@pytest.mark.asyncio
async def test_disconnected_session_no_retry_and_no_duplicate_speech(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    await _assign_conversational(client, admin_token, SOLID)
    calls = {"count": 0}
    from careconnect_api import portal_information_mock as mock_mod

    original = mock_mod.mock_portal_information

    async def _counted(payload, transport=None, timeout_s=None):
        calls["count"] += 1
        return await original(payload)

    monkeypatch.setattr("careconnect_api.portal_information_request.post_portal_information", _counted)
    first = await evaluate_conversation_turn(
        db_session,
        utterance="What's my oxygen level?",
        agent_id=SOLID,
        session_id="sess-dup",
        device_mac=MAC,
        message_id=101,
    )
    assert first["spokenResponse"] == OXYGEN_SPEECH
    assert calls["count"] == 1
    _LAST_FIRE.clear()
    second = await evaluate_conversation_turn(
        db_session,
        utterance="What's my oxygen level?",
        agent_id=SOLID,
        session_id="sess-dup",
        device_mac=MAC,
        message_id=101,
    )
    assert calls["count"] == 1
    if second.get("speechDelivered") or second.get("duplicateSpeech"):
        assert second.get("spokenResponse") in {"", None, OXYGEN_SPEECH}
    else:
        assert second.get("spokenResponse") == OXYGEN_SPEECH
    disconnected = await evaluate_conversation_turn(
        db_session,
        utterance="What's my heart rate?",
        agent_id=SOLID,
        session_id="sess-gone",
        device_mac=MAC,
        session_connected=False,
    )
    assert disconnected.get("speak") is False
    assert not disconnected.get("spokenResponse")


@pytest.mark.asyncio
async def test_bio_watch_and_conversational_together_do_not_double_send(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    await _assign_bio_watch(client, admin_token, SOLID)
    await _assign_conversational(client, admin_token, SOLID)
    reports = {"count": 0}
    posts = {"count": 0}
    from careconnect_api import bridgingcare_events
    from careconnect_api import portal_information_mock as mock_mod

    original_report = bridgingcare_events.request_trigger_report
    original_mock = mock_mod.mock_portal_information

    async def _report(*args, **kwargs):
        reports["count"] += 1
        return await original_report(*args, **kwargs)

    async def _mock(payload, transport=None, timeout_s=None):
        posts["count"] += 1
        return await original_mock(payload)

    monkeypatch.setattr("careconnect_api.bridgingcare_events.request_trigger_report", _report)
    monkeypatch.setattr("careconnect_api.command_trigger_runtime.request_trigger_report", _report, raising=False)
    monkeypatch.setattr("careconnect_api.portal_information_request.post_portal_information", _mock)

    info = await evaluate_conversation_turn(
        db_session,
        utterance="What's my heart rate?",
        agent_id=SOLID,
        session_id="sess-info",
        device_mac=MAC,
    )
    assert info["matched"] is True
    assert info["portalInformation"]["context"]["requestMode"] == "conversational"
    assert not info.get("portalReport")
    assert posts["count"] == 1
    assert reports["count"] == 0

    _LAST_FIRE.clear()
    hurting = await evaluate_conversation_turn(
        db_session,
        utterance="My heart is hurting.",
        agent_id=SOLID,
        session_id="sess-hurt",
        device_mac=MAC,
    )
    assert hurting["matched"] is True
    assert hurting["trigger"]["name"] == "Bio-Watch heart"
    assert hurting.get("portalInformation") in (None, {})

    _LAST_FIRE.clear()
    mixed = await evaluate_conversation_turn(
        db_session,
        utterance="My heart is hurting. What is my heart rate?",
        agent_id=SOLID,
        session_id="sess-mixed",
        device_mac=MAC,
    )
    assert mixed["matched"] is True
    assert mixed["trigger"]["name"] == "Bio-Watch heart"
    assert mixed.get("portalInformation") in (None, {})


@pytest.mark.asyncio
async def test_virtual_and_solid_authorization_and_fallback(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    await _assign_conversational(client, admin_token, SOLID)
    await _assign_conversational(client, admin_token, VIRTUAL)
    solid = await evaluate_conversation_turn(
        db_session,
        utterance="What's my oxygen level?",
        agent_id=SOLID,
        session_id="sess-solid",
        device_mac=MAC,
    )
    virtual = await evaluate_conversation_turn(
        db_session,
        utterance="What's my oxygen level?",
        agent_id=VIRTUAL,
        session_id="sess-virtual",
        device_mac=None,
    )
    assert solid["spokenResponse"] == OXYGEN_SPEECH
    assert virtual["matched"] is True
    fallback = await evaluate_conversation_turn(
        db_session,
        utterance="How are you doing today?",
        agent_id=SOLID,
        session_id="sess-chat",
        device_mac=MAC,
    )
    assert fallback["matched"] is False
    _LAST_FIRE.clear()
    preview = await evaluate_conversation_turn(
        db_session,
        utterance="What's my oxygen level?",
        agent_id=SOLID,
        session_id="sess-preview",
        device_mac=MAC,
        preview_only=True,
    )
    assert preview["matched"] is True
    assert preview["conversationalPortal"] is True
    assert preview["reason"] == "matched_not_executed"


@pytest.mark.asyncio
async def test_disabled_or_unassigned_library_cannot_execute(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    fixture = load_conversational_portal_information_fixture()
    created = await client.post(
        "/api/trigger-libraries",
        json={"name": "Disabled conversational", "libraryType": "care_wellness", "enabled": False},
        headers=_auth(admin_token),
    )
    library_id = created.json()["data"]["id"]
    item = fixture["triggers"][0]
    added = await client.post(
        f"/api/trigger-libraries/{library_id}/triggers",
        json={
            "name": item["name"],
            "phrases": item["phrases"],
            "matchingMethod": item["matchingMethod"],
            "actions": item["actions"],
        },
        headers=_auth(admin_token),
    )
    assert added.json()["code"] == 0, added.json()
    await client.post(
        f"/api/trigger-libraries/{library_id}/assign",
        json={"agentId": SOLID},
        headers=_auth(admin_token),
    )
    disabled = await evaluate_conversation_turn(
        db_session,
        utterance="What's my oxygen level?",
        agent_id=SOLID,
        session_id="sess-disabled",
        device_mac=MAC,
    )
    assert disabled["matched"] is False
    unassigned = await evaluate_conversation_turn(
        db_session,
        utterance="What's my oxygen level?",
        agent_id=VIRTUAL,
        session_id="sess-unassigned",
    )
    assert unassigned["matched"] is False


@pytest.mark.asyncio
async def test_structured_timeout_path_stays_structured(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    created = await client.post(
        "/api/trigger-libraries",
        json={"name": "Structured heart", "libraryType": "care_wellness"},
        headers=_auth(admin_token),
    )
    library_id = created.json()["data"]["id"]
    added = await client.post(
        f"/api/trigger-libraries/{library_id}/triggers",
        json={
            "name": "Structured heart rate",
            "phrases": ["What is my heart rate?"],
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
        headers=_auth(admin_token),
    )
    assert added.json()["code"] == 0, added.json()
    await client.post(
        f"/api/trigger-libraries/{library_id}/assign",
        json={"agentId": SOLID},
        headers=_auth(admin_token),
    )
    hit = await evaluate_conversation_turn(
        db_session,
        utterance="What is my heart rate?",
        agent_id=SOLID,
        session_id="sess-structured-timeout",
        device_mac=MAC,
    )
    assert hit["portalInformation"]["context"]["requestMode"] == "structured"
    expiration = hit["portalInformation"]["context"]["expiration"]
    timestamp = hit["portalInformation"]["context"]["timestamp"]
    expires = datetime.fromisoformat(expiration.replace("Z", "+00:00"))
    generated = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    assert (expires - generated).total_seconds() == 30
