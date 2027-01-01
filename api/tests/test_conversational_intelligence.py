"""Ted's recognized conversation fixtures for trivia, schedule, follow-up, and distance."""
from __future__ import annotations

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from careconnect_api.auth import ROLE_ROOT, hash_password, issue_token
from careconnect_api.command_trigger import _LAST_FIRE
from careconnect_api.command_trigger_match import (
    is_ambiguous_schedule_question,
    is_calendar_display_request,
    is_health_information_request,
    is_symptom_statement,
    is_trivia_request,
    is_walking_distance_request,
    select_trigger,
)
from careconnect_api.conversation_context import (
    remember_trivia_context,
    resolve_followup_question,
    trivia_context_active,
)
from careconnect_api.conversation_context import clear_conversation_context, is_contextual_followup
from careconnect_api.conversation_triggers import evaluate_conversation_turn
from careconnect_api.models import AiAgent, AiDevice, CcBridgingcareCompanionMap, SysUser
from careconnect_api.portal_information_mock import reset_mock, set_mock_mode
from careconnect_api.portal_information_speech import DISTANCE_UNAVAILABLE_SPEECH
from tests.portal_auth_helpers import enable_authorized_mock_portal
from tests.test_conversational_continuity import _assign_live_bio_watch, _assign_live_calendar
from tests.test_conversational_portal_corrections import MAC, SOLID, _assign_conversational

# Exact recognized speech from Ted's 11:12 AM CST conversation after 9cb0bd7.
TED_TURNS = (
    "Betty, are you online?",
    "Can you connect to my portal?",
    "How is my blood pressure?",
    "Is that okay, how am I doing?",
    "How far have I walked today so far?",
    "Is that good, should I do more?",
    "How.",
    "What's the weather like?",
    "Should I walk outside, would that be good today or should I wear a coat?",
    "Says it's foggy, should I wear a coat?",
    "You want to play trirevia with me?",
    "Well要。",
    "I want to play Tvio.",
    "Can you.",
    "Do we have any appointments to?",
    "Cool.",
    "What's the schedule?",
)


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
    db_session.add(AiDevice(id="dev-betty", mac_address=MAC, agent_id=SOLID))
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


