"""Mocked Portal speech-session, segmentation, and device-transport tests.

Successful mocked transmission is not physical speaker playback. Firmware does
not send a playback acknowledgement.
"""
from __future__ import annotations

import asyncio
import queue
import sys
import threading
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.handle.portal_speech_turn import (  # noqa: E402
    CHECKING_READINGS_SPEECH,
    EXPIRED_SPEECH,
    UNAVAILABLE_SPEECH,
    begin_new_speech_turn,
    finish_pending_portal_turn,
    mark_owned_transmission_completed,
    new_portal_turn_id,
    session_can_speak,
    speak_completed_trigger,
    start_delayed_portal_acknowledgement,
    tts_message_owns,
)
from core.providers.tts.dto.dto import ContentType, SentenceType, TTSMessageDTO  # noqa: E402
from core.utils.tts_segment import (  # noqa: E402
    is_short_complete_sentence,
    is_short_single_sentence,
)

OXYGEN_ANSWER = "Your latest recorded oxygen level was 95 percent, taken this morning."
MULTI_SENTENCE = "Your oxygen is 95 percent. It was taken this morning."
SIGNAGE_OK = "Okay."
ORDINARY_REPLY = "Good morning. I am here if you need anything."


class FakeWebSocket:
    def __init__(self) -> None:
        self.closed = False
        self.sent: list[object] = []

    async def send(self, payload) -> None:
        self.sent.append(payload)


class FakeStopEvent:
    def __init__(self) -> None:
        self._set = False

    def is_set(self) -> bool:
        return self._set

    def set(self) -> None:
        self._set = True


class FakeTTS:
    def __init__(self) -> None:
        self.tts_text_queue: queue.Queue = queue.Queue()

    def tts_one_sentence(
        self,
        conn,
        content_type,
        content_detail=None,
        content_file=None,
        sentence_id=None,
        speech_generation=None,
    ):
        if content_detail and is_short_single_sentence(content_detail):
            self.tts_text_queue.put(
                TTSMessageDTO(
                    sentence_id=conn.sentence_id,
                    sentence_type=SentenceType.MIDDLE,
                    content_type=content_type,
                    content_detail=content_detail,
                    speech_generation=speech_generation,
                )
            )
            return
        import re

        for seg in re.split(r"([。！？!?；;.\n])", content_detail or ""):
            self.tts_text_queue.put(
                TTSMessageDTO(
                    sentence_id=conn.sentence_id,
                    sentence_type=SentenceType.MIDDLE,
                    content_type=content_type,
                    content_detail=seg,
                    speech_generation=speech_generation,
                )
            )


