"""Bugbot speech regression: abort lifecycle and nonblocking Portal wait.

Mocked services and transport only. Successful transmission is not speaker
playback. These tests do not send live Portal, paid AI, or TTS requests.
"""
from __future__ import annotations

import asyncio
import sys
import threading
import time
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.test_portal_speech_delivery import (  # noqa: E402
    CHECKING_READINGS_SPEECH,
    FakeConn,
    OXYGEN_ANSWER,
    ORDINARY_REPLY,
    SIGNAGE_OK,
    _install_tts_import_stubs,
    fake_send_stt,
    run,
)
from core.handle.portal_speech_turn import (  # noqa: E402
    begin_new_speech_turn,
    cancel_speech_turn,
    finish_pending_portal_turn,
    new_portal_turn_id,
    session_can_speak,
    speak_completed_trigger,
    speech_turn_cancelled,
    start_delayed_portal_acknowledgement,
    wait_for_portal_worker,
)

SIGNAGE_QUESTION = "What's the weather outside?"
PORTAL_QUESTION = "What's my current oxygen level?"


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


class ChatConn(FakeConn):
    def __init__(self) -> None:
        super().__init__()
        self.need_bind = False
        self.max_output_size = 0
        self.headers = {"device-id": self.device_id}
        self.logger = _Logger()
        self.cc_agent_id = "agent-betty"
        self.cc_bot_name = None
        self.current_speaker = None
        self.cc_last_revel_action = None
        self.executor = types.SimpleNamespace(submit=lambda *a, **k: None)
        self.chat_calls: list[str] = []
        self.intent_handled = False

    def chat(self, text, *args, **kwargs):
        self.chat_calls.append(text)

    def clear_queues(self) -> None:
        self._drain_queue()

    def clearSpeakStatus(self) -> None:
        self.client_is_speaking = False
        self.device_state = "listening"


def _install_start_to_chat_stubs() -> None:
    _install_tts_import_stubs()
    counter = sys.modules.get("core.utils.output_counter")
    if counter is None:
        counter = types.ModuleType("core.utils.output_counter")
        sys.modules["core.utils.output_counter"] = counter
    if not hasattr(counter, "check_device_output_limit"):
        counter.check_device_output_limit = lambda *a, **k: False
    if not hasattr(counter, "add_device_output"):
        counter.add_device_output = lambda *a, **k: None
    util = sys.modules.get("core.utils.util")
    if util is None:
        util = types.ModuleType("core.utils.util")
        sys.modules["core.utils.util"] = util
    if not hasattr(util, "audio_to_data"):
        util.audio_to_data = lambda *a, **k: ([], 0)
    send = sys.modules.get("core.handle.sendAudioHandle")
    if send is None:
        send = types.ModuleType("core.handle.sendAudioHandle")
        sys.modules["core.handle.sendAudioHandle"] = send
    if not hasattr(send, "SentenceType"):
        class SentenceType:
            FIRST = "FIRST"
            MIDDLE = "MIDDLE"
            LAST = "LAST"

        send.SentenceType = SentenceType
    if not hasattr(send, "send_stt_message"):
        async def send_stt_message(conn, text):
            await fake_send_stt(conn, text)

        send.send_stt_message = send_stt_message
    if not hasattr(send, "sendAudioMessage"):
        async def sendAudioMessage(*args, **kwargs):
            return None

        send.sendAudioMessage = sendAudioMessage
    intent = sys.modules.get("core.handle.intentHandler")
    if intent is None:
        intent = types.ModuleType("core.handle.intentHandler")
        sys.modules["core.handle.intentHandler"] = intent
    if not hasattr(intent, "handle_user_intent"):
        async def handle_user_intent(conn, text, generation=None):
            return bool(getattr(conn, "intent_handled", False))

        intent.handle_user_intent = handle_user_intent
    if "core.revel_wake" not in sys.modules:
        revel = types.ModuleType("core.revel_wake")
        revel.utterance_from_asr_text = lambda text: text
        revel.strip_wake_prefix = lambda utterance, bot_name: (False, utterance)
        sys.modules["core.revel_wake"] = revel
    db = sys.modules.get("config.careconnect_db")
    if db is None:
        db = types.ModuleType("config.careconnect_db")
        sys.modules["config.careconnect_db"] = db
    if not hasattr(db, "lookup_agent_id"):
        db.lookup_agent_id = lambda *a, **k: "agent-betty"
    if not hasattr(db, "post_command_trigger"):
        db.post_command_trigger = lambda *a, **k: None
    if not hasattr(db, "post_revel_command"):
        db.post_revel_command = lambda *a, **k: None
    if not hasattr(db, "report"):
        db.report = lambda *a, **k: None


