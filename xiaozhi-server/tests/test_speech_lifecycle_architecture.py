"""Architecture regressions for speech ownership, queue consumption, and delivery.

Mocked TTS and audio transport only. Queued speech is not delivered speech.
Completed transmission is not physical playback.
"""
from __future__ import annotations

import asyncio
import os
import queue
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.handle.portal_speech_turn import (  # noqa: E402
    SPEECH_SUPERSEDED,
    SPEECH_TRANSMITTED,
    begin_new_speech_turn,
    begin_server_speech_turn,
    cancel_speech_turn,
    finish_pending_portal_turn,
    mark_owned_transmission_completed,
    new_portal_turn_id,
    speak_completed_trigger,
    start_delayed_portal_acknowledgement,
    tts_message_owns,
    wait_for_owned_transmission,
)
from core.providers.tts.dto.dto import ContentType, SentenceType, TTSMessageDTO  # noqa: E402
from tests.test_conversation_lifecycle import _bind_handler  # noqa: E402
from tests.test_portal_speech_delivery import (  # noqa: E402
    FakeConn,
    OXYGEN_ANSWER,
    fake_send_stt,
    run,
)


def _drain_owned(conn) -> list:
    kept = []
    while True:
        try:
            message = conn.tts.tts_text_queue.get_nowait()
        except queue.Empty:
            break
        if tts_message_owns(conn, getattr(message, "speech_generation", None)):
            kept.append(message)
    return kept


class ReminderArchitectureTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._path = Path(self._tmpdir.name) / "reminders.json"
        os.environ["CC_REMINDERS_PATH"] = str(self._path)
        import importlib
        import config.reminders as reminders

        self.reminders = importlib.reload(reminders)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_queued_reminder_dropped_by_later_turn_stays_due(self):
        rec = self.reminders.add_reminder("agent-a", "take medicine", int(time.time()) - 5)
        conn = _bind_handler()
        generation = begin_server_speech_turn(conn)
        self.assertIsNotNone(generation)
        self.assertTrue(self.reminders.claim_reminder("agent-a", rec["id"]))
        queued = conn._cc_speak_now(
            "This is your reminder to take medicine.",
            generation=generation,
        )
        self.assertTrue(queued)
        begin_new_speech_turn(conn)
        kept = _drain_owned(conn)
        self.assertEqual(kept, [])
        self.reminders.release_reminder_claim("agent-a", rec["id"])
        due = self.reminders.due_reminders("agent-a")
        self.assertEqual([item["id"] for item in due], [rec["id"]])
        self.assertFalse(due[0].get("fired"))

    def test_daily_reminder_does_not_roll_forward_when_speech_is_dropped(self):
        rec = self.reminders.add_reminder(
            "agent-a", "stretch", int(time.time()) - 5, recurring="daily"
        )
        original_due = rec["due_at"]
        conn = _bind_handler()
        generation = begin_server_speech_turn(conn)
        self.assertTrue(self.reminders.claim_reminder("agent-a", rec["id"]))
        self.assertTrue(
            conn._cc_speak_now("This is your reminder to stretch.", generation=generation)
        )
        begin_new_speech_turn(conn)
        _drain_owned(conn)
        self.reminders.release_reminder_claim("agent-a", rec["id"])
        stored = self.reminders.due_reminders("agent-a")[0]
        self.assertEqual(stored["due_at"], original_due)

    def test_owned_reminder_transmission_marks_fired_without_claiming_playback(self):
        rec = self.reminders.add_reminder("agent-a", "drink water", int(time.time()) - 5)
        conn = _bind_handler()
        generation = begin_server_speech_turn(conn)
        self.assertTrue(self.reminders.claim_reminder("agent-a", rec["id"]))
        self.assertTrue(
            conn._cc_speak_now("This is your reminder to drink water.", generation=generation)
        )
        mark_owned_transmission_completed(conn, generation)
        self.reminders.mark_fired("agent-a", rec["id"])
        self.assertEqual(self.reminders.due_reminders("agent-a"), [])
        source = (ROOT / "core" / "connection.py").read_text()
        self.assertIn("Owned transmission only", source)
        self.assertNotIn("playback confirmed", source.lower())

    def test_aborted_reminder_before_transmission_stays_due(self):
        rec = self.reminders.add_reminder("agent-a", "walk", int(time.time()) - 5)
        conn = _bind_handler()
        generation = begin_server_speech_turn(conn)
        self.assertTrue(self.reminders.claim_reminder("agent-a", rec["id"]))
        self.assertTrue(conn._cc_speak_now("This is your reminder to walk.", generation=generation))
        cancel_speech_turn(conn)
        self.reminders.release_reminder_claim("agent-a", rec["id"])
        due = self.reminders.due_reminders("agent-a")
        self.assertEqual([item["id"] for item in due], [rec["id"]])


