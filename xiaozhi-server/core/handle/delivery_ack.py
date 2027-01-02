"""Nexus Device Delivery Acknowledgement V1.

Bilateral hello negotiation is required before any ACK protocol fields or
inbound delivery_ack messages are used. Transmission bookkeeping stays
separate from firmware acknowledgement.

firmware_output_drained is a firmware report that its output path drained.
It is not verified physical speaker output and not proof that a person heard
Betty. Missing acknowledgement is unknown, not successful playback, and is
not permission to replay speech.
"""
from __future__ import annotations

import asyncio
import threading
import time
import uuid
from typing import Any

TAG = __name__

DELIVERY_ACK_VERSION = 1
DELIVERY_ACK_MAX_RECORDS = 32
DELIVERY_ACK_MAX_TEXT_RECORDS = 64
DELIVERY_ACK_TIMEOUT_MIN_S = 15.0
DELIVERY_ACK_TIMEOUT_MAX_S = 120.0
DELIVERY_ACK_TIMEOUT_MARGIN_S = 10.0
DELIVERY_ACK_FRAME_DURATION_S = 0.06

EVENT_TEXT_RECEIVED = "text_received"
EVENT_AUDIO_STARTED_RECEIVING = "audio_started_receiving"
EVENT_AUDIO_RECEIVED = "audio_received"
EVENT_PLAYBACK_STARTED = "playback_started"
EVENT_PLAYBACK_COMPLETED = "playback_completed"
EVENT_PLAYBACK_INTERRUPTED = "playback_interrupted"
EVENT_PLAYBACK_CANCELLED = "playback_cancelled"
EVENT_PLAYBACK_FAILED = "playback_failed"

DELIVERY_ACK_EVENTS = {
    EVENT_TEXT_RECEIVED,
    EVENT_AUDIO_STARTED_RECEIVING,
    EVENT_AUDIO_RECEIVED,
    EVENT_PLAYBACK_STARTED,
    EVENT_PLAYBACK_COMPLETED,
    EVENT_PLAYBACK_INTERRUPTED,
    EVENT_PLAYBACK_CANCELLED,
    EVENT_PLAYBACK_FAILED,
}
TERMINAL_EVENTS = {
    EVENT_PLAYBACK_COMPLETED,
    EVENT_PLAYBACK_INTERRUPTED,
    EVENT_PLAYBACK_CANCELLED,
    EVENT_PLAYBACK_FAILED,
}
TERMINAL_REASONS = {
    "user_abort",
    "server_cancel",
    "superseded",
    "decoder_reset",
    "decode_failed",
    "queue_full",
    "codec_write_failed",
    "incomplete_stream",
    "protocol_error",
}
COMPLETION_EVIDENCE_FIRMWARE_OUTPUT_DRAINED = "firmware_output_drained"
STREAM_END_REASONS = {"completed", "cancelled", "failed"}

ACK_GENERATED = "generated"
ACK_TRANSMITTED = "transmitted"
ACK_TEXT_RECEIVED = "text_received"
ACK_AUDIO_RECEPTION_STARTED = "audio_reception_started"
ACK_COMPLETE_AUDIO_RECEIVED = "complete_audio_received"
ACK_PLAYBACK_STARTED = "playback_started"
ACK_FIRMWARE_OUTPUT_DRAINED = "firmware_output_drained"
ACK_INTERRUPTED = "interrupted"
ACK_CANCELLED = "cancelled"
ACK_FAILED = "failed"
ACK_UNKNOWN = "unknown"
ACK_LEGACY_WITHOUT_ACK = "legacy_without_ack"

_ACK_STATE_RANK = {
    ACK_GENERATED: 0,
    ACK_TRANSMITTED: 1,
    ACK_TEXT_RECEIVED: 2,
    ACK_AUDIO_RECEPTION_STARTED: 3,
    ACK_COMPLETE_AUDIO_RECEIVED: 4,
    ACK_PLAYBACK_STARTED: 5,
    ACK_FIRMWARE_OUTPUT_DRAINED: 6,
    ACK_INTERRUPTED: 6,
    ACK_CANCELLED: 6,
    ACK_FAILED: 6,
    ACK_UNKNOWN: 6,
    ACK_LEGACY_WITHOUT_ACK: 6,
}
_ACK_TERMINAL_STATES = {
    ACK_FIRMWARE_OUTPUT_DRAINED,
    ACK_INTERRUPTED,
    ACK_CANCELLED,
    ACK_FAILED,
    ACK_UNKNOWN,
    ACK_LEGACY_WITHOUT_ACK,
}


def _lock(conn: Any) -> threading.RLock:
    lock = getattr(conn, "cc_delivery_ack_lock", None)
    if lock is None:
        lock = threading.RLock()
        conn.cc_delivery_ack_lock = lock
    return lock