def _portal_trigger(spoken=OXYGEN_ANSWER, conversational=True):
    return {
        "handled": True,
        "matched": True,
        "spokenResponse": spoken,
        "conversationalPortal": conversational,
        "command": "portal_information_request",
    }


class AbortLifecycleTest(unittest.TestCase):
    def test_previous_conversation_interrupted_does_not_block_new_command(self):
        conn = FakeConn()
        conn.client_abort = True
        self.assertFalse(session_can_speak(conn))
        begin_new_speech_turn(conn)
        self.assertTrue(session_can_speak(conn))
        trigger = _portal_trigger()
        run(speak_completed_trigger(conn, PORTAL_QUESTION, trigger, fake_send_stt, generation=conn.cc_speech_generation))
        self.assertEqual(conn.spoken_now, [OXYGEN_ANSWER])
        self.assertEqual(conn.device_state, "listening")

    def test_new_conversation_speaks_successfully_after_barge_in(self):
        conn = FakeConn()
        turn_id = new_portal_turn_id()
        run(start_delayed_portal_acknowledgement(conn, PORTAL_QUESTION, turn_id, fake_send_stt, generation=conn.cc_speech_generation))
        cancel_speech_turn(conn)
        self.assertFalse(session_can_speak(conn))
        begin_new_speech_turn(conn)
        trigger = {
            "handled": True,
            "spokenResponse": SIGNAGE_OK,
            "command": "revel_show",
            "conversationalPortal": False,
        }
        run(speak_completed_trigger(conn, SIGNAGE_QUESTION, trigger, fake_send_stt, generation=conn.cc_speech_generation))
        self.assertEqual(conn.spoken_now, [SIGNAGE_OK])

    def test_current_conversation_interruption_stays_silent(self):
        conn = FakeConn()
        begin_new_speech_turn(conn)
        generation = conn.cc_speech_generation
        cancel_speech_turn(conn)
        self.assertTrue(speech_turn_cancelled(conn, generation))
        trigger = _portal_trigger()
        run(speak_completed_trigger(conn, PORTAL_QUESTION, trigger, fake_send_stt, generation=generation))
        self.assertEqual(conn.spoken_now, [])
        self.assertNotIn(OXYGEN_ANSWER, conn.transmitted)

    def test_current_turn_abort_is_not_cleared_by_open_speech(self):
        conn = FakeConn()
        begin_new_speech_turn(conn)
        cancel_speech_turn(conn)
        started = conn._cc_begin_open_speech()
        self.assertFalse(started)
        self.assertTrue(conn.client_abort)

    def test_superseded_conversation_response_is_rejected(self):
        conn = FakeConn()
        begin_new_speech_turn(conn)
        turn_id = new_portal_turn_id()
        run(start_delayed_portal_acknowledgement(conn, PORTAL_QUESTION, turn_id, fake_send_stt, generation=conn.cc_speech_generation))
        begin_new_speech_turn(conn)
        trigger = _portal_trigger()
        owned = run(finish_pending_portal_turn(conn, turn_id, trigger, True, generation=conn.cc_speech_generation))
        self.assertFalse(owned)
        self.assertNotIn(OXYGEN_ANSWER, conn.transmitted)

    def test_no_stale_speech_after_abort_then_new_turn(self):
        conn = FakeConn()
        begin_new_speech_turn(conn)
        turn_id = new_portal_turn_id()
        run(start_delayed_portal_acknowledgement(conn, PORTAL_QUESTION, turn_id, fake_send_stt, generation=conn.cc_speech_generation))
        cancel_speech_turn(conn)
        begin_new_speech_turn(conn)
        trigger = _portal_trigger()
        run(finish_pending_portal_turn(conn, turn_id, trigger, True, generation=conn.cc_speech_generation))
        self.assertNotIn(OXYGEN_ANSWER, conn.transmitted)


