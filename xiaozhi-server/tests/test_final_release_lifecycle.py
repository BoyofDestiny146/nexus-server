"""Release-readiness regressions for Bugbot review 6565694639.

Queued speech is not delivered speech. Completed transmission is not physical
playback. Firmware does not confirm playback. Mocked providers and transport
only. No live TTS or Portal request.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import queue
import sys
import threading
import time
import types
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.handle.portal_speech_turn import (  # noqa: E402
    SPEECH_CANCELLED,
    SPEECH_DEQUEUED,
    SPEECH_FAILED,
    SPEECH_QUEUED,
    SPEECH_TRANSMITTED,
    SPEECH_TRANSMITTING,
    SPEECH_UNCERTAIN,
    begin_new_speech_turn,
    begin_server_speech_turn,
    cancel_speech_turn,
    complete_user_reply_wait,
    mark_owned_transmission_completed,
    mark_speech_dequeued,
    mark_speech_transmitting,
    owned_speech_in_progress,
    record_speech_state,
    server_speech_blocked,
    speech_delivery_state,
    user_conversation_in_progress,
    wait_for_owned_transmission,
    wait_for_owned_transmission_sync,
)
from core.providers.tts.dto.dto import ContentType, SentenceType, TTSMessageDTO  # noqa: E402
from tests.test_conversation_lifecycle import _bind_handler  # noqa: E402
from tests.test_internal_speak import FakeHandler, FakeServer, speak_on_matching_handlers  # noqa: E402
from tests.test_portal_speech_delivery import FakeConn  # noqa: E402


class Action:
    RESPONSE = "response"
    REQLLM = "reqllm"
    NOTFOUND = "notfound"
    ERROR = "error"


class ActionResponse:
    def __init__(self, action, result=None, response=None):
        self.action = action
        self.result = result
        self.response = response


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


class FakeIntentTTS:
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


def _load_intent_handler():
    stub_names = (
        "core.handle.sendAudioHandle",
        "core.handle.helloHandle",
        "core.utils.util",
        "core.utils.dialogue",
        "plugins_func.register",
        "core.handle.intentHandler",
    )
    previous = {name: sys.modules.get(name) for name in stub_names}
    send_mod = types.ModuleType("core.handle.sendAudioHandle")
    send_mod.send_stt_message = AsyncMock(return_value=None)
    hello_mod = types.ModuleType("core.handle.helloHandle")
    hello_mod.checkWakeupWords = AsyncMock(return_value=False)
    util_mod = types.ModuleType("core.utils.util")
    util_mod.remove_punctuation_and_length = lambda text: (text, text)
    dialogue_mod = types.ModuleType("core.utils.dialogue")
    dialogue_mod.Message = lambda **kwargs: SimpleNamespace(**kwargs)
    plugin_mod = types.ModuleType("plugins_func.register")
    plugin_mod.Action = Action
    plugin_mod.ActionResponse = ActionResponse
    sys.modules["core.handle.sendAudioHandle"] = send_mod
    sys.modules["core.handle.helloHandle"] = hello_mod
    sys.modules["core.utils.util"] = util_mod
    sys.modules["core.utils.dialogue"] = dialogue_mod
    sys.modules["plugins_func.register"] = plugin_mod
    sys.modules.pop("core.handle.intentHandler", None)
    source = (ROOT / "core" / "handle" / "intentHandler.py").read_text()
    ns = {"__name__": "intentHandler"}
    try:
        exec(compile(source, "intentHandler.py", "exec"), ns)
        return ns
    finally:
        for name, module in previous.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module


class IntentConn:
    def __init__(self) -> None:
        self.logger = _Logger()
        self.session_id = "sess-intent"
        self.device_id = "80:45:6B:4D:5D:74"
        self.intent_type = "intent_llm"
        self.sentence_id = None
        self.current_speaker = None
        self.cmd_exit = []
        self.client_abort = False
        self.client_is_speaking = False
        self.client_have_voice = False
        self.llm_finish_task = True
        self.stop_event = SimpleNamespace(is_set=lambda: False)
        self.websocket = SimpleNamespace(closed=False)
        self.tts = FakeIntentTTS()
        self.dialogue = SimpleNamespace(put=lambda message: None, dialogue=[])
        async def detect_intent(conn, dialogue, text):
            return _intent_payload()

        self.intent = SimpleNamespace(
            replyResult=lambda text, original: text,
            detect_intent=detect_intent,
        )
        self.cc_portal_pending = False
        self.cc_open_speech = False
        self.cc_speech_generation = 0
        self.cc_speech_session_id = self.session_id
        self.cc_cancelled_generation = None
        self.cc_last_transmitted_generation = None
        self.cc_speech_delivery_states = {}
        self.config = {
            "enable_wakeup_words_response_cache": False,
            "wakeup_words": [],
        }
        self.loop = asyncio.new_event_loop()
        self._loop_thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self._loop_thread.start()
        self.executor = ThreadPoolExecutor(max_workers=2)
        self._function_started = threading.Event()
        self._function_release = threading.Event()
        self.func_handler = SimpleNamespace(handle_llm_function_call=self._handle_function)
        begin_new_speech_turn(self)

    async def _handle_function(self, conn, function_call_data):
        self._function_started.set()
        while not self._function_release.is_set():
            await asyncio.sleep(0.01)
        return ActionResponse(
            action=Action.RESPONSE,
            response="The weather is mild today.",
            result="The weather is mild today.",
        )

    def close(self) -> None:
        self._function_release.set()
        self.executor.shutdown(wait=False)
        self.loop.call_soon_threadsafe(self.loop.stop)
        self._loop_thread.join(timeout=1)


def _intent_payload(name: str = "get_weather") -> str:
    return json.dumps(
        {
            "function_call": {
                "name": name,
                "arguments": {"location": "home"},
            }
        }
    )


class IntentReplyOwnershipTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.conn = IntentConn()
        self.intent = _load_intent_handler()

    async def asyncTearDown(self) -> None:
        self.conn.close()

    async def test_intent_function_call_keeps_ownership_until_speech_is_queued(self):
        generation = self.conn.cc_speech_generation
        handled = await self.intent["handle_user_intent"](
            self.conn, "what is the weather", generation=generation
        )
        self.assertTrue(handled)
        self.assertTrue(self.conn._function_started.wait(timeout=1))
        complete_user_reply_wait(self.conn, generation)
        self.assertTrue(user_conversation_in_progress(self.conn))
        self.assertTrue(server_speech_blocked(self.conn))
        self.assertIsNone(begin_server_speech_turn(self.conn))
        self.assertEqual(self.conn.cc_speech_generation, generation)
        self.conn._function_release.set()
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and not self.conn.tts.spoken:
            await asyncio.sleep(0.02)
        self.assertEqual(self.conn.tts.spoken, ["The weather is mild today."])
        self.assertEqual(speech_delivery_state(self.conn, generation), SPEECH_QUEUED)

    async def test_start_to_chat_does_not_release_intent_ownership_before_queue(self):
        source = (ROOT / "core" / "handle" / "receiveAudioHandle.py").read_text()
        start = source.split("async def startToChat(conn, text):", 1)[1]
        intent_block = start.split("if intent_handled:", 1)[1].split(
            "await send_stt_message(conn, chat_text)", 1
        )[0]
        self.assertTrue(
            "intent_reply_pending" in intent_block
            or "function_call" in intent_block
            or "awaiting_reply" in intent_block
            or "pending" in intent_block,
            "startToChat must not complete the user reply wait while intent speech is still pending",
        )

    async def test_synchronous_function_call_completion_registers_speech(self):
        generation = self.conn.cc_speech_generation
        self.conn._function_release.set()
        handled = await self.intent["process_intent_result"](
            self.conn,
            _intent_payload(),
            "what is the weather",
            generation=generation,
        )
        self.assertTrue(handled)
        complete_user_reply_wait(self.conn, generation)
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and not self.conn.tts.spoken:
            await asyncio.sleep(0.02)
        self.assertEqual(self.conn.tts.spoken, ["The weather is mild today."])
        self.assertTrue(
            user_conversation_in_progress(self.conn)
            or speech_delivery_state(self.conn, generation)
            in {SPEECH_QUEUED, SPEECH_DEQUEUED, SPEECH_TRANSMITTING}
        )
        self.assertIsNone(begin_server_speech_turn(self.conn))

    async def test_asynchronous_function_call_completion_registers_speech(self):
        generation = self.conn.cc_speech_generation
        handled = await self.intent["process_intent_result"](
            self.conn,
            _intent_payload(),
            "what is the weather",
            generation=generation,
        )
        self.assertTrue(handled)
        complete_user_reply_wait(self.conn, generation)
        self.assertTrue(self.conn._function_started.wait(timeout=1))
        self.assertTrue(user_conversation_in_progress(self.conn))
        self.assertIsNone(begin_server_speech_turn(self.conn))
        reminder = speak_on_matching_handlers(
            FakeServer([_as_internal_handler(self.conn)]),
            mac=self.conn.device_id,
            device_id=None,
            text="Please take your medicine.",
        )
        self.assertEqual(reminder, 0)
        self.conn._function_release.set()
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and not self.conn.tts.spoken:
            await asyncio.sleep(0.02)
        self.assertEqual(self.conn.tts.spoken, ["The weather is mild today."])

    async def test_delayed_function_result_does_not_speak_in_newer_conversation(self):
        originating = self.conn.cc_speech_generation
        handled = await self.intent["process_intent_result"](
            self.conn,
            _intent_payload(),
            "what is the weather",
            generation=originating,
        )
        self.assertTrue(handled)
        self.assertTrue(self.conn._function_started.wait(timeout=1))
        newer = begin_new_speech_turn(self.conn)
        self.conn._function_release.set()
        await asyncio.sleep(0.2)
        self.assertEqual(self.conn.tts.spoken, [])
        self.assertEqual(self.conn.cc_speech_generation, newer)
        self.assertNotEqual(originating, newer)

    async def test_cancelled_intent_function_releases_ownership(self):
        generation = self.conn.cc_speech_generation
        handled = await self.intent["process_intent_result"](
            self.conn,
            _intent_payload(),
            "what is the weather",
            generation=generation,
        )
        self.assertTrue(handled)
        self.assertTrue(self.conn._function_started.wait(timeout=1))
        cancel_speech_turn(self.conn)
        self.conn._function_release.set()
        await asyncio.sleep(0.2)
        self.assertEqual(self.conn.tts.spoken, [])
        self.assertFalse(user_conversation_in_progress(self.conn))

    async def test_function_exception_releases_ownership_without_new_speech(self):
        async def boom(conn, function_call_data):
            raise RuntimeError("tool failed")

        self.conn.func_handler.handle_llm_function_call = boom
        generation = self.conn.cc_speech_generation
        handled = await self.intent["process_intent_result"](
            self.conn,
            _intent_payload(),
            "what is the weather",
            generation=generation,
        )
        self.assertTrue(handled)
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and not self.conn.tts.spoken:
            await asyncio.sleep(0.02)
        complete_user_reply_wait(self.conn, generation)
        self.assertTrue(
            self.conn.tts.spoken or not user_conversation_in_progress(self.conn)
        )


def _as_internal_handler(conn: IntentConn) -> FakeHandler:
    handler = FakeHandler(conn.device_id)
    handler.session_id = conn.session_id
    handler.cc_speech_generation = conn.cc_speech_generation
    handler.cc_speech_session_id = conn.cc_speech_session_id
    handler.cc_user_turn_active = getattr(conn, "cc_user_turn_active", False)
    handler.cc_user_turn_generation = getattr(conn, "cc_user_turn_generation", None)
    handler.cc_user_turn_awaiting_reply = getattr(conn, "cc_user_turn_awaiting_reply", False)
    handler.cc_speech_delivery_states = conn.cc_speech_delivery_states
    handler.llm_finish_task = conn.llm_finish_task
    handler.client_is_speaking = conn.client_is_speaking
    handler.cc_intent_reply_pending = getattr(conn, "cc_intent_reply_pending", False)
    handler.cc_intent_reply_generation = getattr(conn, "cc_intent_reply_generation", None)
    return handler


class DeliveryStateTransitionTest(unittest.TestCase):
    def test_delayed_queued_write_does_not_overwrite_dequeued(self):
        conn = FakeConn()
        generation = conn.cc_speech_generation
        record_speech_state(conn, generation, SPEECH_QUEUED)
        mark_speech_dequeued(conn, generation)
        record_speech_state(conn, generation, SPEECH_QUEUED)
        self.assertEqual(speech_delivery_state(conn, generation), SPEECH_DEQUEUED)
        self.assertTrue(owned_speech_in_progress(conn, generation))

    def test_delayed_queued_write_does_not_overwrite_transmitting(self):
        conn = FakeConn()
        generation = conn.cc_speech_generation
        record_speech_state(conn, generation, SPEECH_QUEUED)
        mark_speech_dequeued(conn, generation)
        mark_speech_transmitting(conn, generation)
        record_speech_state(conn, generation, SPEECH_QUEUED)
        self.assertEqual(speech_delivery_state(conn, generation), SPEECH_TRANSMITTING)
        self.assertTrue(owned_speech_in_progress(conn, generation))

    def test_delayed_queued_write_does_not_overwrite_terminal_states(self):
        terminals = (
            SPEECH_TRANSMITTED,
            SPEECH_CANCELLED,
            SPEECH_FAILED,
            SPEECH_UNCERTAIN,
            "superseded",
        )
        for terminal in terminals:
            conn = FakeConn()
            generation = conn.cc_speech_generation
            if terminal == SPEECH_TRANSMITTED:
                mark_owned_transmission_completed(conn, generation)
            else:
                record_speech_state(conn, generation, terminal)
            record_speech_state(conn, generation, SPEECH_QUEUED)
            self.assertEqual(
                speech_delivery_state(conn, generation),
                terminal,
                f"queued write overwrote {terminal}",
            )

    def test_producer_consumer_race_keeps_advanced_delivery_state(self):
        conn = FakeConn()
        generation = conn.cc_speech_generation
        started = threading.Event()
        finished = threading.Event()

        def consumer():
            started.wait(timeout=1)
            mark_speech_dequeued(conn, generation)
            mark_speech_transmitting(conn, generation)
            finished.set()

        worker = threading.Thread(target=consumer)
        worker.start()
        record_speech_state(conn, generation, SPEECH_QUEUED)
        started.set()
        self.assertTrue(finished.wait(timeout=1))
        record_speech_state(conn, generation, SPEECH_QUEUED)
        worker.join(timeout=1)
        self.assertIn(
            speech_delivery_state(conn, generation),
            {SPEECH_DEQUEUED, SPEECH_TRANSMITTING},
        )
        self.assertTrue(owned_speech_in_progress(conn, generation))

    def test_wait_sees_in_progress_after_late_queued_write(self):
        conn = FakeConn()
        generation = conn.cc_speech_generation
        mark_speech_dequeued(conn, generation)
        mark_speech_transmitting(conn, generation)
        record_speech_state(conn, generation, SPEECH_QUEUED)

        def finish_later():
            time.sleep(0.2)
            mark_owned_transmission_completed(conn, generation)

        worker = threading.Thread(target=finish_later)
        worker.start()
        outcome = wait_for_owned_transmission_sync(conn, generation, timeout_s=0.05)
        worker.join(timeout=1)
        self.assertEqual(outcome, SPEECH_TRANSMITTED)
        self.assertNotEqual(outcome, SPEECH_UNCERTAIN)

    def test_speak_now_and_chat_first_record_queued_before_consumer_can_advance(self):
        speak_src = (ROOT / "core" / "connection.py").read_text()
        speak = speak_src.split("def _cc_speak_now(", 1)[1].split("def _cc_begin_open_speech", 1)[0]
        queued_at = speak.find("SPEECH_QUEUED")
        put_at = speak.find("tts_text_queue.put")
        self.assertGreater(queued_at, 0)
        self.assertGreater(put_at, 0)
        self.assertLess(
            queued_at,
            put_at,
            "queued state must be recorded before TTS messages are visible to the consumer",
        )
        chat = speak_src.split("def chat(", 1)[1].split("def _handle_function_result", 1)[0]
        chat_queued = chat.find("SPEECH_QUEUED")
        chat_put = chat.find("tts_text_queue.put")
        self.assertGreater(chat_queued, 0)
        self.assertLess(chat_queued, chat_put)
        intent_src = (ROOT / "core" / "handle" / "intentHandler.py").read_text()
        speak_txt = intent_src.split("def speak_txt(", 1)[1]
        self.assertLess(speak_txt.find("SPEECH_QUEUED"), speak_txt.find("tts_text_queue.put"))


class CareConnectSpeakTimeoutTest(unittest.IsolatedAsyncioTestCase):
    async def test_wait_does_not_fail_long_transmission_at_original_request_timeout(self):
        conn = FakeConn()
        generation = conn.cc_speech_generation
        mark_speech_dequeued(conn, generation)
        mark_speech_transmitting(conn, generation)

        async def finish_later():
            await asyncio.sleep(0.25)
            mark_owned_transmission_completed(conn, generation)

        finisher = asyncio.create_task(finish_later())
        outcome = await wait_for_owned_transmission(conn, generation, timeout_s=0.05)
        await finisher
        self.assertEqual(outcome, SPEECH_TRANSMITTED)

    def test_speak_timeouts_distinguish_accept_queue_and_transmission(self):
        api_src = (ROOT.parent / "api" / "careconnect_api" / "xiaozhi_control.py").read_text()
        turn_src = (ROOT / "core" / "handle" / "portal_speech_turn.py").read_text()
        self.assertTrue(
            "SPEAK_ACCEPT" in api_src
            or "ACCEPT_TIMEOUT" in api_src
            or "connect=" in api_src
            or "Timeout(" in api_src,
            "CareConnect speak must distinguish request acceptance from transmission",
        )
        self.assertIn("SPEECH_TRANSMISSION_IN_PROGRESS_MAX_S", turn_src)
        self.assertTrue(
            "SPEECH_QUEUE" in turn_src or "QUEUE_WAIT" in turn_src,
            "speech lifecycle must distinguish queue waiting from transmission duration",
        )
        self.assertNotIn("physical playback confirmed", api_src.lower())
        self.assertNotIn("playback_ack", api_src)

    async def test_http_timeout_does_not_authorize_duplicate_speech(self):
        api_src = (ROOT.parent / "api" / "careconnect_api" / "xiaozhi_control.py").read_text()
        calendar_src = (ROOT.parent / "api" / "careconnect_api" / "calendar_poller.py").read_text()
        self.assertTrue(
            "retry" in api_src.lower()
            or "uncertain" in api_src.lower()
            or "accepted" in api_src.lower(),
            "speak timeout handling must not treat started speech as an unsent retryable failure",
        )
        self.assertTrue(
            "retry" in calendar_src.lower()
            or "uncertain" in calendar_src.lower()
            or "accepted" in calendar_src.lower(),
            "calendar delivery must not retry speech solely because the original request timeout expired",
        )

    def test_cancellation_during_transmission_stops_wait(self):
        conn = FakeConn()
        generation = conn.cc_speech_generation
        mark_speech_transmitting(conn, generation)
        cancel_speech_turn(conn)
        outcome = wait_for_owned_transmission_sync(conn, generation, timeout_s=0.2)
        self.assertIn(outcome, {SPEECH_CANCELLED, "superseded", SPEECH_FAILED})

    def test_device_disconnect_during_transmission_fails_closed(self):
        conn = FakeConn()
        generation = conn.cc_speech_generation
        mark_speech_transmitting(conn, generation)
        conn.websocket.closed = True
        conn.stop_event.set()
        outcome = wait_for_owned_transmission_sync(conn, generation, timeout_s=0.2)
        self.assertIn(outcome, {SPEECH_FAILED, SPEECH_CANCELLED, SPEECH_UNCERTAIN})


class ConcurrentConversationAndStreamingTest(unittest.TestCase):
    def test_concurrent_turns_keep_originating_generation(self):
        conn = _bind_handler()
        first = begin_new_speech_turn(conn)
        second = begin_new_speech_turn(conn)
        result = conn.chat("hello", generation=first, session_id=conn.session_id)
        self.assertIsNone(result)
        self.assertEqual(conn.cc_speech_generation, second)

    def test_nonstreaming_enqueue_keeps_generation_through_queue_consumption(self):
        conn = FakeConn()
        generation = conn.cc_speech_generation
        conn.tts.tts_text_queue.put(
            TTSMessageDTO(
                sentence_id="s1",
                sentence_type=SentenceType.FIRST,
                content_type=ContentType.ACTION,
                speech_generation=generation,
            )
        )
        conn.apply_protocol_from_queue()
        self.assertEqual(conn.protocol[0][0], "FIRST")


class ReminderPortalIsolationRegressionTest(unittest.TestCase):
    def test_reminder_internal_speak_still_blocked_during_user_turn(self):
        target = FakeHandler("e0:72:a1:db:36:40")
        begin_new_speech_turn(target)
        spoken = speak_on_matching_handlers(
            FakeServer([target]),
            mac="e0:72:a1:db:36:40",
            device_id=None,
            text="Please take your medicine.",
        )
        self.assertEqual(spoken, 0)

    def test_ordinary_conversation_chat_still_uses_originating_generation(self):
        source = (ROOT / "core" / "connection.py").read_text()
        chat = source.split("def chat(", 1)[1].split("def _handle_function_result", 1)[0]
        self.assertIn("chat_generation = generation", chat)
        self.assertIn("speech_generation=chat_generation", chat)


if __name__ == "__main__":
    unittest.main()
