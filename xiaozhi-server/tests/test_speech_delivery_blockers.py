"""Regressions for Bugbot review 6566529371 of 9eda6fc.

Dequeue is not audio transmission. Session start is not successful enqueue.
Mocked providers and transport only. No paid AI, TTS, or live Portal request.
"""
from __future__ import annotations

import asyncio
import json
import queue
import sys
import unittest
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.api.speak_handler import handle_device_speak  # noqa: E402
from core.handle.portal_speech_turn import (  # noqa: E402
    SPEECH_CANCELLED,
    SPEECH_DEQUEUED,
    SPEECH_FAILED,
    SPEECH_QUEUED,
    SPEECH_TRANSMITTED,
    SPEECH_TRANSMITTING,
    begin_new_speech_turn,
    begin_server_speech_turn,
    cancel_speech_turn,
    mark_owned_transmission_completed,
    mark_speech_dequeued,
    mark_speech_transmitting,
    owned_speech_in_progress,
    record_speech_state,
    server_speech_blocked,
    speech_delivery_state,
    speech_transmission_started,
    user_conversation_in_progress,
    wait_for_owned_transmission_sync,
)
from core.providers.tts.dto.dto import SentenceType  # noqa: E402
from tests.test_conversation_lifecycle import _bind_handler  # noqa: E402
from tests.test_internal_speak import (  # noqa: E402
    CANONICAL,
    FakeHandler,
    FakeRequest,
    FakeServer,
    SPOKEN,
)
from tests.test_portal_speech_delivery import FakeConn  # noqa: E402


def _drain(conn) -> list:
    items = []
    while True:
        try:
            items.append(conn.tts.tts_text_queue.get_nowait())
        except queue.Empty:
            break
    return items


class DeliveryBoundaryTest(unittest.TestCase):
    def test_queued_is_not_dequeued_or_transmitted(self):
        conn = FakeConn()
        generation = conn.cc_speech_generation
        record_speech_state(conn, generation, SPEECH_QUEUED)
        self.assertEqual(speech_delivery_state(conn, generation), SPEECH_QUEUED)
        self.assertFalse(speech_transmission_started(conn, generation))
        self.assertFalse(owned_speech_in_progress(conn, generation))

    def test_dequeued_is_not_audio_transmission(self):
        conn = FakeConn()
        generation = conn.cc_speech_generation
        record_speech_state(conn, generation, SPEECH_QUEUED)
        mark_speech_dequeued(conn, generation)
        self.assertEqual(speech_delivery_state(conn, generation), SPEECH_DEQUEUED)
        self.assertFalse(
            speech_transmission_started(conn, generation),
            "dequeue is not evidence that audio transmission has started",
        )
        self.assertTrue(owned_speech_in_progress(conn, generation))

    def test_transmitting_is_partial_not_completed(self):
        conn = FakeConn()
        generation = conn.cc_speech_generation
        mark_speech_dequeued(conn, generation)
        mark_speech_transmitting(conn, generation)
        self.assertEqual(speech_delivery_state(conn, generation), SPEECH_TRANSMITTING)
        self.assertTrue(speech_transmission_started(conn, generation))
        self.assertNotEqual(speech_delivery_state(conn, generation), SPEECH_TRANSMITTED)

    def test_completed_transmission_is_not_playback_proof(self):
        conn = FakeConn()
        generation = conn.cc_speech_generation
        mark_speech_transmitting(conn, generation)
        mark_owned_transmission_completed(conn, generation)
        self.assertEqual(speech_delivery_state(conn, generation), SPEECH_TRANSMITTED)
        self.assertTrue(speech_transmission_started(conn, generation))
        source = (ROOT / "core" / "handle" / "portal_speech_turn.py").read_text()
        self.assertIn("not physical playback", source.lower())
        self.assertNotIn("playback confirmed", source.lower())