class FakeConn:
    """Minimal connection that records the supported device speech protocol."""

    def __init__(self) -> None:
        self.websocket = FakeWebSocket()
        self.stop_event = FakeStopEvent()
        self.client_abort = False
        self.client_is_speaking = False
        self.llm_finish_task = True
        self.sentence_id = None
        self.device_id = "80:45:6B:4D:5D:74"
        self.session_id = "4867d91c-bec8-4832-b76b-9c43426622fd"
        self.tts = FakeTTS()
        self.cc_portal_pending = False
        self.cc_portal_turn_id = None
        self.cc_open_speech = False
        self.cc_speech_generation = 0
        self.cc_portal_speech_generation = None
        self.cc_speech_session_id = self.session_id
        self.cc_cancelled_generation = None
        self.cc_open_speech_generation = None
        self.cc_chat_generation = None
        self.cc_last_transmitted_generation = None
        self.cc_speech_delivery_states = {}
        self.protocol: list[tuple] = []
        self.spoken_now: list[str] = []
        self.device_state = "listening"
        self.listen_starts = 1
        self.transmitted: list[str] = []
        self.ignored_after_listen: list[str] = []
        self.playback_ack_supported = False
        begin_new_speech_turn(self)

    def _drain_queue(self) -> list[TTSMessageDTO]:
        items = []
        while True:
            try:
                items.append(self.tts.tts_text_queue.get_nowait())
            except queue.Empty:
                break
        return items

    def apply_protocol_from_queue(self) -> None:
        """Replay queued TTS markers as device-protocol state transitions."""
        for message in self._drain_queue():
            generation = getattr(message, "speech_generation", None)
            if not tts_message_owns(self, generation):
                continue
            if message.sentence_type == SentenceType.FIRST:
                self.protocol.append(("FIRST", None))
            elif message.sentence_type == SentenceType.MIDDLE and message.content_detail:
                text = message.content_detail
                self.protocol.append(("MIDDLE", text))
                if self.device_state != "speaking":
                    self.ignored_after_listen.append(text)
                else:
                    self.transmitted.append(text)
            elif message.sentence_type == SentenceType.LAST:
                self.protocol.append(("LAST", None))
                if self.llm_finish_task:
                    self.protocol.append(("tts_stop", None))
                    self.client_is_speaking = False
                    self.device_state = "listening"
                    self.listen_starts += 1
                    self.protocol.append(("listen_start", None))
                    mark_owned_transmission_completed(self, generation)

    def _cc_speak_now(self, text: str, log_turn: bool = True, generation: int | None = None) -> bool:
        if not text or generation is None:
            return False
        if int(getattr(self, "cc_speech_generation", 0) or 0) != int(generation):
            return False
        if self.client_abort or self.stop_event.is_set():
            return False
        self.spoken_now.append(text)
        self.llm_finish_task = False
        self.sentence_id = "oneshot"
        self.tts.tts_text_queue.put(
            TTSMessageDTO(
                "oneshot",
                SentenceType.FIRST,
                ContentType.ACTION,
                speech_generation=generation,
            )
        )
        self.tts.tts_one_sentence(
            self, ContentType.TEXT, content_detail=text, speech_generation=generation
        )
        self.tts.tts_text_queue.put(
            TTSMessageDTO(
                "oneshot",
                SentenceType.LAST,
                ContentType.ACTION,
                speech_generation=generation,
            )
        )
        self.llm_finish_task = True
        self.apply_protocol_from_queue()
        return True

    def _cc_begin_open_speech(self, generation: int | None = None) -> bool:
        if generation is None or int(getattr(self, "cc_speech_generation", 0) or 0) != int(generation):
            return False
        if self.client_abort or self.stop_event.is_set():
            return False
        self.cc_open_speech_generation = generation
        self.llm_finish_task = False
        self.sentence_id = "open"
        self.cc_open_speech = True
        self.tts.tts_text_queue.put(
            TTSMessageDTO(
                "open",
                SentenceType.FIRST,
                ContentType.ACTION,
                speech_generation=generation,
            )
        )
        return True

    def _cc_speak_open_segment(self, text: str, log_turn: bool = True, generation: int | None = None) -> bool:
        if generation is None or int(getattr(self, "cc_speech_generation", 0) or 0) != int(generation):
            return False
        if not text or not self.cc_open_speech or self.client_abort or self.stop_event.is_set():
            return False
        self.tts.tts_one_sentence(
            self, ContentType.TEXT, content_detail=text, speech_generation=generation
        )
        self.apply_protocol_from_queue()
        return True

    def _cc_finish_open_speech(self, generation: int | None = None) -> bool:
        open_generation = getattr(self, "cc_open_speech_generation", None)
        if generation is None:
            generation = open_generation
        if generation is None or (
            open_generation is not None and int(generation) != int(open_generation)
        ):
            return False
        if not self.cc_open_speech:
            return False
        if self.client_abort or self.stop_event.is_set():
            self.cc_open_speech = False
            self.llm_finish_task = True
            return False
        self.llm_finish_task = True
        self.tts.tts_text_queue.put(
            TTSMessageDTO(
                "open",
                SentenceType.LAST,
                ContentType.ACTION,
                speech_generation=generation,
            )
        )
        self.cc_open_speech = False
        self.apply_protocol_from_queue()
        return True

    def abort(self) -> None:
        self.client_abort = True
        self.cc_portal_pending = False
        self.cc_portal_turn_id = None
        self.cc_open_speech = False
        self._drain_queue()
        self.protocol.append(("tts_stop", "abort"))
        self.client_is_speaking = False
        self.device_state = "listening"
        self.listen_starts += 1

    def disconnect(self) -> None:
        self.stop_event.set()
        self.websocket.closed = True
        self.cc_portal_pending = False
        self.cc_open_speech = False


