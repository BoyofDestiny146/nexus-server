"""Private Client Knowledge grounding stays bounded and fail-open."""
from core.private_knowledge_grounding import format_private_section, ground_private_messages


PERSONA = "You are a companion."


def test_denied_or_empty_payload_does_not_ground():
    messages = [{"role": "system", "content": PERSONA}]
    out, meta = ground_private_messages(
        mac="aa:bb",
        query="I'm bored",
        messages=messages,
        search=lambda mac, query, limit=3: {"allowed": False, "results": []},
    )
    assert out == messages
    assert meta["grounding_applied"] is False


def test_authorized_history_is_appended_without_changing_persona_prefix():
    messages = [{"role": "system", "content": PERSONA}]
    payload = {
        "allowed": True,
        "results": [
            {
                "category": "Interests & Hobbies",
                "title": "History",
                "content": "Client enjoys American history.",
            }
        ],
    }
    out, meta = ground_private_messages(
        mac="aa:bb",
        query="I'm bored",
        messages=messages,
        search=lambda mac, query, limit=3: payload,
    )
    assert meta["grounding_applied"] is True
    assert out[0]["content"].startswith(PERSONA)
    assert "American history" in out[0]["content"]
    assert "BridgingCare remains the source" in format_private_section(payload)
