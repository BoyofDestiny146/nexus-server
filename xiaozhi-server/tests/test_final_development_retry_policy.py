"""Regressions for Bugbot review 6566678327 of 441cbf1.

Uncertain playback is not retried. A later handler cannot override successful
speech. Failed enqueue cannot retry speech that already started sending.
Mocked providers and transport only. No paid AI, TTS, or live Portal request.
Firmware still has no playback acknowledgement.
"""
from __future__ import annotations

import asyncio
import json
import sys
import threading
import unittest
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.api.speak_handler import handle_device_speak  # noqa: E402
from core.handle.portal_speech_turn import (  # noqa: E402
    SPEECH_QUEUED,
    SPEECH_TRANSMITTING,
    SPEECH_UNCERTAIN,
    abandon_incomplete_speech_enqueue,
    begin_server_speech_turn,
    mark_owned_transmission_completed,
    mark_speech_dequeued,
    mark_speech_transmitting,
    record_speech_state,
    speech_delivery_state,
    speech_transmission_started,
    tts_message_owns,
)
from core.handle.sendAudioHandle import sendAudioMessage  # noqa: E402
from tests.test_conversation_lifecycle import _bind_handler  # noqa: E402
from tests.test_internal_speak import (  # noqa: E402
    CANONICAL,
    FakeHandler,
    FakeRequest,
    FakeServer,
    SPOKEN,
)
from tests.test_portal_speech_delivery import FakeConn  # noqa: E402


class OrderedServer:
    def __init__(self, handlers):
        self.active_connections = list(handlers)


def _speak_request(handler):
    handlers = handler if isinstance(handler, list) else [handler]
    app = {"websocket_server": OrderedServer(handlers)}
    return FakeRequest(
        {"X-Internal-Token": "secret"},
        {"deviceId": CANONICAL, "text": SPOKEN},
        app,
    )


@pytest.mark.asyncio
async def test_uncertain_queued_speech_is_not_retryable_while_still_owned(monkeypatch):
    monkeypatch.setattr(
        "core.api.speak_handler._expected_internal_token", lambda: "secret"
    )

    async def wait_uncertain(handler, generation, timeout_s=20.0, poll_s=0.05):
        record_speech_state(handler, generation, SPEECH_UNCERTAIN)
        handler._cc_last_speak_generation = int(generation)
        return SPEECH_UNCERTAIN

    monkeypatch.setattr(
        "core.handle.portal_speech_turn.wait_for_owned_transmission",
        wait_uncertain,
    )

    class QueuedUncertainHandler(FakeHandler):
        def _cc_speak_now(self, text: str, log_turn: bool = True, generation: int | None = None):
            if generation is None:
                return False
            self.spoken.append(text)
            self.log_turns.append(log_turn)
            record_speech_state(self, generation, SPEECH_QUEUED)
            self.cc_last_queued_speech_generation = int(generation)
            return True

    target = QueuedUncertainHandler("e0:72:a1:db:36:40")
    resp = await handle_device_speak(_speak_request(target))
    body = json.loads(resp.body)
    generation = getattr(target, "_cc_last_speak_generation", None)
    assert target.spoken == [SPOKEN]
    assert body["spoken"] == 0
    assert body.get("retry") is False, (
        "uncertain speech must not be retried while the original utterance can still transmit"
    )
    assert body.get("uncertain") is True
    assert generation is not None
    assert tts_message_owns(target, generation), (
        "uncertain wait must not invent cancellation; firmware still owns playback uncertainty"
    )
    mark_speech_transmitting(target, generation)
    assert speech_transmission_started(target, generation) or speech_delivery_state(
        target, generation
    ) in {SPEECH_UNCERTAIN, SPEECH_TRANSMITTING}


@pytest.mark.asyncio
async def test_uncertain_dequeued_speech_is_not_retryable(monkeypatch):
    monkeypatch.setattr(
        "core.api.speak_handler._expected_internal_token", lambda: "secret"
    )

    async def wait_uncertain(handler, generation, timeout_s=20.0, poll_s=0.05):
        record_speech_state(handler, generation, SPEECH_UNCERTAIN)
        return SPEECH_UNCERTAIN

    monkeypatch.setattr(
        "core.handle.portal_speech_turn.wait_for_owned_transmission",
        wait_uncertain,
    )

    class DequeuedUncertainHandler(FakeHandler):
        def _cc_speak_now(self, text: str, log_turn: bool = True, generation: int | None = None):
            if generation is None:
                return False
            self.spoken.append(text)
            record_speech_state(self, generation, SPEECH_QUEUED)
            mark_speech_dequeued(self, generation)
            return True

    target = DequeuedUncertainHandler("e0:72:a1:db:36:40")
    resp = await handle_device_speak(_speak_request(target))
    body = json.loads(resp.body)
    assert body["spoken"] == 0
    assert body.get("retry") is False
    assert body.get("uncertain") is True