async def fake_send_stt(conn: FakeConn, text: str) -> None:
    conn.protocol.append(("stt", text))
    conn.client_is_speaking = True
    conn.device_state = "speaking"
    conn.protocol.append(("tts_start", None))
    # Drain FIRST after tts start so acknowledgement audio stays in-session.
    conn.apply_protocol_from_queue()


def run(coro):
    return asyncio.run(coro)


class PortalSpeechDeliveryTest(unittest.TestCase):
    def test_immediate_portal_response_uses_one_closed_session(self):
        conn = FakeConn()
        trigger = {
            "handled": True,
            "spokenResponse": OXYGEN_ANSWER,
            "conversationalPortal": True,
        }
        run(speak_completed_trigger(conn, "What's my current oxygen level?", trigger, fake_send_stt, generation=conn.cc_speech_generation))
        self.assertEqual(conn.protocol[0], ("stt", "What's my current oxygen level?"))
        self.assertEqual(conn.protocol[1], ("tts_start", None))
        self.assertIn(("MIDDLE", OXYGEN_ANSWER), conn.protocol)
        self.assertEqual(conn.protocol[-2:], [("tts_stop", None), ("listen_start", None)])
        self.assertEqual(conn.transmitted, [OXYGEN_ANSWER])
        self.assertEqual(conn.device_state, "listening")
        self.assertFalse(conn.playback_ack_supported)

    def test_delayed_acknowledgement_does_not_finalize_turn(self):
        conn = FakeConn()
        turn_id = new_portal_turn_id()
        started = run(
            start_delayed_portal_acknowledgement(
                conn, "What's my current oxygen level?", turn_id, fake_send_stt,
                generation=conn.cc_speech_generation,
            )
        )
        self.assertTrue(started)
        self.assertTrue(conn.cc_portal_pending)
        self.assertEqual(conn.protocol[1], ("tts_start", None))
        self.assertIn(("MIDDLE", CHECKING_READINGS_SPEECH), conn.protocol)
        self.assertNotIn(("tts_stop", None), conn.protocol)
        self.assertEqual(conn.device_state, "speaking")
        self.assertEqual(conn.listen_starts, 1)

        trigger = {"handled": True, "spokenResponse": OXYGEN_ANSWER}
        owned = run(finish_pending_portal_turn(conn, turn_id, trigger, True, generation=conn.cc_speech_generation))
        self.assertTrue(owned)
        self.assertIn(("MIDDLE", OXYGEN_ANSWER), conn.protocol)
        stop_indexes = [i for i, item in enumerate(conn.protocol) if item[0] == "tts_stop"]
        self.assertEqual(len(stop_indexes), 1)
        ack_index = conn.protocol.index(("MIDDLE", CHECKING_READINGS_SPEECH))
        answer_index = conn.protocol.index(("MIDDLE", OXYGEN_ANSWER))
        self.assertLess(ack_index, answer_index)
        self.assertLess(answer_index, stop_indexes[0])
        self.assertEqual(conn.transmitted, [CHECKING_READINGS_SPEECH, OXYGEN_ANSWER])
        self.assertEqual(conn.ignored_after_listen, [])
        self.assertEqual(conn.device_state, "listening")
        self.assertFalse(conn.cc_portal_pending)

    def test_short_comma_answer_stays_one_fragment(self):
        self.assertTrue(is_short_single_sentence(OXYGEN_ANSWER))
        self.assertTrue(is_short_complete_sentence(OXYGEN_ANSWER))
        conn = FakeConn()
        trigger = {"handled": True, "spokenResponse": OXYGEN_ANSWER}
        run(speak_completed_trigger(conn, "What's my current oxygen level?", trigger, fake_send_stt, generation=conn.cc_speech_generation))
        middle = [text for kind, text in conn.protocol if kind == "MIDDLE"]
        self.assertEqual(middle, [OXYGEN_ANSWER])
        self.assertNotIn("taken this morning", middle)

    def test_multi_sentence_answer_keeps_sentence_segmentation(self):
        self.assertFalse(is_short_single_sentence(MULTI_SENTENCE))
        conn = FakeConn()
        trigger = {"handled": True, "spokenResponse": MULTI_SENTENCE}
        run(speak_completed_trigger(conn, "What's my oxygen?", trigger, fake_send_stt, generation=conn.cc_speech_generation))
        middle = [text for kind, text in conn.protocol if kind == "MIDDLE" and text and text.strip() not in {".", ""}]
        self.assertGreaterEqual(len(middle), 2)
        self.assertTrue(any("95 percent" in (text or "") for text in middle))
        self.assertTrue(any("this morning" in (text or "") for text in middle))

    def test_structured_portal_request_does_not_use_pending_ack(self):
        conn = FakeConn()
        trigger = {
            "handled": True,
            "spokenResponse": "Your latest blood oxygen is 95 percent.",
            "conversationalPortal": False,
        }
        run(speak_completed_trigger(conn, "blood oxygen", trigger, fake_send_stt, generation=conn.cc_speech_generation))
        self.assertFalse(conn.cc_portal_pending)
        self.assertNotIn(("MIDDLE", CHECKING_READINGS_SPEECH), conn.protocol)
        self.assertEqual(conn.spoken_now, ["Your latest blood oxygen is 95 percent."])
        self.assertEqual(conn.device_state, "listening")

    def test_conversational_portal_request_preserves_checking_speech(self):
        self.assertEqual(CHECKING_READINGS_SPEECH, "Let me check your recorded readings.")
        handle = (ROOT / "core" / "handle" / "receiveAudioHandle.py").read_text()
        self.assertIn(CHECKING_READINGS_SPEECH, handle)
        self.assertIn("preview_only=True", handle)
        self.assertIn("acknowledgement_spoken", handle)
        self.assertIn("start_delayed_portal_acknowledgement", handle)
        self.assertIn("finish_pending_portal_turn", handle)
        self.assertIn("wait_for_portal_worker", handle)
        self.assertNotIn("worker.join()", handle)
        self.assertNotIn("worker.join(1.0)", handle)

    def test_portal_timeout_speaks_expiry_in_open_session(self):
        conn = FakeConn()
        turn_id = new_portal_turn_id()
        run(start_delayed_portal_acknowledgement(conn, "What's my oxygen?", turn_id, fake_send_stt, generation=conn.cc_speech_generation))
        trigger = {"handled": True, "spokenResponse": EXPIRED_SPEECH}
        run(finish_pending_portal_turn(conn, turn_id, trigger, True, generation=conn.cc_speech_generation))
        self.assertIn(("MIDDLE", EXPIRED_SPEECH), conn.protocol)
        self.assertEqual(conn.device_state, "listening")

    def test_unavailable_response_finishes_session(self):
        conn = FakeConn()
        turn_id = new_portal_turn_id()
        run(start_delayed_portal_acknowledgement(conn, "What's my oxygen?", turn_id, fake_send_stt, generation=conn.cc_speech_generation))
        run(finish_pending_portal_turn(conn, turn_id, None, True, generation=conn.cc_speech_generation))
        self.assertIn(("MIDDLE", UNAVAILABLE_SPEECH), conn.protocol)
        self.assertEqual(conn.device_state, "listening")

    def test_tts_failure_still_closes_session(self):
        conn = FakeConn()

        def boom(text, log_turn=True):
            raise RuntimeError("tts failed")

        conn._cc_speak_open_segment = boom  # type: ignore[method-assign]
        turn_id = new_portal_turn_id()
        run(start_delayed_portal_acknowledgement(conn, "What's my oxygen?", turn_id, fake_send_stt, generation=conn.cc_speech_generation))
        trigger = {"handled": True, "spokenResponse": OXYGEN_ANSWER}
        run(finish_pending_portal_turn(conn, turn_id, trigger, True, generation=conn.cc_speech_generation))
        self.assertIn(("tts_stop", None), conn.protocol)
        self.assertEqual(conn.device_state, "listening")
        self.assertFalse(conn.cc_portal_pending)

    def test_device_disconnect_rejects_late_answer(self):
        conn = FakeConn()
        turn_id = new_portal_turn_id()
        run(start_delayed_portal_acknowledgement(conn, "What's my oxygen?", turn_id, fake_send_stt, generation=conn.cc_speech_generation))
        conn.disconnect()
        trigger = {"handled": True, "spokenResponse": OXYGEN_ANSWER}
        run(finish_pending_portal_turn(conn, turn_id, trigger, True, generation=conn.cc_speech_generation))
        middle = [text for kind, text in conn.protocol if kind == "MIDDLE"]
        self.assertNotIn(OXYGEN_ANSWER, middle)
        self.assertFalse(session_can_speak(conn))

    def test_user_interruption_cancels_pending_answer(self):
        conn = FakeConn()
        turn_id = new_portal_turn_id()
        run(start_delayed_portal_acknowledgement(conn, "What's my oxygen?", turn_id, fake_send_stt, generation=conn.cc_speech_generation))
        conn.abort()
        trigger = {"handled": True, "spokenResponse": OXYGEN_ANSWER}
        run(finish_pending_portal_turn(conn, turn_id, trigger, True, generation=conn.cc_speech_generation))
        middle = [text for kind, text in conn.protocol if kind == "MIDDLE"]
        self.assertNotIn(OXYGEN_ANSWER, middle)
        self.assertIn(("tts_stop", "abort"), conn.protocol)

    def test_late_response_after_cancelled_turn_is_rejected(self):
        conn = FakeConn()
        turn_id = new_portal_turn_id()
        run(start_delayed_portal_acknowledgement(conn, "What's my oxygen?", turn_id, fake_send_stt, generation=conn.cc_speech_generation))
        conn.abort()
        conn.client_abort = False
        conn.device_state = "listening"
        trigger = {"handled": True, "spokenResponse": OXYGEN_ANSWER}
        run(finish_pending_portal_turn(conn, turn_id, trigger, True, generation=conn.cc_speech_generation))
        self.assertNotIn(OXYGEN_ANSWER, conn.transmitted)

    def test_no_duplicate_speech_when_portal_marks_duplicate(self):
        conn = FakeConn()
        turn_id = new_portal_turn_id()
        run(start_delayed_portal_acknowledgement(conn, "What's my oxygen?", turn_id, fake_send_stt, generation=conn.cc_speech_generation))
        trigger = {
            "handled": True,
            "spokenResponse": OXYGEN_ANSWER,
            "duplicateSpeech": True,
            "speak": False,
        }
        run(finish_pending_portal_turn(conn, turn_id, trigger, True, generation=conn.cc_speech_generation))
        middle = [text for kind, text in conn.protocol if kind == "MIDDLE"]
        self.assertEqual(middle, [CHECKING_READINGS_SPEECH])
        self.assertEqual(conn.device_state, "listening")

    def test_listening_state_restored_after_answer(self):
        conn = FakeConn()
        turn_id = new_portal_turn_id()
        run(start_delayed_portal_acknowledgement(conn, "What's my oxygen?", turn_id, fake_send_stt, generation=conn.cc_speech_generation))
        self.assertEqual(conn.device_state, "speaking")
        trigger = {"handled": True, "spokenResponse": OXYGEN_ANSWER}
        run(finish_pending_portal_turn(conn, turn_id, trigger, True, generation=conn.cc_speech_generation))
        self.assertEqual(conn.protocol[-1], ("listen_start", None))
        self.assertEqual(conn.device_state, "listening")
        self.assertFalse(conn.client_is_speaking)

    def test_ordinary_non_portal_conversation_path_unchanged(self):
        handle = (ROOT / "core" / "handle" / "receiveAudioHandle.py").read_text()
        start = handle.split("async def startToChat(conn, text):", 1)[1]
        self.assertIn("await handle_user_intent(", start)
        self.assertIn("generation=speech_generation", start)
        self.assertIn("generation=speech_generation", start)
        self.assertIn("conn.executor.submit(", start)
        chat = (ROOT / "core" / "connection.py").read_text()
        self.assertIn("sentence_type=SentenceType.LAST", chat)
        self.assertIn("def chat(self, query, tool_call=False, depth=0, generation=None, session_id=None):", chat)

    def test_digital_signage_trigger_keeps_oneshot_speech(self):
        conn = FakeConn()
        trigger = {
            "handled": True,
            "spokenResponse": SIGNAGE_OK,
            "command": "revel_show",
            "conversationalPortal": False,
        }
        run(speak_completed_trigger(conn, "What's the weather outside?", trigger, fake_send_stt, generation=conn.cc_speech_generation))
        self.assertEqual(conn.spoken_now, [SIGNAGE_OK])
        self.assertNotIn(("MIDDLE", CHECKING_READINGS_SPEECH), conn.protocol)
        self.assertEqual(conn.device_state, "listening")
        handle = (ROOT / "core" / "handle" / "receiveAudioHandle.py").read_text()
        self.assertIn("conversationalPortal", handle)
        self.assertIn("speak_completed_trigger", handle)

    def test_shared_portal_deadline_is_not_playback_duration(self):
        db = (ROOT / "config" / "careconnect_db.py").read_text()
        trigger_fn = db.split("def post_command_trigger", 1)[1].split("def post_revel_command", 1)[0]
        self.assertIn("28.0", trigger_fn)
        self.assertNotIn("timeout=12.0", trigger_fn)
        speech = (ROOT / "core" / "handle" / "portal_speech_turn.py").read_text()
        self.assertNotIn("25-second", speech)
        self.assertIn("Successful transmission is not confirmed speaker playback", speech)

    def test_tts_start_precedes_acknowledgement_audio(self):
        conn = FakeConn()
        turn_id = new_portal_turn_id()
        run(start_delayed_portal_acknowledgement(conn, "What's my oxygen?", turn_id, fake_send_stt, generation=conn.cc_speech_generation))
        start_index = conn.protocol.index(("tts_start", None))
        ack_index = conn.protocol.index(("MIDDLE", CHECKING_READINGS_SPEECH))
        self.assertLess(start_index, ack_index)