def _log(conn: Any, message: str) -> None:
    logger = getattr(conn, "logger", None)
    if logger is None:
        return
    try:
        logger.bind(tag=TAG).info(message)
    except Exception:
        pass


def transport_supports_delivery_ack(conn: Any) -> bool:
    """ACK is advertised only on the verified live Betty path: direct WebSocket."""
    if getattr(conn, "conn_from_mqtt_gateway", False):
        return False
    return True


def _device_requests_v1(features: Any) -> bool:
    if not isinstance(features, dict):
        return False
    if features.get("playback_ack") is not True:
        return False
    try:
        version = int(features.get("delivery_ack_version"))
    except (TypeError, ValueError):
        return False
    return version == DELIVERY_ACK_VERSION


def delivery_ack_negotiated(conn: Any) -> bool:
    return bool(getattr(conn, "cc_delivery_ack_negotiated", False))


def negotiate_delivery_ack(conn: Any, features: Any) -> bool:
    """Enable ACK only after bilateral V1 negotiation on a verified transport."""
    requested = _device_requests_v1(features)
    verified = transport_supports_delivery_ack(conn)
    negotiated = bool(requested and verified)
    conn.cc_delivery_ack_negotiated = negotiated
    conn.cc_delivery_ack_requested = requested
    if negotiated:
        conn.playback_ack_supported = True
        _ensure_stores(conn)
        _log(conn, "delivery_ack negotiated version=1 transport=websocket")
    else:
        conn.playback_ack_supported = False
        if requested and not verified:
            _log(
                conn,
                "delivery_ack not advertised: transport end-to-end support is unverified",
            )
        elif isinstance(features, dict) and features.get("playback_ack") is True:
            _log(conn, "delivery_ack not negotiated: unsupported or incomplete capability")
    return negotiated


def server_hello_ack_features() -> dict[str, Any]:
    return {
        "playback_ack": True,
        "delivery_ack_version": DELIVERY_ACK_VERSION,
    }


def _ensure_stores(conn: Any) -> None:
    if not isinstance(getattr(conn, "cc_speech_deliveries", None), dict):
        conn.cc_speech_deliveries = {}
    if not isinstance(getattr(conn, "cc_text_messages", None), dict):
        conn.cc_text_messages = {}
    if not isinstance(getattr(conn, "cc_delivery_ack_timeouts", None), dict):
        conn.cc_delivery_ack_timeouts = {}
    if getattr(conn, "cc_current_speech_delivery_id", None) is None:
        conn.cc_current_speech_delivery_id = None
    if getattr(conn, "cc_open_sentence_text_id", None) is None:
        conn.cc_open_sentence_text_id = None
    if getattr(conn, "cc_count_delivery_frames", True) is None:
        conn.cc_count_delivery_frames = True


def _new_id() -> str:
    return uuid.uuid4().hex


def _evict_if_needed(store: dict, limit: int) -> None:
    while len(store) > limit:
        oldest_key = next(iter(store))
        store.pop(oldest_key, None)


def _evict_deliveries_if_needed(conn: Any) -> None:
    store = getattr(conn, "cc_speech_deliveries", None)
    if not isinstance(store, dict):
        return
    while len(store) > DELIVERY_ACK_MAX_RECORDS:
        oldest_key = next(iter(store))
        store.pop(oldest_key, None)
        _cancel_timeout_locked(conn, str(oldest_key))
    _prune_timeouts_locked(conn)


def _current_generation(conn: Any) -> int | None:
    current = getattr(conn, "cc_speech_generation", None)
    if current is None:
        return None
    try:
        return int(current)
    except (TypeError, ValueError):
        return None


