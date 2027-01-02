"""First Encounter grounding stays fail-open and does not start on empty input."""
from core.first_encounter_grounding import ground_first_encounter_messages


PERSONA = "You are a companion."


def test_inactive_encounter_does_not_change_messages():
    messages = [{"role": "system", "content": PERSONA}]
    out, meta = ground_first_encounter_messages(
        mac="aa:bb",
        query="hello",
        messages=messages,
        prepare=lambda mac, query: {"active": False, "reason": "completed", "status": "completed"},
    )
    assert out == messages
    assert meta["applied"] is False


def test_active_encounter_appends_guidance_without_rewriting_persona():
    messages = [{"role": "system", "content": PERSONA}]
    out, meta = ground_first_encounter_messages(
        mac="aa:bb",
        query="hello",
        messages=messages,
        prepare=lambda mac, query: {
            "active": True,
            "status": "in_progress",
            "instructions": "First Encounter guidance:\nHello! I'm Betty.",
        },
    )
    assert meta["applied"] is True
    assert out[0]["content"].startswith(PERSONA)
    assert "First Encounter guidance" in out[0]["content"]
