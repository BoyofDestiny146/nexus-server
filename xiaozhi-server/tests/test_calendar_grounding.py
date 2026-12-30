"""Calendar grounding for appointment questions. Fail-open. No iCal URL."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.calendar_grounding import (  # noqa: E402
    format_calendar_section,
    ground_calendar_messages,
    should_ground_calendar,
)

MAC = "80:45:6B:4D:5D:74"
QUERY = "Do I have any appointments today?"
PERSONA = "You are Betty, a warm companion."


def test_appointment_question_is_detected():
    assert should_ground_calendar(QUERY) is True
    assert should_ground_calendar("When is my next appointment?") is True
    assert should_ground_calendar("What is my next appointment?") is True
    assert should_ground_calendar("hello") is False


def test_disconnected_calendar_tells_agent_not_to_invent():
    section = format_calendar_section({"connected": False, "today": [], "upcoming": []})
    assert "not connected" in section.lower()
    assert "invent" in section.lower()


def test_today_events_are_grounded_without_url():
    captured = {}

    def lookup(mac: str):
        captured["mac"] = mac
        return {
            "connected": True,
            "today": [
                {
                    "title": "Afternoon Medication Reminder",
                    "start": "2026-12-27T16:00:00-06:00",
                    "allDay": False,
                    "description": "Take the afternoon dose.",
                }
            ],
            "upcoming": [],
        }

    messages = [
        {"role": "system", "content": PERSONA},
        {"role": "user", "content": QUERY},
    ]
    grounded, meta = ground_calendar_messages(
        mac=MAC,
        query=QUERY,
        messages=messages,
        lookup=lookup,
    )
    assert meta["grounding_applied"] is True
    assert captured["mac"] == MAC
    system = grounded[0]["content"]
    assert "Afternoon Medication Reminder" in system
    assert "calendar.google.com" not in system
    assert "private-" not in system
    assert PERSONA in system


def test_non_calendar_question_skips_lookup():
    def lookup(_mac: str):
        raise AssertionError("lookup should not run")

    messages = [{"role": "system", "content": PERSONA}]
    grounded, meta = ground_calendar_messages(
        mac=MAC,
        query="How are you?",
        messages=messages,
        lookup=lookup,
    )
    assert grounded == messages
    assert meta["skipped"] == "not_calendar"