def register_speech_delivery(conn: Any, generation: int | None = None) -> str | None:
    """Register a speech delivery before the corresponding TTS messages are sent."""
    if not delivery_ack_negotiated(conn):
        return None
    with _lock(conn):
        _ensure_stores(conn)
        current_id = getattr(conn, "cc_current_speech_delivery_id", None)
        current = conn.cc_speech_deliveries.get(current_id) if current_id else None
        generation_now = generation if generation is not None else _current_generation(conn)
        current_generation = None if not isinstance(current, dict) else current.get("generation")
        same_generation = (
            generation_now is None
            or current_generation is None
            or int(current_generation) == int(generation_now)
        )
        if (
            isinstance(current, dict)
            and current.get("stream_ended") is not True
            and current.get("session_id") == getattr(conn, "session_id", None)
            and same_generation
        ):
            return str(current_id)
        superseded_id = None
        superseded_frames = 0
        if (
            isinstance(current, dict)
            and current.get("stream_ended") is not True
            and current.get("session_id") == getattr(conn, "session_id", None)
            and not same_generation
        ):
            # A newer generation must not inherit this stream. Keep the old
            # record for delayed acknowledgements and bound a missing ACK.
            current["transmitted_at"] = time.monotonic()
            if current.get("ack_state") not in _ACK_TERMINAL_STATES:
                if current.get("ack_state") == ACK_GENERATED:
                    current["ack_state"] = ACK_TRANSMITTED
            superseded_id = str(current_id)
            superseded_frames = int(current.get("audio_frame_count") or 0)
        delivery_id = _new_id()
        record = {
            "speech_delivery_id": delivery_id,
            "session_id": getattr(conn, "session_id", None),
            "device_id": getattr(conn, "device_id", None),
            "generation": generation if generation is not None else _current_generation(conn),
            "audio_frame_count": 0,
            "text_message_ids": [],
            "events": [],
            "seen_event_keys": set(),
            "last_event_seq": 0,
            "terminal_event": None,
            "ack_state": ACK_GENERATED,
            "stream_ended": False,
            "stream_end_reason": None,
            "reported_audio_frame_count": None,
            "frame_count_mismatch": False,
            "created_at": time.monotonic(),
            "transmitted_at": None,
        }
        conn.cc_speech_deliveries[delivery_id] = record
        conn.cc_current_speech_delivery_id = delivery_id
        conn.cc_open_sentence_text_id = None
        _evict_deliveries_if_needed(conn)
        _log(
            conn,
            f"delivery_ack generated speech_delivery_id={delivery_id} "
            f"generation={record['generation']}",
        )
    if superseded_id:
        # Remaining audio may still be transmitting. Use the maximum bound now
        # and replace it with the actual frame-based timeout when that send ends.
        _schedule_timeout(
            conn,
            superseded_id,
            _timeout_seconds(conn, superseded_frames, maximum=True),
            replace=True,
        )
        _log(
            conn,
            f"delivery_ack superseded speech_delivery_id={superseded_id} "
            "missing acknowledgement is not successful playback and is not replay permission",
        )
    return delivery_id


def current_speech_delivery(conn: Any) -> dict[str, Any] | None:
    delivery_id = getattr(conn, "cc_current_speech_delivery_id", None)
    store = getattr(conn, "cc_speech_deliveries", None)
    if not delivery_id or not isinstance(store, dict):
        return None
    record = store.get(delivery_id)
    return record if isinstance(record, dict) else None


def open_speech_delivery(conn: Any) -> dict[str, Any] | None:
    """Return the current delivery only while its TTS stream is still open."""
    record = current_speech_delivery(conn)
    if record is None or record.get("stream_ended"):
        return None
    if record.get("session_id") != getattr(conn, "session_id", None):
        return None
    current_generation = _current_generation(conn)
    record_generation = record.get("generation")
    if (
        current_generation is not None
        and record_generation is not None
        and int(current_generation) != int(record_generation)
    ):
        return None
    return record


def unfinished_speech_delivery(conn: Any) -> dict[str, Any] | None:
    """Return the current unfinished delivery, including after abort bumps generation."""
    record = current_speech_delivery(conn)
    if record is None or record.get("stream_ended"):
        return None
    if record.get("session_id") != getattr(conn, "session_id", None):
        return None
    return record


def register_text_message(
    conn: Any,
    text: str | None,
    speech_delivery_id: str | None = None,
) -> str | None:
    """Register an acknowledgeable logical text before it is transmitted."""
    if not delivery_ack_negotiated(conn):
        return None
    if text is None:
        return None
    with _lock(conn):
        _ensure_stores(conn)
        text_id = _new_id()
        record = {
            "text_message_id": text_id,
            "session_id": getattr(conn, "session_id", None),
            "speech_delivery_id": speech_delivery_id,
            "text": str(text),
            "received": False,
            "created_at": time.monotonic(),
        }
        conn.cc_text_messages[text_id] = record
        if speech_delivery_id:
            delivery = conn.cc_speech_deliveries.get(speech_delivery_id)
            if isinstance(delivery, dict):
                ids = delivery.setdefault("text_message_ids", [])
                ids.append(text_id)
        _evict_if_needed(conn.cc_text_messages, DELIVERY_ACK_MAX_TEXT_RECORDS)
        return text_id


def reuse_open_sentence_text_id(conn: Any, text: str | None) -> str | None:
    """sentence_end repeats the same logical text. Do not mint a second id."""
    if not delivery_ack_negotiated(conn):
        return None
    open_id = getattr(conn, "cc_open_sentence_text_id", None)
    if not open_id:
        return None
    store = getattr(conn, "cc_text_messages", None)
    if not isinstance(store, dict):
        return None
    record = store.get(open_id)
    if not isinstance(record, dict):
        return None
    if text is not None and record.get("text") != str(text):
        return open_id
    return str(open_id)