class PortalAndQueueArchitectureTest(unittest.IsolatedAsyncioTestCase):
    async def test_portal_last_carries_generation_and_later_turn_does_not_stop_newer_speech(self):
        conn = FakeConn()
        older = conn.cc_speech_generation
        turn_id = new_portal_turn_id()
        started = await start_delayed_portal_acknowledgement(
            conn, "What's my oxygen?", turn_id, fake_send_stt, generation=older
        )
        self.assertTrue(started)
        conn.apply_protocol_from_queue = lambda: None  # type: ignore[method-assign]
        self.assertTrue(conn._cc_finish_open_speech(generation=older))
        queued = []
        while True:
            try:
                queued.append(conn.tts.tts_text_queue.get_nowait())
            except queue.Empty:
                break
        lasts = [item for item in queued if item.sentence_type == SentenceType.LAST]
        self.assertTrue(lasts)
        self.assertTrue(all(item.speech_generation == older for item in lasts))
        newer = begin_new_speech_turn(conn)
        self.assertFalse(tts_message_owns(conn, older))
        self.assertTrue(tts_message_owns(conn, newer))
        kept = [item for item in queued if tts_message_owns(conn, item.speech_generation)]
        self.assertEqual(kept, [])
        source = (ROOT / "core" / "connection.py").read_text()
        finish = source.split("def _cc_finish_open_speech", 1)[1].split("\n    def ", 1)[0]
        self.assertIn("speech_generation=generation", finish)

    async def test_failed_queue_does_not_mark_portal_delivery(self):
        conn = FakeConn()
        marks: list[str] = []
        conn._cc_mark_portal_speech = lambda request_id, session_id=None: marks.append(request_id)
        conn._cc_speak_now = lambda *a, **k: False  # type: ignore[method-assign]
        trigger = {
            "handled": True,
            "spokenResponse": OXYGEN_ANSWER,
            "portalInformation": {"requestId": "pir-failed-queue"},
        }
        await speak_completed_trigger(
            conn,
            "What's my oxygen?",
            trigger,
            fake_send_stt,
            generation=conn.cc_speech_generation,
        )
        self.assertEqual(marks, [])

    async def test_finish_pending_failed_speech_does_not_mark_delivery(self):
        conn = FakeConn()
        marks: list[str] = []
        conn._cc_mark_portal_speech = lambda request_id, session_id=None: marks.append(request_id)
        turn_id = new_portal_turn_id()
        await start_delayed_portal_acknowledgement(
            conn, "What's my oxygen?", turn_id, fake_send_stt, generation=conn.cc_speech_generation
        )
        conn._cc_speak_open_segment = lambda *a, **k: False  # type: ignore[method-assign]
        trigger = {
            "handled": True,
            "spokenResponse": OXYGEN_ANSWER,
            "portalInformation": {"requestId": "pir-finish-failed"},
        }
        await finish_pending_portal_turn(
            conn, turn_id, trigger, True, generation=conn.cc_speech_generation
        )
        self.assertEqual(marks, [])

    async def test_wait_reports_superseded_queued_speech(self):
        conn = FakeConn()
        generation = conn.cc_speech_generation
        begin_new_speech_turn(conn)
        outcome = await wait_for_owned_transmission(conn, generation, timeout_s=0.2)
        self.assertEqual(outcome, SPEECH_SUPERSEDED)

    async def test_mocked_transport_consumes_queue_and_records_transmission(self):
        conn = FakeConn()
        generation = conn.cc_speech_generation
        conn.llm_finish_task = False
        conn.tts.tts_text_queue.put(
            TTSMessageDTO("s1", SentenceType.FIRST, ContentType.ACTION, speech_generation=generation)
        )
        conn.tts.tts_text_queue.put(
            TTSMessageDTO(
                "s1",
                SentenceType.MIDDLE,
                ContentType.TEXT,
                content_detail="Good morning.",
                speech_generation=generation,
            )
        )
        conn.tts.tts_text_queue.put(
            TTSMessageDTO("s1", SentenceType.LAST, ContentType.ACTION, speech_generation=generation)
        )
        conn.client_is_speaking = True
        conn.device_state = "speaking"
        conn.llm_finish_task = True
        conn.apply_protocol_from_queue()
        self.assertEqual(conn.transmitted, ["Good morning."])
        self.assertEqual(conn.cc_last_transmitted_generation, generation)
        outcome = await wait_for_owned_transmission(conn, generation, timeout_s=0.2)
        self.assertEqual(outcome, SPEECH_TRANSMITTED)

    async def test_partial_transmission_is_not_delivery(self):
        conn = FakeConn()
        generation = conn.cc_speech_generation
        conn.client_is_speaking = True
        conn.device_state = "speaking"
        conn.llm_finish_task = False
        conn.tts.tts_text_queue.put(
            TTSMessageDTO(
                "s1",
                SentenceType.MIDDLE,
                ContentType.TEXT,
                content_detail="Partial.",
                speech_generation=generation,
            )
        )
        conn.apply_protocol_from_queue()
        self.assertEqual(conn.transmitted, ["Partial."])
        self.assertNotEqual(conn.cc_last_transmitted_generation, generation)

    async def test_transport_failure_leaves_delivery_unmarked(self):
        conn = FakeConn()
        generation = conn.cc_speech_generation
        conn._cc_speak_now = lambda *a, **k: False  # type: ignore[method-assign]
        marks: list[str] = []
        conn._cc_mark_portal_speech = lambda request_id, session_id=None: marks.append(request_id)
        trigger = {
            "handled": True,
            "spokenResponse": OXYGEN_ANSWER,
            "portalInformation": {"requestId": "pir-transport"},
        }
        await speak_completed_trigger(
            conn, "What's my oxygen?", trigger, fake_send_stt, generation=generation
        )
        self.assertEqual(marks, [])


