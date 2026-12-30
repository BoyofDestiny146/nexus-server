"""Deterministic conversation-ownership barriers A through M.

Mocked transport only. No live Portal, paid AI, or TTS. Successful
transmission is not speaker playback.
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

from tests.test_portal_speech_bugbot import (  # noqa: E402
    PORTAL_QUESTION,
    SIGNAGE_QUESTION,
    ChatConn,
    _install_start_to_chat_stubs,
    _portal_trigger,
)
from tests.test_portal_speech_delivery import (  # noqa: E402
    CHECKING_READINGS_SPEECH,
    FakeConn,
    OXYGEN_ANSWER,
    ORDINARY_REPLY,
    SIGNAGE_OK,
    fake_send_stt,
    run,
)
from core.handle.portal_speech_turn import (  # noqa: E402
    begin_new_speech_turn,
    cancel_speech_turn,
    finish_pending_portal_turn,
    new_portal_turn_id,
    originating_turn_owns,
    speak_completed_trigger,
    start_delayed_portal_acknowledgement,
    tts_first_may_clear_abort,
)
from core.providers.tts.dto.dto import SentenceType  # noqa: E402


class BarrierTest(unittest.IsolatedAsyncioTestCase):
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
        return patch.object(self.receive, "send_stt_message", fake_send_stt), patch.object(
            self.receive, "handle_user_intent", AsyncMock(return_value=False)
        )

    async def test_a_stale_acknowledgement_does_not_adopt_newer_generation(self):
        conn = FakeConn()
        begin_new_speech_turn(conn)
        older = conn.cc_speech_generation
        gate = asyncio.Event()
        started = asyncio.Event()

        async def blocked_stt(target, text):
            started.set()
            await gate.wait()
            await fake_send_stt(target, text)

        turn_id = new_portal_turn_id()
        task = asyncio.create_task(
            start_delayed_portal_acknowledgement(
                conn, PORTAL_QUESTION, turn_id, blocked_stt, older
            )
        )
        await started.wait()
        newer = begin_new_speech_turn(conn)
        gate.set()
        opened = await task
        self.assertFalse(opened)
        self.assertNotEqual(getattr(conn, "cc_portal_speech_generation", None), newer)
        self.assertNotIn(CHECKING_READINGS_SPEECH, conn.transmitted)
        self.assertFalse(conn.cc_open_speech)

    async def test_b_late_portal_response_stays_silent_after_newer_conversation(self):
        conn = FakeConn()
        begin_new_speech_turn(conn)
        older = conn.cc_speech_generation
        turn_id = new_portal_turn_id()
        opened = await start_delayed_portal_acknowledgement(
            conn, PORTAL_QUESTION, turn_id, fake_send_stt, older
        )
        self.assertTrue(opened)
        begin_new_speech_turn(conn)
        owned = await finish_pending_portal_turn(
            conn, turn_id, _portal_trigger(), True, older
        )
        self.assertFalse(owned)
        self.assertNotIn(OXYGEN_ANSWER, conn.transmitted)
        self.assertTrue(originating_turn_owns(conn, conn.cc_speech_generation, conn.session_id))

    async def test_c_superseded_completed_trigger_does_not_speak(self):
        conn = FakeConn()
        begin_new_speech_turn(conn)
        older = conn.cc_speech_generation
        gate = asyncio.Event()
        started = asyncio.Event()

        async def blocked_stt(target, text):
            started.set()
            await gate.wait()
            await fake_send_stt(target, text)

        task = asyncio.create_task(
            speak_completed_trigger(
                conn, PORTAL_QUESTION, _portal_trigger(), blocked_stt, generation=older
            )
        )
        await started.wait()
        begin_new_speech_turn(conn)
        gate.set()
        await task
        self.assertEqual(conn.spoken_now, [])
        self.assertNotIn(OXYGEN_ANSWER, conn.transmitted)

    async def test_d_superseded_ordinary_chat_is_not_submitted(self):
        gate = asyncio.Event()
        started = asyncio.Event()

        async def blocked_stt(conn, text):
            started.set()
            await gate.wait()
            await fake_send_stt(conn, text)

        submitted: list[str] = []
        self.conn.executor = types.SimpleNamespace(submit=lambda fn, text, **kwargs: submitted.append(text))

        def evaluate():
            return None

        p1, p2 = self._patch_triggers(
            evaluate, preview={"matched": False, "conversationalPortal": False}
        )
        with p1, p2, patch.object(self.receive, "send_stt_message", blocked_stt):
            chat_task = asyncio.create_task(self.receive.startToChat(self.conn, ORDINARY_REPLY))
            await started.wait()
            begin_new_speech_turn(self.conn)
            gate.set()
            await chat_task
        self.assertEqual(submitted, [])
        self.assertEqual(self.conn.chat_calls, [])

    def test_e_tts_first_does_not_clear_current_or_newer_abort(self):
        conn = FakeConn()
        begin_new_speech_turn(conn)
        cancel_speech_turn(conn)
        self.assertTrue(conn.client_abort)
        self.assertFalse(tts_first_may_clear_abort(conn, conn.cc_cancelled_generation))
        begin_new_speech_turn(conn)
        newer = conn.cc_speech_generation
        cancel_speech_turn(conn)
        self.assertFalse(tts_first_may_clear_abort(conn, newer))
        self.assertTrue(conn.client_abort)

    async def test_f_interruption_during_portal_wait_restores_listening(self):
        started = threading.Event()
        release = threading.Event()

        def evaluate():
            started.set()
            release.wait(1.5)
            return _portal_trigger()

        p1, p2 = self._patch_triggers(evaluate)
        with p1, p2, patch("core.handle.portal_speech_turn.PORTAL_ACK_DELAY_S", 0.08), patch(
            "core.handle.portal_speech_turn.PORTAL_EVALUATE_WAIT_S", 2.0
        ):
            chat_task = asyncio.create_task(self.receive.startToChat(self.conn, PORTAL_QUESTION))
            self.assertTrue(await asyncio.to_thread(started.wait, 1.0))
            await asyncio.sleep(0.12)
            from core.handle.abortHandle import handleAbortMessage

            await handleAbortMessage(self.conn)
            release.set()
            await chat_task
        self.assertNotIn(OXYGEN_ANSWER, self.conn.transmitted)
        self.assertEqual(self.conn.device_state, "listening")

    async def test_g_disconnect_reconnect_does_not_deliver_old_answer(self):
        started = threading.Event()
        release = threading.Event()

        def evaluate():
            started.set()
            release.wait(1.5)
            return _portal_trigger()

        p1, p2 = self._patch_triggers(evaluate)
        with p1, p2, patch("core.handle.portal_speech_turn.PORTAL_ACK_DELAY_S", 0.08), patch(
            "core.handle.portal_speech_turn.PORTAL_EVALUATE_WAIT_S", 2.0
        ):
            chat_task = asyncio.create_task(self.receive.startToChat(self.conn, PORTAL_QUESTION))
            self.assertTrue(await asyncio.to_thread(started.wait, 1.0))
            await asyncio.sleep(0.12)
            old_session = self.conn.session_id
            self.conn.disconnect()
            release.set()
            await chat_task
        self.assertNotIn(OXYGEN_ANSWER, self.conn.transmitted)
        reconnected = ChatConn()
        reconnected.session_id = "new-session-after-reconnect"
        begin_new_speech_turn(reconnected)
        self.assertNotEqual(reconnected.session_id, old_session)
        self.assertNotIn(OXYGEN_ANSWER, reconnected.transmitted)

    async def test_h_obsolete_finish_does_not_close_newer_speech_session(self):
        conn = FakeConn()
        begin_new_speech_turn(conn)
        older = conn.cc_speech_generation
        old_turn = new_portal_turn_id()
        await start_delayed_portal_acknowledgement(
            conn, PORTAL_QUESTION, old_turn, fake_send_stt, older
        )
        newer = begin_new_speech_turn(conn)
        new_turn = new_portal_turn_id()
        opened = await start_delayed_portal_acknowledgement(
            conn, PORTAL_QUESTION, new_turn, fake_send_stt, newer
        )
        self.assertTrue(opened)
        self.assertTrue(conn.cc_open_speech)
        await finish_pending_portal_turn(conn, old_turn, _portal_trigger(), True, older)
        self.assertTrue(conn.cc_open_speech)
        self.assertEqual(conn.cc_portal_turn_id, new_turn)
        await finish_pending_portal_turn(conn, new_turn, _portal_trigger(), True, newer)
        self.assertIn(OXYGEN_ANSWER, conn.transmitted)
        self.assertEqual(conn.device_state, "listening")

    async def test_i_two_consecutive_conversations_complete(self):
        def evaluate():
            return _portal_trigger(SIGNAGE_OK, conversational=False)

        p1, p2 = self._patch_triggers(
            evaluate, preview={"matched": True, "conversationalPortal": False}
        )
        with p1, p2:
            await self.receive.startToChat(self.conn, SIGNAGE_QUESTION)
            first = list(self.conn.spoken_now)
            await self.receive.startToChat(self.conn, SIGNAGE_QUESTION)
        self.assertEqual(first, [SIGNAGE_OK])
        self.assertEqual(self.conn.spoken_now, [SIGNAGE_OK, SIGNAGE_OK])

    async def test_j_acknowledgement_delivered_while_portal_processing_continues(self):
        gate = threading.Event()

        def evaluate():
            gate.wait(1.5)
            return _portal_trigger()

        p1, p2 = self._patch_triggers(evaluate)
        with p1, p2, patch("core.handle.portal_speech_turn.PORTAL_ACK_DELAY_S", 0.08), patch(
            "core.handle.portal_speech_turn.PORTAL_EVALUATE_WAIT_S", 2.0
        ):
            chat_task = asyncio.create_task(self.receive.startToChat(self.conn, PORTAL_QUESTION))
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
        self.assertIn(OXYGEN_ANSWER, self.conn.transmitted)

    async def test_k_digital_signage_command_speech_remains_functional(self):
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

    async def test_ordinary_chat_still_submits_when_turn_owns_conversation(self):
        def evaluate():
            return None

        submitted: list[str] = []
        self.conn.executor = types.SimpleNamespace(submit=lambda fn, text, **kwargs: submitted.append(text))
        p1, p2 = self._patch_triggers(
            evaluate, preview={"matched": False, "conversationalPortal": False}
        )
        with p1, p2:
            await self.receive.startToChat(self.conn, ORDINARY_REPLY)
        self.assertEqual(submitted, [ORDINARY_REPLY])


class QueueOwnershipTest(unittest.TestCase):
    def test_obsolete_first_marker_does_not_clear_abort(self):
        conn = FakeConn()
        begin_new_speech_turn(conn)
        generation = conn.cc_speech_generation
        cancel_speech_turn(conn)
        self.assertFalse(tts_first_may_clear_abort(conn, generation))
        self.assertEqual(SentenceType.FIRST.value, "FIRST")


if __name__ == "__main__":
    unittest.main()