def test_ted_followups_and_signage_phrases_are_classified():
    assert is_contextual_followup("Is that okay, how am I doing?") is True
    assert is_contextual_followup("Is that good, should I do more?") is True
    assert is_contextual_followup("How am I doing?") is False
    assert is_contextual_followup("Should I do more?") is False
    assert is_health_information_request("Let me see my heart rate.") is True
    assert is_calendar_display_request("When can I see my appointment?") is False
    assert is_ambiguous_schedule_question("When can I see my appointment?") is True
    assert is_calendar_display_request("Did you see my appointment?") is False
    assert is_ambiguous_schedule_question("Did you see my appointment?") is True
    assert is_calendar_display_request("Let me see my calendar.") is True
    assert is_calendar_display_request("See my calendar.") is True
    assert is_calendar_display_request("I want to see my schedule.") is True
    assert is_calendar_display_request("I see my appointment is tomorrow.") is False
    assert is_calendar_display_request("I see today's schedule.") is False
    assert is_calendar_display_request("See today's schedule.") is True
    assert is_calendar_display_request("See you at my appointment.") is False
    assert is_symptom_statement("Pressure in my chest.") is True
    assert is_health_information_request("Pressure in my chest.") is False
    better_week = resolve_followup_question(
        "Is that better this week?",
        {"measurement": "bloodPressure"},
    )
    assert "better" in better_week
    assert "this week" in better_week
    both_weeks = resolve_followup_question(
        "How does that compare this week to last week?",
        {"measurement": "bloodPressure"},
    )
    assert "this week" in both_weeks
    assert "last week" in both_weeks
    this_week = resolve_followup_question(
        "How does that compare this week?",
        {"measurement": "bloodPressure"},
    )
    assert "this week" in this_week
    assert "last week" not in this_week
    assert is_calendar_display_request("What's my medication schedule?") is False
    assert is_ambiguous_schedule_question("What's my medication schedule?") is False
    assert is_calendar_display_request("Show the bus schedule.") is False
    assert is_calendar_display_request("Show my schedule on the TV.") is True
    assert is_ambiguous_schedule_question("Have we any appointments today?") is True
    assert is_ambiguous_schedule_question("Have an appointment today.") is False
    assert is_contextual_followup("How am I doing okay?", allow_wellness=True) is True
    assert is_contextual_followup("How's that?") is True
    assert is_trivia_request("Don't play trivia.") is False
    assert is_trivia_request("Don't play trirevia.") is False
    assert is_trivia_request("I want to watch Tvio.", trivia_context=True) is False
    assert is_ambiguous_schedule_question("I have an appointment.") is False
    assert is_contextual_followup("How am I doing?", allow_wellness=True) is True
    assert is_contextual_followup("How am I doing on steps?", allow_wellness=True) is False
    today = resolve_followup_question("Is that good today?", {"measurement": "bloodPressure"})
    assert "today" in today
    distance_follow = resolve_followup_question(
        "Is that good, should I do more?",
        {"measurement": "distance"},
    )
    assert is_walking_distance_request(distance_follow) is True
    assert is_trivia_request("Let's play trivia.") is True
    assert is_trivia_request("Do you want to play trivia with me?") is True
    assert is_trivia_request("I want to play trivia.") is True
    assert is_trivia_request("Show me today's trivia.") is True
    assert is_trivia_request("You want to play trirevia with me?") is True
    assert is_trivia_request("I want to play Tvio.") is False
    assert is_trivia_request("I want to play Tvio.", trivia_context=True) is True
    assert is_trivia_request("I want to watch Tvio.") is False
    assert is_calendar_display_request("Show me my schedule.") is True
    assert is_calendar_display_request("Display my appointments.") is True
    assert is_calendar_display_request("Let me see my calendar.") is True
    assert is_calendar_display_request("What's on my schedule today?") is False
    assert is_ambiguous_schedule_question("What's on my schedule today?") is True
    assert is_ambiguous_schedule_question("What's the schedule?") is True
    assert is_ambiguous_schedule_question("Do we have any appointments to?") is True
    assert is_walking_distance_request("How many steps have I taken?") is False
    assert is_walking_distance_request("How far have I walked?") is True
    assert is_walking_distance_request("How far have I walked today so far?") is True
    assert TED_TURNS[3] == "Is that okay, how am I doing?"