class DequeueBeforeAudioRetryTest(unittest.IsolatedAsyncioTestCase):
    async def test_cancel_after_dequeue_without_audio_remains_retryable(self):
        conn = FakeConn()
        generation = conn.cc_speech_generation
        record_speech_state(conn, generation, SPEECH_QUEUED)
        mark_speech_dequeued(conn, generation)
        cancel_speech_turn(conn)
        outcome = wait_for_owned_transmission_sync(conn, generation, timeout_s=0.2)
        self.assertIn(outcome, {SPEECH_CANCELLED, "superseded", SPEECH_FAILED})
        self.assertFalse(speech_transmission_started(conn, generation))


@pytest.mark.asyncio
async def test_cancelled_speech_after_dequeue_without_audio_is_retryable(monkeypatch):
    monkeypatch.setattr(
        "core.api.speak_handler._expected_internal_token", lambda: "secret"
    )

    class DequeuedThenCancelledHandler(FakeHandler):
        def _cc_speak_now(self, text: str, log_turn: bool = True, generation: int | None = None):
            if generation is None:
                return False
            self.spoken.append(text)
            self.log_turns.append(log_turn)
            record_speech_state(self, generation, SPEECH_QUEUED)
            mark_speech_dequeued(self, generation)
            cancel_speech_turn(self)
            return True

    target = DequeuedThenCancelledHandler("e0:72:a1:db:36:40")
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
    assert body.get("accepted") is False
    assert body.get("retry") is True
    assert body.get("transmitting") is False


@pytest.mark.asyncio
async def test_failed_speech_after_dequeue_without_audio_is_retryable(monkeypatch):
    monkeypatch.setattr(
        "core.api.speak_handler._expected_internal_token", lambda: "secret"
    )

    class DequeuedThenFailedHandler(FakeHandler):
        def _cc_speak_now(self, text: str, log_turn: bool = True, generation: int | None = None):
            if generation is None:
                return False
            self.spoken.append(text)
            self.log_turns.append(log_turn)
            record_speech_state(self, generation, SPEECH_QUEUED)
            mark_speech_dequeued(self, generation)
            self.websocket.closed = True
            self.stop_event = type("Stop", (), {"is_set": lambda self: True})()
            record_speech_state(self, generation, SPEECH_FAILED)
            return True

    target = DequeuedThenFailedHandler("e0:72:a1:db:36:40")
    app = {"websocket_server": FakeServer([target])}
    req = FakeRequest(
        {"X-Internal-Token": "secret"},
        {"deviceId": CANONICAL, "text": SPOKEN},
        app,
    )
    resp = await handle_device_speak(req)
    body = json.loads(resp.body)
    assert body["spoken"] == 0
    assert body.get("accepted") is False
    assert body.get("retry") is True


@pytest.mark.asyncio
async def test_superseded_speech_after_dequeue_without_audio_is_not_retried(monkeypatch):
    monkeypatch.setattr(
        "core.api.speak_handler._expected_internal_token", lambda: "secret"
    )

    class DequeuedThenSupersededHandler(FakeHandler):
        def _cc_speak_now(self, text: str, log_turn: bool = True, generation: int | None = None):
            if generation is None:
                return False
            self.spoken.append(text)
            self.log_turns.append(log_turn)
            record_speech_state(self, generation, SPEECH_QUEUED)
            mark_speech_dequeued(self, generation)
            begin_new_speech_turn(self)
            return True

    target = DequeuedThenSupersededHandler("e0:72:a1:db:36:40")
    app = {"websocket_server": FakeServer([target])}
    req = FakeRequest(
        {"X-Internal-Token": "secret"},
        {"deviceId": CANONICAL, "text": SPOKEN},
        app,
    )
    resp = await handle_device_speak(req)
    body = json.loads(resp.body)
    assert body["spoken"] == 0
    assert body.get("retry") is False
    assert body.get("accepted") is False