class SegmentHelperTest(unittest.TestCase):
    def test_long_sentence_is_not_forced_into_short_path(self):
        long_text = (
            "Your latest recorded oxygen level was 95 percent, taken this morning, "
            "and the earlier reading from yesterday afternoon was 96 percent, "
            "which is still inside the recorded range for this resident."
        )
        self.assertGreater(len(long_text), 160)
        self.assertFalse(is_short_single_sentence(long_text))

    def test_ordinary_streaming_clause_without_period_is_not_complete(self):
        self.assertFalse(is_short_complete_sentence("Hello, I was just"))


def _install_tts_import_stubs() -> None:
    if "numpy" not in sys.modules:
        sys.modules["numpy"] = types.ModuleType("numpy")
    for name in ("opuslib_next", "pydub", "requests"):
        if name not in sys.modules:
            sys.modules[name] = types.ModuleType(name)
    if "pydub" in sys.modules and not hasattr(sys.modules["pydub"], "AudioSegment"):
        sys.modules["pydub"].AudioSegment = object
    if "core.utils.p3" not in sys.modules:
        p3 = types.ModuleType("core.utils.p3")
        p3.decode_opus_from_file = lambda *a, **k: ([], 0)
        sys.modules["core.utils.p3"] = p3
    if "core.utils.util" not in sys.modules:
        util = types.ModuleType("core.utils.util")
        util.audio_to_data = lambda *a, **k: ([], 0)
        util.audio_bytes_to_data = lambda *a, **k: ([], 0)
        sys.modules["core.utils.util"] = util
    if "core.utils.tts" not in sys.modules:
        tts_util = types.ModuleType("core.utils.tts")

        class MarkdownCleaner:
            @staticmethod
            def clean_markdown(text):
                return text

        tts_util.MarkdownCleaner = MarkdownCleaner
        sys.modules["core.utils.tts"] = tts_util
    if "core.utils.output_counter" not in sys.modules:
        counter = types.ModuleType("core.utils.output_counter")
        counter.add_device_output = lambda *a, **k: None
        counter.check_device_output_limit = lambda *a, **k: False
        sys.modules["core.utils.output_counter"] = counter
    if "core.handle.reportHandle" not in sys.modules:
        report = types.ModuleType("core.handle.reportHandle")
        report.enqueue_tts_report = lambda *a, **k: None
        sys.modules["core.handle.reportHandle"] = report
    if "config.logger" not in sys.modules:
        logger_mod = types.ModuleType("config.logger")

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

        logger_mod.setup_logging = lambda: _Logger()
        sys.modules["config.logger"] = logger_mod
    if "config.careconnect_db" not in sys.modules:
        db = types.ModuleType("config.careconnect_db")
        db.report = lambda *a, **k: None
        sys.modules["config.careconnect_db"] = db
    if "loguru" not in sys.modules:
        loguru = types.ModuleType("loguru")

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

        loguru.logger = _Logger()
        sys.modules["loguru"] = loguru


class RealSegmenterTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _install_tts_import_stubs()

    def test_real_segmenter_keeps_short_comma_sentence_together(self):
        try:
            from core.providers.tts.base import TTSProviderBase
        except Exception as exc:
            self.fail(f"TTSProviderBase import unavailable: {exc}")

        class Probe(TTSProviderBase):
            async def text_to_speak(self, text, output_file):
                return None

        probe = Probe({"output_dir": "tmp/"}, True)
        probe.is_first_sentence = True
        probe.tts_text_buff = [OXYGEN_ANSWER]
        probe.processed_chars = 0
        segment = probe._get_segment_text()
        self.assertIsNotNone(segment)
        self.assertIn("95 percent, taken this morning", segment)
        self.assertNotEqual(segment, "Your latest recorded oxygen level was 95 percent")

    def test_real_oneshot_queues_short_comma_sentence_once(self):
        try:
            from core.providers.tts.base import TTSProviderBase
        except Exception as exc:
            self.fail(f"TTSProviderBase import unavailable: {exc}")

        class Probe(TTSProviderBase):
            async def text_to_speak(self, text, output_file):
                return None

        probe = Probe({"output_dir": "tmp/"}, True)
        conn = types.SimpleNamespace(sentence_id="s1")
        probe.tts_one_sentence(conn, ContentType.TEXT, content_detail=OXYGEN_ANSWER)
        details = []
        while True:
            try:
                details.append(probe.tts_text_queue.get_nowait().content_detail)
            except queue.Empty:
                break
        self.assertEqual(details, [OXYGEN_ANSWER])

    def test_real_segmenter_still_splits_long_first_sentence_on_comma(self):
        try:
            from core.providers.tts.base import TTSProviderBase
        except Exception as exc:
            self.fail(f"TTSProviderBase import unavailable: {exc}")

        class Probe(TTSProviderBase):
            async def text_to_speak(self, text, output_file):
                return None

        probe = Probe({"output_dir": "tmp/"}, True)
        probe.is_first_sentence = True
        long_text = (
            "Your latest recorded oxygen level was 95 percent, taken this morning, "
            "and the earlier reading from yesterday afternoon was 96 percent, "
            "which is still inside the recorded range for this resident"
        )
        probe.tts_text_buff = [long_text]
        probe.processed_chars = 0
        segment = probe._get_segment_text()
        self.assertIsNotNone(segment)
        self.assertNotEqual(segment, long_text)
        self.assertTrue(segment.startswith("Your latest recorded oxygen level was 95 percent"))


if __name__ == "__main__":
    unittest.main()