class NonblockingWaitTest(unittest.TestCase):
    def test_wait_for_portal_worker_detects_abort_without_join(self):
        conn = FakeConn()
        begin_new_speech_turn(conn)
        started = threading.Event()
        release = threading.Event()

        def _block():
            started.set()
            release.wait(2.0)

        worker = threading.Thread(target=_block, daemon=True)
        worker.start()
        self.assertTrue(started.wait(1.0))

        async def _run():
            async def _abort():
                await asyncio.sleep(0.05)
                cancel_speech_turn(conn)

            abort_task = asyncio.create_task(_abort())
            status = await wait_for_portal_worker(
                conn, worker, 1.5, conn.cc_speech_generation, poll_s=0.02
            )
            await abort_task
            return status

        status = run(_run())
        release.set()
        worker.join(1.0)
        self.assertEqual(status, "cancelled")

    def test_late_worker_completion_after_timeout_is_discarded(self):
        conn = FakeConn()
        begin_new_speech_turn(conn)
        turn_id = new_portal_turn_id()
        run(start_delayed_portal_acknowledgement(conn, PORTAL_QUESTION, turn_id, fake_send_stt, generation=conn.cc_speech_generation))
        release = threading.Event()
        result_box: dict = {}

        def _late():
            release.wait(2.0)
            result_box["trigger"] = _portal_trigger()

        worker = threading.Thread(target=_late, daemon=True)
        worker.start()
        status = run(
            wait_for_portal_worker(conn, worker, 0.12, conn.cc_speech_generation, poll_s=0.02)
        )
        self.assertEqual(status, "timeout")
        run(
            finish_pending_portal_turn(
                conn,
                turn_id,
                {"handled": True, "spokenResponse": "That portal request expired before the answer arrived."},
                True,
                generation=conn.cc_speech_generation,
            )
        )
        release.set()
        worker.join(1.0)
        late = result_box.get("trigger")
        run(finish_pending_portal_turn(conn, turn_id, late, True, generation=conn.cc_speech_generation))
        middle = [text for kind, text in conn.protocol if kind == "MIDDLE"]
        self.assertIn("That portal request expired before the answer arrived.", middle)
        self.assertNotIn(OXYGEN_ANSWER, middle)
        self.assertEqual(conn.device_state, "listening")

    def test_late_worker_completion_after_abort_is_discarded(self):
        conn = FakeConn()
        begin_new_speech_turn(conn)
        turn_id = new_portal_turn_id()
        run(start_delayed_portal_acknowledgement(conn, PORTAL_QUESTION, turn_id, fake_send_stt, generation=conn.cc_speech_generation))
        cancel_speech_turn(conn)
        trigger = _portal_trigger()
        run(finish_pending_portal_turn(conn, turn_id, trigger, True, generation=conn.cc_speech_generation))
        self.assertNotIn(OXYGEN_ANSWER, [text for kind, text in conn.protocol if kind == "MIDDLE"])


