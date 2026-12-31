"""Nexus Device Delivery Acknowledgement V1.

Synthetic messages and simulated connections only. firmware_output_drained is
not verified physical speaker output and not proof that a person heard Betty.
Missing acknowledgement is unknown and is not replay permission.
"""
from __future__ import annotations

import asyncio
import json
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.test_portal_speech_delivery import _install_tts_import_stubs  # noqa: E402

_install_tts_import_stubs()
_util = sys.modules.get("core.utils.util")
if _util is not None:
    if not hasattr(_util, "remove_punctuation_and_length"):
        _util.remove_punctuation_and_length = lambda text: (len(str(text or "")), str(text or ""))
    if not hasattr(_util, "opus_datas_to_wav_bytes"):
        _util.opus_datas_to_wav_bytes = lambda *a, **k: b""
    if not hasattr(_util, "filter_sensitive_info"):
        _util.filter_sensitive_info = lambda value: value
    if not hasattr(_util, "sanitize_tool_name"):
        _util.sanitize_tool_name = lambda name: name
if "core.providers.tools.device_mcp" not in sys.modules:
    mcp = types.ModuleType("core.providers.tools.device_mcp")
    mcp.MCPClient = object
    mcp.send_mcp_initialize_message = lambda *a, **k: None
    mcp.send_mcp_tools_list_request = lambda *a, **k: None
    mcp.handle_mcp_message = lambda *a, **k: None
    sys.modules["core.providers.tools.device_mcp"] = mcp
if "core.providers.tools.device_mcp.mcp_protocol" not in sys.modules:
    proto = types.ModuleType("core.providers.tools.device_mcp.mcp_protocol")
    proto.wants_modern_mcp = lambda *a, **k: False
    sys.modules["core.providers.tools.device_mcp.mcp_protocol"] = proto
if "core.providers.tools.device_mcp.mcp_handler" not in sys.modules:
    handler = types.ModuleType("core.providers.tools.device_mcp.mcp_handler")
    handler.send_mcp_discover_message = lambda *a, **k: None
    sys.modules["core.providers.tools.device_mcp.mcp_handler"] = handler
if "core.utils.wakeup_word" not in sys.modules:
    wake = types.ModuleType("core.utils.wakeup_word")

    class WakeupWordsConfig:
        def get_wakeup_response(self, voice):
            return None

        def generate_file_path(self, voice):
            return "wakeup.wav"

    wake.WakeupWordsConfig = WakeupWordsConfig
    sys.modules["core.utils.wakeup_word"] = wake
if "core.utils.dialogue" not in sys.modules:
    dialogue = types.ModuleType("core.utils.dialogue")
    dialogue.Message = object
    sys.modules["core.utils.dialogue"] = dialogue
_report = sys.modules.get("core.handle.reportHandle")
if _report is not None and not hasattr(_report, "enqueue_asr_report"):
    _report.enqueue_asr_report = lambda *a, **k: None

from core.handle.delivery_ack import (  # noqa: E402
    ACK_AUDIO_RECEPTION_STARTED,
    ACK_CANCELLED,
    ACK_COMPLETE_AUDIO_RECEIVED,
    ACK_FAILED,
    ACK_FIRMWARE_OUTPUT_DRAINED,
    ACK_INTERRUPTED,
    ACK_LEGACY_WITHOUT_ACK,
    ACK_PLAYBACK_STARTED,
    ACK_TRANSMITTED,
    ACK_UNKNOWN,
    DELIVERY_ACK_MAX_RECORDS,
    cleanup_delivery_ack,
    delivery_ack_negotiated,
    firmware_ack_state,
    handle_delivery_ack,
    mark_delivery_unknown_if_pending,
    negotiate_delivery_ack,
)
from core.handle.helloHandle import handleHelloMessage  # noqa: E402
from core.handle.portal_speech_turn import (  # noqa: E402
    SPEECH_TRANSMITTED,
    begin_new_speech_turn,
    cancel_speech_turn,
    mark_owned_transmission_completed,
    speech_delivery_state,
)
from core.handle.sendAudioHandle import (  # noqa: E402
    sendAudio,
    send_stt_message,
    send_tts_message,
)
from core.providers.tts.dto.dto import SentenceType  # noqa: E402
from core.handle.sendAudioHandle import sendAudioMessage  # noqa: E402


SESSION = "11111111-2222-3333-4444-555555555555"
OTHER_SESSION = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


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
        self.tts_audio_first_sentence = True

    def audio_to_opus_data(self, _path):
        return [b"notify"], 0.06


