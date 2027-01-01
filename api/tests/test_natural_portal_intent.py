"""Natural Portal wording. Synthetic data and mocked Portal responses only."""
from __future__ import annotations

from pathlib import Path

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from careconnect_api.auth import ROLE_ROOT, hash_password, issue_token
from careconnect_api.command_trigger import _LAST_FIRE, prefer_trigger_decision
from careconnect_api.command_trigger_match import (
    clarify_measurement_speech,
    is_health_information_request,
    is_portal_connectivity_question,
    select_trigger,
)
from careconnect_api.conversation_triggers import evaluate_conversation_turn
from careconnect_api.models import (
    AiAgent,
    AiDevice,
    CcBridgingcareCompanionMap,
    CcVirtualAgentBinding,
    SysUser,
)
from careconnect_api.portal_information_fixture import load_conversational_portal_information_fixture
from careconnect_api.portal_information_mock import reset_mock
from tests.portal_auth_helpers import enable_authorized_mock_portal
from tests.test_conversational_portal_corrections import (
    MAC,
    SOLID,
    VIRTUAL,
    _assign_bio_watch,
    _assign_conversational,
    _bio_watch,
    _conversational_triggers,
)

UNAUTH = "aa11aa11aa114444aaaaaa11aa11aa11"
REPORTED = (
    "How is my heart right this morning?",
    "Can you tell me how my heart's been for the last week?",
    "How my heart's been for the last week?",
    "Cause my blood pressure today.",
    "blood pressure today",
)
NATURAL = (
    "How's my pulse right now?",
    "What's my oxygen level this morning?",
    "How many steps did I take yesterday?",
    "How much sleep did I get last week?",
    "How has my heart rate been over the last two weeks?",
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
    db_session.add(AiAgent(id=UNAUTH, agent_name="Other", bot_name="Other", chat_history_conf=0, organization_id="org-a"))
    db_session.add(AiDevice(id="dev-betty", mac_address=MAC, agent_id=SOLID))
    db_session.add(CcVirtualAgentBinding(client_id=SOLID, virtual_agent_id=VIRTUAL, created_by=1))
    db_session.add(
        CcBridgingcareCompanionMap(
            agent_id=SOLID,
            companion_id=MAC,
            account_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
            client_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
            expected_agent_name="Henry Morgan",
            verified_at=__import__("datetime").datetime.now(),
        )
    )
    await db_session.commit()
    token, _expire = issue_token(user.id, user.username, ROLE_ROOT)
    return token


@pytest_asyncio.fixture(autouse=True)
async def _authorized_mock_portal(client: AsyncClient, admin_token: str, monkeypatch) -> None:
    await enable_authorized_mock_portal(client, admin_token, monkeypatch, [SOLID, VIRTUAL])


def test_reported_phrases_select_portal_not_bio_watch():
    triggers = [_bio_watch(), *_conversational_triggers()]
    expected = {
        "How is my heart right this morning?": "Latest heart rate",
        "Can you tell me how my heart's been for the last week?": "Heart rate history",
        "How my heart's been for the last week?": "Heart rate history",
        "Cause my blood pressure today.": "Latest blood pressure",
        "blood pressure today": "Latest blood pressure",
    }
    for utterance, name in expected.items():
        chosen = select_trigger(utterance, triggers)
        assert chosen["matched"] is True, utterance
        assert chosen["trigger"]["name"] == name
        assert chosen["trigger"]["actions"][0]["requestMode"] == "conversational"


def test_natural_equivalents_and_existing_working_phrase():
    triggers = [_bio_watch(), *_conversational_triggers()]
    working = select_trigger("What's my heart rate?", triggers)
    assert working["trigger"]["name"] == "Latest heart rate"
    expected = {
        "How's my pulse right now?": "Latest heart rate",
        "What's my oxygen level this morning?": "Latest blood oxygen",
        "How many steps did I take yesterday?": "Latest steps",
        "How much sleep did I get last week?": "Latest sleep",
        "How has my heart rate been over the last two weeks?": "Heart rate history",
        "blood oxygen yesterday": "Latest blood oxygen",
        "oxygen last three days": "Latest blood oxygen",
        "How has my oxygen been this week?": "Blood oxygen this week",
        "Compare my oxygen this week to last week.": "Oxygen comparison",
    }
    for utterance in NATURAL:
        chosen = select_trigger(utterance, triggers)
        assert chosen["matched"] is True, utterance
        assert chosen["trigger"]["name"] != "Bio-Watch heart"
        assert chosen["trigger"]["actions"][0]["requestMode"] == "conversational"
    for utterance, name in expected.items():
        chosen = select_trigger(utterance, triggers)
        assert chosen["matched"] is True, utterance
        assert chosen["trigger"]["name"] == name


def test_symptom_stays_on_care_path_and_mixed_stays_symptom():
    hurting = select_trigger("My heart is hurting.", [_bio_watch(), *_conversational_triggers()])
    assert hurting["matched"] is True
    assert hurting["trigger"]["name"] == "Bio-Watch heart"
    mixed = select_trigger(
        "My heart is hurting. What is my heart rate?",
        [_bio_watch(), *_conversational_triggers()],
    )
    assert mixed["trigger"]["name"] == "Bio-Watch heart"
    assert is_health_information_request("My heart is hurting.") is False


def test_ambiguous_measurement_asks_for_clarification():
    chosen = select_trigger(
        "What's my heart rate and blood pressure?",
        [_bio_watch(), *_conversational_triggers()],
    )
    assert chosen["matched"] is False
    assert chosen["ambiguous"] is True
    assert chosen["spokenResponse"] == clarify_measurement_speech("What's my heart rate and blood pressure?")
    assert "heart rate" in chosen["spokenResponse"]
    assert "blood pressure" in chosen["spokenResponse"]
    assert "oxygen" not in chosen["spokenResponse"]
    other = select_trigger(
        "What's my steps and sleep?",
        [_bio_watch(), *_conversational_triggers()],
    )
    assert other["ambiguous"] is True
    assert "steps" in other["spokenResponse"]
    assert "sleep" in other["spokenResponse"]
    assert "heart rate" not in other["spokenResponse"]


def test_connectivity_question_is_not_a_measurement_match():
    assert is_portal_connectivity_question("Are you able to connect to the portal?") is True
    assert is_portal_connectivity_question("What did the portal say about my visit?") is False
    chosen = select_trigger(
        "Are you able to connect to the portal?",
        [_bio_watch(), *_conversational_triggers()],
    )
    assert chosen["matched"] is False


def test_owned_unmatched_portal_trigger_does_not_hide_assigned_match():
    owned = {
        "id": "owned-pressure",
        "name": "Owned blood pressure",
        "enabled": True,
        "matchingMethod": "keyword",
        "phrases": ["What was my last blood pressure?"],
        "priority": 0,
        "libraryType": "care_wellness",
        "commandName": "care_wellness",
        "actions": [
            {
                "type": "portal_information_request",
                "requestMode": "conversational",
                "informationType": "latest_sensor_measurement",
            }
        ],
    }
    question = "What's my heart rate and oxygen?"
    owned_decision = select_trigger(question, [owned])
    assigned = select_trigger(question, _conversational_triggers())
    assert owned_decision["matched"] is False
    assert assigned["matched"] is True
    assert assigned["trigger"]["name"] == "Heart rate and oxygen this week"
    assert owned_decision.get("spokenResponse")
    display_match = {
        "matched": True,
        "ambiguous": False,
        "trigger": {
            "name": "Assigned display",
            "commandName": "nexus_show_zone",
            "actions": [{"type": "device_command"}],
        },
    }
    kept = prefer_trigger_decision(owned_decision, display_match)
    assert kept["ambiguous"] is True
    assert kept.get("spokenResponse")
    portal_kept = prefer_trigger_decision(owned_decision, assigned)
    assert portal_kept["matched"] is True
    assert portal_kept["trigger"]["name"] == "Heart rate and oxygen this week"


def test_display_request_with_two_measurements_does_not_speak_clarification():
    display = {
        "id": "display-both",
        "name": "Vitals display",
        "enabled": True,
        "matchingMethod": "keyword",
        "phrases": ["show my heart rate and blood pressure on the display"],
        "priority": 0,
        "libraryType": "device_interaction",
        "commandName": "nexus_show_zone",
        "actions": [{"type": "device_command", "commandName": "nexus_show_zone"}],
    }
    chosen = select_trigger(
        "Show my heart rate and blood pressure on the display.",
        [display, *_conversational_triggers()],
    )
    assert chosen.get("spokenResponse") in {None, ""}
    if chosen["matched"]:
        assert chosen["trigger"]["name"] == "Vitals display"


@pytest.mark.asyncio
async def test_historical_question_sends_full_recognized_text(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    captured: dict[str, object] = {}

    async def _capture(payload, transport=None, timeout_s=None):
        captured.update(payload)
        from careconnect_api.portal_information_mock import mock_portal_information

        return await mock_portal_information(payload)

    monkeypatch.setattr("careconnect_api.portal_information_request.post_portal_information", _capture)
    await _assign_bio_watch(client, admin_token, SOLID)
    await _assign_conversational(client, admin_token, SOLID)
    question = "Can you tell me how my heart's been for the last week?"
    hit = await evaluate_conversation_turn(
        db_session,
        utterance=question,
        agent_id=SOLID,
        session_id="sess-history",
        device_mac=MAC,
    )
    assert hit["handled"] is True
    assert hit["trigger"]["name"] == "Heart rate history"
    assert captured["requestMode"] == "conversational"
    assert captured["question"] == question
    assert captured.get("informationType") == "latest_sensor_measurement"
    assert "metric" not in captured


@pytest.mark.asyncio
async def test_morning_heart_does_not_use_bio_watch_report(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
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
    await _assign_bio_watch(client, admin_token, SOLID)
    await _assign_conversational(client, admin_token, SOLID)
    hit = await evaluate_conversation_turn(
        db_session,
        utterance="How is my heart right this morning?",
        agent_id=SOLID,
        session_id="sess-morning",
        device_mac=MAC,
    )
    assert hit["trigger"]["name"] == "Latest heart rate"
    assert posts["count"] == 1
    assert reports["count"] == 0


@pytest.mark.asyncio
async def test_disabled_execution_and_unauthorized_agent_do_not_post(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    posted = {"count": 0}

    async def _no_post(payload, transport=None, timeout_s=None):
        posted["count"] += 1
        return 200, {}, None

    monkeypatch.setattr("careconnect_api.portal_information_request.post_portal_information", _no_post)
    await _assign_conversational(client, admin_token, SOLID)
    await _assign_conversational(client, admin_token, UNAUTH)
    off = await client.put(
        "/api/settings/bridgingcare-portal-execution",
        json={"enabled": False},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert off.json()["code"] == 0
    blocked = await evaluate_conversation_turn(
        db_session,
        utterance="What's my heart rate?",
        agent_id=SOLID,
        session_id="sess-off",
        device_mac=MAC,
    )
    assert blocked["portalInformation"]["posted"] is False
    assert blocked["portalInformation"]["reason"] == "execution_disabled"
    assert posted["count"] == 0
    monkeypatch.setenv("BRIDGINGCARE_PORTAL_INFORMATION_EXECUTE_ENABLED", "true")
    monkeypatch.setenv("CC_BRIDGINGCARE_PORTAL_INFORMATION_EXECUTE_ENABLED", "true")
    on = await client.put(
        "/api/settings/bridgingcare-portal-execution",
        json={"enabled": True},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert on.json()["code"] == 0
    unauthorized = await evaluate_conversation_turn(
        db_session,
        utterance="What's my heart rate?",
        agent_id=UNAUTH,
        session_id="sess-unauth",
        device_mac=MAC,
    )
    assert unauthorized["portalInformation"]["posted"] is False
    assert posted["count"] == 0
    assert "72" not in (unauthorized.get("spokenResponse") or "")


@pytest.mark.asyncio
async def test_connectivity_answers_from_status_without_a_portal_post(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    posted = {"count": 0}

    async def _no_post(payload, transport=None, timeout_s=None):
        posted["count"] += 1
        return 200, {}, None

    monkeypatch.setattr("careconnect_api.portal_information_request.post_portal_information", _no_post)
    monkeypatch.setattr("careconnect_api.portal_connectivity.portal_information_url", lambda: "https://example.test/portal")
    monkeypatch.setattr("careconnect_api.portal_connectivity.portal_information_secret", lambda: "synthetic")
    await _assign_conversational(client, admin_token, SOLID)
    ready = await evaluate_conversation_turn(
        db_session,
        utterance="Are you able to connect to the portal?",
        agent_id=SOLID,
        session_id="sess-connect",
        device_mac=MAC,
    )
    assert ready["handled"] is True
    assert ready["reason"] == "portal_connectivity"
    assert ready["portalConnectivity"]["retrieved"] is False
    assert ready["portalConnectivity"]["runtimeEnabled"] is True
    assert "have not retrieved" in ready["spokenResponse"]
    assert "accessed BridgingCare" not in ready["spokenResponse"]
    assert posted["count"] == 0

    off = await client.put(
        "/api/settings/bridgingcare-portal-execution",
        json={"enabled": False},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert off.json()["code"] == 0
    disabled = await evaluate_conversation_turn(
        db_session,
        utterance="Are you able to connect to the portal?",
        agent_id=SOLID,
        session_id="sess-connect-off",
        device_mac=MAC,
    )
    assert "turned off" in disabled["spokenResponse"]
    assert disabled["portalConnectivity"]["retrieved"] is False
    assert posted["count"] == 0

    denied = await evaluate_conversation_turn(
        db_session,
        utterance="Are you able to connect to the portal?",
        agent_id=UNAUTH,
        session_id="sess-connect-unauth",
        device_mac=MAC,
    )
    assert "not authorized" in denied["spokenResponse"]
    assert posted["count"] == 0

    async def _expired_mapping(*_args, **_kwargs):
        return None, "association_expired"

    monkeypatch.setattr("careconnect_api.portal_connectivity.resolve_portal_mapping", _expired_mapping)
    unmapped = await evaluate_conversation_turn(
        db_session,
        utterance="Are you able to connect to the portal?",
        agent_id=SOLID,
        session_id="sess-connect-map",
        device_mac=MAC,
    )
    assert "mapping is not verified" in unmapped["spokenResponse"]
    assert unmapped["portalConnectivity"]["mapped"] is False
    assert posted["count"] == 0


def test_conversation_prompt_forbids_false_portal_claims():
    source = (
        Path(__file__).resolve().parents[2]
        / "xiaozhi-server"
        / "core"
        / "connection.py"
    ).read_text()
    assert "Never claim you accessed BridgingCare or the Portal" in source
    assert "Never invent resident measurements" in source
    assert "user_prompt = user_prompt + portal_guard" in source
    assert "get_quick_prompt(user_prompt)" in source
    fixture = load_conversational_portal_information_fixture()
    assert any(item["name"] == "Latest heart rate" for item in fixture["triggers"])