def note_audio_frame_sent(conn: Any, speech_delivery_id: str | None = None) -> None:
    if not delivery_ack_negotiated(conn):
        return
    if getattr(conn, "cc_count_delivery_frames", True) is False:
        return
    with _lock(conn):
        record = None
        if speech_delivery_id:
            store = getattr(conn, "cc_speech_deliveries", None)
            if isinstance(store, dict):
                candidate = store.get(str(speech_delivery_id))
                if isinstance(candidate, dict):
                    record = candidate
        else:
            record = unfinished_speech_delivery(conn)
        if record is None or record.get("stream_ended"):
            return
        if record.get("session_id") != getattr(conn, "session_id", None):
            return
        record["audio_frame_count"] = int(record.get("audio_frame_count") or 0) + 1


def current_audio_frame_count(conn: Any) -> int:
    record = unfinished_speech_delivery(conn)
    if record is None:
        return 0
    return int(record.get("audio_frame_count") or 0)


def attach_stt_fields(conn: Any, message: dict[str, Any], text: str | None) -> dict[str, Any]:
    if not delivery_ack_negotiated(conn):
        return message
    text_id = register_text_message(conn, text, speech_delivery_id=None)
    if text_id:
        message["text_message_id"] = text_id
    return message


def _delivery_by_id(conn: Any, speech_delivery_id: str | None) -> dict[str, Any] | None:
    if not speech_delivery_id:
        return None
    store = getattr(conn, "cc_speech_deliveries", None)
    if not isinstance(store, dict):
        return None
    record = store.get(str(speech_delivery_id))
    if not isinstance(record, dict):
        return None
    if record.get("session_id") != getattr(conn, "session_id", None):
        return None
    return record


def attach_tts_fields(
    conn: Any,
    message: dict[str, Any],
    state: str,
    text: str | None = None,
    stream_end_reason: str | None = None,
    speech_delivery_id: str | None = None,
    text_message_id: str | None = None,
) -> dict[str, Any]:
    if not delivery_ack_negotiated(conn):
        return message
    if state == "start":
        delivery_id = register_speech_delivery(conn)
        if delivery_id:
            message["speech_delivery_id"] = delivery_id
        return message
    if state == "stop":
        # Abort increments generation before stop. Close the unfinished delivery
        # that was actually transmitting, not a later turn.
        delivery = unfinished_speech_delivery(conn)
    else:
        delivery = _delivery_by_id(conn, speech_delivery_id)
        if delivery is not None and delivery.get("stream_ended"):
            # Abort or stop already closed this stream. Do not attach late sentence ids.
            return message
        if delivery is None:
            delivery = open_speech_delivery(conn)
        if delivery is None and state in {"sentence_start", "sentence_end"}:
            unfinished = unfinished_speech_delivery(conn)
            current = current_speech_delivery(conn)
            if unfinished is not None:
                # Generation changed, but this stream is still unfinished.
                delivery = unfinished
            elif current is None:
                # Reminder, wakeup, and other server speech may omit tts start.
                register_speech_delivery(conn)
                delivery = open_speech_delivery(conn)
            else:
                # Abort or stop already ended the stream. Do not reopen it.
                return message
    if delivery is None:
        # Idle stop/abort must not rewrite a finished delivery or invent ACK fields.
        return message
    delivery_id = delivery.get("speech_delivery_id")
    if delivery_id:
        message["speech_delivery_id"] = delivery_id
    if state == "sentence_start":
        text_id = register_text_message(conn, text, speech_delivery_id=delivery_id)
        conn.cc_open_sentence_text_id = text_id
        if text_id:
            message["text_message_id"] = text_id
        return message
    if state == "sentence_end":
        if text_message_id:
            text_id = text_message_id
        elif speech_delivery_id:
            # A pinned sentence with no text id must not inherit another open sentence.
            text_id = None
        else:
            text_id = reuse_open_sentence_text_id(conn, text)
        if text_id:
            message["text_message_id"] = text_id
        if getattr(conn, "cc_open_sentence_text_id", None) == text_id:
            conn.cc_open_sentence_text_id = None
        return message
    if state == "stop":
        reason = stream_end_reason if stream_end_reason in STREAM_END_REASONS else None
        if reason is None:
            if getattr(conn, "client_abort", False):
                reason = "cancelled"
            elif getattr(conn, "stop_event", None) is not None and conn.stop_event.is_set():
                reason = "failed"
            else:
                reason = "completed"
        frame_count = current_audio_frame_count(conn)
        message["stream_end_reason"] = reason
        message["audio_frame_count"] = frame_count
        mark_delivery_stream_ended(conn, reason)
        return message
    return message