class AckConn:
    def __init__(self, session_id: str = SESSION, device_id: str = "80:45:6B:4D:5D:74") -> None:
        self.websocket = FakeWebSocket()
        self.stop_event = FakeStopEvent()
        self.client_abort = False
        self.client_is_speaking = False
        self.llm_finish_task = True
        self.session_id = session_id
        self.device_id = device_id
        self.logger = _Logger()
        self.tts = FakeTTS()
        self.config = {
            "enable_stop_tts_notify": False,
            "end_prompt": {},
        }
        self.welcome_msg = {
            "type": "hello",
            "version": 1,
            "transport": "websocket",
            "session_id": session_id,
            "audio_params": {
                "format": "opus",
                "sample_rate": 24000,
                "channels": 1,
                "frame_duration": 60,
            },
        }
        self.features = None
        self.conn_from_mqtt_gateway = False
        self.audio_format = "opus"
        self.cc_speech_generation = 1
        self.cc_speech_session_id = session_id
        self.cc_speech_delivery_states = {}
        self.cc_speech_started_generations = set()
        self.cc_delivery_ack_timeout_s = 0.05
        self.last_activity_time = 0
        self.close_after_chat = False
        begin_new_speech_turn(self)

    def clearSpeakStatus(self) -> None:
        self.client_is_speaking = False

    def json_messages(self) -> list[dict]:
        out = []
        for item in self.websocket.sent:
            if isinstance(item, str):
                out.append(json.loads(item))
        return out

    def binary_frames(self) -> list[object]:
        return [item for item in self.websocket.sent if isinstance(item, (bytes, bytearray))]


def run(coro):
    return asyncio.run(coro)


async def negotiate(conn: AckConn, version: int = 1, playback_ack: bool = True) -> dict:
    await handleHelloMessage(
        conn,
        {
            "type": "hello",
            "version": 1,
            "transport": "websocket",
            "audio_params": {
                "format": "opus",
                "sample_rate": 16000,
                "channels": 1,
                "frame_duration": 60,
            },
            "features": {
                "mcp": False,
                "playback_ack": playback_ack,
                "delivery_ack_version": version,
            },
        },
    )
    hellos = [msg for msg in conn.json_messages() if msg.get("type") == "hello"]
    return hellos[-1]


def ack_payload(conn: AckConn, event: str, seq: int, **extra) -> dict:
    payload = {
        "type": "delivery_ack",
        "version": 1,
        "session_id": conn.session_id,
        "event": event,
        "event_seq": seq,
    }
    payload.update(extra)
    return payload


class DeliveryAckNegotiationTest(unittest.IsolatedAsyncioTestCase):
    async def test_bilateral_hello_negotiation_confirms_both_features(self):
        conn = AckConn()
        hello = await negotiate(conn)
        self.assertTrue(delivery_ack_negotiated(conn))
        self.assertEqual(hello["features"]["playback_ack"], True)
        self.assertEqual(hello["features"]["delivery_ack_version"], 1)
        self.assertEqual(hello["session_id"], SESSION)

    async def test_legacy_device_keeps_hello_without_ack_protocol(self):
        conn = AckConn()
        await handleHelloMessage(
            conn,
            {
                "type": "hello",
                "version": 1,
                "transport": "websocket",
                "features": {"mcp": False},
            },
        )
        hello = [msg for msg in conn.json_messages() if msg.get("type") == "hello"][-1]
        self.assertFalse(delivery_ack_negotiated(conn))
        self.assertNotIn("features", hello)
        await send_stt_message(conn, "synthetic user text")
        stt = [msg for msg in conn.json_messages() if msg.get("type") == "stt"][-1]
        start = [msg for msg in conn.json_messages() if msg.get("state") == "start"][-1]
        self.assertNotIn("text_message_id", stt)
        self.assertNotIn("speech_delivery_id", start)
        self.assertEqual(firmware_ack_state(conn), ACK_LEGACY_WITHOUT_ACK)

    async def test_unsupported_version_does_not_negotiate(self):
        conn = AckConn()
        hello = await negotiate(conn, version=2)
        self.assertFalse(delivery_ack_negotiated(conn))
        self.assertNotIn("features", hello)
        result = handle_delivery_ack(
            conn,
            ack_payload(conn, "playback_started", 1, speech_delivery_id="missing"),
        )
        self.assertFalse(result["accepted"])
        self.assertEqual(result["reason"], "not_negotiated")

    async def test_mqtt_gateway_transport_does_not_advertise_ack(self):
        conn = AckConn()
        conn.conn_from_mqtt_gateway = True
        hello = await negotiate(conn)
        self.assertFalse(delivery_ack_negotiated(conn))
        self.assertNotIn("features", hello)


class DeliveryAckProtocolTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.conn = AckConn()
        await negotiate(self.conn)
        self.conn.websocket.sent.clear()

    async def asyncTearDown(self) -> None:
        cleanup_delivery_ack(self.conn, reason="test")

    async def _speak_one(self, text: str = "Synthetic status sentence.", frames: int = 4):
        await send_stt_message(self.conn, "synthetic user text")
        await send_tts_message(self.conn, "sentence_start", text)
        await sendAudio(self.conn, [b"opus"] * frames, pre_buffer=False)
        await send_tts_message(self.conn, "sentence_end", text)
        await send_tts_message(self.conn, "stop", None)
        messages = self.conn.json_messages()
        start = [msg for msg in messages if msg.get("state") == "start"][-1]
        sentence_start = [msg for msg in messages if msg.get("state") == "sentence_start"][-1]
        sentence_end = [msg for msg in messages if msg.get("state") == "sentence_end"][-1]
        stop = [msg for msg in messages if msg.get("state") == "stop"][-1]
        stt = [msg for msg in messages if msg.get("type") == "stt"][-1]
        return stt, start, sentence_start, sentence_end, stop

    async def test_negotiated_tts_and_stt_include_registered_identifiers(self):
        stt, start, sentence_start, sentence_end, stop = await self._speak_one()
        self.assertIn("text_message_id", stt)
        self.assertNotIn("speech_delivery_id", stt)
        self.assertEqual(start["speech_delivery_id"], stop["speech_delivery_id"])
        self.assertEqual(sentence_start["speech_delivery_id"], start["speech_delivery_id"])
        self.assertEqual(sentence_start["text_message_id"], sentence_end["text_message_id"])
        self.assertNotEqual(stt["text_message_id"], sentence_start["text_message_id"])
        self.assertEqual(stop["stream_end_reason"], "completed")
        self.assertEqual(stop["audio_frame_count"], 4)
        self.assertEqual(len(self.conn.binary_frames()), 4)

    async def test_standalone_stt_ack_omits_speech_delivery_id(self):
        await send_stt_message(self.conn, "synthetic user text")
        stt = [msg for msg in self.conn.json_messages() if msg.get("type") == "stt"][-1]
        result = handle_delivery_ack(
            self.conn,
            ack_payload(
                self.conn,
                "text_received",
                1,
                text_message_id=stt["text_message_id"],
            ),
        )
        self.assertTrue(result["accepted"])
        duplicate = handle_delivery_ack(
            self.conn,
            ack_payload(
                self.conn,
                "text_received",
                2,
                text_message_id=stt["text_message_id"],
            ),
        )
        self.assertTrue(duplicate["accepted"])
        self.assertTrue(duplicate["duplicate"])

    async def test_standalone_stt_ack_with_speech_delivery_id_is_rejected_when_unbound(self):
        conn = AckConn()
        await negotiate(conn)
        from core.handle.delivery_ack import attach_stt_fields

        message = {"type": "stt", "text": "typed text", "session_id": conn.session_id}
        attach_stt_fields(conn, message, "typed text")
        result = handle_delivery_ack(
            conn,
            ack_payload(
                conn,
                "text_received",
                1,
                text_message_id=message["text_message_id"],
                speech_delivery_id="not-a-delivery",
            ),
        )
        self.assertFalse(result["accepted"])
        cleanup_delivery_ack(conn, reason="test")

    async def test_multiple_logical_tts_texts_get_distinct_ids(self):
        await send_stt_message(self.conn, "synthetic user text")
        await send_tts_message(self.conn, "sentence_start", "First sentence.")
        await send_tts_message(self.conn, "sentence_end", "First sentence.")
        await send_tts_message(self.conn, "sentence_start", "Second sentence.")
        await send_tts_message(self.conn, "sentence_end", "Second sentence.")
        starts = [msg for msg in self.conn.json_messages() if msg.get("state") == "sentence_start"]
        ends = [msg for msg in self.conn.json_messages() if msg.get("state") == "sentence_end"]
        self.assertEqual(len(starts), 2)
        self.assertNotEqual(starts[0]["text_message_id"], starts[1]["text_message_id"])
        self.assertEqual(starts[0]["text_message_id"], ends[0]["text_message_id"])
        self.assertEqual(starts[1]["text_message_id"], ends[1]["text_message_id"])
        first = handle_delivery_ack(
            self.conn,
            ack_payload(
                self.conn,
                "text_received",
                1,
                speech_delivery_id=starts[0]["speech_delivery_id"],
                text_message_id=starts[0]["text_message_id"],
            ),
        )
        second = handle_delivery_ack(
            self.conn,
            ack_payload(
                self.conn,
                "text_received",
                2,
                speech_delivery_id=starts[1]["speech_delivery_id"],
                text_message_id=starts[1]["text_message_id"],
            ),
        )
        self.assertTrue(first["accepted"])
        self.assertTrue(second["accepted"])

    async def test_playback_started_does_not_require_audio_received(self):
        _stt, start, _ss, _se, stop = await self._speak_one()
        started = handle_delivery_ack(
            self.conn,
            ack_payload(
                self.conn,
                "playback_started",
                1,
                speech_delivery_id=start["speech_delivery_id"],
            ),
        )
        self.assertTrue(started["accepted"])
        self.assertEqual(
            firmware_ack_state(self.conn, start["speech_delivery_id"]),
            ACK_PLAYBACK_STARTED,
        )
        self.assertEqual(stop["audio_frame_count"], 4)

    async def test_firmware_output_drain_is_not_physical_speaker_proof(self):
        _stt, start, _ss, _se, _stop = await self._speak_one()
        completed = handle_delivery_ack(
            self.conn,
            ack_payload(
                self.conn,
                "playback_completed",
                1,
                speech_delivery_id=start["speech_delivery_id"],
                completion_evidence="firmware_output_drained",
            ),
        )
        self.assertTrue(completed["accepted"])
        record = self.conn.cc_speech_deliveries[start["speech_delivery_id"]]
        self.assertEqual(record["ack_state"], ACK_FIRMWARE_OUTPUT_DRAINED)
        self.assertFalse(record["physical_speaker_output_verified"])
        self.assertFalse(record["heard_by_person"])

    async def test_bad_completion_evidence_is_rejected(self):
        _stt, start, _ss, _se, _stop = await self._speak_one()
        result = handle_delivery_ack(
            self.conn,
            ack_payload(
                self.conn,
                "playback_completed",
                1,
                speech_delivery_id=start["speech_delivery_id"],
                completion_evidence="speaker_verified",
            ),
        )
        self.assertFalse(result["accepted"])
        self.assertEqual(result["reason"], "bad_completion_evidence")
        self.assertNotEqual(
            firmware_ack_state(self.conn, start["speech_delivery_id"]),
            ACK_FIRMWARE_OUTPUT_DRAINED,
        )

    async def test_audio_received_requires_matching_frame_count(self):
        _stt, start, _ss, _se, stop = await self._speak_one(frames=5)
        mismatch = handle_delivery_ack(
            self.conn,
            ack_payload(
                self.conn,
                "audio_received",
                1,
                speech_delivery_id=start["speech_delivery_id"],
                audio_frame_count=4,
            ),
        )
        self.assertFalse(mismatch["accepted"])
        self.assertEqual(mismatch["reason"], "frame_count_mismatch")
        matched = handle_delivery_ack(
            self.conn,
            ack_payload(
                self.conn,
                "audio_received",
                2,
                speech_delivery_id=start["speech_delivery_id"],
                audio_frame_count=stop["audio_frame_count"],
            ),
        )
        self.assertTrue(matched["accepted"])
        self.assertEqual(
            firmware_ack_state(self.conn, start["speech_delivery_id"]),
            ACK_COMPLETE_AUDIO_RECEIVED,
        )

    async def test_interrupt_cancel_and_fail_are_terminal(self):
        cases = (
            ("playback_interrupted", "user_abort", ACK_INTERRUPTED),
            ("playback_cancelled", "server_cancel", ACK_CANCELLED),
            ("playback_failed", "decode_failed", ACK_FAILED),
        )
        for event, reason, state in cases:
            conn = AckConn()
            await negotiate(conn)
            conn.websocket.sent.clear()
            await send_tts_message(conn, "start")
            await send_tts_message(conn, "stop")
            start = [msg for msg in conn.json_messages() if msg.get("state") == "start"][-1]
            missing_reason = handle_delivery_ack(
                conn,
                ack_payload(conn, event, 1, speech_delivery_id=start["speech_delivery_id"]),
            )
            self.assertFalse(missing_reason["accepted"])
            accepted = handle_delivery_ack(
                conn,
                ack_payload(
                    conn,
                    event,
                    2,
                    speech_delivery_id=start["speech_delivery_id"],
                    reason=reason,
                ),
            )
            self.assertTrue(accepted["accepted"])
            self.assertEqual(firmware_ack_state(conn, start["speech_delivery_id"]), state)
            cleanup_delivery_ack(conn, reason="test")

    async def test_duplicate_and_out_of_order_events(self):
        _stt, start, sentence_start, _se, _stop = await self._speak_one()
        delivery_id = start["speech_delivery_id"]
        completed = handle_delivery_ack(
            self.conn,
            ack_payload(
                self.conn,
                "playback_completed",
                3,
                speech_delivery_id=delivery_id,
                completion_evidence="firmware_output_drained",
            ),
        )
        duplicate = handle_delivery_ack(
            self.conn,
            ack_payload(
                self.conn,
                "playback_completed",
                3,
                speech_delivery_id=delivery_id,
                completion_evidence="firmware_output_drained",
            ),
        )
        late_started = handle_delivery_ack(
            self.conn,
            ack_payload(self.conn, "playback_started", 1, speech_delivery_id=delivery_id),
        )
        text = handle_delivery_ack(
            self.conn,
            ack_payload(
                self.conn,
                "text_received",
                2,
                speech_delivery_id=delivery_id,
                text_message_id=sentence_start["text_message_id"],
            ),
        )
        self.assertTrue(completed["accepted"])
        self.assertTrue(duplicate["accepted"])
        self.assertTrue(duplicate["duplicate"])
        self.assertFalse(late_started["accepted"])
        self.assertTrue(text["accepted"])
        self.assertEqual(firmware_ack_state(self.conn, delivery_id), ACK_FIRMWARE_OUTPUT_DRAINED)

    async def test_unknown_ids_and_wrong_session_are_rejected(self):
        _stt, start, _ss, _se, _stop = await self._speak_one()
        unknown = handle_delivery_ack(
            self.conn,
            ack_payload(
                self.conn,
                "playback_started",
                1,
                speech_delivery_id="ffffffffffffffffffffffffffffffff",
            ),
        )
        wrong_session = handle_delivery_ack(
            self.conn,
            {
                "type": "delivery_ack",
                "version": 1,
                "session_id": OTHER_SESSION,
                "speech_delivery_id": start["speech_delivery_id"],
                "event": "playback_started",
                "event_seq": 1,
            },
        )
        self.assertFalse(unknown["accepted"])
        self.assertEqual(unknown["reason"], "unknown_speech_delivery_id")
        self.assertFalse(wrong_session["accepted"])
        self.assertEqual(wrong_session["reason"], "session_mismatch")

    async def test_delayed_event_does_not_attach_to_newer_generation(self):
        _stt, start, _ss, _se, _stop = await self._speak_one()
        old_id = start["speech_delivery_id"]
        old_generation = self.conn.cc_speech_deliveries[old_id]["generation"]
        newer = begin_new_speech_turn(self.conn)
        self.assertNotEqual(newer, old_generation)
        delayed = handle_delivery_ack(
            self.conn,
            ack_payload(
                self.conn,
                "playback_completed",
                1,
                speech_delivery_id=old_id,
                completion_evidence="firmware_output_drained",
            ),
        )
        self.assertTrue(delayed["accepted"])
        self.assertFalse(delayed["attached_to_current_generation"])
        self.assertEqual(self.conn.cc_speech_generation, newer)
        self.assertEqual(
            self.conn.cc_speech_deliveries[old_id]["generation"],
            old_generation,
        )
        self.assertNotEqual(self.conn.cc_speech_generation, old_generation)

    async def test_simultaneous_devices_do_not_share_deliveries(self):
        betty = self.conn
        other = AckConn(session_id=OTHER_SESSION, device_id="11:22:33:44:55:66")
        await negotiate(other)
        await send_tts_message(betty, "start")
        await send_tts_message(other, "start")
        betty_start = [msg for msg in betty.json_messages() if msg.get("state") == "start"][-1]
        other_start = [msg for msg in other.json_messages() if msg.get("state") == "start"][-1]
        self.assertNotEqual(betty_start["speech_delivery_id"], other_start["speech_delivery_id"])
        crossed = handle_delivery_ack(
            other,
            ack_payload(
                other,
                "playback_started",
                1,
                speech_delivery_id=betty_start["speech_delivery_id"],
            ),
        )
        self.assertFalse(crossed["accepted"])
        own = handle_delivery_ack(
            betty,
            ack_payload(
                betty,
                "playback_started",
                1,
                speech_delivery_id=betty_start["speech_delivery_id"],
            ),
        )
        self.assertTrue(own["accepted"])
        cleanup_delivery_ack(other, reason="test")

    async def test_consecutive_deliveries_keep_distinct_ids(self):
        await send_tts_message(self.conn, "start")
        first = self.conn.cc_current_speech_delivery_id
        await send_tts_message(self.conn, "stop")
        await send_tts_message(self.conn, "start")
        second = self.conn.cc_current_speech_delivery_id
        await send_tts_message(self.conn, "stop")
        self.assertNotEqual(first, second)
        late_first = handle_delivery_ack(
            self.conn,
            ack_payload(
                self.conn,
                "playback_started",
                1,
                speech_delivery_id=first,
            ),
        )
        self.assertTrue(late_first["accepted"])
        self.assertEqual(firmware_ack_state(self.conn, second), ACK_TRANSMITTED)

    async def test_disconnect_timeout_and_reconnect_mark_unknown_without_replay(self):
        _stt, start, _ss, _se, _stop = await self._speak_one()
        delivery_id = start["speech_delivery_id"]
        generation = self.conn.cc_speech_generation
        mark_owned_transmission_completed(self.conn, generation)
        await asyncio.sleep(0.08)
        self.assertEqual(firmware_ack_state(self.conn, delivery_id), ACK_UNKNOWN)
        self.assertEqual(speech_delivery_state(self.conn, generation), SPEECH_TRANSMITTED)
        cleanup_delivery_ack(self.conn, reason="disconnect")
        reconnected = AckConn(session_id="99999999-2222-3333-4444-555555555555")
        await negotiate(reconnected)
        stale = handle_delivery_ack(
            reconnected,
            {
                "type": "delivery_ack",
                "version": 1,
                "session_id": SESSION,
                "speech_delivery_id": delivery_id,
                "event": "playback_completed",
                "event_seq": 1,
                "completion_evidence": "firmware_output_drained",
            },
        )
        self.assertFalse(stale["accepted"])
        source = (ROOT / "core" / "handle" / "delivery_ack.py").read_text()
        self.assertIn("not replay permission", source)
        self.assertNotIn("replay_speech", source)
        cleanup_delivery_ack(reconnected, reason="test")

    async def test_missing_ack_does_not_auto_replay_or_block_event_loop(self):
        started = asyncio.get_event_loop().time()
        _stt, start, _ss, _se, _stop = await self._speak_one()
        elapsed = asyncio.get_event_loop().time() - started
        self.assertLess(elapsed, 0.5)
        mark_delivery_unknown_if_pending(self.conn, start["speech_delivery_id"], reason="timeout")
        self.assertEqual(
            firmware_ack_state(self.conn, start["speech_delivery_id"]),
            ACK_UNKNOWN,
        )
        self.assertEqual(self.conn.llm_finish_task, True)

    async def test_audio_started_receiving_and_legacy_conversation_text_handler(self):
        _stt, start, _ss, _se, _stop = await self._speak_one()
        handle_delivery_ack(
            self.conn,
            ack_payload(
                self.conn,
                "audio_started_receiving",
                1,
                speech_delivery_id=start["speech_delivery_id"],
            ),
        )
        self.assertEqual(
            firmware_ack_state(self.conn, start["speech_delivery_id"]),
            ACK_AUDIO_RECEPTION_STARTED,
        )
        source = (ROOT / "core" / "handle" / "textHandle.py").read_text()
        self.assertIn('msg_json["type"] == "delivery_ack"', source)

    async def test_abort_stop_includes_cancelled_reason_and_frame_count(self):
        from core.handle.abortHandle import handleAbortMessage

        self.conn.clear_queues = lambda: None
        await send_tts_message(self.conn, "start")
        await sendAudio(self.conn, [b"a", b"b"], pre_buffer=False)
        await handleAbortMessage(self.conn)
        stop = [msg for msg in self.conn.json_messages() if msg.get("state") == "stop"][-1]
        self.assertEqual(stop["stream_end_reason"], "cancelled")
        self.assertEqual(stop["audio_frame_count"], 2)
        self.assertIn("speech_delivery_id", stop)

    async def test_bounded_records_do_not_grow_without_limit(self):
        for _ in range(DELIVERY_ACK_MAX_RECORDS + 5):
            await send_tts_message(self.conn, "start")
            await send_tts_message(self.conn, "stop")
        self.assertLessEqual(len(self.conn.cc_speech_deliveries), DELIVERY_ACK_MAX_RECORDS)

    async def test_transmission_bookkeeping_stays_separate_from_firmware_ack(self):
        generation = self.conn.cc_speech_generation
        _stt, start, _ss, _se, _stop = await self._speak_one()
        mark_owned_transmission_completed(self.conn, generation)
        self.assertEqual(speech_delivery_state(self.conn, generation), SPEECH_TRANSMITTED)
        self.assertNotEqual(
            firmware_ack_state(self.conn, start["speech_delivery_id"]),
            ACK_FIRMWARE_OUTPUT_DRAINED,
        )
        handle_delivery_ack(
            self.conn,
            ack_payload(
                self.conn,
                "playback_completed",
                1,
                speech_delivery_id=start["speech_delivery_id"],
                completion_evidence="firmware_output_drained",
            ),
        )
        self.assertEqual(speech_delivery_state(self.conn, generation), SPEECH_TRANSMITTED)
        self.assertEqual(
            firmware_ack_state(self.conn, start["speech_delivery_id"]),
            ACK_FIRMWARE_OUTPUT_DRAINED,
        )

    async def test_cancel_does_not_invent_firmware_success(self):
        await send_tts_message(self.conn, "start")
        delivery_id = self.conn.cc_current_speech_delivery_id
        cancel_speech_turn(self.conn)
        self.assertNotEqual(firmware_ack_state(self.conn, delivery_id), ACK_FIRMWARE_OUTPUT_DRAINED)

    async def test_send_audio_message_counts_frames_for_owned_delivery(self):
        self.conn.cc_speech_session_id = self.conn.session_id
        generation = self.conn.cc_speech_generation
        await send_tts_message(self.conn, "start")
        await sendAudioMessage(
            self.conn,
            SentenceType.LAST,
            [b"one", b"two", b"three"],
            "Counted sentence.",
            speech_generation=generation,
        )
        stop = [msg for msg in self.conn.json_messages() if msg.get("state") == "stop"][-1]
        self.assertEqual(stop["audio_frame_count"], 3)

    async def test_server_speech_without_prior_start_registers_new_delivery(self):
        await send_tts_message(self.conn, "start")
        await send_tts_message(self.conn, "stop")
        previous_id = self.conn.cc_current_speech_delivery_id
        previous_reason = self.conn.cc_speech_deliveries[previous_id]["stream_end_reason"]
        self.conn.cc_speech_session_id = self.conn.session_id
        generation = self.conn.cc_speech_generation
        self.conn.websocket.sent.clear()
        await sendAudioMessage(
            self.conn,
            SentenceType.LAST,
            [b"one", b"two"],
            "Reminder sentence.",
            speech_generation=generation,
        )
        messages = self.conn.json_messages()
        start = [msg for msg in messages if msg.get("state") == "start"][-1]
        sentence_start = [msg for msg in messages if msg.get("state") == "sentence_start"][-1]
        stop = [msg for msg in messages if msg.get("state") == "stop"][-1]
        self.assertNotEqual(start["speech_delivery_id"], previous_id)
        self.assertEqual(sentence_start["speech_delivery_id"], start["speech_delivery_id"])
        self.assertEqual(stop["speech_delivery_id"], start["speech_delivery_id"])
        self.assertEqual(stop["audio_frame_count"], 2)
        self.assertEqual(
            self.conn.cc_speech_deliveries[previous_id]["stream_end_reason"],
            previous_reason,
        )

    async def test_idle_abort_does_not_rewrite_finished_delivery(self):
        from core.handle.abortHandle import handleAbortMessage

        self.conn.clear_queues = lambda: None
        await send_tts_message(self.conn, "start")
        await sendAudio(self.conn, [b"a", b"b"], pre_buffer=False)
        await send_tts_message(self.conn, "stop")
        delivery_id = self.conn.cc_current_speech_delivery_id
        record = self.conn.cc_speech_deliveries[delivery_id]
        self.assertEqual(record["stream_end_reason"], "completed")
        self.conn.websocket.sent.clear()
        await handleAbortMessage(self.conn)
        stop = [msg for msg in self.conn.json_messages() if msg.get("state") == "stop"][-1]
        self.assertNotIn("speech_delivery_id", stop)
        self.assertNotIn("stream_end_reason", stop)
        self.assertNotIn("audio_frame_count", stop)
        self.assertEqual(record["stream_end_reason"], "completed")
        self.assertEqual(record["audio_frame_count"], 2)

    async def test_new_generation_start_does_not_reuse_open_delivery(self):
        await send_tts_message(self.conn, "start")
        first = self.conn.cc_current_speech_delivery_id
        first_generation = self.conn.cc_speech_deliveries[first]["generation"]
        newer = begin_new_speech_turn(self.conn)
        self.assertNotEqual(newer, first_generation)
        await send_tts_message(self.conn, "start")
        second = self.conn.cc_current_speech_delivery_id
        self.assertNotEqual(first, second)
        self.assertEqual(self.conn.cc_speech_deliveries[first]["generation"], first_generation)
        self.assertEqual(self.conn.cc_speech_deliveries[second]["generation"], newer)
        delayed = handle_delivery_ack(
            self.conn,
            ack_payload(
                self.conn,
                "playback_started",
                1,
                speech_delivery_id=first,
            ),
        )
        self.assertTrue(delayed["accepted"])
        self.assertFalse(delayed["attached_to_current_generation"])

    async def test_same_generation_duplicate_start_reuses_open_delivery(self):
        await send_tts_message(self.conn, "start")
        first = self.conn.cc_current_speech_delivery_id
        await send_tts_message(self.conn, "start")
        self.assertEqual(self.conn.cc_current_speech_delivery_id, first)

    async def test_negotiated_stop_counts_notify_frames_sent_before_stop(self):
        self.conn.config["enable_stop_tts_notify"] = True
        await send_tts_message(self.conn, "start")
        await sendAudio(self.conn, [b"a", b"b"], pre_buffer=False)
        await send_tts_message(self.conn, "stop")
        stop = [msg for msg in self.conn.json_messages() if msg.get("state") == "stop"][-1]
        self.assertEqual(stop["audio_frame_count"], 3)
        self.assertEqual(len(self.conn.binary_frames()), 3)

    async def test_late_sentence_after_abort_does_not_reopen_delivery(self):
        from core.handle.abortHandle import handleAbortMessage

        self.conn.clear_queues = lambda: None
        await send_tts_message(self.conn, "start")
        await send_tts_message(self.conn, "sentence_start", "Interrupted sentence.")
        delivery_id = self.conn.cc_current_speech_delivery_id
        await handleAbortMessage(self.conn)
        self.assertTrue(self.conn.cc_speech_deliveries[delivery_id]["stream_ended"])
        before = set(self.conn.cc_speech_deliveries)
        self.conn.websocket.sent.clear()
        await send_tts_message(self.conn, "sentence_end", "Interrupted sentence.")
        sentence_end = [msg for msg in self.conn.json_messages() if msg.get("state") == "sentence_end"][-1]
        self.assertNotIn("speech_delivery_id", sentence_end)
        self.assertEqual(set(self.conn.cc_speech_deliveries), before)
        self.assertEqual(self.conn.cc_current_speech_delivery_id, delivery_id)
        self.assertTrue(self.conn.cc_speech_deliveries[delivery_id]["stream_ended"])

    async def test_new_generation_server_speech_does_not_reuse_open_delivery(self):
        await send_tts_message(self.conn, "start")
        first = self.conn.cc_current_speech_delivery_id
        newer = begin_new_speech_turn(self.conn)
        self.conn.cc_speech_session_id = self.conn.session_id
        self.conn.websocket.sent.clear()
        await sendAudioMessage(
            self.conn,
            SentenceType.LAST,
            [b"one"],
            "New turn sentence.",
            speech_generation=newer,
        )
        messages = self.conn.json_messages()
        start = [msg for msg in messages if msg.get("state") == "start"][-1]
        stop = [msg for msg in messages if msg.get("state") == "stop"][-1]
        self.assertNotEqual(start["speech_delivery_id"], first)
        self.assertEqual(stop["speech_delivery_id"], start["speech_delivery_id"])
        self.assertEqual(self.conn.cc_speech_deliveries[first]["generation"] + 1, newer)

    async def test_generation_change_keeps_in_flight_frame_count_on_original_delivery(self):
        await send_tts_message(self.conn, "start")
        first = self.conn.cc_current_speech_delivery_id
        await sendAudio(self.conn, [b"a"], pre_buffer=False, speech_delivery_id=first)
        begin_new_speech_turn(self.conn)
        await sendAudio(self.conn, [b"b", b"c"], pre_buffer=False, speech_delivery_id=first)
        self.assertEqual(self.conn.cc_speech_deliveries[first]["audio_frame_count"], 3)

    async def test_superseded_sentence_keeps_original_acknowledgement_ids(self):
        await send_tts_message(self.conn, "start")
        await send_tts_message(self.conn, "sentence_start", "Open sentence.")
        first = self.conn.cc_current_speech_delivery_id
        text_id = self.conn.cc_open_sentence_text_id
        begin_new_speech_turn(self.conn)
        self.conn.websocket.sent.clear()
        await send_tts_message(self.conn, "sentence_end", "Open sentence.")
        sentence_end = [msg for msg in self.conn.json_messages() if msg.get("state") == "sentence_end"][-1]
        self.assertEqual(sentence_end["speech_delivery_id"], first)
        self.assertEqual(sentence_end["text_message_id"], text_id)
        self.assertIsNone(self.conn.cc_open_sentence_text_id)

    async def test_superseded_delivery_times_out_as_unknown_without_replay(self):
        await send_tts_message(self.conn, "start")
        first = self.conn.cc_current_speech_delivery_id
        begin_new_speech_turn(self.conn)
        await send_tts_message(self.conn, "start")
        second = self.conn.cc_current_speech_delivery_id
        self.assertNotEqual(first, second)
        await asyncio.sleep(0.12)
        self.assertEqual(firmware_ack_state(self.conn, first), ACK_UNKNOWN)
        self.assertNotEqual(firmware_ack_state(self.conn, second), ACK_FIRMWARE_OUTPUT_DRAINED)

    async def test_sentence_audio_keeps_delivery_captured_before_sentence_start(self):
        self.conn.cc_speech_session_id = self.conn.session_id
        generation = self.conn.cc_speech_generation
        await send_tts_message(self.conn, "start")
        first = self.conn.cc_current_speech_delivery_id
        original_send = self.conn.websocket.send

        async def hijack(payload):
            await original_send(payload)
            if isinstance(payload, str) and '"sentence_start"' in payload:
                begin_new_speech_turn(self.conn)
                await send_tts_message(self.conn, "start")

        self.conn.websocket.send = hijack
        await sendAudioMessage(
            self.conn,
            SentenceType.LAST,
            [b"one", b"two"],
            "Captured sentence.",
            speech_generation=generation,
        )
        self.assertEqual(self.conn.cc_speech_deliveries[first]["audio_frame_count"], 2)
        second = self.conn.cc_current_speech_delivery_id
        self.assertNotEqual(first, second)
        self.assertEqual(self.conn.cc_speech_deliveries[second]["audio_frame_count"], 0)
        sentence_end = [
            msg for msg in self.conn.json_messages() if msg.get("state") == "sentence_end"
        ][-1]
        sentence_start = [
            msg for msg in self.conn.json_messages() if msg.get("state") == "sentence_start"
        ][0]
        self.assertEqual(sentence_start["speech_delivery_id"], first)
        self.assertEqual(sentence_end["speech_delivery_id"], first)
        self.assertEqual(sentence_end["text_message_id"], sentence_start["text_message_id"])

    async def test_late_sentence_end_after_abort_omits_ended_delivery_ids(self):
        from core.handle.abortHandle import handleAbortMessage

        self.conn.clear_queues = lambda: None
        await send_tts_message(self.conn, "start")
        start = await send_tts_message(self.conn, "sentence_start", "Interrupted sentence.")
        delivery_id = start["speech_delivery_id"]
        text_id = start["text_message_id"]
        await handleAbortMessage(self.conn)
        self.conn.websocket.sent.clear()
        await send_tts_message(
            self.conn,
            "sentence_end",
            "Interrupted sentence.",
            speech_delivery_id=delivery_id,
            text_message_id=text_id,
        )
        sentence_end = [msg for msg in self.conn.json_messages() if msg.get("state") == "sentence_end"][-1]
        self.assertNotIn("speech_delivery_id", sentence_end)
        self.assertNotIn("text_message_id", sentence_end)
        self.assertTrue(self.conn.cc_speech_deliveries[delivery_id]["stream_ended"])

    async def test_last_marker_does_not_reuse_another_sentence_text_id(self):
        await send_tts_message(self.conn, "start")
        first = self.conn.cc_current_speech_delivery_id
        last_start = await send_tts_message(
            self.conn, "sentence_start", None, speech_delivery_id=first
        )
        self.assertNotIn("text_message_id", last_start)
        begin_new_speech_turn(self.conn)
        await send_tts_message(self.conn, "start")
        newer = await send_tts_message(self.conn, "sentence_start", "Newer sentence.")
        self.conn.websocket.sent.clear()
        await send_tts_message(
            self.conn,
            "sentence_end",
            None,
            speech_delivery_id=first,
            text_message_id=None,
        )
        sentence_end = [msg for msg in self.conn.json_messages() if msg.get("state") == "sentence_end"][-1]
        self.assertEqual(sentence_end.get("speech_delivery_id"), first)
        self.assertNotEqual(sentence_end.get("text_message_id"), newer["text_message_id"])
        self.assertNotIn("text_message_id", sentence_end)

    async def test_timeout_map_stays_bounded_with_delivery_records(self):
        for _ in range(DELIVERY_ACK_MAX_RECORDS + 5):
            await send_tts_message(self.conn, "start")
            await send_tts_message(self.conn, "stop")
        await asyncio.sleep(0.12)
        timeouts = getattr(self.conn, "cc_delivery_ack_timeouts", {})
        self.assertLessEqual(len(self.conn.cc_speech_deliveries), DELIVERY_ACK_MAX_RECORDS)
        self.assertLessEqual(len(timeouts), DELIVERY_ACK_MAX_RECORDS)


class DeliveryAckSourceGuards(unittest.TestCase):
    def test_portal_duplicate_suppression_still_uses_transmission_mark(self):
        source = (
            ROOT.parent / "api" / "careconnect_api" / "portal_information_request.py"
        ).read_text()
        self.assertIn("if row.speech_delivered:", source)
        self.assertIn("already_spoken", source)
        self.assertIn("Missing firmware acknowledgement is unknown", source)

    def test_auth_was_not_silently_enabled(self):
        config = (ROOT / "config.yaml").read_text()
        self.assertIn("enabled: false", config)

    def test_firmware_output_drained_wording(self):
        source = (ROOT / "core" / "handle" / "delivery_ack.py").read_text()
        self.assertIn("not verified physical speaker output", source)
        self.assertIn("not proof that a person heard", source)


if __name__ == "__main__":
    unittest.main()
