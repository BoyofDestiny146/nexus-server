"""Betty stability corrections: matching, failed assessments, resident speech."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from careconnect_api.assessment_status import assessment_completed, public_status
from careconnect_api.command_trigger_match import phrase_matches, select_trigger
from careconnect_api.models import AiAgent, AiAgentChatHistory, AiMedicalAssessment
from careconnect_api.resident_speech import looks_like_provider_error, safe_resident_text
from careconnect_api.triage.runner import TriageResult, run_for_agent

OXYGEN = {
    "id": 17,
    "name": "Blood oxygen",
    "enabled": True,
    "matchingMethod": "keyword",
    "phrases": ["What is my blood oxygen?"],
    "priority": 0,
    "commandName": "portal_information_request",
    "arguments": {"metric": "spo2"},
}
PRESSURE = {
    "id": 16,
    "name": "Blood pressure",
    "enabled": True,
    "matchingMethod": "keyword",
    "phrases": ["What was my last blood pressure?"],
    "priority": 0,
    "commandName": "portal_information_request",
    "arguments": {"metric": "bloodPressure"},
}
EXACT = {
    "id": 3,
    "name": "Exact oxygen",
    "enabled": True,
    "matchingMethod": "exact",
    "phrases": ["What is my blood oxygen?"],
    "priority": 0,
    "commandName": "portal_information_request",
    "arguments": {"metric": "spo2"},
}


@pytest.mark.parametrize(
    "utterance",
    [
        "What's my oxygen level?",
        "How is my oxygen?",
        "What is my blood oxygen?",
        "What's my O2?",
        "What is my oxygen saturation?",
        "What is my SpO2?",
    ],
)
def test_natural_oxygen_variations_match_blood_oxygen(utterance: str):
    matched, negated = phrase_matches(utterance, "What is my blood oxygen?", "keyword")
    assert matched is True
    assert negated is False
    chosen = select_trigger(utterance, [OXYGEN, PRESSURE])
    assert chosen["matched"] is True
    assert chosen["trigger"]["name"] == "Blood oxygen"


@pytest.mark.parametrize(
    "utterance,phrase,name",
    [
        ("What's my heart rate?", "What is my heart rate?", "Heart rate"),
        ("How is my pulse?", "What is my heart rate?", "Heart rate"),
        ("What's my current blood pressure?", "What was my last blood pressure?", "Blood pressure"),
        ("What's my skin temperature?", "What was my skin temperature?", "Skin temperature"),
        ("What's my HRV?", "What is my heart rate variability?", "HRV"),
        ("How much did I sleep?", "How much sleep was recorded?", "Sleep"),
        ("Who are my caregivers?", "Who are my assigned caregivers?", "Caregivers"),
        ("What's the room temperature?", "What is the room temperature?", "Room temperature"),
        ("Was there movement?", "Was movement recorded?", "Movement"),
        ("What's the sensor battery level?", "What is the sensor battery level?", "Sensor battery"),
    ],
)
def test_other_portal_measurement_variations(utterance: str, phrase: str, name: str):
    trigger = {
        "id": 40,
        "name": name,
        "enabled": True,
        "matchingMethod": "keyword",
        "phrases": [phrase],
        "priority": 0,
        "commandName": "portal_information_request",
        "arguments": {"metric": name},
    }
    chosen = select_trigger(utterance, [trigger])
    assert chosen["matched"] is True
    assert chosen["trigger"]["name"] == name


def test_other_portal_variations_and_exact_preserved():
    chosen = select_trigger("What's my current blood pressure?", [OXYGEN, PRESSURE])
    assert chosen["trigger"]["name"] == "Blood pressure"
    steps = select_trigger(
        "Do you know how many steps I took so far today?",
        [
            {
                "id": 8,
                "name": "Steps",
                "enabled": True,
                "matchingMethod": "keyword",
                "phrases": ["How many steps have I taken?"],
                "priority": 0,
                "commandName": "portal_information_request",
                "arguments": {"metric": "steps"},
            }
        ],
    )
    assert steps["matched"] is True
    exact, _ = phrase_matches("What's my oxygen level?", "What is my blood oxygen?", "exact")
    assert exact is False
    kept, _ = phrase_matches("What is my blood oxygen?", "What is my blood oxygen?", "exact")
    assert kept is True


def test_negated_ambiguous_and_unrelated_questions_do_not_match():
    denied = select_trigger("I don't want my oxygen level. What's my oxygen level?", [OXYGEN])
    assert denied["matched"] is False
    assert denied["reason"] == "negated"
    both = select_trigger("What's my oxygen level and blood pressure?", [OXYGEN, PRESSURE])
    assert both["matched"] is False
    assert both["ambiguous"] is True
    repeated = select_trigger("What's my oxygen level and what's my blood pressure?", [OXYGEN, PRESSURE])
    assert repeated["matched"] is False
    assert repeated["ambiguous"] is True
    unrelated = select_trigger("What's the temperature outside?", [OXYGEN, PRESSURE])
    assert unrelated["matched"] is False
    battery = select_trigger(
        "What's my battery level?",
        [
            {
                "id": 9,
                "name": "Sensor battery",
                "enabled": True,
                "matchingMethod": "keyword",
                "phrases": ["What is the sensor battery level?"],
                "priority": 0,
                "commandName": "portal_information_request",
                "arguments": {"metric": "measure_battery"},
            }
        ],
    )
    assert battery["matched"] is False


def test_provider_error_text_is_not_resident_speech():
    raw = (
        "cdb9beadbbb293e85803c569b01bd37ed059d2715faa7bb405f31caa6', "
        "'type': 'api_error', 'param': None, 'code': None}}"
    )
    assert looks_like_provider_error(raw) is True
    spoken = safe_resident_text(raw)
    assert "api_error" not in spoken
    assert "cdb9bead" not in spoken
    assert spoken.startswith("I'm sorry")
    assert safe_resident_text("Your oxygen looks steady today.") == "Your oxygen looks steady today."


@pytest.mark.asyncio
async def test_failed_assessment_has_no_successful_risk(db_session: AsyncSession, monkeypatch):
    agent_id = "agentfailedassess000000000000001"
    db_session.add(AiAgent(id=agent_id, agent_name="Fail Case", chat_history_conf=0))
    db_session.add(
        AiAgentChatHistory(
            id=9001,
            agent_id=agent_id,
            session_id="s-fail",
            chat_type=1,
            content="I feel fine",
            created_at=datetime.now(),
        )
    )
    db_session.add(
        AiMedicalAssessment(
            id=9002,
            agent_id=agent_id,
            for_date=date.today(),
            risk_level="moderate",
            status="completed",
            confidence=Decimal("0.700"),
            concerns_json="[]",
            recommendations_json="[]",
            source_msg_count=1,
            llm_model="cc-llm",
            generated_at=datetime(2026, 12, 28, 8, 0, 0),
        )
    )
    await db_session.commit()

    async def _boom(_dialogue: str):
        raise RuntimeError("provider failed")

    monkeypatch.setattr("careconnect_api.triage.runner._invoke_llm", _boom)
    row = await run_for_agent(db_session, agent_id)
    assert row is not None
    assert row.status == "failed"
    assert row.risk_level is None
    assert row.confidence is None
    assert public_status(row) == "failed"
    assert assessment_completed(row) is False

    previous = (
        await db_session.execute(
            select(AiMedicalAssessment).where(AiMedicalAssessment.id == 9002)
        )
    ).scalar_one()
    assert previous.risk_level == "moderate"
    assert previous.generated_at == datetime(2026, 12, 28, 8, 0, 0)
    assert previous.status == "completed"


def test_parse_error_result_is_failed_not_low():
    result = TriageResult.parse_error("llm_call_failed: HTTPStatusError")
    assert result.status == "failed"
    assert result.risk_level is None
    assert result.confidence is None


def test_invalid_risk_level_is_failed_not_low():
    from careconnect_api.triage.runner import _parse_llm_json

    result = _parse_llm_json('{"risk_level":"unknown","confidence":0.9}')
    assert result.status == "failed"
    assert result.risk_level is None


def test_http_200_provider_error_body_is_not_an_assessment():
    from careconnect_api.triage.runner import _parse_llm_json

    raw = (
        "{'error': {'message': 'cuda', 'type': 'api_error', "
        "'param': None, 'code': None}}"
    )
    assert looks_like_provider_error(raw) is True
    # A body with no assessment object is a failed parse, not low risk.
    result = _parse_llm_json("no assessment json here")
    assert result.status == "failed"
    assert result.risk_level is None
