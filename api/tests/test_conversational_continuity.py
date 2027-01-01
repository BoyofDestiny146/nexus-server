"""Multi-turn Portal continuity, walking distance, and calendar display. Mock only."""
from __future__ import annotations

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from careconnect_api.auth import ROLE_ROOT, hash_password, issue_token
from careconnect_api.command_trigger import _LAST_FIRE
from careconnect_api.command_trigger_match import select_trigger
from careconnect_api.conversation_context import clear_conversation_context
from careconnect_api.conversation_triggers import evaluate_conversation_turn
from careconnect_api.models import AiAgent, AiDevice, CcBridgingcareCompanionMap, SysUser
from careconnect_api.portal_information_mock import reset_mock
from tests.portal_auth_helpers import enable_authorized_mock_portal
from tests.test_conversational_portal_corrections import (
    MAC,
    SOLID,
    _assign_conversational,
)

OTHER = "bb22bb22bb224444bbbbbb22bb22bb22"
OTHER_MAC = "80:45:6B:4D:5D:75"


@pytest.fixture(autouse=True)
def _reset_state():
    _LAST_FIRE.clear()
    reset_mock()
    clear_conversation_context()
    yield
    _LAST_FIRE.clear()
    reset_mock()
    clear_conversation_context()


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
    db_session.add(AiAgent(id=OTHER, agent_name="Other", bot_name="Other", chat_history_conf=0, organization_id="org-b"))
    db_session.add(AiDevice(id="dev-betty", mac_address=MAC, agent_id=SOLID))
    db_session.add(AiDevice(id="dev-other", mac_address=OTHER_MAC, agent_id=OTHER))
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
async def _authorized(client: AsyncClient, admin_token: str, monkeypatch) -> None:
    await enable_authorized_mock_portal(client, admin_token, monkeypatch, [SOLID])