@pytest.mark.asyncio
async def test_ted_continuous_conversation_trivia_schedule_and_followup(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    captured: list[dict] = []

    async def _capture(payload, transport=None, timeout_s=None):
        captured.append(dict(payload))
        from careconnect_api.portal_information_mock import mock_portal_information

        return await mock_portal_information(payload)

    monkeypatch.setattr("careconnect_api.portal_information_request.post_portal_information", _capture)
    await _assign_live_bio_watch(client, admin_token)
    await _assign_live_calendar(client, admin_token)
    await _assign_conversational(client, admin_token, SOLID)

    session = "sess-ted-intelligence"
    pressure = await evaluate_conversation_turn(
        db_session,
        utterance="How is my blood pressure?",
        agent_id=SOLID,
        session_id=session,
        device_mac=MAC,
    )
    assert pressure["handled"] is True
    assert "120 over 80" in (pressure.get("spokenResponse") or "")

    follow = await evaluate_conversation_turn(
        db_session,
        utterance="Is that okay, how am I doing?",
        agent_id=SOLID,
        session_id=session,
        device_mac=MAC,
    )
    assert follow["handled"] is True
    assert "blood pressure" in captured[-1]["question"].casefold()
    assert "okay" not in (follow.get("spokenResponse") or "").casefold()
    assert "120 over 80" in (follow.get("spokenResponse") or "")

    walked = await evaluate_conversation_turn(
        db_session,
        utterance="How far have I walked today so far?",
        agent_id=SOLID,
        session_id=session,
        device_mac=MAC,
    )
    assert walked["handled"] is True
    assert captured[-1]["question"] == "How far have I walked today so far?"
    assert captured[-1]["requestMode"] == "conversational"
    assert captured[-1]["metric"] == "distance"
    assert captured[-1]["period"] == "today"
    assert "metricHint" not in captured[-1]
    assert "walking distance" in (walked.get("spokenResponse") or "").casefold()
    assert "1101" not in (walked.get("spokenResponse") or "")

    more = await evaluate_conversation_turn(
        db_session,
        utterance="Is that good, should I do more?",
        agent_id=SOLID,
        session_id=session,
        device_mac=MAC,
    )
    assert more["handled"] is True
    assert "walking distance" in captured[-1]["question"].casefold()
    assert "okay" not in (more.get("spokenResponse") or "").casefold()

    weather = await evaluate_conversation_turn(
        db_session,
        utterance="What's the weather like?",
        agent_id=SOLID,
        session_id=session,
        device_mac=MAC,
        dry_run=True,
    )
    assert weather["trigger"]["name"] == "Weather Trigger"
    assert (weather.get("arguments") or {}).get("zone") == "Weather"

    trivia = await evaluate_conversation_turn(
        db_session,
        utterance="You want to play trirevia with me?",
        agent_id=SOLID,
        session_id=session,
        device_mac=MAC,
        dry_run=True,
    )
    assert trivia["matched"] is True
    assert trivia["trigger"]["name"] == "Trivia Game"
    assert trivia["command"] == "nexus_show_zone"
    assert (trivia.get("arguments") or {}).get("zone") == "Trivia"

    tvio = await evaluate_conversation_turn(
        db_session,
        utterance="I want to play Tvio.",
        agent_id=SOLID,
        session_id=session,
        device_mac=MAC,
        dry_run=True,
    )
    assert tvio["matched"] is True
    assert tvio["trigger"]["name"] == "Trivia Game"
    assert (tvio.get("arguments") or {}).get("zone") == "Trivia"

    isolated = await evaluate_conversation_turn(
        db_session,
        utterance="I want to play Tvio.",
        agent_id=SOLID,
        session_id="sess-other-tvio",
        device_mac=MAC,
        dry_run=True,
    )
    assert isolated["matched"] is False

    for utterance in (
        "Let's play trivia.",
        "Do you want to play trivia with me?",
        "I want to play trivia.",
        "Show me today's trivia.",
        "Show me my schedule.",
        "Display my appointments.",
        "Let me see my calendar.",
    ):
        hit = await evaluate_conversation_turn(
            db_session,
            utterance=utterance,
            agent_id=SOLID,
            session_id=f"sess-{utterance}",
            device_mac=MAC,
            dry_run=True,
        )
        assert hit["matched"] is True, utterance
        assert hit["command"] == "nexus_show_zone"
        zone = (hit.get("arguments") or {}).get("zone")
        if "trivia" in utterance.casefold():
            assert zone == "Trivia"
            assert hit["handled"] is True
        else:
            assert zone == "Calendar"
            assert hit["handled"] is True

    for utterance in (
        "What's on my schedule today?",
        "Do we have any appointments to?",
        "What's the schedule?",
    ):
        hit = await evaluate_conversation_turn(
            db_session,
            utterance=utterance,
            agent_id=SOLID,
            session_id=f"sess-ask-{utterance}",
            device_mac=MAC,
            dry_run=True,
        )
        assert hit["matched"] is True, utterance
        assert hit["trigger"]["name"] == "Calendar Display"
        assert (hit.get("arguments") or {}).get("zone") == "Calendar"
        assert hit["handled"] is False
        assert hit["reason"] == "calendar_display_and_speak"


@pytest.mark.asyncio
async def test_steps_question_stays_steps_and_missing_distance_is_explained(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    captured: list[dict] = []

    async def _capture(payload, transport=None, timeout_s=None):
        captured.append(dict(payload))
        if payload.get("metric") == "distance":
            return 200, {
                "schemaVersion": "1.0",
                "requestId": payload["requestId"],
                "correlationId": payload["correlationId"],
                "accountId": payload["accountId"],
                "clientId": payload["clientId"],
                "informationType": payload["informationType"],
                "status": "ok",
                "generatedAt": payload["generatedAt"],
                "spoken": "Your watch recorded 1101 steps today.",
                "facts": {
                    "requestMode": "conversational",
                    "interpretedIntent": "historical",
                    "metrics": [{"metric": "steps", "latest": 1101, "unit": "steps"}],
                    "aiInvoked": False,
                },
                "error": None,
            }, None
        from careconnect_api.portal_information_mock import mock_portal_information

        return await mock_portal_information(payload)

    monkeypatch.setattr("careconnect_api.portal_information_request.post_portal_information", _capture)
    await _assign_conversational(client, admin_token, SOLID)
    steps = await evaluate_conversation_turn(
        db_session,
        utterance="How many steps have I taken?",
        agent_id=SOLID,
        session_id="sess-steps",
        device_mac=MAC,
    )
    assert steps["handled"] is True
    assert captured[-1]["question"] == "How many steps have I taken?"
    assert captured[-1].get("metric") in {None, "steps"}
    assert "distance" not in (steps.get("spokenResponse") or "").casefold()

    walked = await evaluate_conversation_turn(
        db_session,
        utterance="How far have I walked?",
        agent_id=SOLID,
        session_id="sess-distance-missing",
        device_mac=MAC,
    )
    assert captured[-1]["metric"] == "distance"
    assert walked["spokenResponse"] == DISTANCE_UNAVAILABLE_SPEECH
    assert "1101" not in (walked.get("spokenResponse") or "")
    assert "recorded 1101" not in (walked.get("spokenResponse") or "").casefold()


@pytest.mark.asyncio
async def test_bugbot_guards_negation_cooldown_and_distance_followup(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    captured: list[dict] = []

    async def _capture(payload, transport=None, timeout_s=None):
        captured.append(dict(payload))
        if payload.get("metric") == "distance":
            return 200, {
                "schemaVersion": "1.0",
                "requestId": payload["requestId"],
                "correlationId": payload["correlationId"],
                "accountId": payload["accountId"],
                "clientId": payload["clientId"],
                "informationType": payload["informationType"],
                "status": "ok",
                "generatedAt": payload["generatedAt"],
                "spoken": "Your watch recorded 1101 steps today.",
                "facts": {
                    "requestMode": "conversational",
                    "interpretedIntent": "historical",
                    "metrics": [{"metric": "steps", "latest": 1101, "unit": "steps"}],
                    "aiInvoked": False,
                },
                "error": None,
            }, None
        from careconnect_api.portal_information_mock import mock_portal_information

        return await mock_portal_information(payload)

    async def _fake_execute(command, arguments, mac=None, dry_run=False, approved=None):
        return {"apiAccepted": True, "playerExecuted": None, "dryRun": dry_run, "command": command}

    monkeypatch.setattr("careconnect_api.portal_information_request.post_portal_information", _capture)
    monkeypatch.setattr("careconnect_api.command_trigger.execute_revel_command", _fake_execute)
    await _assign_live_bio_watch(client, admin_token)
    await _assign_live_calendar(client, admin_token)
    await _assign_conversational(client, admin_token, SOLID)

    heart = await evaluate_conversation_turn(
        db_session,
        utterance="Let me see my heart rate.",
        agent_id=SOLID,
        session_id="sess-heart-see",
        device_mac=MAC,
    )
    assert heart["handled"] is True
    assert "heart" in captured[-1]["question"].casefold()

    ordinary = await evaluate_conversation_turn(
        db_session,
        utterance="How am I doing?",
        agent_id=SOLID,
        session_id="sess-ordinary",
        device_mac=MAC,
        dry_run=True,
    )
    assert ordinary.get("reason") != "followup_needs_context"
    assert ordinary.get("handled") is not True or "Which measurement" not in (ordinary.get("spokenResponse") or "")

    for utterance in ("Don't play trivia.", "Don't show my appointments.", "What's my medication schedule?", "Show the bus schedule."):
        miss = await evaluate_conversation_turn(
            db_session,
            utterance=utterance,
            agent_id=SOLID,
            session_id=f"sess-miss-{utterance}",
            device_mac=MAC,
            dry_run=True,
        )
        zone = ((miss.get("arguments") or {}).get("zone") or "")
        assert zone not in {"Trivia", "Calendar"}, utterance

    see = await evaluate_conversation_turn(
        db_session,
        utterance="When can I see my appointment?",
        agent_id=SOLID,
        session_id="sess-see-appt",
        device_mac=MAC,
        dry_run=True,
    )
    assert see["handled"] is False
    assert see["reason"] == "calendar_display_and_speak"

    first = await evaluate_conversation_turn(
        db_session,
        utterance="What's on my schedule today?",
        agent_id=SOLID,
        session_id="sess-cool",
        device_mac=MAC,
    )
    second = await evaluate_conversation_turn(
        db_session,
        utterance="What's the schedule?",
        agent_id=SOLID,
        session_id="sess-cool",
        device_mac=MAC,
    )
    assert first["reason"] == "calendar_display_and_speak"
    assert first["handled"] is False
    assert second["reason"] == "calendar_display_and_speak"
    assert second["handled"] is False

    walked = await evaluate_conversation_turn(
        db_session,
        utterance="How far have I walked?",
        agent_id=SOLID,
        session_id="sess-distance-follow",
        device_mac=MAC,
    )
    assert walked["spokenResponse"] == DISTANCE_UNAVAILABLE_SPEECH
    more = await evaluate_conversation_turn(
        db_session,
        utterance="Is that good, should I do more?",
        agent_id=SOLID,
        session_id="sess-distance-follow",
        device_mac=MAC,
    )
    assert captured[-1]["metric"] == "distance"
    assert more["spokenResponse"] == DISTANCE_UNAVAILABLE_SPEECH
    assert "1101" not in (more.get("spokenResponse") or "")

    remember_trivia_context(SOLID, "sess-keep")
    clear_conversation_context(SOLID, None)
    assert trivia_context_active(SOLID, "sess-keep") is True
    calendar_triggers = [
        {
            "id": "cal",
            "name": "Calendar Display",
            "enabled": True,
            "matchingMethod": "keyword",
            "phrases": ["appointment", "appointments"],
            "commandName": "nexus_show_zone",
            "arguments": {"zone": "Calendar"},
            "libraryType": "device_interaction",
        }
    ]
    assert select_trigger("Don't show my appointments.", calendar_triggers)["matched"] is False
    assert select_trigger("Don't show my schedule please right now thanks a lot", calendar_triggers)["matched"] is False
    later = select_trigger(
        "Don't play trivia. I want to know the weather outside right now please.",
        [
            {
                "id": "trivia",
                "name": "Trivia Game",
                "enabled": True,
                "matchingMethod": "keyword",
                "phrases": ["trivia"],
                "commandName": "nexus_show_zone",
                "arguments": {"zone": "Trivia"},
                "libraryType": "device_interaction",
            },
            {
                "id": "weather",
                "name": "Weather Trigger",
                "enabled": True,
                "matchingMethod": "keyword",
                "phrases": ["weather"],
                "commandName": "nexus_show_zone",
                "arguments": {"zone": "Weather"},
                "libraryType": "device_interaction",
            },
        ],
    )
    assert later["matched"] is True
    assert later["trigger"]["name"] == "Weather Trigger"

    asked = await evaluate_conversation_turn(
        db_session,
        utterance="What's my heart rate and blood pressure?",
        agent_id=SOLID,
        session_id="sess-clarify",
        device_mac=MAC,
    )
    assert asked["spokenResponse"]
    assert "Which measurement" in (asked.get("spokenResponse") or "")
    answered = await evaluate_conversation_turn(
        db_session,
        utterance="Blood pressure.",
        agent_id=SOLID,
        session_id="sess-clarify",
        device_mac=MAC,
    )
    assert answered["handled"] is True
    assert "blood pressure" in captured[-1]["question"].casefold()
    assert "120 over 80" in (answered.get("spokenResponse") or "")


def test_bugbot_refusal_scope_keeps_the_asked_request():
    calendar_triggers = [
        {
            "id": "cal",
            "name": "Calendar Display",
            "enabled": True,
            "matchingMethod": "keyword",
            "phrases": ["appointment", "appointments"],
            "commandName": "nexus_show_zone",
            "arguments": {"zone": "Calendar"},
            "libraryType": "device_interaction",
        },
        {
            "id": "trivia",
            "name": "Trivia Game",
            "enabled": True,
            "matchingMethod": "keyword",
            "phrases": ["trivia"],
            "commandName": "nexus_show_zone",
            "arguments": {"zone": "Trivia"},
            "libraryType": "device_interaction",
        },
    ]
    heart = [
        {
            "id": "hr",
            "name": "Latest heart rate",
            "enabled": True,
            "matchingMethod": "keyword",
            "phrases": ["heart rate"],
            "libraryType": "care_wellness",
            "actions": [
                {
                    "type": "portal_information_request",
                    "requestMode": "conversational",
                    "informationType": "latest_sensor_measurement",
                }
            ],
        }
    ]
    mixed = select_trigger("Show my calendar. Don't play trivia.", calendar_triggers)
    assert mixed["matched"] is True
    assert mixed["trigger"]["arguments"]["zone"] == "Calendar"
    assert select_trigger("Don't play trivia. Show my calendar.", calendar_triggers)["trigger"]["arguments"]["zone"] == "Calendar"
    assert select_trigger("Show my calendar. Don't.", calendar_triggers)["matched"] is False
    assert select_trigger("Show my schedule, no problem.", calendar_triggers)["matched"] is True
    assert select_trigger("Show my calendar, not sure.", calendar_triggers)["matched"] is True
    assert select_trigger("See my calendar.", calendar_triggers)["matched"] is True
    assert select_trigger("I want to see my schedule.", calendar_triggers)["matched"] is True
    assert select_trigger("Don't play trivia. See my calendar.", calendar_triggers)["matched"] is True
    assert is_calendar_display_request("I see my appointment is tomorrow.") is False
    assert select_trigger("I don't want to see my schedule.", calendar_triggers)["matched"] is False
    assert is_health_information_request("No problem, how is my heart this morning?") is True
    assert select_trigger("No problem, what's my heart rate?", heart)["matched"] is True
    assert select_trigger("Not sure, no, the problem is heart rate?", heart)["matched"] is False
    assert select_trigger("Don't tell me my heart rate.", heart)["matched"] is False
    why_schedule = select_trigger("Why not tell me my schedule?", calendar_triggers)
    assert why_schedule["matched"] is True
    assert why_schedule["trigger"]["arguments"]["zone"] == "Calendar"
    assert select_trigger("Don't tell me my schedule.", calendar_triggers)["matched"] is False
    assert select_trigger("I see today's schedule.", calendar_triggers)["matched"] is False
    assert select_trigger("See today's schedule.", calendar_triggers)["matched"] is True


@pytest.mark.asyncio
async def test_clarification_accepts_no_blood_pressure_and_failed_portal_keeps_trivia(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    captured: list[dict] = []

    async def _capture(payload, transport=None, timeout_s=None):
        captured.append(dict(payload))
        from careconnect_api.portal_information_mock import mock_portal_information

        return await mock_portal_information(payload)

    monkeypatch.setattr("careconnect_api.portal_information_request.post_portal_information", _capture)
    await _assign_live_bio_watch(client, admin_token)
    await _assign_live_calendar(client, admin_token)
    await _assign_conversational(client, admin_token, SOLID)

    asked = await evaluate_conversation_turn(
        db_session,
        utterance="What's my heart rate and blood pressure?",
        agent_id=SOLID,
        session_id="sess-clarify-no",
        device_mac=MAC,
    )
    assert "Which measurement" in (asked.get("spokenResponse") or "")
    answered = await evaluate_conversation_turn(
        db_session,
        utterance="No, blood pressure.",
        agent_id=SOLID,
        session_id="sess-clarify-no",
        device_mac=MAC,
    )
    assert answered["handled"] is True
    assert "blood pressure" in captured[-1]["question"].casefold()
    assert "120 over 80" in (answered.get("spokenResponse") or "")

    asked_again = await evaluate_conversation_turn(
        db_session,
        utterance="What's my heart rate and blood pressure?",
        agent_id=SOLID,
        session_id="sess-clarify-not",
        device_mac=MAC,
    )
    assert "Which measurement" in (asked_again.get("spokenResponse") or "")
    before = len(captured)
    declined = await evaluate_conversation_turn(
        db_session,
        utterance="Not blood pressure.",
        agent_id=SOLID,
        session_id="sess-clarify-not",
        device_mac=MAC,
    )
    assert len(captured) == before
    assert "120 over 80" not in (declined.get("spokenResponse") or "")

    _LAST_FIRE.clear()
    asked_choice = await evaluate_conversation_turn(
        db_session,
        utterance="What's my heart rate and blood pressure?",
        agent_id=SOLID,
        session_id="sess-clarify-choice",
        device_mac=MAC,
    )
    assert "Which measurement" in (asked_choice.get("spokenResponse") or "")
    chosen = await evaluate_conversation_turn(
        db_session,
        utterance="No, the blood pressure.",
        agent_id=SOLID,
        session_id="sess-clarify-choice",
        device_mac=MAC,
    )
    assert chosen["handled"] is True
    assert "blood pressure" in captured[-1]["question"].casefold()
    assert "120 over 80" in (chosen.get("spokenResponse") or "")

    asked_alias = await evaluate_conversation_turn(
        db_session,
        utterance="What's my heart rate and blood pressure?",
        agent_id=SOLID,
        session_id="sess-clarify-alias",
        device_mac=MAC,
    )
    assert "Which measurement" in (asked_alias.get("spokenResponse") or "")
    before_alias = len(captured)
    declined_alias = await evaluate_conversation_turn(
        db_session,
        utterance="Not spo2.",
        agent_id=SOLID,
        session_id="sess-clarify-alias",
        device_mac=MAC,
    )
    assert len(captured) == before_alias
    assert declined_alias.get("handled") is not True or "oxygen" not in (declined_alias.get("spokenResponse") or "").casefold()

    trivia = await evaluate_conversation_turn(
        db_session,
        utterance="Let's play trivia.",
        agent_id=SOLID,
        session_id="sess-trivia-keep",
        device_mac=MAC,
        dry_run=True,
    )
    assert trivia["matched"] is True
    assert trivia_context_active(SOLID, "sess-trivia-keep") is True
    set_mock_mode("unauthorized")
    failed = await evaluate_conversation_turn(
        db_session,
        utterance="How is my blood pressure?",
        agent_id=SOLID,
        session_id="sess-trivia-keep",
        device_mac=MAC,
    )
    assert failed["spokenResponse"] == "I cannot retrieve that portal information."
    assert trivia_context_active(SOLID, "sess-trivia-keep") is True
    tvio = await evaluate_conversation_turn(
        db_session,
        utterance="I want to play Tvio.",
        agent_id=SOLID,
        session_id="sess-trivia-keep",
        device_mac=MAC,
        dry_run=True,
    )
    assert tvio["matched"] is True
    assert tvio["trigger"]["name"] == "Trivia Game"

    reset_mock()
    _LAST_FIRE.clear()
    pressure = await evaluate_conversation_turn(
        db_session,
        utterance="How is my blood pressure?",
        agent_id=SOLID,
        session_id="sess-failed-follow",
        device_mac=MAC,
    )
    assert "120 over 80" in (pressure.get("spokenResponse") or "")
    set_mock_mode("unavailable")
    missed = await evaluate_conversation_turn(
        db_session,
        utterance="How is my heart rate?",
        agent_id=SOLID,
        session_id="sess-failed-follow",
        device_mac=MAC,
    )
    assert "120 over 80" not in (missed.get("spokenResponse") or "")
    follow = await evaluate_conversation_turn(
        db_session,
        utterance="How is that?",
        agent_id=SOLID,
        session_id="sess-failed-follow",
        device_mac=MAC,
    )
    assert follow.get("reason") == "followup_needs_context"
    assert "120 over 80" not in (follow.get("spokenResponse") or "")


@pytest.mark.asyncio
async def test_bounded_calendar_symptom_and_comparison_guards(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    captured: list[dict] = []

    async def _capture(payload, transport=None, timeout_s=None):
        captured.append(dict(payload))
        from careconnect_api.portal_information_mock import mock_portal_information

        return await mock_portal_information(payload)

    async def _fake_execute(command, arguments, mac=None, dry_run=False, approved=None):
        return {"apiAccepted": True, "playerExecuted": None, "dryRun": dry_run, "command": command}

    monkeypatch.setattr("careconnect_api.portal_information_request.post_portal_information", _capture)
    monkeypatch.setattr("careconnect_api.command_trigger.execute_revel_command", _fake_execute)
    await _assign_live_bio_watch(client, admin_token)
    await _assign_live_calendar(client, admin_token)
    await _assign_conversational(client, admin_token, SOLID)

    seen = await evaluate_conversation_turn(
        db_session,
        utterance="I see today's schedule.",
        agent_id=SOLID,
        session_id="sess-see-statement",
        device_mac=MAC,
        dry_run=True,
    )
    assert ((seen.get("arguments") or {}).get("zone") or "") != "Calendar"

    asked = await evaluate_conversation_turn(
        db_session,
        utterance="What's my heart rate and blood pressure?",
        agent_id=SOLID,
        session_id="sess-chest",
        device_mac=MAC,
    )
    assert "Which measurement" in (asked.get("spokenResponse") or "")
    before = len(captured)
    chest = await evaluate_conversation_turn(
        db_session,
        utterance="Pressure in my chest.",
        agent_id=SOLID,
        session_id="sess-chest",
        device_mac=MAC,
    )
    assert len(captured) == before
    assert "blood pressure" not in (chest.get("spokenResponse") or "").casefold()
    assert "120 over 80" not in (chest.get("spokenResponse") or "")

    pressure = await evaluate_conversation_turn(
        db_session,
        utterance="How is my blood pressure?",
        agent_id=SOLID,
        session_id="sess-compare",
        device_mac=MAC,
    )
    assert "120 over 80" in (pressure.get("spokenResponse") or "")
    before = len(captured)
    better = await evaluate_conversation_turn(
        db_session,
        utterance="Is that better yesterday?",
        agent_id=SOLID,
        session_id="sess-compare",
        device_mac=MAC,
    )
    assert len(captured) == before
    assert better.get("reason") == "comparison_needs_clarification"
    assert "compare" in (better.get("spokenResponse") or "").casefold()
    compared = await evaluate_conversation_turn(
        db_session,
        utterance="How does that compare to last week?",
        agent_id=SOLID,
        session_id="sess-compare",
        device_mac=MAC,
    )
    assert "compare" in captured[-1]["question"].casefold()
    assert "last week" in captured[-1]["question"].casefold()
    assert "blood pressure" in (compared.get("spokenResponse") or "").casefold()