def mark_delivery_stream_ended(conn: Any, reason: str) -> None:
    if not delivery_ack_negotiated(conn):
        return
    timeout_s = DELIVERY_ACK_TIMEOUT_MIN_S
    delivery_id = None
    with _lock(conn):
        record = unfinished_speech_delivery(conn)
        if record is None:
            return
        record["stream_ended"] = True
        record["stream_end_reason"] = reason
        record["transmitted_at"] = time.monotonic()
        if record.get("ack_state") not in _ACK_TERMINAL_STATES:
            if record.get("ack_state") == ACK_GENERATED:
                record["ack_state"] = ACK_TRANSMITTED
        reported = record.get("reported_audio_frame_count")
        frames_now = int(record.get("audio_frame_count") or 0)
        if reported is not None and int(reported) != frames_now:
            record["frame_count_mismatch"] = True
        elif reported is not None and int(reported) == frames_now:
            if record.get("ack_state") not in _ACK_TERMINAL_STATES:
                _advance_ack_state(record, ACK_COMPLETE_AUDIO_RECEIVED)
        delivery_id = record.get("speech_delivery_id")
        frames = int(record.get("audio_frame_count") or 0)
        timeout_s = _timeout_seconds(conn, frames)
        _log(
            conn,
            f"delivery_ack transmitted speech_delivery_id={delivery_id} "
            f"audio_frame_count={frames} stream_end_reason={reason} "
            f"ack_state={record.get('ack_state')}",
        )
    if delivery_id:
        _schedule_timeout(conn, str(delivery_id), timeout_s, replace=True)


def schedule_superseded_delivery_timeout(conn: Any, speech_delivery_id: str) -> None:
    """After a superseded send finishes, bound the missing ACK from actual frames."""
    if not delivery_ack_negotiated(conn):
        return
    frames = 0
    with _lock(conn):
        store = getattr(conn, "cc_speech_deliveries", None)
        if not isinstance(store, dict):
            return
        record = store.get(str(speech_delivery_id))
        if not isinstance(record, dict):
            return
        if record.get("terminal_event") or record.get("ack_state") in _ACK_TERMINAL_STATES:
            return
        current_id = getattr(conn, "cc_current_speech_delivery_id", None)
        if str(speech_delivery_id) == str(current_id) and not record.get("stream_ended"):
            return
        frames = int(record.get("audio_frame_count") or 0)
        if record.get("ack_state") not in _ACK_TERMINAL_STATES:
            if record.get("ack_state") == ACK_GENERATED:
                record["ack_state"] = ACK_TRANSMITTED
    _schedule_timeout(
        conn,
        str(speech_delivery_id),
        _timeout_seconds(conn, frames),
        replace=True,
    )


def _timeout_seconds(conn: Any, frames: int, maximum: bool = False) -> float:
    override = getattr(conn, "cc_delivery_ack_timeout_s", None)
    if override is not None:
        return max(0.01, float(override))
    if maximum:
        return DELIVERY_ACK_TIMEOUT_MAX_S
    return min(
        DELIVERY_ACK_TIMEOUT_MAX_S,
        max(
            DELIVERY_ACK_TIMEOUT_MIN_S,
            frames * DELIVERY_ACK_FRAME_DURATION_S + DELIVERY_ACK_TIMEOUT_MARGIN_S,
        ),
    )


def _schedule_timeout(
    conn: Any, delivery_id: str, timeout_s: float, replace: bool = False
) -> None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = getattr(conn, "loop", None)
        if loop is None:
            return

        def _start() -> None:
            _schedule_timeout(conn, delivery_id, timeout_s, replace=replace)

        try:
            loop.call_soon_threadsafe(_start)
        except Exception:
            return
        return

    timeouts = getattr(conn, "cc_delivery_ack_timeouts", None)
    if not isinstance(timeouts, dict):
        conn.cc_delivery_ack_timeouts = {}
        timeouts = conn.cc_delivery_ack_timeouts
    _prune_timeouts(conn)
    existing = timeouts.get(delivery_id)
    if existing is not None and not existing.done():
        if not replace:
            return
        existing.cancel()

    async def _expire() -> None:
        try:
            await asyncio.sleep(max(0.01, float(timeout_s)))
            mark_delivery_unknown_if_pending(conn, delivery_id, reason="timeout")
        except asyncio.CancelledError:
            return
        finally:
            current = getattr(conn, "cc_delivery_ack_timeouts", None)
            if isinstance(current, dict) and current.get(delivery_id) is asyncio.current_task():
                current.pop(delivery_id, None)

    timeouts[delivery_id] = loop.create_task(_expire())


def mark_delivery_unknown_if_pending(
    conn: Any, delivery_id: str, reason: str = "timeout"
) -> None:
    with _lock(conn):
        store = getattr(conn, "cc_speech_deliveries", None)
        if not isinstance(store, dict):
            return
        record = store.get(delivery_id)
        if not isinstance(record, dict):
            return
        if record.get("ack_state") in _ACK_TERMINAL_STATES:
            return
        if record.get("terminal_event"):
            return
        record["ack_state"] = ACK_UNKNOWN
        record["unknown_reason"] = reason
        _log(
            conn,
            f"delivery_ack unknown speech_delivery_id={delivery_id} reason={reason} "
            "missing acknowledgement is not successful playback and is not replay permission",
        )


