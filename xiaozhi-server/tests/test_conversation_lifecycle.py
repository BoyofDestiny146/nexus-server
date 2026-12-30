"""Conversation lifecycle regressions for delayed chat, in-chat speech, and reminders.

Mocked LLM and TTS only. No paid AI or TTS. Successful queueing is not
physical speaker playback. Firmware does not confirm playback.
"""
from __future__ import annotations

import asyncio
import os
import queue
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.handle.portal_speech_turn import (  # noqa: E402
    begin_new_speech_turn,
    cancel_speech_turn,
    originating_turn_owns,
    tts_message_owns,
)
from core.providers.tts.dto.dto import ContentType, SentenceType, TTSMessageDTO  # noqa: E402
from core.utils.dialogue import Dialogue  # noqa: E402


class _Logger:
    def bind(self, **kwargs):
        return self

    def info(self, *args, **kwargs):
        return None

    def debug(self, *args, **kwargs):
        return None

    def warning(self, *args, **kwargs):
        return None

    def error(self, *args, **kwargs):
        return None


class FakeStopEvent:
    def __init__(self) -> None:
        self._set = False

    def is_set(self) -> bool:
        return self._set

    def set(self) -> None:
        self._set = True


class FakeWebSocket:
    def __init__(self) -> None:
        self.closed = False


class FakeTTS:
    def __init__(self) -> None:
        self.tts_text_queue: queue.Queue = queue.Queue()
        self.spoken: list[str] = []

    def tts_one_sentence(
        self,
        conn,
        content_type,
        content_detail=None,
        content_file=None,
        sentence_id=None,
        speech_generation=None,
    ):
        if content_detail:
            self.spoken.append(content_detail)
            self.tts_text_queue.put(
                TTSMessageDTO(
                    sentence_id=conn.sentence_id,
                    sentence_type=SentenceType.MIDDLE,
                    content_type=content_type,
                    content_detail=content_detail,
                    speech_generation=speech_generation,
                )
            )


class FakeLLM:
    def __init__(self) -> None:
        self.calls = 0
        self.reply = "Good morning. I am here if you need anything."
        self.hold = None

    def response(self, session_id, messages, max_tokens=None):
        self.calls += 1
        if self.hold is not None:
            self.hold.wait(timeout=2)
        yield self.reply

    def response_with_functions(self, session_id, messages, functions=None, max_tokens=None):
        self.calls += 1
        yield self.reply, None


async def _async_none(*args, **kwargs):
    return None


def _extract_method(src: str, name: str) -> str:
    marker = f"    def {name}("
    start = src.index(marker)
    rest = src[start + len(marker) :]
    nxt = rest.find("\n    def ")
    body = src[start:] if nxt < 0 else src[start : start + len(marker) + nxt]
    return "\n".join(line[4:] if line.startswith("    ") else line for line in body.splitlines())


def _bind_handler():
    from core.utils.dialogue import Message

    src = (ROOT / "core" / "connection.py").read_text()
    ns = {
        "TAG": "lifecycle-test",
        "uuid": __import__("uuid"),
        "time": time,
        "asyncio": asyncio,
        "json": __import__("json"),
        "re": __import__("re"),
        "Message": Message,
        "TTSMessageDTO": TTSMessageDTO,
        "SentenceType": SentenceType,
        "ContentType": ContentType,
        "textUtils": types.SimpleNamespace(get_emotion=_async_none),
    }
    for name in ("_cc_owns_turn", "_cc_speak_now", "chat", "_handle_function_result"):
        exec(_extract_method(src, name), ns)

    conn = types.SimpleNamespace()
    conn.logger = _Logger()
    conn.tts = FakeTTS()
    conn.llm = FakeLLM()
    conn.dialogue = Dialogue()
    conn.memory = None
    conn.intent_type = "nointent"
    conn.session_id = "sess-lifecycle"
    conn.device_id = "80:45:6B:4D:5D:74"
    conn.client_abort = False
    conn.stop_event = FakeStopEvent()
    conn.websocket = FakeWebSocket()
    conn.client_is_speaking = False
    conn.llm_finish_task = True
    conn.sentence_id = None
    conn.close_after_chat = False
    conn.config = {"voiceprint": {}}
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    conn.loop = loop
    conn._test_loop_thread = thread
    conn.cc_speech_generation = 0
    conn.cc_speech_session_id = conn.session_id
    conn.cc_cancelled_generation = None
    conn.cc_chat_generation = None
    conn.cc_last_transmitted_generation = None
    conn.cc_speech_delivery_states = {}
    conn.cc_response_length = "brief"
    conn.cc_portal_pending = False
    conn.cc_open_speech = False
    conn._cc_owns_turn = ns["_cc_owns_turn"].__get__(conn)
    conn._cc_speak_now = ns["_cc_speak_now"].__get__(conn)
    conn.chat = ns["chat"].__get__(conn)
    conn._cc_is_camera_request = lambda query: False
    conn._cc_is_goodbye = lambda query: False
    conn._cc_ground_calendar_messages = lambda query, messages: messages
    conn._cc_ground_llm_messages = lambda query, messages: messages
    conn._cc_maybe_knowledge_revel = lambda query: None
    conn._handle_function_result = ns["_handle_function_result"].__get__(conn)
    return conn


