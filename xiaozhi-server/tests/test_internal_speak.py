"""Internal XiaoZhi POST /internal/device/speak → ConnectionHandler._cc_speak_now.

No firmware, no LLM, no reminder-wrapper. Offline Watchers return spoken=0.
"""
from __future__ import annotations

import ast
import inspect
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.api.speak_handler import (  # noqa: E402
    handle_device_speak,
    speak_on_matching_handlers,
    speak_on_matching_handlers_async,
)


COLON = "E0:72:A1:DB:36:40"
CANONICAL = "watcher-e072a1db3640"
SPOKEN = (
    "Hi, please take your heat medication.\n"
    "Remember only at 4:00 with food."
)


class FakeStopEvent:
    def is_set(self) -> bool:
        return False


class FakeWebSocket:
    closed = False


class FakeHandler:
    def __init__(self, device_id: str, *, fail: bool = False):
        self.device_id = device_id
        self.spoken: list[str] = []
        self.log_turns: list[bool] = []
        self.fail = fail
        self.session_id = "sess-internal"
        self.cc_speech_generation = 0
        self.cc_speech_session_id = self.session_id
        self.cc_cancelled_generation = None
        self.cc_last_transmitted_generation = None
        self.cc_speech_delivery_states = {}
        self.client_abort = False
        self.client_is_speaking = False
        self.cc_open_speech = False
        self.cc_portal_pending = False
        self.stop_event = FakeStopEvent()
        self.websocket = FakeWebSocket()

    def _cc_begin_server_speech(self):
        from core.handle.portal_speech_turn import begin_server_speech_turn

        return begin_server_speech_turn(self)

    def _cc_speak_now(self, text: str, log_turn: bool = True, generation: int | None = None):
        if self.fail:
            raise RuntimeError("tts down")
        if generation is None:
            return False
        self.spoken.append(text)
        self.log_turns.append(log_turn)
        from core.handle.portal_speech_turn import mark_owned_transmission_completed

        mark_owned_transmission_completed(self, generation)
        return True


class QueuedOnlyHandler(FakeHandler):
    def _cc_speak_now(self, text: str, log_turn: bool = True, generation: int | None = None):
        if generation is None:
            return False
        self.spoken.append(text)
        self.log_turns.append(log_turn)
        return True


class FakeServer:
    def __init__(self, handlers):
        self.active_connections = set(handlers)


class FakeRequest:
    def __init__(self, headers, body, app):
        self.headers = headers
        self._body = body
        self.app = app

    async def json(self):
        return self._body


@pytest.mark.asyncio
async def test_speak_unauthorized(monkeypatch):
    monkeypatch.setattr(
        "core.api.speak_handler._expected_internal_token", lambda: "secret"
    )
    req = FakeRequest({}, {"mac": COLON, "text": SPOKEN}, {})
    resp = await handle_device_speak(req)
    assert resp.status == 401


@pytest.mark.asyncio
async def test_speak_matching_handler_gets_verbatim_text(monkeypatch):
    monkeypatch.setattr(
        "core.api.speak_handler._expected_internal_token", lambda: "secret"
    )
    keep = FakeHandler("aa:bb:cc:dd:ee:00")
    target = FakeHandler("e0:72:a1:db:36:40")
    app = {"websocket_server": FakeServer([keep, target])}
    req = FakeRequest(
        {"X-Internal-Token": "secret"},
        {"deviceId": CANONICAL, "text": SPOKEN},
        app,
    )
    resp = await handle_device_speak(req)
    body = json.loads(resp.body)
    assert body["ok"] is True
    assert body["spoken"] == 1
    assert target.spoken == [SPOKEN]
    assert target.log_turns == [False]
    assert keep.spoken == []
    assert "This is your reminder" not in target.spoken[0]


@pytest.mark.asyncio
async def test_matched_watcher_refusal_is_retryable_not_accepted(monkeypatch):
    monkeypatch.setattr(
        "core.api.speak_handler._expected_internal_token", lambda: "secret"
    )
    target = FakeHandler("e0:72:a1:db:36:40")
    target.cc_user_turn_active = True
    app = {"websocket_server": FakeServer([target])}
    req = FakeRequest(
        {"X-Internal-Token": "secret"},
        {"deviceId": CANONICAL, "text": SPOKEN},
        app,
    )
    resp = await handle_device_speak(req)
    body = json.loads(resp.body)
    assert body["ok"] is True
    assert body["spoken"] == 0
    assert target.spoken == []
    assert body.get("accepted") is False
    assert body.get("retry") is True


@pytest.mark.asyncio
async def test_speak_offline_is_zero(monkeypatch):
    monkeypatch.setattr(
        "core.api.speak_handler._expected_internal_token", lambda: "secret"
    )
    app = {"websocket_server": FakeServer([])}
    req = FakeRequest(
        {"X-Internal-Token": "secret"},
        {"mac": COLON, "text": SPOKEN},
        app,
    )
    resp = await handle_device_speak(req)
    body = json.loads(resp.body)
    assert body["ok"] is True
    assert body["spoken"] == 0