def firmware_ack_state(conn: Any, speech_delivery_id: str | None = None) -> str | None:
    if not delivery_ack_negotiated(conn):
        return ACK_LEGACY_WITHOUT_ACK
    store = getattr(conn, "cc_speech_deliveries", None)
    if not isinstance(store, dict):
        return None
    delivery_id = speech_delivery_id or getattr(conn, "cc_current_speech_delivery_id", None)
    record = store.get(delivery_id) if delivery_id else None
    if not isinstance(record, dict):
        return None
    return str(record.get("ack_state"))


def ack_diagnostics(conn: Any) -> dict[str, Any]:
    """Snapshot distinguishing transmission from firmware acknowledgement."""
    negotiated = delivery_ack_negotiated(conn)
    deliveries = []
    store = getattr(conn, "cc_speech_deliveries", None)
    if isinstance(store, dict):
        for record in store.values():
            if not isinstance(record, dict):
                continue
            deliveries.append(
                {
                    "speech_delivery_id": record.get("speech_delivery_id"),
                    "generation": record.get("generation"),
                    "ack_state": record.get("ack_state")
                    if negotiated
                    else ACK_LEGACY_WITHOUT_ACK,
                    "audio_frame_count": record.get("audio_frame_count"),
                    "stream_end_reason": record.get("stream_end_reason"),
                    "terminal_event": record.get("terminal_event"),
                    "frame_count_mismatch": bool(record.get("frame_count_mismatch")),
                    "completion_evidence_is_physical_speaker_output": False,
                    "heard_by_person": False,
                }
            )
    return {
        "negotiated": negotiated,
        "legacy_without_ack": not negotiated,
        "transport_verified": transport_supports_delivery_ack(conn),
        "deliveries": deliveries,
    }


def _reject(conn: Any, reason: str) -> dict[str, Any]:
    _log(conn, f"delivery_ack rejected reason={reason}")
    return {"accepted": False, "reason": reason}


def handle_delivery_ack(conn: Any, msg_json: dict[str, Any]) -> dict[str, Any]:
    """Apply one inbound acknowledgement. Never waits and never replays speech."""
    if not isinstance(msg_json, dict):
        return _reject(conn, "invalid_payload")
    if not delivery_ack_negotiated(conn):
        return _reject(conn, "not_negotiated")
    try:
        version = int(msg_json.get("version"))
    except (TypeError, ValueError):
        return _reject(conn, "unsupported_version")
    if version != DELIVERY_ACK_VERSION:
        return _reject(conn, "unsupported_version")
    session_id = msg_json.get("session_id")
    if not session_id or session_id != getattr(conn, "session_id", None):
        return _reject(conn, "session_mismatch")
    event = str(msg_json.get("event") or "")
    if event not in DELIVERY_ACK_EVENTS:
        return _reject(conn, "unknown_event")
    result = _handle_delivery_ack_event(conn, msg_json, event)
    if (
        isinstance(result, dict)
        and result.get("accepted")
        and not result.get("duplicate")
        and event == EVENT_PLAYBACK_COMPLETED
        and getattr(conn, "cc_first_encounter_active", False)
    ):
        try:
            from config.careconnect_db import mark_device_first_encounter_delivered

            mark_device_first_encounter_delivered(getattr(conn, "device_id", "") or "")
        except Exception:
            pass
        conn.cc_first_encounter_active = False
    return result


def _handle_delivery_ack_event(conn: Any, msg_json: dict[str, Any], event: str) -> dict[str, Any]:
    """Original acknowledgement handling. First Encounter observes completion only."""
    try:
        event_seq = int(msg_json.get("event_seq"))
    except (TypeError, ValueError):
        return _reject(conn, "missing_event_seq")
    if event_seq < 1:
        return _reject(conn, "missing_event_seq")

    session_id = msg_json.get("session_id")
    speech_delivery_id = msg_json.get("speech_delivery_id")
    text_message_id = msg_json.get("text_message_id")

    if event == EVENT_TEXT_RECEIVED:
        return _handle_text_received(
            conn, session_id, speech_delivery_id, text_message_id, event_seq
        )
    if not speech_delivery_id:
        return _reject(conn, "missing_speech_delivery_id")
    return _handle_delivery_event(conn, msg_json, str(speech_delivery_id), event, event_seq)