class DelayedChatOwnershipTest(unittest.TestCase):
    def test_delayed_chat_keeps_original_generation_and_does_not_adopt_newer_turn(self):
        conn = _bind_handler()
        older = begin_new_speech_turn(conn)
        newer = begin_new_speech_turn(conn)
        conn.cc_chat_generation = newer
        result = conn.chat(
            "What time is it?",
            generation=older,
            session_id=conn.session_id,
        )
        self.assertIsNone(result)
        self.assertEqual(conn.llm.calls, 0)
        self.assertEqual(conn.tts.spoken, [])
        self.assertEqual(conn.dialogue.dialogue, [])
        self.assertTrue(originating_turn_owns(conn, newer, conn.session_id))

    def test_superseded_chat_does_not_submit_model_or_enqueue_speech(self):
        conn = _bind_handler()
        generation = begin_new_speech_turn(conn)
        cancel_speech_turn(conn)
        result = conn.chat(
            "Tell me a story",
            generation=generation,
            session_id=conn.session_id,
        )
        self.assertIsNone(result)
        self.assertEqual(conn.llm.calls, 0)
        self.assertEqual(conn.tts.spoken, [])

    def test_owned_ordinary_chat_still_speaks(self):
        conn = _bind_handler()
        generation = begin_new_speech_turn(conn)
        result = conn.chat(
            "Good morning",
            generation=generation,
            session_id=conn.session_id,
        )
        self.assertTrue(result)
        self.assertEqual(conn.llm.calls, 1)
        queued = []
        while True:
            try:
                queued.append(conn.tts.tts_text_queue.get_nowait())
            except queue.Empty:
                break
        spoken = [item.content_detail for item in queued if item.content_detail]
        self.assertTrue(spoken)

    def test_start_to_chat_passes_immutable_generation_into_chat(self):
        handle = (ROOT / "core" / "handle" / "receiveAudioHandle.py").read_text()
        start = handle.split("async def startToChat(conn, text):", 1)[1]
        self.assertIn("generation=speech_generation", start)
        self.assertIn("session_id=getattr(conn, \"session_id\", None)", start)
        chat = (ROOT / "core" / "connection.py").read_text()
        chat_fn = chat.split("def chat(self, query, tool_call=False, depth=0, generation=None, session_id=None):", 1)[1]
        chat_fn = chat_fn.split("\n    def ", 1)[0]
        self.assertNotIn('getattr(self, "cc_chat_generation"', chat_fn)


class InChatSpeechOwnershipTest(unittest.TestCase):
    def test_in_chat_reminder_confirmation_uses_originating_generation(self):
        conn = _bind_handler()
        older = begin_new_speech_turn(conn)
        newer = begin_new_speech_turn(conn)
        spoken = conn._cc_speak_now(
            "Okay, I'll remind you to take your medicine in 20 minutes.",
            generation=older,
        )
        self.assertFalse(spoken)
        self.assertEqual(conn.tts.spoken, [])
        owned = conn._cc_speak_now(
            "Okay, I'll remind you to take your medicine in 20 minutes.",
            generation=newer,
        )
        self.assertTrue(owned)
        chat = (ROOT / "core" / "connection.py").read_text()
        chat_fn = chat.split("def chat(self, query, tool_call=False, depth=0, generation=None, session_id=None):", 1)[1]
        chat_fn = chat_fn.split("\n    def ", 1)[0]
        self.assertIn("generation=speak_generation", chat_fn)
        self.assertNotIn("self._cc_speak_now(msg)", chat_fn)

    def test_stale_tts_message_does_not_own_newer_turn(self):
        conn = _bind_handler()
        older = begin_new_speech_turn(conn)
        begin_new_speech_turn(conn)
        self.assertFalse(tts_message_owns(conn, older))
        self.assertFalse(tts_message_owns(conn, None))
        self.assertTrue(tts_message_owns(conn, conn.cc_speech_generation))


class ReminderDeliveryTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._path = Path(self._tmpdir.name) / "reminders.json"
        os.environ["CC_REMINDERS_PATH"] = str(self._path)
        import importlib
        import config.reminders as reminders

        self.reminders = importlib.reload(reminders)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_aborted_reminder_is_not_marked_fired(self):
        rec = self.reminders.add_reminder("agent-a", "take your medicine", int(time.time()) - 5)
        conn = _bind_handler()
        begin_new_speech_turn(conn)
        cancel_speech_turn(conn)
        claimed = self.reminders.claim_reminder("agent-a", rec["id"])
        self.assertTrue(claimed)
        spoken = conn._cc_speak_now(
            "This is your reminder to take your medicine.",
            generation=conn.cc_speech_generation,
        )
        self.assertFalse(spoken)
        if spoken and not conn.client_abort:
            self.reminders.mark_fired("agent-a", rec["id"])
        else:
            self.reminders.release_reminder_claim("agent-a", rec["id"])
        due = self.reminders.due_reminders("agent-a")
        self.assertEqual([item["id"] for item in due], [rec["id"]])
        self.assertFalse(due[0].get("fired"))

    def test_successful_queue_marks_fired_without_claiming_playback(self):
        from core.handle.portal_speech_turn import mark_owned_transmission_completed

        rec = self.reminders.add_reminder("agent-a", "drink water", int(time.time()) - 5)
        conn = _bind_handler()
        generation = begin_new_speech_turn(conn)
        self.assertTrue(self.reminders.claim_reminder("agent-a", rec["id"]))
        spoken = conn._cc_speak_now(
            "This is your reminder to drink water.",
            generation=generation,
        )
        self.assertTrue(spoken)
        self.assertEqual([item["id"] for item in self.reminders.due_reminders("agent-a")], [])
        mark_owned_transmission_completed(conn, generation)
        self.reminders.mark_fired("agent-a", rec["id"])
        self.assertEqual(self.reminders.due_reminders("agent-a"), [])
        source = (ROOT / "core" / "connection.py").read_text()
        loop = source.split("async def _cc_reminder_loop(self):", 1)[1]
        loop = loop.split("\n    def ", 1)[0]
        self.assertIn("claim_reminder", loop)
        self.assertIn("release_reminder_claim", loop)
        self.assertIn("wait_for_owned_transmission", loop)
        self.assertIn("_cc_begin_server_speech", loop)
        self.assertNotIn("if spoken and not self.client_abort", loop)

    def test_duplicate_claim_prevents_second_delivery(self):
        rec = self.reminders.add_reminder("agent-a", "stretch", int(time.time()) - 5)
        self.assertTrue(self.reminders.claim_reminder("agent-a", rec["id"]))
        self.assertFalse(self.reminders.claim_reminder("agent-a", rec["id"]))
        self.assertEqual(self.reminders.due_reminders("agent-a"), [])
        self.reminders.release_reminder_claim("agent-a", rec["id"])
        self.assertEqual([item["id"] for item in self.reminders.due_reminders("agent-a")], [rec["id"]])


class SpeechEntryPointReviewTest(unittest.TestCase):
    def test_speech_entry_points_use_shared_ownership(self):
        files = {
            "connection": (ROOT / "core" / "connection.py").read_text(),
            "intent": (ROOT / "core" / "handle" / "intentHandler.py").read_text(),
            "portal": (ROOT / "core" / "handle" / "portal_speech_turn.py").read_text(),
            "tts": (ROOT / "core" / "providers" / "tts" / "base.py").read_text(),
            "speak": (ROOT / "core" / "api" / "speak_handler.py").read_text(),
            "asr": (ROOT / "core" / "providers" / "asr" / "base.py").read_text(),
        }
        self.assertIn("originating_turn_owns", files["connection"])
        self.assertIn("originating_turn_owns", files["intent"])
        self.assertIn("originating_turn_owns", files["portal"])
        self.assertIn("tts_message_owns", files["tts"])
        self.assertIn("queued is False", files["speak"])
        self.assertIn("generation=", files["asr"])

    def test_disconnect_and_reconnect_session_mismatch_fails_closed(self):
        conn = _bind_handler()
        generation = begin_new_speech_turn(conn)
        conn.session_id = "sess-reconnected"
        self.assertFalse(originating_turn_owns(conn, generation, "sess-lifecycle"))
        result = conn.chat("Hello again", generation=generation, session_id="sess-lifecycle")
        self.assertIsNone(result)
        self.assertEqual(conn.llm.calls, 0)


class ConcurrentTurnTest(unittest.IsolatedAsyncioTestCase):
    async def test_delayed_ordinary_chat_after_newer_turn_stays_silent(self):
        from tests.test_portal_speech_bugbot import ChatConn, _install_start_to_chat_stubs

        _install_start_to_chat_stubs()
        import core.handle.receiveAudioHandle as receive

        startToChat = receive.startToChat
        conn = ChatConn()
        conn.cmd_exit = []
        submitted: list[tuple] = []

        def _submit(fn, *args, **kwargs):
            submitted.append((fn, args, kwargs))

        conn.executor.submit = _submit
        receive.handle_user_intent = __import__("unittest.mock", fromlist=["AsyncMock"]).AsyncMock(
            return_value=False
        )
        db = sys.modules["config.careconnect_db"]
        db.lookup_agent_id = lambda *a, **k: "agent-betty"
        db.post_command_trigger = lambda *a, **k: None
        db.post_revel_command = lambda *a, **k: None
        await startToChat(conn, "Good morning")
        first_generation = conn.cc_speech_generation
        await startToChat(conn, "What day is it?")
        second_generation = conn.cc_speech_generation
        self.assertNotEqual(first_generation, second_generation)
        self.assertEqual(len(submitted), 2)
        self.assertEqual(submitted[0][2].get("generation"), first_generation)
        self.assertEqual(submitted[1][2].get("generation"), second_generation)


if __name__ == "__main__":
    unittest.main()