class StartToChatConcurrencyTest(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        _install_start_to_chat_stubs()

    async def asyncSetUp(self):
        _install_start_to_chat_stubs()
        import core.handle.receiveAudioHandle as receive

        self.receive = receive
        self.conn = ChatConn()

    def _patch_triggers(self, evaluate_impl, preview=None):
        preview_result = preview if preview is not None else {
            "matched": True,
            "conversationalPortal": True,
        }

        def post_command_trigger(agent_id, utterance, device_mac, session_id=None, session_connected=True, preview_only=False, **kwargs):
            if preview_only:
                return preview_result
            return evaluate_impl()

        db = sys.modules["config.careconnect_db"]
        db.lookup_agent_id = lambda *a, **k: "agent-betty"
        db.post_command_trigger = post_command_trigger
        # startToChat imports these names inside the function from config.careconnect_db.
        return patch.object(self.receive, "send_stt_message", fake_send_stt), patch.object(
            self.receive, "handle_user_intent", AsyncMock(return_value=False)
        )

    async def test_previous_interrupted_start_to_chat_speaks_new_command(self):
        self.conn.client_abort = True
        self.conn.client_is_speaking = False

        def evaluate():
            return _portal_trigger(SIGNAGE_OK, conversational=False)

        p1, p2 = self._patch_triggers(
            evaluate,
            preview={"matched": True, "conversationalPortal": False},
        )
        with p1, p2, patch(
            "core.handle.portal_speech_turn.PORTAL_ACK_DELAY_S", 0.05
        ):
            await self.receive.startToChat(self.conn, SIGNAGE_QUESTION)
        self.assertEqual(self.conn.spoken_now, [SIGNAGE_OK])
        self.assertFalse(self.conn.client_abort)

    async def test_event_loop_remains_responsive_during_portal_wait(self):
        release = threading.Event()

        def evaluate():
            release.wait(1.2)
            return _portal_trigger()

        ticks: list[float] = []

        async def heartbeat():
            for _ in range(6):
                ticks.append(time.monotonic())
                await asyncio.sleep(0.04)

        p1, p2 = self._patch_triggers(evaluate)
        with p1, p2, patch(
            "core.handle.portal_speech_turn.PORTAL_ACK_DELAY_S", 0.08
        ), patch(
            "core.handle.portal_speech_turn.PORTAL_EVALUATE_WAIT_S", 2.0
        ):
            chat_task = asyncio.create_task(
                self.receive.startToChat(self.conn, PORTAL_QUESTION)
            )
            beat_task = asyncio.create_task(heartbeat())
            await beat_task
            heartbeat_done = time.monotonic()
            self.assertFalse(chat_task.done())
            self.assertEqual(len(ticks), 6)
            release.set()
            await chat_task
        self.assertLess(heartbeat_done, time.monotonic())
        self.assertIn(OXYGEN_ANSWER, self.conn.transmitted)

    async def test_acknowledgement_audio_transmitted_before_delayed_portal_response(self):
        gate = threading.Event()

        def evaluate():
            gate.wait(1.5)
            return _portal_trigger()

        p1, p2 = self._patch_triggers(evaluate)
        with p1, p2, patch(
            "core.handle.portal_speech_turn.PORTAL_ACK_DELAY_S", 0.08
        ), patch(
            "core.handle.portal_speech_turn.PORTAL_EVALUATE_WAIT_S", 2.0
        ):
            chat_task = asyncio.create_task(
                self.receive.startToChat(self.conn, PORTAL_QUESTION)
            )
            deadline = time.monotonic() + 0.8
            while time.monotonic() < deadline:
                if CHECKING_READINGS_SPEECH in self.conn.transmitted:
                    break
                await asyncio.sleep(0.02)
            self.assertIn(CHECKING_READINGS_SPEECH, self.conn.transmitted)
            self.assertNotIn(OXYGEN_ANSWER, self.conn.transmitted)
            self.assertFalse(chat_task.done())
            gate.set()
            await chat_task
        ack_index = self.conn.transmitted.index(CHECKING_READINGS_SPEECH)
        answer_index = self.conn.transmitted.index(OXYGEN_ANSWER)
        self.assertLess(ack_index, answer_index)
        self.assertEqual(self.conn.device_state, "listening")

    async def test_interruption_during_portal_wait_discards_late_answer(self):
        started = threading.Event()
        release = threading.Event()

        def evaluate():
            started.set()
            release.wait(1.5)
            return _portal_trigger()

        p1, p2 = self._patch_triggers(evaluate)
        with p1, p2, patch(
            "core.handle.portal_speech_turn.PORTAL_ACK_DELAY_S", 0.08
        ), patch(
            "core.handle.portal_speech_turn.PORTAL_EVALUATE_WAIT_S", 2.0
        ):
            chat_task = asyncio.create_task(
                self.receive.startToChat(self.conn, PORTAL_QUESTION)
            )
            self.assertTrue(await asyncio.to_thread(started.wait, 1.0))
            await asyncio.sleep(0.12)
            from core.handle.abortHandle import handleAbortMessage

            await handleAbortMessage(self.conn)
            release.set()
            await chat_task
        self.assertNotIn(OXYGEN_ANSWER, self.conn.transmitted)
        self.assertTrue(self.conn.client_abort)

    async def test_interruption_during_acknowledgement_stays_silent(self):
        def evaluate():
            time.sleep(0.35)
            return _portal_trigger()

        original_ack = start_delayed_portal_acknowledgement

        async def aborting_ack(conn, chat_text, turn_id, send_stt_message, generation=None):
            started = await original_ack(conn, chat_text, turn_id, send_stt_message, generation)
            cancel_speech_turn(conn)
            return started

        p1, p2 = self._patch_triggers(evaluate)
        with p1, p2, patch(
            "core.handle.portal_speech_turn.PORTAL_ACK_DELAY_S", 0.05
        ), patch(
            "core.handle.portal_speech_turn.PORTAL_EVALUATE_WAIT_S", 1.5
        ), patch(
            "core.handle.portal_speech_turn.start_delayed_portal_acknowledgement",
            aborting_ack,
        ), patch(
            "core.handle.receiveAudioHandle.start_delayed_portal_acknowledgement",
            aborting_ack,
            create=True,
        ):
            await self.receive.startToChat(self.conn, PORTAL_QUESTION)
        self.assertNotIn(OXYGEN_ANSWER, self.conn.transmitted)

    async def test_disconnect_during_portal_wait_rejects_answer(self):
        started = threading.Event()
        release = threading.Event()

        def evaluate():
            started.set()
            release.wait(1.5)
            return _portal_trigger()

        p1, p2 = self._patch_triggers(evaluate)
        with p1, p2, patch(
            "core.handle.portal_speech_turn.PORTAL_ACK_DELAY_S", 0.08
        ), patch(
            "core.handle.portal_speech_turn.PORTAL_EVALUATE_WAIT_S", 2.0
        ):
            chat_task = asyncio.create_task(
                self.receive.startToChat(self.conn, PORTAL_QUESTION)
            )
            self.assertTrue(await asyncio.to_thread(started.wait, 1.0))
            await asyncio.sleep(0.12)
            self.conn.disconnect()
            release.set()
            await chat_task
        self.assertNotIn(OXYGEN_ANSWER, self.conn.transmitted)
        self.assertFalse(session_can_speak(self.conn))

    async def test_delayed_portal_response_keeps_one_session(self):
        def evaluate():
            time.sleep(0.2)
            return _portal_trigger()

        p1, p2 = self._patch_triggers(evaluate)
        with p1, p2, patch(
            "core.handle.portal_speech_turn.PORTAL_ACK_DELAY_S", 0.05
        ), patch(
            "core.handle.portal_speech_turn.PORTAL_EVALUATE_WAIT_S", 1.5
        ):
            await self.receive.startToChat(self.conn, PORTAL_QUESTION)
        self.assertEqual(
            self.conn.transmitted, [CHECKING_READINGS_SPEECH, OXYGEN_ANSWER]
        )
        stops = [item for item in self.conn.protocol if item[0] == "tts_stop"]
        self.assertEqual(len(stops), 1)
        self.assertEqual(self.conn.device_state, "listening")
        self.assertEqual(self.conn.protocol[-1], ("listen_start", None))

    async def test_no_duplicate_speech_on_delayed_answer(self):
        def evaluate():
            time.sleep(0.18)
            return _portal_trigger()

        p1, p2 = self._patch_triggers(evaluate)
        with p1, p2, patch(
            "core.handle.portal_speech_turn.PORTAL_ACK_DELAY_S", 0.05
        ), patch(
            "core.handle.portal_speech_turn.PORTAL_EVALUATE_WAIT_S", 1.5
        ):
            await self.receive.startToChat(self.conn, PORTAL_QUESTION)
        self.assertEqual(self.conn.transmitted.count(OXYGEN_ANSWER), 1)
        self.assertEqual(self.conn.transmitted.count(CHECKING_READINGS_SPEECH), 1)

    async def test_existing_digital_signage_command_speech(self):
        def evaluate():
            return {
                "handled": True,
                "matched": True,
                "spokenResponse": SIGNAGE_OK,
                "conversationalPortal": False,
                "command": "revel_show",
            }

        p1, p2 = self._patch_triggers(
            evaluate, preview={"matched": True, "conversationalPortal": False}
        )
        with p1, p2:
            await self.receive.startToChat(self.conn, SIGNAGE_QUESTION)
        self.assertEqual(self.conn.spoken_now, [SIGNAGE_OK])
        self.assertNotIn(CHECKING_READINGS_SPEECH, self.conn.transmitted)

    async def test_existing_ordinary_conversation_speech_path(self):
        def evaluate():
            return None

        p1, p2 = self._patch_triggers(
            evaluate, preview={"matched": False, "conversationalPortal": False}
        )
        submitted: list[str] = []
        self.conn.executor = types.SimpleNamespace(
            submit=lambda fn, text, **kwargs: submitted.append(text)
        )
        with p1, p2:
            await self.receive.startToChat(self.conn, ORDINARY_REPLY)
        self.assertEqual(submitted, [ORDINARY_REPLY])
        self.assertEqual(self.conn.spoken_now, [])

    async def test_listening_restored_after_portal_completion(self):
        def evaluate():
            time.sleep(0.16)
            return _portal_trigger()

        p1, p2 = self._patch_triggers(evaluate)
        with p1, p2, patch(
            "core.handle.portal_speech_turn.PORTAL_ACK_DELAY_S", 0.05
        ), patch(
            "core.handle.portal_speech_turn.PORTAL_EVALUATE_WAIT_S", 1.5
        ):
            await self.receive.startToChat(self.conn, PORTAL_QUESTION)
        self.assertEqual(self.conn.device_state, "listening")
        self.assertFalse(self.conn.client_is_speaking)
        self.assertFalse(self.conn.cc_portal_pending)


if __name__ == "__main__":
    unittest.main()