@pytest.mark.asyncio
async def test_partial_audio_then_cancel_is_not_retryable(monkeypatch):
    monkeypatch.setattr(
        "core.api.speak_handler._expected_internal_token", lambda: "secret"
    )

    class PartialThenCancelledHandler(FakeHandler):
        def _cc_speak_now(self, text: str, log_turn: bool = True, generation: int | None = None):
            if generation is None:
                return False
            self.spoken.append(text)
            self.log_turns.append(log_turn)
            mark_speech_dequeued(self, generation)
            mark_speech_transmitting(self, generation)
            cancel_speech_turn(self)
            return True

    target = PartialThenCancelledHandler("e0:72:a1:db:36:40")
    app = {"websocket_server": FakeServer([target])}
    req = FakeRequest(
        {"X-Internal-Token": "secret"},
        {"deviceId": CANONICAL, "text": SPOKEN},
        app,
    )
    resp = await handle_device_speak(req)
    body = json.loads(resp.body)
    assert body["spoken"] == 0
    assert body.get("accepted") is True
    assert body.get("retry") is False


@pytest.mark.asyncio
async def test_completed_transmission_is_not_retryable(monkeypatch):
    monkeypatch.setattr(
        "core.api.speak_handler._expected_internal_token", lambda: "secret"
    )
    target = FakeHandler("e0:72:a1:db:36:40")
    app = {"websocket_server": FakeServer([target])}
    req = FakeRequest(
        {"X-Internal-Token": "secret"},
        {"deviceId": CANONICAL, "text": SPOKEN},
        app,
    )
    resp = await handle_device_speak(req)
    body = json.loads(resp.body)
    assert body["spoken"] == 1
    assert body.get("accepted") is True
    assert body.get("retry") is False


class FailedEnqueueAfterSessionStartTest(unittest.TestCase):
    def test_successful_enqueue_records_complete_queue(self):
        conn = _bind_handler()
        generation = begin_server_speech_turn(conn)
        self.assertTrue(
            conn._cc_speak_now("Please take your medicine.", generation=generation)
        )
        queued = _drain(conn)
        types = [item.sentence_type for item in queued]
        self.assertEqual(
            types,
            [SentenceType.FIRST, SentenceType.MIDDLE, SentenceType.LAST],
        )
        self.assertEqual(conn.cc_last_queued_speech_generation, generation)
        self.assertEqual(speech_delivery_state(conn, generation), SPEECH_QUEUED)
        self.assertFalse(speech_transmission_started(conn, generation))

    def test_failed_sentence_enqueue_after_first_is_not_accepted(self):
        conn = _bind_handler()
        generation = begin_server_speech_turn(conn)

        def boom(*args, **kwargs):
            raise RuntimeError("sentence enqueue failed")

        conn.tts.tts_one_sentence = boom
        accepted = conn._cc_speak_now(
            "Please take your medicine.",
            generation=generation,
        )
        self.assertFalse(
            accepted,
            "session start and FIRST enqueue do not establish successful speech acceptance",
        )
        queued = _drain(conn)
        types = [item.sentence_type for item in queued]
        self.assertNotIn(SentenceType.LAST, types)
        self.assertNotEqual(
            getattr(conn, "cc_last_queued_speech_generation", None),
            generation,
        )
        self.assertNotEqual(speech_delivery_state(conn, generation), SPEECH_TRANSMITTED)
        self.assertFalse(speech_transmission_started(conn, generation))

    def test_failed_last_enqueue_is_not_accepted(self):
        conn = _bind_handler()
        generation = begin_server_speech_turn(conn)
        original_put = conn.tts.tts_text_queue.put

        def put_or_fail(item):
            if getattr(item, "sentence_type", None) == SentenceType.LAST:
                raise RuntimeError("LAST enqueue failed")
            return original_put(item)

        conn.tts.tts_text_queue.put = put_or_fail
        accepted = conn._cc_speak_now(
            "Please take your medicine.",
            generation=generation,
        )
        self.assertFalse(accepted)
        self.assertNotEqual(
            getattr(conn, "cc_last_queued_speech_generation", None),
            generation,
        )

    def test_failed_enqueue_releases_server_speech_ownership(self):
        conn = _bind_handler()
        generation = begin_server_speech_turn(conn)

        def boom(*args, **kwargs):
            raise RuntimeError("sentence enqueue failed")

        conn.tts.tts_one_sentence = boom
        self.assertFalse(
            conn._cc_speak_now("Please take your medicine.", generation=generation)
        )
        self.assertFalse(user_conversation_in_progress(conn))
        retry_generation = begin_server_speech_turn(conn)
        self.assertIsNotNone(retry_generation)
        self.assertNotEqual(retry_generation, generation)

    def test_failed_enqueue_does_not_replace_newer_conversation(self):
        conn = _bind_handler()
        generation = begin_server_speech_turn(conn)
        original_sentence = conn.tts.tts_one_sentence

        def boom_then_newer(*args, **kwargs):
            begin_new_speech_turn(conn)
            raise RuntimeError("sentence enqueue failed")

        conn.tts.tts_one_sentence = boom_then_newer
        accepted = conn._cc_speak_now(
            "Please take your medicine.",
            generation=generation,
        )
        self.assertFalse(accepted)
        newer = conn.cc_speech_generation
        self.assertNotEqual(newer, generation)
        self.assertTrue(user_conversation_in_progress(conn))
        self.assertTrue(server_speech_blocked(conn))
        conn.tts.tts_one_sentence = original_sentence
        self.assertFalse(
            conn._cc_speak_now("stale reminder", generation=generation)
        )
        self.assertEqual(conn.cc_speech_generation, newer)

    def test_session_start_alone_is_not_queued_speech(self):
        conn = _bind_handler()
        generation = begin_server_speech_turn(conn)
        self.assertEqual(speech_delivery_state(conn, generation), SPEECH_QUEUED)
        self.assertIsNone(getattr(conn, "cc_last_queued_speech_generation", None))
        self.assertFalse(speech_transmission_started(conn, generation))