def _handle_text_received(
    conn: Any,
    session_id: str,
    speech_delivery_id: Any,
    text_message_id: Any,
    event_seq: int,
) -> dict[str, Any]:
    if not text_message_id:
        return _reject(conn, "missing_text_message_id")
    with _lock(conn):
        _ensure_stores(conn)
        text_record = conn.cc_text_messages.get(str(text_message_id))
        if not isinstance(text_record, dict):
            return _reject(conn, "unknown_text_message_id")
        if text_record.get("session_id") != session_id:
            return _reject(conn, "session_mismatch")
        registered_delivery = text_record.get("speech_delivery_id")
        if registered_delivery:
            if not speech_delivery_id or str(speech_delivery_id) != str(registered_delivery):
                return _reject(conn, "speech_delivery_mismatch")
            delivery = conn.cc_speech_deliveries.get(str(registered_delivery))
            if not isinstance(delivery, dict):
                return _reject(conn, "unknown_speech_delivery_id")
            if delivery.get("session_id") != session_id:
                return _reject(conn, "session_mismatch")
            duplicate = _note_event(delivery, EVENT_TEXT_RECEIVED, event_seq, str(text_message_id))
            if duplicate:
                return {"accepted": True, "duplicate": True, "event": EVENT_TEXT_RECEIVED}
            text_record["received"] = True
            _advance_ack_state(delivery, ACK_TEXT_RECEIVED)
            _log(
                conn,
                f"delivery_ack text_received speech_delivery_id={registered_delivery} "
                f"text_message_id={text_message_id}",
            )
            return {"accepted": True, "duplicate": False, "event": EVENT_TEXT_RECEIVED}
        if speech_delivery_id:
            return _reject(conn, "standalone_stt_must_omit_speech_delivery_id")
        if text_record.get("received"):
            return {"accepted": True, "duplicate": True, "event": EVENT_TEXT_RECEIVED}
        text_record["received"] = True
        text_record["event_seq"] = event_seq
        _log(
            conn,
            f"delivery_ack text_received standalone text_message_id={text_message_id}",
        )
        return {"accepted": True, "duplicate": False, "event": EVENT_TEXT_RECEIVED}


def _note_event(
    record: dict[str, Any], event: str, event_seq: int, extra: str | None = None
) -> bool:
    key = (event, event_seq, extra)
    seen = record.setdefault("seen_event_keys", set())
    if key in seen:
        return True
    for item in seen:
        if item[0] == event and item[2] == extra:
            return True
    seen.add(key)
    record.setdefault("events", []).append(
        {"event": event, "event_seq": event_seq, "extra": extra}
    )
    last = int(record.get("last_event_seq") or 0)
    if event_seq > last:
        record["last_event_seq"] = event_seq
    return False


def _advance_ack_state(record: dict[str, Any], state: str) -> None:
    current = str(record.get("ack_state") or ACK_GENERATED)
    if current in _ACK_TERMINAL_STATES:
        return
    if _ACK_STATE_RANK.get(state, -1) >= _ACK_STATE_RANK.get(current, -1):
        record["ack_state"] = state