class InternalAndEntryPointTest(unittest.TestCase):
    def test_internal_speech_dropped_after_later_turn_is_not_kept(self):
        conn = _bind_handler()
        generation = begin_server_speech_turn(conn)
        self.assertTrue(conn._cc_speak_now("Please take your medicine.", generation=generation, log_turn=False))
        begin_new_speech_turn(conn)
        kept = _drain_owned(conn)
        self.assertEqual(kept, [])

    def test_missing_generation_fails_closed(self):
        conn = _bind_handler()
        begin_new_speech_turn(conn)
        self.assertFalse(tts_message_owns(conn, None))
        self.assertFalse(conn._cc_speak_now("hello"))

    def test_chat_without_generation_does_not_adopt_current_turn(self):
        conn = _bind_handler()
        begin_new_speech_turn(conn)
        result = conn.chat("Good morning")
        self.assertIsNone(result)
        self.assertEqual(conn.llm.calls, 0)

    def test_speech_entry_points_stamp_generation(self):
        files = {
            "finish": (ROOT / "core" / "connection.py").read_text(),
            "music": (ROOT / "plugins_func" / "functions" / "play_music.py").read_text(),
            "bind": (ROOT / "core" / "handle" / "receiveAudioHandle.py").read_text(),
            "linker": (ROOT / "core" / "providers" / "tts" / "linkerai.py").read_text(),
            "asr": (ROOT / "core" / "providers" / "asr" / "base.py").read_text(),
            "intent": (ROOT / "core" / "handle" / "intentHandler.py").read_text(),
            "audio": (ROOT / "core" / "handle" / "sendAudioHandle.py").read_text(),
        }
        self.assertIn("speech_generation=generation", files["finish"])
        self.assertIn("speech_generation=music_generation", files["music"])
        self.assertIn("enqueue_tts_audio", files["bind"])
        self.assertIn("tts_message_owns", files["linker"])
        self.assertIn("originating_generation", files["asr"])
        self.assertNotIn("cc_speech_generation", files["intent"].split("originating = generation", 1)[1][:200])
        self.assertIn("tts_message_owns", files["audio"])


class ConcurrentConversationTest(unittest.TestCase):
    def test_server_speech_refused_while_device_is_speaking(self):
        conn = _bind_handler()
        begin_new_speech_turn(conn)
        conn.client_is_speaking = True
        self.assertIsNone(begin_server_speech_turn(conn))


if __name__ == "__main__":
    unittest.main()