async def _assign_live_bio_watch(client: AsyncClient, token: str) -> None:
    created = await client.post(
        "/api/trigger-libraries",
        json={"name": "Health Status from Portal", "libraryType": "care_wellness"},
        headers={"Authorization": f"Bearer {token}"},
    )
    library_id = created.json()["data"]["id"]
    added = await client.post(
        f"/api/trigger-libraries/{library_id}/triggers",
        json={
            "name": "Bio-Watch",
            "phrases": ["heart", "breathing", "walk", "far"],
            "matchingMethod": "keyword",
            "actions": [{"type": "care_wellness_assessment", "order": 20}],
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert added.json()["code"] == 0, added.json()
    assigned = await client.post(
        f"/api/trigger-libraries/{library_id}/assign",
        json={"agentId": SOLID},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert assigned.json()["code"] == 0, assigned.json()


async def _assign_live_calendar(client: AsyncClient, token: str) -> None:
    created = await client.post(
        "/api/trigger-libraries",
        json={"name": "Digital Signage Triggers", "libraryType": "device_interaction"},
        headers={"Authorization": f"Bearer {token}"},
    )
    library_id = created.json()["data"]["id"]
    for name, phrases, zone in (
        ("Weather Trigger", ["weather", "climate", "outside"], "Weather"),
        ("Trivia Game", ["trivia", "game", "entertainment"], "Trivia"),
        ("Calendar Display", ["laundry", "meeting", "appointment", "appointments"], "Calendar"),
    ):
        added = await client.post(
            f"/api/trigger-libraries/{library_id}/triggers",
            json={
                "name": name,
                "phrases": phrases,
                "matchingMethod": "keyword",
                "zoneName": zone,
                "commandName": "nexus_show_zone",
            },
            headers={"Authorization": f"Bearer {token}"},
        )
        assert added.json()["code"] == 0, added.json()
    assigned = await client.post(
        f"/api/trigger-libraries/{library_id}/assign",
        json={"agentId": SOLID},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert assigned.json()["code"] == 0, assigned.json()


def test_walking_statement_and_symptom_stay_off_distance_request():
    triggers = [
        {
            "id": "bio",
            "name": "Bio-Watch",
            "enabled": True,
            "matchingMethod": "keyword",
            "phrases": ["heart", "breathing", "walk", "far"],
            "libraryType": "care_wellness",
            "commandName": "care_wellness",
            "actions": [{"type": "care_wellness_assessment"}],
        }
    ]
    walked = select_trigger("I walked very far this morning.", triggers)
    assert walked["matched"] is False
    from careconnect_api.command_trigger_match import is_walking_distance_request
    from careconnect_api.conversation_context import is_contextual_followup

    assert is_walking_distance_request("What is the distance to the pharmacy?") is False
    assert is_contextual_followup("Am I okay?") is False
    assert is_contextual_followup("How was your day today?") is False
    assert is_contextual_followup("What about yesterday please?") is True
    assert is_contextual_followup("And last week too?") is True
    assert is_contextual_followup("What was my highest then?") is True
    assert is_contextual_followup("How is that, am I okay?") is True
    assert is_contextual_followup("How is that? What about yesterday?") is True
    assert is_contextual_followup("How is that for today?") is True
    assert is_contextual_followup("How is that right now?") is True
    assert is_contextual_followup("How does that compare for last week?") is True
    assert is_contextual_followup("And last week I am okay") is False
    assert is_contextual_followup("What about yesterday I am okay") is False
    assert is_contextual_followup("Is that okay, how am I doing?") is True
    assert is_contextual_followup("Is that good, should I do more?") is True
    from careconnect_api.conversation_context import resolve_followup_question

    highest = resolve_followup_question(
        "What was my highest last week?",
        {"measurement": "bloodPressure"},
    )
    assert "highest" in highest
    assert "compare" not in highest
    assert "last week" in highest
    highest_today = resolve_followup_question(
        "What was my highest today?",
        {"measurement": "bloodPressure"},
    )
    assert "highest" in highest_today
    assert "today" in highest_today
    compare_today = resolve_followup_question(
        "How does that compare for today?",
        {"measurement": "bloodPressure"},
    )
    assert "compare" in compare_today
    assert "today" in compare_today
    assert "last week" not in compare_today
    from careconnect_api.command_trigger_match import is_calendar_display_request

    assert is_calendar_display_request("Show me my calendar on the TV.") is True
    assert is_calendar_display_request("Show me the weather schedule.") is False
    steps = select_trigger(
        "How many steps did I walk?",
        [
            {
                "id": "steps",
                "name": "Latest steps",
                "enabled": True,
                "matchingMethod": "keyword",
                "phrases": ["How many steps have I taken?"],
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
        ],
    )
    assert steps["matched"] is True
    assert steps["trigger"]["name"] == "Latest steps"
    symptom = select_trigger("My breathing is hurting.", triggers)
    assert symptom["matched"] is True
    assert symptom["trigger"]["name"] == "Bio-Watch"


@pytest.mark.asyncio
async def test_blood_pressure_followups_retrieve_again(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    captured: list[dict] = []

    async def _capture(payload, transport=None, timeout_s=None):
        captured.append(dict(payload))
        from careconnect_api.portal_information_mock import mock_portal_information

        return await mock_portal_information(payload)

    monkeypatch.setattr("careconnect_api.portal_information_request.post_portal_information", _capture)
    await _assign_conversational(client, admin_token, SOLID)
    first = await evaluate_conversation_turn(
        db_session,
        utterance="What's my blood pressure?",
        agent_id=SOLID,
        session_id="sess-bp",
        device_mac=MAC,
    )
    assert first["handled"] is True
    assert "120 over 80" in (first.get("spokenResponse") or "")
    assert "okay" not in (first.get("spokenResponse") or "").casefold()
    follow = await evaluate_conversation_turn(
        db_session,
        utterance="How is that, am I okay?",
        agent_id=SOLID,
        session_id="sess-bp",
        device_mac=MAC,
    )
    assert follow["handled"] is True
    assert "blood pressure" in captured[-1]["question"].casefold()
    assert "120 over 80" in (follow.get("spokenResponse") or "")
    assert "you are okay" not in (follow.get("spokenResponse") or "").casefold()
    compare = await evaluate_conversation_turn(
        db_session,
        utterance="How does that compare to last week?",
        agent_id=SOLID,
        session_id="sess-bp",
        device_mac=MAC,
    )
    assert "compare" in captured[-1]["question"].casefold()
    assert "last week" in captured[-1]["question"].casefold()
    assert "blood pressure" in (compare.get("spokenResponse") or "").casefold()
    assert len(captured) == 3


@pytest.mark.asyncio
async def test_heart_rate_and_walking_followup_keep_topic(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    captured: list[str] = []

    async def _capture(payload, transport=None, timeout_s=None):
        captured.append(str(payload.get("question") or ""))
        from careconnect_api.portal_information_mock import mock_portal_information

        return await mock_portal_information(payload)

    monkeypatch.setattr("careconnect_api.portal_information_request.post_portal_information", _capture)
    await _assign_live_bio_watch(client, admin_token)
    await _assign_conversational(client, admin_token, SOLID)
    heart = await evaluate_conversation_turn(
        db_session,
        utterance="What's my heart rate?",
        agent_id=SOLID,
        session_id="sess-hr",
        device_mac=MAC,
    )
    assert heart["trigger"]["name"] == "Latest heart rate"
    yesterday = await evaluate_conversation_turn(
        db_session,
        utterance="What about yesterday?",
        agent_id=SOLID,
        session_id="sess-hr",
        device_mac=MAC,
    )
    assert yesterday["handled"] is True
    assert "heart rate" in captured[-1].casefold()
    assert "yesterday" in captured[-1].casefold()
    walked = await evaluate_conversation_turn(
        db_session,
        utterance="How far have I walked?",
        agent_id=SOLID,
        session_id="sess-walk",
        device_mac=MAC,
    )
    assert walked["handled"] is True
    assert walked["trigger"]["name"] != "Bio-Watch"
    assert captured[-1] == "How far have I walked?"
    assert "walking distance" in (walked.get("spokenResponse") or "").casefold()
    assert "1250" not in (walked.get("spokenResponse") or "")
    today = await evaluate_conversation_turn(
        db_session,
        utterance="So far today.",
        agent_id=SOLID,
        session_id="sess-walk",
        device_mac=MAC,
    )
    assert today["handled"] is True
    assert "walked" in captured[-1].casefold()
    assert "today" in captured[-1].casefold()
    statement = await evaluate_conversation_turn(
        db_session,
        utterance="I walked very far this morning.",
        agent_id=SOLID,
        session_id="sess-walk-statement",
        device_mac=MAC,
    )
    assert statement["matched"] is False
    assert statement["handled"] is False


@pytest.mark.asyncio
async def test_followup_without_context_asks_and_other_session_is_isolated(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    await _assign_conversational(client, admin_token, SOLID)
    missing = await evaluate_conversation_turn(
        db_session,
        utterance="How is that?",
        agent_id=SOLID,
        session_id="sess-empty",
        device_mac=MAC,
    )
    assert missing["handled"] is True
    assert missing["spokenResponse"] == "Which measurement should I check?"
    await evaluate_conversation_turn(
        db_session,
        utterance="What's my blood pressure?",
        agent_id=SOLID,
        session_id="sess-one",
        device_mac=MAC,
    )
    other_session = await evaluate_conversation_turn(
        db_session,
        utterance="How is that?",
        agent_id=SOLID,
        session_id="sess-two",
        device_mac=MAC,
    )
    assert other_session["spokenResponse"] == "Which measurement should I check?"
    other_agent = await evaluate_conversation_turn(
        db_session,
        utterance="How is that?",
        agent_id=OTHER,
        session_id="sess-one",
        device_mac=OTHER_MAC,
    )
    assert "120" not in (other_agent.get("spokenResponse") or "")


@pytest.mark.asyncio
async def test_revoked_authorization_does_not_reuse_prior_reading(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    posted = {"count": 0}

    async def _capture(payload, transport=None, timeout_s=None):
        posted["count"] += 1
        from careconnect_api.portal_information_mock import mock_portal_information

        return await mock_portal_information(payload)

    monkeypatch.setattr("careconnect_api.portal_information_request.post_portal_information", _capture)
    await _assign_conversational(client, admin_token, SOLID)
    first = await evaluate_conversation_turn(
        db_session,
        utterance="What's my blood pressure?",
        agent_id=SOLID,
        session_id="sess-revoke",
        device_mac=MAC,
    )
    assert "120 over 80" in (first.get("spokenResponse") or "")
    revoked = await client.put(
        f"/api/agent/{SOLID}/portal-authorization",
        json={"enabled": False},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert revoked.json()["code"] == 0
    follow = await evaluate_conversation_turn(
        db_session,
        utterance="How is that?",
        agent_id=SOLID,
        session_id="sess-revoke",
        device_mac=MAC,
    )
    assert "120" not in (follow.get("spokenResponse") or "")
    assert follow.get("spokenResponse") == "I cannot retrieve that portal information."
    assert posted["count"] == 1


@pytest.mark.asyncio
async def test_calendar_display_phrases_and_verbal_schedule(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    await _assign_live_calendar(client, admin_token)
    for utterance in (
        "Show me my calendar.",
        "Display my calendar.",
        "Show me my schedule.",
        "Display my schedule, my calendar.",
        "Can you show me my schedule?",
        "Show me my calendar on the TV.",
    ):
        hit = await evaluate_conversation_turn(
            db_session,
            utterance=utterance,
            agent_id=SOLID,
            session_id="sess-cal",
            device_mac=MAC,
            dry_run=True,
        )
        assert hit["matched"] is True, utterance
        assert hit["trigger"]["name"] == "Calendar Display"
        assert hit["command"] == "nexus_show_zone"
        assert (hit.get("arguments") or {}).get("zone") == "Calendar"
    verbal = await evaluate_conversation_turn(
        db_session,
        utterance="What's my schedule for today?",
        agent_id=SOLID,
        session_id="sess-cal-verbal",
        device_mac=MAC,
        dry_run=True,
    )
    assert verbal["matched"] is True
    assert verbal["trigger"]["name"] == "Calendar Display"
    assert verbal["handled"] is False
    assert verbal["reason"] == "calendar_display_and_speak"
    weather_schedule = await evaluate_conversation_turn(
        db_session,
        utterance="Show me the weather schedule.",
        agent_id=SOLID,
        session_id="sess-weather-schedule",
        device_mac=MAC,
        dry_run=True,
    )
    assert (weather_schedule.get("trigger") or {}).get("name") != "Calendar Display"
    weather = await evaluate_conversation_turn(
        db_session,
        utterance="I'm good, what's the weather look like?",
        agent_id=SOLID,
        session_id="sess-weather",
        device_mac=MAC,
        dry_run=True,
    )
    trivia = await evaluate_conversation_turn(
        db_session,
        utterance="I want to play trivia.",
        agent_id=SOLID,
        session_id="sess-trivia",
        device_mac=MAC,
        dry_run=True,
    )
    assert weather["trigger"]["name"] == "Weather Trigger"
    assert trivia["trigger"]["name"] == "Trivia Game"


def test_structured_and_combined_facts_keep_followup_topic():
    from careconnect_api.conversation_context import (
        _STORE,
        remember_portal_context,
        resolve_followup_question,
    )

    remember_portal_context(
        agent_id=SOLID,
        session_id="sess-facts",
        resident_id="resident-a",
        organization_id="org-a",
        question="What's my heart rate?",
        spoken="Your recorded heart rate was 72.",
        portal_result={
            "facts": {
                "metric": "heartRate",
                "value": 72,
                "unit": "bpm",
                "recordedAt": "2026-12-28T15:30:00Z",
            }
        },
    )
    stored = _STORE[(SOLID, "sess-facts")]
    assert stored["measurement"] == "heartRate"
    assert "heart rate" in resolve_followup_question("What about yesterday?", stored)

    remember_portal_context(
        agent_id=SOLID,
        session_id="sess-both",
        resident_id="resident-a",
        organization_id="org-a",
        question="What's my blood pressure and heart rate?",
        spoken="Your recorded readings are available.",
        portal_result={
            "facts": {
                "measurements": [
                    {"metric": "bloodPressure", "systolic": 120, "diastolic": 80, "unit": "mmHg"},
                    {"metric": "heartRate", "value": 72, "unit": "bpm"},
                ]
            }
        },
    )
    combined = _STORE[(SOLID, "sess-both")]
    assert combined["measurement"] == "bloodPressure and heartRate"
    rewritten = resolve_followup_question("And last week?", combined)
    assert "blood pressure" in rewritten
    assert "heart rate" in rewritten


def test_prompt_forbids_false_display_and_okay_claims():
    from pathlib import Path

    source = (
        Path(__file__).resolve().parents[2] / "xiaozhi-server" / "core" / "connection.py"
    ).read_text()
    assert "Never claim information was shown or displayed" in source
    assert "Never diagnose or" in source
    assert "say a person is okay" in source