@pytest.mark.asyncio
async def test_later_handler_failure_does_not_override_successful_speech(monkeypatch):
    monkeypatch.setattr(
        "core.api.speak_handler._expected_internal_token", lambda: "secret"
    )

    first = FakeHandler("e0:72:a1:db:36:40")

    class LaterFailedHandler(FakeHandler):
        def _cc_speak_now(self, text: str, log_turn: bool = True, generation: int | None = None):
            if generation is None:
                return False
            self.spoken.append(text)
            record_speech_state(self, generation, SPEECH_QUEUED)
            self.websocket.closed = True
            self.stop_event = type("Stop", (), {"is_set": lambda self: True})()
            record_speech_state(self, generation, "failed")
            return True

    later = LaterFailedHandler("e0:72:a1:db:36:40")
    later.session_id = "sess-reconnect"
    later.cc_speech_session_id = later.session_id
    resp = await handle_device_speak(_speak_request([first, later]))
    body = json.loads(resp.body)
    assert first.spoken == [SPOKEN]
    assert body["spoken"] >= 1
    assert body.get("accepted") is True
    assert body.get("retry") is False, (
        "a later cancelled, failed, or uncertain handler must not override earlier transmitted speech"
    )


@pytest.mark.asyncio
async def test_later_uncertain_handler_does_not_override_successful_speech(monkeypatch):
    monkeypatch.setattr(
        "core.api.speak_handler._expected_internal_token", lambda: "secret"
    )

    first = FakeHandler("e0:72:a1:db:36:40")
    seen = {"n": 0}

    async def wait_first_ok_then_uncertain(handler, generation, timeout_s=20.0, poll_s=0.05):
        seen["n"] += 1
        if seen["n"] == 1:
            mark_owned_transmission_completed(handler, generation)
            return "transmitted"
        record_speech_state(handler, generation, SPEECH_UNCERTAIN)
        return SPEECH_UNCERTAIN

    monkeypatch.setattr(
        "core.handle.portal_speech_turn.wait_for_owned_transmission",
        wait_first_ok_then_uncertain,
    )

    class QueuedHandler(FakeHandler):
        def _cc_speak_now(self, text: str, log_turn: bool = True, generation: int | None = None):
            if generation is None:
                return False
            self.spoken.append(text)
            record_speech_state(self, generation, SPEECH_QUEUED)
            return True

    later = QueuedHandler("e0:72:a1:db:36:40")
    later.session_id = "sess-later"
    later.cc_speech_session_id = later.session_id
    resp = await handle_device_speak(_speak_request([first, later]))
    body = json.loads(resp.body)
    assert body.get("accepted") is True
    assert body.get("retry") is False


