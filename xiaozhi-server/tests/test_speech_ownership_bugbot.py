"""Regressions for Bugbot review 6565510061 speech-ownership defects.

Queued speech is not delivered speech. Completed transmission is not physical
playback. Mocked providers and transport only. No live TTS or Portal request.
"""
from __future__ import annotations

import asyncio
import inspect
import queue
import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.handle.portal_speech_turn import (  # noqa: E402
    SPEECH_TRANSMITTED,
    SPEECH_TRANSMITTING,
    SPEECH_UNCERTAIN,
    begin_new_speech_turn,
    begin_server_speech_turn,
    cancel_speech_turn,
    enqueue_tts_audio,
    mark_owned_transmission_completed,
    mark_speech_dequeued,
    mark_speech_transmitting,
    owned_transmission_completed,
    tts_message_owns,
    unpack_tts_audio,
    wait_for_owned_transmission,
    wait_for_owned_transmission_sync,
)
from core.providers.tts.dto.dto import SentenceType  # noqa: E402
from tests.test_conversation_lifecycle import _bind_handler  # noqa: E402
from tests.test_internal_speak import FakeHandler, FakeServer, speak_on_matching_handlers  # noqa: E402
from tests.test_portal_speech_delivery import FakeConn  # noqa: E402


class FakeAudioTTS:
    def __init__(self) -> None:
        self.tts_audio_queue: queue.Queue = queue.Queue()
        self.tts_text_queue: queue.Queue = queue.Queue()
        self._active_speech_generation = None
        self.conn = None


def _drain_audio(tts) -> list[tuple]:
    items = []
    while True:
        try:
            items.append(unpack_tts_audio(tts.tts_audio_queue.get_nowait()))
        except queue.Empty:
            break
    return items


class ServerSpeechDoesNotCancelUserTurnTest(unittest.TestCase):
    def test_server_speech_refused_after_user_turn_before_playback(self):
        conn = _bind_handler()
        user_generation = begin_new_speech_turn(conn)
        self.assertFalse(conn.client_is_speaking)
        server_generation = begin_server_speech_turn(conn)
        self.assertIsNone(server_generation)
        self.assertTrue(tts_message_owns(conn, user_generation))
        self.assertEqual(conn.cc_speech_generation, user_generation)

    def test_internal_speak_does_not_cancel_pending_user_reply(self):
        target = FakeHandler("e0:72:a1:db:36:40")
        user_generation = begin_new_speech_turn(target)
        target.client_is_speaking = False
        spoken = speak_on_matching_handlers(
            FakeServer([target]),
            mac="e0:72:a1:db:36:40",
            device_id=None,
            text="Please take your medicine.",
        )
        self.assertEqual(spoken, 0)
        self.assertEqual(target.spoken, [])
        self.assertTrue(tts_message_owns(target, user_generation))

    def test_user_barge_in_still_cancels_current_turn(self):
        conn = _bind_handler()
        generation = begin_new_speech_turn(conn)
        cancel_speech_turn(conn)
        self.assertTrue(conn.client_abort)
        self.assertFalse(tts_message_owns(conn, generation))

    def test_server_speech_allowed_after_user_turn_transmitted(self):
        conn = _bind_handler()
        user_generation = begin_new_speech_turn(conn)
        mark_owned_transmission_completed(conn, user_generation)
        server_generation = begin_server_speech_turn(conn)
        self.assertIsNotNone(server_generation)
        self.assertNotEqual(server_generation, user_generation)

    def test_reminder_loop_waits_out_active_user_turn_not_only_playback(self):
        source = (ROOT / "core" / "connection.py").read_text()
        loop = source.split("async def _cc_reminder_loop(self):", 1)[1].split("\n    def ", 1)[0]
        self.assertIn("server_speech_blocked", loop)


