"""CareConnect speak timeout regressions. Mocked HTTP only. No live TTS."""
from __future__ import annotations

import inspect
from pathlib import Path

import httpx
import pytest

from careconnect_api import xiaozhi_control
from careconnect_api.calendar_poller import deliver_occurrence
from careconnect_api.gcal_ical import CalendarOccurrence


ROOT = Path(__file__).resolve().parents[1]


def test_speak_timeouts_are_split_and_do_not_claim_playback():
    source = inspect.getsource(xiaozhi_control)
    assert "SPEAK_ACCEPT" in source or "ACCEPT_TIMEOUT" in source or "Timeout(" in source
    assert "physical playback" not in source.lower()
    timeout = getattr(xiaozhi_control, "_SPEAK_TIMEOUT_S", None)
    accept = getattr(xiaozhi_control, "_SPEAK_ACCEPT_TIMEOUT_S", None)
    transmission = getattr(xiaozhi_control, "_SPEAK_TRANSMISSION_TIMEOUT_S", None)
    assert accept is not None
    assert transmission is not None
    assert timeout is None or timeout >= transmission
    assert accept < transmission


@pytest.mark.asyncio
async def test_speak_timeout_after_accept_is_not_retryable_failure(monkeypatch):
    class BoomClient:
        def __init__(self, timeout=None):
            self.timeout = timeout

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, *args, **kwargs):
            raise httpx.ReadTimeout("transmission still running")

    monkeypatch.setattr(xiaozhi_control.httpx, "AsyncClient", BoomClient)
    result = await xiaozhi_control.notify_xiaozhi_speak(
        mac="e0:72:a1:db:36:40",
        device_id="watcher-e072a1db3640",
        text="Your appointment is tomorrow at 10:30 AM.",
    )
    assert result.get("spoken") == 0
    assert result.get("retry") is False or result.get("uncertain") is True
    assert result.get("ok") is False


@pytest.mark.asyncio
async def test_write_timeout_is_retryable_unaccepted_failure(monkeypatch):
    class BoomClient:
        def __init__(self, timeout=None):
            self.timeout = timeout

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, *args, **kwargs):
            raise httpx.WriteTimeout("request was not accepted")

    monkeypatch.setattr(xiaozhi_control.httpx, "AsyncClient", BoomClient)
    result = await xiaozhi_control.notify_xiaozhi_speak(
        mac="e0:72:a1:db:36:40",
        device_id="watcher-e072a1db3640",
        text="Your appointment is tomorrow at 10:30 AM.",
    )
    assert result.get("spoken") == 0
    assert result.get("accepted") is not True
    assert result.get("uncertain") is not True
    assert result.get("retry") is True


@pytest.mark.asyncio
async def test_pool_timeout_is_retryable_unaccepted_failure(monkeypatch):
    class BoomClient:
        def __init__(self, timeout=None):
            self.timeout = timeout

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, *args, **kwargs):
            raise httpx.PoolTimeout("connection pool wait expired")

    monkeypatch.setattr(xiaozhi_control.httpx, "AsyncClient", BoomClient)
    result = await xiaozhi_control.notify_xiaozhi_speak(
        mac="e0:72:a1:db:36:40",
        device_id="watcher-e072a1db3640",
        text="Your appointment is tomorrow at 10:30 AM.",
    )
    assert result.get("spoken") == 0
    assert result.get("accepted") is not True
    assert result.get("uncertain") is not True
    assert result.get("retry") is True


@pytest.mark.asyncio
async def test_calendar_retries_when_matched_watcher_refuses_speech(monkeypatch):
    calls = {"n": 0}

    async def speak(**kwargs):
        calls["n"] += 1
        return {
            "attempted": True,
            "ok": False,
            "spoken": 0,
            "accepted": False,
            "retry": True,
        }

    class Device:
        mac_address = "e0:72:a1:db:36:40"
        id = "watcher-e072a1db3640"

    async def bound(db, agent_id):
        return [Device()]

    monkeypatch.setattr("careconnect_api.calendar_poller.bound_watchers", bound)
    occ = CalendarOccurrence(
        provider="google",
        uid="evt-refuse",
        title="Clinic",
        description="",
        location="",
        start=__import__("datetime").datetime(2026, 12, 30, 16, 0),
        end=__import__("datetime").datetime(2026, 12, 30, 17, 0),
        all_day=False,
        recurring=False,
    )
    delivered = await deliver_occurrence(None, "agent-betty", occ, speak_fn=speak)
    assert calls["n"] == 1
    assert delivered is False