class FailedEnqueueTransmissionRaceTest(unittest.TestCase):
    def test_failed_enqueue_does_not_abandon_after_transmission_starts(self):
        conn = _bind_handler()
        generation = begin_server_speech_turn(conn)
        original_started = speech_transmission_started

        def start_after_check(target, gen):
            started = original_started(target, gen)
            if not started:
                mark_speech_transmitting(target, gen)
            return started

        import core.handle.portal_speech_turn as speech_turn

        conn.tts.tts_one_sentence = lambda *args, **kwargs: (_ for _ in ()).throw(
            RuntimeError("sentence enqueue failed")
        )
        original = speech_turn.speech_transmission_started
        speech_turn.speech_transmission_started = start_after_check
        try:
            accepted = conn._cc_speak_now(
                "Please take your medicine.",
                generation=generation,
            )
        finally:
            speech_turn.speech_transmission_started = original

        self.assertTrue(
            speech_transmission_started(conn, generation)
            or speech_delivery_state(conn, generation) == SPEECH_TRANSMITTING,
            "the race must leave transmission started",
        )
        self.assertTrue(
            accepted,
            "failed enqueue must not report unsent speech after audio transmission has started",
        )
        self.assertEqual(
            conn.cc_speech_generation,
            generation,
            "abandon must not advance generation after transmission started",
        )

    def test_abandon_and_transmission_claim_share_one_decision(self):
        conn = FakeConn()
        generation = conn.cc_speech_generation
        record_speech_state(conn, generation, SPEECH_QUEUED)
        barrier = threading.Barrier(2)
        results = {"abandoned_generation": None, "claimed": None}

        def abandon():
            barrier.wait()
            abandon_incomplete_speech_enqueue(conn, generation)
            results["abandoned_generation"] = conn.cc_speech_generation

        def claim():
            barrier.wait()
            from core.handle.portal_speech_turn import claim_owned_transmission

            results["claimed"] = claim_owned_transmission(conn, generation)

        threads = [threading.Thread(target=abandon), threading.Thread(target=claim)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        started = speech_transmission_started(conn, generation)
        abandoned = results["abandoned_generation"] != generation
        self.assertFalse(
            started and abandoned,
            "transmission cannot start after abandon, and abandon cannot follow started transmission",
        )
        if started:
            self.assertTrue(results["claimed"])
            self.assertEqual(conn.cc_speech_generation, generation)
        else:
            self.assertTrue(abandoned)
            self.assertFalse(tts_message_owns(conn, generation))


@pytest.mark.asyncio
async def test_send_audio_does_not_start_after_incomplete_enqueue_abandon():
    conn = FakeConn()
    generation = conn.cc_speech_generation
    record_speech_state(conn, generation, SPEECH_QUEUED)
    abandon_incomplete_speech_enqueue(conn, generation)
    from core.providers.tts.dto.dto import SentenceType

    await sendAudioMessage(conn, SentenceType.FIRST, [], "hello", generation)
    self_started = speech_transmission_started(conn, generation)
    assert not self_started
    assert not tts_message_owns(conn, generation)


@pytest.mark.asyncio
async def test_cancelled_before_audio_remains_retryable(monkeypatch):
    monkeypatch.setattr(
        "core.api.speak_handler._expected_internal_token", lambda: "secret"
    )

    class CancelledBeforeAudio(FakeHandler):
        def _cc_speak_now(self, text: str, log_turn: bool = True, generation: int | None = None):
            if generation is None:
                return False
            self.spoken.append(text)
            record_speech_state(self, generation, SPEECH_QUEUED)
            from core.handle.portal_speech_turn import cancel_speech_turn

            cancel_speech_turn(self)
            return True

    target = CancelledBeforeAudio("e0:72:a1:db:36:40")
    resp = await handle_device_speak(_speak_request(target))
    body = json.loads(resp.body)
    assert body["spoken"] == 0
    assert body.get("accepted") is False
    assert body.get("retry") is True


@pytest.mark.asyncio
async def test_superseded_request_is_not_retried(monkeypatch):
    monkeypatch.setattr(
        "core.api.speak_handler._expected_internal_token", lambda: "secret"
    )

    class SupersededHandler(FakeHandler):
        def _cc_speak_now(self, text: str, log_turn: bool = True, generation: int | None = None):
            if generation is None:
                return False
            self.spoken.append(text)
            record_speech_state(self, generation, SPEECH_QUEUED)
            from core.handle.portal_speech_turn import begin_new_speech_turn

            begin_new_speech_turn(self)
            return True

    target = SupersededHandler("e0:72:a1:db:36:40")
    resp = await handle_device_speak(_speak_request(target))
    body = json.loads(resp.body)
    assert body["spoken"] == 0
    assert body.get("retry") is False


def test_reminder_loop_does_not_retry_uncertain_or_started_speech():
    source = (ROOT / "core" / "connection.py").read_text()
    loop = source.split("async def _cc_reminder_loop(self):", 1)[1]
    loop = loop.split("\n    def ", 1)[0]
    assert "SPEECH_UNCERTAIN" in loop
    assert "speech_transmission_started" in loop
    assert "mark_fired" in loop
    assert "release_reminder_claim" in loop
    assert "does not confirm playback" in loop.lower()


@pytest.mark.asyncio
async def test_completed_transmission_is_not_retryable(monkeypatch):
    monkeypatch.setattr(
        "core.api.speak_handler._expected_internal_token", lambda: "secret"
    )
    target = FakeHandler("e0:72:a1:db:36:40")
    resp = await handle_device_speak(_speak_request(target))
    body = json.loads(resp.body)
    assert body["spoken"] == 1
    assert body.get("accepted") is True
    assert body.get("retry") is False