class StreamingGenerationIdentityTest(unittest.TestCase):
    def test_delayed_streaming_audio_does_not_inherit_newer_generation(self):
        conn = FakeConn()
        tts = FakeAudioTTS()
        tts.conn = conn
        originating = conn.cc_speech_generation
        tts._active_speech_generation = originating
        newer = begin_new_speech_turn(conn)
        tts._active_speech_generation = newer
        enqueue_tts_audio(tts, SentenceType.MIDDLE, [b"late-packet"], None)
        queued = _drain_audio(tts)
        self.assertEqual(len(queued), 1)
        stamped = queued[0][3]
        self.assertNotEqual(stamped, newer)
        self.assertFalse(tts_message_owns(conn, stamped) and stamped == newer)

    def test_streaming_callback_keeps_originating_generation_after_dequeue_advances(self):
        conn = FakeConn()
        tts = FakeAudioTTS()
        tts.conn = conn
        originating = conn.cc_speech_generation
        tts._active_speech_generation = originating
        captured = []

        def delayed_callback():
            time.sleep(0.05)
            enqueue_tts_audio(
                tts,
                SentenceType.MIDDLE,
                [b"stream-audio"],
                None,
                originating,
            )
            captured.append(True)

        worker = threading.Thread(target=delayed_callback)
        worker.start()
        newer = begin_new_speech_turn(conn)
        tts._active_speech_generation = newer
        worker.join(timeout=1)
        self.assertTrue(captured)
        queued = _drain_audio(tts)
        self.assertEqual(queued[0][3], originating)
        self.assertFalse(tts_message_owns(conn, queued[0][3]))
        self.assertTrue(tts_message_owns(conn, newer))

    def test_missing_generation_audio_fails_closed_instead_of_adopting_active(self):
        conn = FakeConn()
        tts = FakeAudioTTS()
        tts.conn = conn
        tts._active_speech_generation = conn.cc_speech_generation
        enqueue_tts_audio(tts, SentenceType.MIDDLE, [b"unowned"], None)
        queued = _drain_audio(tts)
        self.assertEqual(len(queued), 1)
        self.assertIsNone(queued[0][3])
        self.assertFalse(tts_message_owns(conn, queued[0][3]))

    def test_streaming_and_nonstreaming_enqueue_paths_stamp_originating_generation(self):
        files = {
            "aliyun": (ROOT / "core" / "providers" / "tts" / "aliyun_stream.py").read_text(),
            "huoshan": (ROOT / "core" / "providers" / "tts" / "huoshan_double_stream.py").read_text(),
            "linker": (ROOT / "core" / "providers" / "tts" / "linkerai.py").read_text(),
            "base": (ROOT / "core" / "providers" / "tts" / "base.py").read_text(),
            "enqueue": inspect.getsource(enqueue_tts_audio),
        }
        self.assertNotIn("_active_speech_generation", files["enqueue"])
        for name in ("aliyun", "huoshan", "linker"):
            monitor = files[name]
            self.assertIn("speech_generation", monitor)
            self.assertNotRegex(
                monitor,
                r"enqueue_tts_audio\(\s*self,\s*SentenceType\.(FIRST|MIDDLE|LAST),\s*[^,\n]+,\s*[^,\n\)]+\)",
            )
        remaining = files["base"].split("def _process_remaining_text", 1)[1]
        self.assertIn("speech_generation", remaining)
        before_stop = files["base"].split("def _process_before_stop_play_files", 1)[1].split(
            "def _process_remaining_text", 1
        )[0]
        self.assertIn("speech_generation", before_stop)


class LaterSpeechDoesNotHideEarlierTransmissionTest(unittest.IsolatedAsyncioTestCase):
    async def test_earlier_generation_stays_transmitted_after_later_speech_finishes(self):
        conn = FakeConn()
        earlier = conn.cc_speech_generation
        mark_owned_transmission_completed(conn, earlier)
        later = begin_new_speech_turn(conn)
        mark_owned_transmission_completed(conn, later)
        self.assertTrue(owned_transmission_completed(conn, earlier))
        self.assertTrue(owned_transmission_completed(conn, later))
        outcome = await wait_for_owned_transmission(conn, earlier, timeout_s=0.2)
        self.assertEqual(outcome, SPEECH_TRANSMITTED)

    def test_sync_wait_sees_earlier_transmission_after_later_generation(self):
        conn = FakeConn()
        earlier = conn.cc_speech_generation
        mark_owned_transmission_completed(conn, earlier)
        later = begin_new_speech_turn(conn)
        mark_owned_transmission_completed(conn, later)
        outcome = wait_for_owned_transmission_sync(conn, earlier, timeout_s=0.2)
        self.assertEqual(outcome, SPEECH_TRANSMITTED)