@pytest.mark.asyncio
async def test_calendar_does_not_treat_unaccepted_retry_false_as_delivered(monkeypatch):
    async def speak(**kwargs):
        return {
            "attempted": True,
            "ok": False,
            "spoken": 0,
            "accepted": False,
            "retry": False,
        }

    class Device:
        mac_address = "e0:72:a1:db:36:40"
        id = "watcher-e072a1db3640"

    async def bound(db, agent_id):
        return [Device()]

    monkeypatch.setattr("careconnect_api.calendar_poller.bound_watchers", bound)
    occ = CalendarOccurrence(
        provider="google",
        uid="evt-unaccepted",
        title="Clinic",
        description="",
        location="",
        start=__import__("datetime").datetime(2026, 12, 30, 16, 0),
        end=__import__("datetime").datetime(2026, 12, 30, 17, 0),
        all_day=False,
        recurring=False,
    )
    delivered = await deliver_occurrence(None, "agent-betty", occ, speak_fn=speak)
    assert delivered is False


@pytest.mark.asyncio
async def test_calendar_does_not_retry_interrupted_accepted_speech(monkeypatch):
    calls = {"n": 0}

    async def speak(**kwargs):
        calls["n"] += 1
        return {
            "attempted": True,
            "ok": False,
            "spoken": 0,
            "accepted": True,
            "retry": False,
        }

    class Device:
        mac_address = "e0:72:a1:db:36:40"
        id = "watcher-e072a1db3640"

    async def bound(db, agent_id):
        return [Device()]

    monkeypatch.setattr("careconnect_api.calendar_poller.bound_watchers", bound)
    occ = CalendarOccurrence(
        provider="google",
        uid="evt-interrupted",
        title="Clinic",
        description="",
        location="",
        start=__import__("datetime").datetime(2026, 12, 30, 16, 0),
        end=__import__("datetime").datetime(2026, 12, 30, 17, 0),
        all_day=False,
        recurring=False,
    )
    delivered = await deliver_occurrence(None, "agent-betty", occ, speak_fn=speak)
    assert calls["n"] == 1
    assert delivered is True


@pytest.mark.asyncio
async def test_calendar_does_not_treat_uncertain_timeout_as_unsent(monkeypatch):
    calls = {"n": 0}

    async def speak(**kwargs):
        calls["n"] += 1
        return {
            "attempted": True,
            "ok": False,
            "spoken": 0,
            "uncertain": True,
            "retry": False,
        }

    class Device:
        mac_address = "e0:72:a1:db:36:40"
        id = "watcher-e072a1db3640"

    async def bound(db, agent_id):
        return [Device()]

    monkeypatch.setattr("careconnect_api.calendar_poller.bound_watchers", bound)
    occ = CalendarOccurrence(
        provider="google",
        uid="evt-1",
        title="Clinic",
        description="",
        location="",
        start=__import__("datetime").datetime(2026, 12, 30, 16, 0),
        end=__import__("datetime").datetime(2026, 12, 30, 17, 0),
        all_day=False,
        recurring=False,
    )
    delivered = await deliver_occurrence(None, "agent-betty", occ, speak_fn=speak)
    assert calls["n"] == 1
    assert delivered is True
    source = inspect.getsource(deliver_occurrence)
    assert "retry" in source or "uncertain" in source


@pytest.mark.asyncio
async def test_xiaozhi_uncertain_speak_body_is_not_retryable(monkeypatch):
    class FakeResponse:
        status_code = 200

        def json(self):
            return {
                "ok": True,
                "spoken": 0,
                "accepted": True,
                "transmitting": False,
                "uncertain": True,
                "retry": False,
            }

    class OkClient:
        def __init__(self, timeout=None):
            self.timeout = timeout

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, *args, **kwargs):
            return FakeResponse()

    monkeypatch.setattr(xiaozhi_control.httpx, "AsyncClient", OkClient)
    result = await xiaozhi_control.notify_xiaozhi_speak(
        mac="e0:72:a1:db:36:40",
        device_id="watcher-e072a1db3640",
        text="Your appointment is tomorrow at 10:30 AM.",
    )
    assert result.get("spoken") == 0
    assert result.get("retry") is False
    assert result.get("uncertain") is True


@pytest.mark.asyncio
async def test_calendar_does_not_retry_uncertain_xiaozhi_speech(monkeypatch):
    calls = {"n": 0}

    async def speak(**kwargs):
        calls["n"] += 1
        return {
            "attempted": True,
            "ok": False,
            "spoken": 0,
            "accepted": True,
            "uncertain": True,
            "retry": False,
        }

    class Device:
        mac_address = "e0:72:a1:db:36:40"
        id = "watcher-e072a1db3640"

    async def bound(db, agent_id):
        return [Device()]

    monkeypatch.setattr("careconnect_api.calendar_poller.bound_watchers", bound)
    occ = CalendarOccurrence(
        provider="google",
        uid="evt-uncertain-body",
        title="Clinic",
        description="",
        location="",
        start=__import__("datetime").datetime(2026, 12, 30, 16, 0),
        end=__import__("datetime").datetime(2026, 12, 30, 17, 0),
        all_day=False,
        recurring=False,
    )
    delivered = await deliver_occurrence(None, "agent-betty", occ, speak_fn=speak)
    assert calls["n"] == 1
    assert delivered is True