def _handle_delivery_event(
    conn: Any,
    msg_json: dict[str, Any],
    speech_delivery_id: str,
    event: str,
    event_seq: int,
) -> dict[str, Any]:
    with _lock(conn):
        _ensure_stores(conn)
        record = conn.cc_speech_deliveries.get(speech_delivery_id)
        if not isinstance(record, dict):
            return _reject(conn, "unknown_speech_delivery_id")
        if record.get("session_id") != getattr(conn, "session_id", None):
            return _reject(conn, "session_mismatch")
        if record.get("device_id") and getattr(conn, "device_id", None):
            if record.get("device_id") != getattr(conn, "device_id", None):
                return _reject(conn, "device_mismatch")

        if record.get("terminal_event"):
            if record.get("terminal_event") == event:
                return {"accepted": True, "duplicate": True, "event": event}
            return _reject(conn, "terminal_already_recorded")

        if event == EVENT_AUDIO_RECEIVED:
            if "audio_frame_count" not in msg_json:
                return _reject(conn, "missing_audio_frame_count")
            try:
                reported = int(msg_json.get("audio_frame_count"))
            except (TypeError, ValueError):
                return _reject(conn, "missing_audio_frame_count")
            record["reported_audio_frame_count"] = reported
            expected = int(record.get("audio_frame_count") or 0)
            if record.get("stream_ended") and reported != expected:
                record["frame_count_mismatch"] = True
                return _reject(conn, "frame_count_mismatch")
            if not record.get("stream_ended"):
                # Complete-stream receipt is judged after stop. Store the report.
                return {
                    "accepted": True,
                    "duplicate": False,
                    "event": event,
                    "pending_stop": True,
                }

        if event == EVENT_PLAYBACK_COMPLETED:
            evidence = msg_json.get("completion_evidence")
            if evidence != COMPLETION_EVIDENCE_FIRMWARE_OUTPUT_DRAINED:
                return _reject(conn, "bad_completion_evidence")

        if event in {
            EVENT_PLAYBACK_INTERRUPTED,
            EVENT_PLAYBACK_CANCELLED,
            EVENT_PLAYBACK_FAILED,
        }:
            reason = str(msg_json.get("reason") or "")
            if reason not in TERMINAL_REASONS:
                return _reject(conn, "missing_or_invalid_reason")

        duplicate = _note_event(record, event, event_seq)
        if duplicate:
            return {"accepted": True, "duplicate": True, "event": event}

        if event == EVENT_AUDIO_STARTED_RECEIVING:
            _advance_ack_state(record, ACK_AUDIO_RECEPTION_STARTED)
        elif event == EVENT_AUDIO_RECEIVED:
            _advance_ack_state(record, ACK_COMPLETE_AUDIO_RECEIVED)
        elif event == EVENT_PLAYBACK_STARTED:
            # audio_received is not required before playback_started.
            _advance_ack_state(record, ACK_PLAYBACK_STARTED)
        elif event == EVENT_PLAYBACK_COMPLETED:
            record["terminal_event"] = event
            record["completion_evidence"] = COMPLETION_EVIDENCE_FIRMWARE_OUTPUT_DRAINED
            record["ack_state"] = ACK_FIRMWARE_OUTPUT_DRAINED
            record["physical_speaker_output_verified"] = False
            record["heard_by_person"] = False
        elif event == EVENT_PLAYBACK_INTERRUPTED:
            record["terminal_event"] = event
            record["terminal_reason"] = msg_json.get("reason")
            record["ack_state"] = ACK_INTERRUPTED
        elif event == EVENT_PLAYBACK_CANCELLED:
            record["terminal_event"] = event
            record["terminal_reason"] = msg_json.get("reason")
            record["ack_state"] = ACK_CANCELLED
        elif event == EVENT_PLAYBACK_FAILED:
            record["terminal_event"] = event
            record["terminal_reason"] = msg_json.get("reason")
            record["ack_state"] = ACK_FAILED

        current_generation = _current_generation(conn)
        record_generation = record.get("generation")
        attached_to_current = (
            current_generation is not None
            and record_generation is not None
            and int(current_generation) == int(record_generation)
        )
        _log(
            conn,
            f"delivery_ack event={event} speech_delivery_id={speech_delivery_id} "
            f"ack_state={record.get('ack_state')} current_generation={attached_to_current}",
        )
        if record.get("terminal_event"):
            _cancel_timeout_locked(conn, speech_delivery_id)
        return {
            "accepted": True,
            "duplicate": False,
            "event": event,
            "ack_state": record.get("ack_state"),
            "attached_to_current_generation": attached_to_current,
        }


def _cancel_timeout_locked(conn: Any, delivery_id: str) -> None:
    timeouts = getattr(conn, "cc_delivery_ack_timeouts", None)
    if not isinstance(timeouts, dict):
        return
    task = timeouts.pop(delivery_id, None)
    if task is not None and not task.done():
        task.cancel()


def _prune_timeouts_locked(conn: Any) -> None:
    timeouts = getattr(conn, "cc_delivery_ack_timeouts", None)
    store = getattr(conn, "cc_speech_deliveries", None)
    if not isinstance(timeouts, dict):
        return
    live_ids = set(store) if isinstance(store, dict) else set()
    for delivery_id, task in list(timeouts.items()):
        stale = delivery_id not in live_ids
        done = task is None or task.done()
        if stale or done:
            if task is not None and not task.done():
                task.cancel()
            timeouts.pop(delivery_id, None)


def _prune_timeouts(conn: Any) -> None:
    with _lock(conn):
        _prune_timeouts_locked(conn)


def cleanup_delivery_ack(conn: Any, reason: str = "disconnect") -> None:
    """Bound cleanup. Pending acknowledgements become unknown. Never replay."""
    with _lock(conn):
        timeouts = getattr(conn, "cc_delivery_ack_timeouts", None)
        if isinstance(timeouts, dict):
            for task in list(timeouts.values()):
                if task is not None and not task.done():
                    task.cancel()
            timeouts.clear()
        store = getattr(conn, "cc_speech_deliveries", None)
        if isinstance(store, dict):
            for delivery_id, record in list(store.items()):
                if not isinstance(record, dict):
                    continue
                if record.get("ack_state") not in _ACK_TERMINAL_STATES and not record.get(
                    "terminal_event"
                ):
                    record["ack_state"] = ACK_UNKNOWN
                    record["unknown_reason"] = reason
            while len(store) > DELIVERY_ACK_MAX_RECORDS:
                oldest_key = next(iter(store))
                store.pop(oldest_key, None)
        texts = getattr(conn, "cc_text_messages", None)
        if isinstance(texts, dict):
            while len(texts) > DELIVERY_ACK_MAX_TEXT_RECORDS:
                oldest_key = next(iter(texts))
                texts.pop(oldest_key, None)
        conn.cc_current_speech_delivery_id = None
        conn.cc_open_sentence_text_id = None
    _log(conn, f"delivery_ack cleanup reason={reason}")