class TransmissionWaitDoesNotRetryStartedSpeechTest(unittest.IsolatedAsyncioTestCase):
    async def test_wait_does_not_return_uncertain_while_owned_speech_is_transmitting(self):
        conn = FakeConn()
        generation = conn.cc_speech_generation
        mark_speech_dequeued(conn, generation)
        mark_speech_transmitting(conn, generation)
        self.assertEqual(conn.cc_speech_delivery_states[generation], SPEECH_TRANSMITTING)

        async def finish_later():
            await asyncio.sleep(0.25)
            mark_owned_transmission_completed(conn, generation)

        finisher = asyncio.create_task(finish_later())
        outcome = await wait_for_owned_transmission(conn, generation, timeout_s=0.1)
        await finisher
        self.assertEqual(outcome, SPEECH_TRANSMITTED)
        self.assertNotEqual(outcome, SPEECH_UNCERTAIN)

    def test_sync_wait_does_not_retry_speech_that_already_started(self):
        conn = FakeConn()
        generation = conn.cc_speech_generation
        mark_speech_transmitting(conn, generation)

        def finish_later():
            time.sleep(0.25)
            mark_owned_transmission_completed(conn, generation)

        worker = threading.Thread(target=finish_later)
        worker.start()
        outcome = wait_for_owned_transmission_sync(conn, generation, timeout_s=0.1)
        worker.join(timeout=1)
        self.assertEqual(outcome, SPEECH_TRANSMITTED)

    async def test_reminder_wait_timeout_does_not_treat_started_speech_as_unsent(self):
        source = (ROOT / "core" / "connection.py").read_text()
        loop = source.split("async def _cc_reminder_loop(self):", 1)[1].split("\n    def ", 1)[0]
        self.assertIn("SPEECH_TRANSMITTED", loop)
        wait_src = inspect.getsource(wait_for_owned_transmission)
        self.assertTrue(
            "SPEECH_TRANSMITTING" in wait_src or "in_progress" in wait_src or "already started" in wait_src
        )


class MockedStreamingQueueConsumptionTest(unittest.IsolatedAsyncioTestCase):
    async def test_async_streaming_callback_and_queue_consumption_keep_originating_generation(self):
        conn = FakeConn()
        tts = FakeAudioTTS()
        tts.conn = conn
        originating = conn.cc_speech_generation
        tts._active_speech_generation = originating
        audio_q = tts.tts_audio_queue

        async def streaming_callback(generation):
            await asyncio.sleep(0.02)
            enqueue_tts_audio(tts, SentenceType.FIRST, [], None, generation)
            await asyncio.sleep(0.02)
            enqueue_tts_audio(tts, SentenceType.MIDDLE, [b"opus"], "Hello.", generation)
            enqueue_tts_audio(tts, SentenceType.LAST, [], None, generation)

        callback = asyncio.create_task(streaming_callback(originating))
        newer = begin_new_speech_turn(conn)
        tts._active_speech_generation = newer
        await callback

        consumed = []
        while True:
            try:
                item = audio_q.get_nowait()
            except queue.Empty:
                break
            sentence_type, audio_datas, text, generation = unpack_tts_audio(item)
            consumed.append((sentence_type, generation, tts_message_owns(conn, generation)))

        self.assertEqual([item[1] for item in consumed], [originating, originating, originating])
        self.assertTrue(all(item[2] is False for item in consumed))
        self.assertTrue(tts_message_owns(conn, newer))
        self.assertNotEqual(originating, newer)


class MockedProviderImportTest(unittest.TestCase):
    def test_streaming_provider_callbacks_close_over_originating_generation(self):
        try:
            from core.providers.tts import aliyun_stream, huoshan_double_stream, linkerai
        except Exception as exc:
            self.skipTest(f"streaming provider import unavailable: {type(exc).__name__}")
        for module in (aliyun_stream, huoshan_double_stream, linkerai):
            source = inspect.getsource(module)
            self.assertIn("enqueue_tts_audio", source)
            self.assertRegex(source, r"enqueue_tts_audio\([^)]*speech_generation")


if __name__ == "__main__":
    unittest.main()