@pytest.mark.asyncio
async def test_failed_enqueue_after_session_start_is_retryable(monkeypatch):
    monkeypatch.setattr(
        "core.api.speak_handler._expected_internal_token", lambda: "secret"
    )

    class PartialEnqueueHandler(FakeHandler):
        def _cc_begin_server_speech(self):
            return begin_server_speech_turn(self)

        def _cc_speak_now(self, text: str, log_turn: bool = True, generation: int | None = None):
            if generation is None:
                return False
            record_speech_state(self, generation, SPEECH_QUEUED)
            self.cc_last_queued_speech_generation = int(generation)
            cancel_speech_turn(self)
            return True

    target = PartialEnqueueHandler("e0:72:a1:db:36:40")
    app = {"websocket_server": FakeServer([target])}
    req = FakeRequest(
        {"X-Internal-Token": "secret"},
        {"deviceId": CANONICAL, "text": SPOKEN},
        app,
    )
    resp = await handle_device_speak(req)
    body = json.loads(resp.body)
    assert body["spoken"] == 0
    assert body.get("accepted") is False
    assert body.get("retry") is True


class DuplicatePreventionBoundaryTest(unittest.TestCase):
    def test_retry_eligibility_at_each_delivery_boundary(self):
        cases = (
            (SPEECH_QUEUED, False, True),
            (SPEECH_DEQUEUED, False, True),
            (SPEECH_TRANSMITTING, True, False),
            (SPEECH_TRANSMITTED, True, False),
        )
        for state, started, retry_if_cancelled in cases:
            conn = FakeConn()
            generation = conn.cc_speech_generation
            if state == SPEECH_QUEUED:
                record_speech_state(conn, generation, SPEECH_QUEUED)
            elif state == SPEECH_DEQUEUED:
                mark_speech_dequeued(conn, generation)
            elif state == SPEECH_TRANSMITTING:
                mark_speech_transmitting(conn, generation)
            else:
                mark_owned_transmission_completed(conn, generation)
            self.assertEqual(speech_transmission_started(conn, generation), started)
            cancel_speech_turn(conn)
            if retry_if_cancelled:
                self.assertFalse(speech_transmission_started(conn, generation))
            else:
                self.assertTrue(speech_transmission_started(conn, generation))


if __name__ == "__main__":
    unittest.main()