def test_speak_stays_on_originating_session_and_agent():
    betty = FakeHandler("e0:72:a1:db:36:40")
    betty.session_id = "sess-betty"
    betty.cc_agent_id = "agent-betty"
    other = FakeHandler("44:1b:f6:81:a6:84")
    other.session_id = "sess-other"
    other.cc_agent_id = "agent-other"
    server = FakeServer([betty, other])
    spoken = speak_on_matching_handlers(
        server,
        mac="e0:72:a1:db:36:40",
        device_id=None,
        text="Your next appointment is tomorrow at 10:30 AM.",
        session_id="sess-betty",
        agent_id="agent-betty",
    )
    assert spoken == 1
    assert betty.spoken == ["Your next appointment is tomorrow at 10:30 AM."]
    assert other.spoken == []
    missed = speak_on_matching_handlers(
        server,
        mac="e0:72:a1:db:36:40",
        device_id=None,
        text="should not replay",
        session_id="sess-later",
        agent_id="agent-betty",
    )
    assert missed == 0
    assert other.spoken == []


@pytest.mark.asyncio
async def test_queued_then_false_speak_is_accepted_not_retryable(monkeypatch):
    monkeypatch.setattr(
        "core.api.speak_handler._expected_internal_token", lambda: "secret"
    )

    class QueuedThenFalseHandler(FakeHandler):
        def _cc_speak_now(self, text: str, log_turn: bool = True, generation: int | None = None):
            if generation is None:
                return False
            self.spoken.append(text)
            self.log_turns.append(log_turn)
            from core.handle.portal_speech_turn import (
                SPEECH_QUEUED,
                begin_new_speech_turn,
                record_speech_state,
            )

            record_speech_state(self, generation, SPEECH_QUEUED)
            self.cc_last_queued_speech_generation = int(generation)
            from core.handle.portal_speech_turn import (
                cancel_speech_turn,
                mark_speech_transmitting,
            )

            mark_speech_transmitting(self, generation)
            cancel_speech_turn(self)
            return False

    target = QueuedThenFalseHandler("e0:72:a1:db:36:40")
    app = {"websocket_server": FakeServer([target])}
    req = FakeRequest(
        {"X-Internal-Token": "secret"},
        {"deviceId": CANONICAL, "text": SPOKEN},
        app,
    )
    resp = await handle_device_speak(req)
    body = json.loads(resp.body)
    assert target.spoken == [SPOKEN]
    assert body["spoken"] == 0
    assert body.get("accepted") is True
    assert body.get("retry") is False


@pytest.mark.asyncio
async def test_cancelled_speech_after_transmission_started_is_not_retryable(monkeypatch):
    monkeypatch.setattr(
        "core.api.speak_handler._expected_internal_token", lambda: "secret"
    )

    class StartedThenCancelledHandler(FakeHandler):
        def _cc_speak_now(self, text: str, log_turn: bool = True, generation: int | None = None):
            if generation is None:
                return False
            self.spoken.append(text)
            self.log_turns.append(log_turn)
            from core.handle.portal_speech_turn import (
                cancel_speech_turn,
                mark_speech_transmitting,
            )

            mark_speech_transmitting(self, generation)
            cancel_speech_turn(self)
            return True

    target = StartedThenCancelledHandler("e0:72:a1:db:36:40")
    app = {"websocket_server": FakeServer([target])}
    req = FakeRequest(
        {"X-Internal-Token": "secret"},
        {"deviceId": CANONICAL, "text": SPOKEN},
        app,
    )
    resp = await handle_device_speak(req)
    body = json.loads(resp.body)
    assert target.spoken == [SPOKEN]
    assert body["spoken"] == 0
    assert body.get("accepted") is True
    assert body.get("retry") is False


def test_queued_internal_speech_dropped_by_later_turn_is_not_spoken():
    from core.handle.portal_speech_turn import begin_new_speech_turn

    target = QueuedOnlyHandler("e0:72:a1:db:36:40")
    server = FakeServer([target])

    original_queue = target._cc_speak_now

    def queue_then_supersede(text, log_turn=True, generation=None):
        queued = original_queue(text, log_turn=log_turn, generation=generation)
        begin_new_speech_turn(target)
        return queued

    target._cc_speak_now = queue_then_supersede  # type: ignore[method-assign]
    spoken = speak_on_matching_handlers(
        server,
        mac="e0:72:a1:db:36:40",
        device_id=None,
        text="Please take your medicine.",
    )
    assert spoken == 0
    assert target.spoken == ["Please take your medicine."]


def test_speak_uses_cc_speak_now_not_reminder_wrapper():
    src = inspect.getsource(speak_on_matching_handlers)
    queue_src = inspect.getsource(
        __import__("core.api.speak_handler", fromlist=["_queue_server_speech"])._queue_server_speech
    )
    assert "_queue_server_speech" in src
    assert "_cc_speak_now" in queue_src
    assert "log_turn=False" in queue_src
    assert "wait_for_owned_transmission_sync" in src
    assert "_cc_begin_server_speech" in queue_src
    async_src = inspect.getsource(speak_on_matching_handlers_async)
    assert "wait_for_owned_transmission" in async_src
    http_handler_src = inspect.getsource(handle_device_speak)
    assert "speak_on_matching_handlers_async" in http_handler_src
    assert "This is your reminder" not in src
    tree = ast.parse(Path(ROOT / "core/api/speak_handler.py").read_text())
    dumped = ast.dump(tree)
    assert "call_mcp_tool" not in dumped.lower()
    http_src = (ROOT / "core/http_server.py").read_text()
    assert "/internal/device/speak" in http_src
