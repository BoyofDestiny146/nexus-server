"""Keep a Conversational Portal acknowledgement and answer in one speech turn.

The device protocol supports one continuous TTS session: tts start, one or more
sentence segments, then tts stop. Firmware does not send a playback
acknowledgement. Successful transmission is not confirmed speaker playback.
When Delivery Acknowledgement V1 is negotiated, firmware events are recorded
separately from transmission and are not verified physical speaker output.

Conversation ownership uses the generation created by begin_new_speech_turn.
That originating generation is immutable for the turn. Shared client_abort is a
device-protocol flag and is not sufficient ownership.
"""
from __future__ import annotations

import asyncio
import threading
import time
import uuid
from typing import Any, Awaitable, Callable

CHECKING_READINGS_SPEECH = "Let me check your recorded readings."
UNAVAILABLE_SPEECH = "The portal information is unavailable right now."
EXPIRED_SPEECH = "That portal request expired before the answer arrived."
PORTAL_ACK_DELAY_S = 1.0
PORTAL_EVALUATE_WAIT_S = 28.0
PORTAL_WAIT_POLL_S = 0.05
SPEECH_REQUEST_ACCEPT_S = 10.0
SPEECH_QUEUE_WAIT_S = 20.0
SPEECH_TRANSMISSION_WAIT_S = 20.0
SPEECH_TRANSMISSION_IN_PROGRESS_MAX_S = 120.0
SPEECH_TRANSMISSION_POLL_S = 0.05

SPEECH_QUEUED = "queued"
SPEECH_DEQUEUED = "dequeued"
SPEECH_TRANSMITTING = "transmitting"
SPEECH_TRANSMITTED = "transmitted"
SPEECH_CANCELLED = "cancelled"
SPEECH_SUPERSEDED = "superseded"
SPEECH_FAILED = "failed"
SPEECH_UNCERTAIN = "uncertain"

_SPEECH_STATE_RANK = {
    SPEECH_QUEUED: 0,
    SPEECH_DEQUEUED: 1,
    SPEECH_TRANSMITTING: 2,
    SPEECH_TRANSMITTED: 3,
    SPEECH_CANCELLED: 4,
    SPEECH_SUPERSEDED: 4,
    SPEECH_FAILED: 4,
    SPEECH_UNCERTAIN: 4,
}
_SPEECH_TERMINAL_STATES = {
    SPEECH_TRANSMITTED,
    SPEECH_CANCELLED,
    SPEECH_SUPERSEDED,
    SPEECH_FAILED,
    SPEECH_UNCERTAIN,
}

SendStt = Callable[[Any, str], Awaitable[None]]


def new_portal_turn_id() -> str:
    return uuid.uuid4().hex


def session_can_speak(conn: Any) -> bool:
    """True when the originating device session can still receive speech."""
    stop_event = getattr(conn, "stop_event", None)
    if stop_event is not None and stop_event.is_set():
        return False
    if getattr(conn, "client_abort", False):
        return False
    websocket = getattr(conn, "websocket", None)
    if websocket is None:
        return False
    if getattr(websocket, "closed", False):
        return False
    state = getattr(websocket, "state", None)
    if state is not None and getattr(state, "name", "") == "CLOSED":
        return False
    return True


def originating_turn_owns(
    conn: Any,
    generation: int | None,
    session_id: str | None = None,
) -> bool:
    """True when this originating turn still owns speech, chat, and session state."""
    if generation is None:
        return False
    if session_id is not None and getattr(conn, "session_id", None) != session_id:
        return False
    originating_session = getattr(conn, "cc_speech_session_id", None)
    if originating_session and getattr(conn, "session_id", None) != originating_session:
        return False
    return not speech_turn_cancelled(conn, generation)


def tts_message_owns(conn: Any, message_generation: int | None) -> bool:
    """Drop queued speech that belongs to a superseded originating turn.

    Missing generation fails closed. Every CareConnect, Portal, music, bind-code,
    and wakeup producer must stamp the owning generation.
    """
    if message_generation is None:
        return False
    current = getattr(conn, "cc_speech_generation", None)
    if current is None:
        return False
    if int(current) != int(message_generation):
        return False
    originating_session = getattr(conn, "cc_speech_session_id", None)
    if originating_session and getattr(conn, "session_id", None) != originating_session:
        return False
    return True


def current_speech_generation(conn: Any) -> int | None:
    current = getattr(conn, "cc_speech_generation", None)
    if current is None:
        return None
    return int(current)


def _speech_state_lock(conn: Any) -> threading.RLock:
    lock = getattr(conn, "cc_speech_state_lock", None)
    if lock is None:
        lock = threading.RLock()
        conn.cc_speech_state_lock = lock
    return lock


def record_speech_state(conn: Any, generation: int | None, state: str) -> None:
    """Advance delivery state. A later queued write cannot hide started speech."""
    if generation is None or not state:
        return
    with _speech_state_lock(conn):
        states = getattr(conn, "cc_speech_delivery_states", None)
        if not isinstance(states, dict):
            states = {}
            conn.cc_speech_delivery_states = states
        key = int(generation)
        current = states.get(key)
        if current in _SPEECH_TERMINAL_STATES:
            return
        if current is not None:
            current_rank = _SPEECH_STATE_RANK.get(str(current), -1)
            new_rank = _SPEECH_STATE_RANK.get(str(state), -1)
            if new_rank < current_rank:
                return
            if state == SPEECH_QUEUED and current != SPEECH_QUEUED:
                return
        states[key] = state
        if state in {SPEECH_TRANSMITTING, SPEECH_TRANSMITTED}:
            started = getattr(conn, "cc_speech_started_generations", None)
            if not isinstance(started, set):
                started = set()
                conn.cc_speech_started_generations = started
            started.add(key)


def speech_transmission_started(conn: Any, generation: int | None) -> bool:
    """True when owned audio transmission has started. Dequeue is not transmission."""
    if generation is None:
        return False
    started = getattr(conn, "cc_speech_started_generations", None)
    if isinstance(started, set) and int(generation) in started:
        return True
    state = speech_delivery_state(conn, generation)
    return state in {SPEECH_TRANSMITTING, SPEECH_TRANSMITTED}


def speech_delivery_state(conn: Any, generation: int | None) -> str | None:
    if generation is None:
        return None
    states = getattr(conn, "cc_speech_delivery_states", None)
    if not isinstance(states, dict):
        return None
    return states.get(int(generation))


def mark_speech_dequeued(conn: Any, generation: int | None) -> None:
    """Record that TTS left the text queue. This is not audio transmission."""
    if tts_message_owns(conn, generation):
        record_speech_state(conn, generation, SPEECH_DEQUEUED)


def abandon_incomplete_speech_enqueue(conn: Any, generation: int | None) -> None:
    """Release a turn whose speech never fully queued and never transmitted.

    A newer conversation is left untouched. Partial or completed transmission is
    not replayed from this path. The transmission claim uses the same lock so
    audio cannot start after this failure decision.
    """
    if generation is None:
        return
    with _speech_state_lock(conn):
        if speech_transmission_started(conn, generation):
            return
        current = getattr(conn, "cc_speech_generation", None)
        if current is None or int(current) != int(generation):
            return
        record_speech_state(conn, generation, SPEECH_FAILED)
        last_queued = getattr(conn, "cc_last_queued_speech_generation", None)
        if last_queued is not None and int(last_queued) == int(generation):
            conn.cc_last_queued_speech_generation = None
        conn.llm_finish_task = True
        conn.cc_speech_generation = int(generation) + 1
        user_generation = getattr(conn, "cc_user_turn_generation", None)
        if user_generation is not None and int(user_generation) == int(generation):
            conn.cc_user_turn_active = False
            conn.cc_user_turn_awaiting_reply = False
        intent_generation = getattr(conn, "cc_intent_reply_generation", None)
        if intent_generation is not None and int(intent_generation) == int(generation):
            conn.cc_intent_reply_pending = False
            conn.cc_intent_reply_generation = None
        open_generation = getattr(conn, "cc_open_speech_generation", None)
        portal_generation = getattr(conn, "cc_portal_speech_generation", None)
        if (
            (open_generation is not None and int(open_generation) == int(generation))
            or (portal_generation is not None and int(portal_generation) == int(generation))
        ):
            clear_portal_turn(conn)


def claim_owned_transmission(conn: Any, generation: int | None) -> bool:
    """Claim audio transmission for the originating turn.

    Ownership and the transmitting mark are decided under the same lock as
    incomplete-enqueue abandon. A superseded or abandoned generation cannot
    start sending.
    """
    if generation is None:
        return False
    with _speech_state_lock(conn):
        if not tts_message_owns(conn, generation):
            return False
        record_speech_state(conn, generation, SPEECH_TRANSMITTING)
        return True


def mark_speech_transmitting(conn: Any, generation: int | None) -> None:
    claim_owned_transmission(conn, generation)


def mark_owned_transmission_completed(conn: Any, generation: int | None) -> None:
    """Record owned LAST transmission. This is not physical playback."""
    if generation is None or not tts_message_owns(conn, generation):
        return
    conn.cc_last_transmitted_generation = int(generation)
    record_speech_state(conn, generation, SPEECH_TRANSMITTED)
    user_generation = getattr(conn, "cc_user_turn_generation", None)
    if user_generation is not None and int(user_generation) == int(generation):
        conn.cc_user_turn_active = False
        conn.cc_user_turn_awaiting_reply = False


def owned_transmission_completed(conn: Any, generation: int | None) -> bool:
    if generation is None:
        return False
    if speech_delivery_state(conn, generation) == SPEECH_TRANSMITTED:
        return True
    transmitted = getattr(conn, "cc_last_transmitted_generation", None)
    return transmitted is not None and int(transmitted) == int(generation)


def owned_speech_in_progress(conn: Any, generation: int | None) -> bool:
    """True when owned speech has started and LAST has not finished."""
    if generation is None or not tts_message_owns(conn, generation):
        return False
    if owned_transmission_completed(conn, generation):
        return False
    state = speech_delivery_state(conn, generation)
    return state in {SPEECH_DEQUEUED, SPEECH_TRANSMITTING}


def speech_transmission_outcome(conn: Any, generation: int | None) -> str:
    if generation is None:
        return SPEECH_FAILED
    if owned_transmission_completed(conn, generation):
        return SPEECH_TRANSMITTED
    cancelled = getattr(conn, "cc_cancelled_generation", None)
    if cancelled is not None and int(cancelled) == int(generation):
        return SPEECH_CANCELLED
    if getattr(conn, "client_abort", False) and not tts_message_owns(conn, generation):
        return SPEECH_CANCELLED
    if not session_can_speak(conn) and not owned_transmission_completed(conn, generation):
        if getattr(conn, "stop_event", None) is not None and conn.stop_event.is_set():
            return SPEECH_FAILED
        websocket = getattr(conn, "websocket", None)
        if websocket is None or getattr(websocket, "closed", False):
            return SPEECH_FAILED
    if not tts_message_owns(conn, generation):
        return SPEECH_SUPERSEDED
    current_state = speech_delivery_state(conn, generation)
    if current_state in {SPEECH_QUEUED, SPEECH_DEQUEUED, SPEECH_TRANSMITTING}:
        return current_state
    return SPEECH_QUEUED


def wait_for_owned_transmission_sync(
    conn: Any,
    generation: int | None,
    timeout_s: float = SPEECH_TRANSMISSION_WAIT_S,
    poll_s: float = SPEECH_TRANSMISSION_POLL_S,
) -> str:
    """Wait until owned LAST is transmitted, or the turn fails.

    Completed transmission is not proof of physical playback.
    """
    started = time.monotonic()
    deadline = started + max(0.0, float(timeout_s))
    hard_deadline = started + max(float(timeout_s), SPEECH_TRANSMISSION_IN_PROGRESS_MAX_S)
    while True:
        outcome = speech_transmission_outcome(conn, generation)
        if outcome in {
            SPEECH_TRANSMITTED,
            SPEECH_CANCELLED,
            SPEECH_SUPERSEDED,
            SPEECH_FAILED,
        }:
            record_speech_state(conn, generation, outcome)
            return outcome
        now = time.monotonic()
        if now >= deadline:
            if owned_speech_in_progress(conn, generation) and now < hard_deadline:
                deadline = min(hard_deadline, now + max(0.05, float(poll_s) * 4))
                continue
            if (
                speech_delivery_state(conn, generation) == SPEECH_QUEUED
                and now < started + SPEECH_QUEUE_WAIT_S + SPEECH_TRANSMISSION_IN_PROGRESS_MAX_S
            ):
                deadline = min(
                    started + SPEECH_QUEUE_WAIT_S + SPEECH_TRANSMISSION_IN_PROGRESS_MAX_S,
                    now + max(0.05, float(poll_s) * 4),
                )
                continue
            record_speech_state(conn, generation, SPEECH_UNCERTAIN)
            return SPEECH_UNCERTAIN
        time.sleep(min(max(0.01, float(poll_s)), max(0.0, deadline - time.monotonic())))


async def wait_for_owned_transmission(
    conn: Any,
    generation: int | None,
    timeout_s: float = SPEECH_TRANSMISSION_WAIT_S,
    poll_s: float = SPEECH_TRANSMISSION_POLL_S,
) -> str:
    started = time.monotonic()
    deadline = started + max(0.0, float(timeout_s))
    hard_deadline = started + max(float(timeout_s), SPEECH_TRANSMISSION_IN_PROGRESS_MAX_S)
    while True:
        outcome = speech_transmission_outcome(conn, generation)
        if outcome in {
            SPEECH_TRANSMITTED,
            SPEECH_CANCELLED,
            SPEECH_SUPERSEDED,
            SPEECH_FAILED,
        }:
            record_speech_state(conn, generation, outcome)
            return outcome
        now = time.monotonic()
        remaining = deadline - now
        if remaining <= 0:
            if owned_speech_in_progress(conn, generation) and now < hard_deadline:
                deadline = min(hard_deadline, now + max(0.05, float(poll_s) * 4))
                continue
            if (
                speech_delivery_state(conn, generation) == SPEECH_QUEUED
                and now < started + SPEECH_QUEUE_WAIT_S + SPEECH_TRANSMISSION_IN_PROGRESS_MAX_S
            ):
                deadline = min(
                    started + SPEECH_QUEUE_WAIT_S + SPEECH_TRANSMISSION_IN_PROGRESS_MAX_S,
                    now + max(0.05, float(poll_s) * 4),
                )
                continue
            record_speech_state(conn, generation, SPEECH_UNCERTAIN)
            return SPEECH_UNCERTAIN
        await asyncio.sleep(min(max(0.01, float(poll_s)), remaining))


def intent_reply_pending(conn: Any, generation: int | None = None) -> bool:
    if not getattr(conn, "cc_intent_reply_pending", False):
        return False
    pending = getattr(conn, "cc_intent_reply_generation", None)
    if pending is None:
        return True
    if generation is not None and int(pending) != int(generation):
        return False
    return tts_message_owns(conn, pending) or originating_turn_owns(
        conn, pending, getattr(conn, "session_id", None)
    )


def begin_intent_reply(conn: Any, generation: int | None) -> None:
    """Keep originating turn ownership until function-call speech is registered."""
    if generation is None:
        return
    conn.cc_intent_reply_pending = True
    conn.cc_intent_reply_generation = int(generation)
    conn.cc_user_turn_awaiting_reply = True
    conn.llm_finish_task = False


def finish_intent_reply(conn: Any, generation: int | None) -> None:
    """Release intent ownership after speech is queued, or after cancel/error."""
    pending = getattr(conn, "cc_intent_reply_generation", None)
    if (
        generation is not None
        and pending is not None
        and int(pending) != int(generation)
    ):
        return
    conn.cc_intent_reply_pending = False
    conn.cc_intent_reply_generation = None
    conn.llm_finish_task = True
    complete_user_reply_wait(conn, generation)


def user_conversation_in_progress(conn: Any) -> bool:
    """True while a user turn owns the device, including before playback."""
    if getattr(conn, "client_have_voice", False):
        return True
    if getattr(conn, "client_is_speaking", False):
        return True
    if getattr(conn, "cc_open_speech", False) or getattr(conn, "cc_portal_pending", False):
        return True
    if intent_reply_pending(conn):
        return True
    if not getattr(conn, "cc_user_turn_active", False):
        return False
    generation = getattr(conn, "cc_user_turn_generation", None)
    if generation is None:
        return True
    if owned_transmission_completed(conn, generation):
        conn.cc_user_turn_active = False
        conn.cc_user_turn_awaiting_reply = False
        return False
    if not tts_message_owns(conn, generation):
        return False
    if getattr(conn, "cc_user_turn_awaiting_reply", False):
        return True
    if getattr(conn, "llm_finish_task", True) is False:
        return True
    state = speech_delivery_state(conn, generation)
    return state in {SPEECH_QUEUED, SPEECH_DEQUEUED, SPEECH_TRANSMITTING}


def complete_user_reply_wait(conn: Any, generation: int | None = None) -> None:
    """User trigger/intent work finished. Keep ownership until queued speech ends."""
    if generation is not None:
        current = getattr(conn, "cc_user_turn_generation", None)
        if current is not None and int(current) != int(generation):
            return
    if intent_reply_pending(conn, generation):
        return
    conn.cc_user_turn_awaiting_reply = False
    if generation is not None and owned_transmission_completed(conn, generation):
        conn.cc_user_turn_active = False


def server_speech_blocked(conn: Any) -> bool:
    """Refuse server-initiated speech while a user or Portal turn owns the device."""
    if not session_can_speak(conn):
        return True
    if user_conversation_in_progress(conn):
        return True
    return False


def begin_server_speech_turn(conn: Any) -> int | None:
    """Start an independent server speech generation. Do not inherit a user turn."""
    if server_speech_blocked(conn):
        return None
    generation = begin_new_speech_turn(conn, user_turn=False)
    record_speech_state(conn, generation, SPEECH_QUEUED)
    return generation


def enqueue_tts_audio(
    tts: Any,
    sentence_type: Any,
    audio_datas: Any,
    text: Any,
    speech_generation: int | None = None,
) -> None:
    """Queue audio with immutable originating generation. Missing generation fails closed."""
    tts.tts_audio_queue.put((sentence_type, audio_datas, text, speech_generation))


def unpack_tts_audio(item: Any) -> tuple[Any, Any, Any, int | None]:
    if isinstance(item, tuple) and len(item) >= 4:
        return item[0], item[1], item[2], item[3]
    if isinstance(item, tuple) and len(item) == 3:
        return item[0], item[1], item[2], None
    raise ValueError("invalid tts audio queue item")


def begin_new_speech_turn(conn: Any, user_turn: bool = True) -> int:
    """Start a new user turn. Leftover abort from a previous conversation is obsolete.

    A cancellation that belongs to this new turn will set client_abort again after
    this boundary. Do not call this to recover a cancelled current turn.
    """
    previous = getattr(conn, "cc_speech_generation", None)
    if previous is not None and not owned_transmission_completed(conn, previous):
        record_speech_state(conn, previous, SPEECH_SUPERSEDED)
    conn.client_abort = False
    generation = int(getattr(conn, "cc_speech_generation", 0) or 0) + 1
    conn.cc_speech_generation = generation
    conn.cc_speech_session_id = getattr(conn, "session_id", None)
    conn.cc_cancelled_generation = None
    if user_turn:
        conn.cc_user_turn_active = True
        conn.cc_user_turn_generation = generation
        conn.cc_user_turn_awaiting_reply = True
    else:
        conn.cc_user_turn_active = False
        conn.cc_user_turn_generation = None
        conn.cc_user_turn_awaiting_reply = False
    conn.cc_intent_reply_pending = False
    conn.cc_intent_reply_generation = None
    if getattr(conn, "cc_portal_pending", False) or getattr(conn, "cc_open_speech", False):
        clear_portal_turn(conn)
    # Delayed firmware events stay bound to the prior speech_delivery_id.
    # They must not attach to this newer generation.
    return generation


def cancel_speech_turn(conn: Any) -> None:
    """Mark the current conversation cancelled. Later turns start a new generation."""
    cancelled = int(getattr(conn, "cc_speech_generation", 0) or 0)
    conn.client_abort = True
    conn.cc_cancelled_generation = cancelled
    record_speech_state(conn, cancelled, SPEECH_CANCELLED)
    conn.cc_speech_generation = cancelled + 1
    conn.cc_user_turn_active = False
    conn.cc_user_turn_awaiting_reply = False
    conn.cc_intent_reply_pending = False
    conn.cc_intent_reply_generation = None
    clear_portal_turn(conn)
    # Cancellation does not invent a firmware playback result. Missing ACK
    # remains unknown and is not replay permission.


def speech_turn_cancelled(conn: Any, generation: int | None = None) -> bool:
    """True when this turn must stay silent."""
    if not session_can_speak(conn):
        return True
    if generation is None:
        return False
    current = getattr(conn, "cc_speech_generation", None)
    if current is None:
        return False
    return int(current) != int(generation)


def tts_first_may_clear_abort(conn: Any, message_generation: int | None = None) -> bool:
    """TTS FIRST must not clear cancellation that belongs to the current generation."""
    if getattr(conn, "client_abort", False):
        return False
    current = getattr(conn, "cc_speech_generation", None)
    if message_generation is not None and current is not None:
        if int(message_generation) != int(current):
            return False
    cancelled = getattr(conn, "cc_cancelled_generation", None)
    if cancelled is not None and current is not None and int(cancelled) == int(current):
        return False
    return False


async def wait_for_portal_worker(
    conn: Any,
    worker: threading.Thread,
    timeout_s: float,
    generation: int | None = None,
    poll_s: float = PORTAL_WAIT_POLL_S,
) -> str:
    """Wait for a Portal evaluate worker without blocking the connection loop.

    Returns ``done``, ``timeout``, or ``cancelled``. TTS transmission, abort, and
    disconnect handling can run while this wait yields.
    """
    deadline = time.monotonic() + max(0.0, float(timeout_s))
    while worker.is_alive():
        if speech_turn_cancelled(conn, generation):
            return "cancelled"
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return "timeout"
        await asyncio.sleep(min(max(0.01, float(poll_s)), remaining))
    if speech_turn_cancelled(conn, generation):
        return "cancelled"
    return "done"


def begin_pending_portal_turn(conn: Any, turn_id: str, generation: int | None = None) -> None:
    conn.cc_portal_pending = True
    conn.cc_portal_turn_id = turn_id
    conn.cc_open_speech = True
    if generation is not None:
        conn.cc_portal_speech_generation = generation
        conn.cc_open_speech_generation = generation


def pending_portal_turn_valid(conn: Any, turn_id: str) -> bool:
    if not getattr(conn, "cc_portal_pending", False):
        return False
    if getattr(conn, "cc_portal_turn_id", None) != turn_id:
        return False
    generation = getattr(conn, "cc_portal_speech_generation", None)
    if generation is not None and speech_turn_cancelled(conn, generation):
        return False
    return session_can_speak(conn)


def clear_portal_turn(conn: Any) -> None:
    conn.cc_portal_pending = False
    conn.cc_portal_turn_id = None
    conn.cc_open_speech = False
    conn.cc_portal_speech_generation = None
    conn.cc_open_speech_generation = None


def portal_answer_text(trigger: dict | None, acknowledgement_spoken: bool) -> str:
    """Return the validated spoken Portal text, or empty when speech is suppressed."""
    if not trigger:
        return UNAVAILABLE_SPEECH
    spoken = trigger.get("spokenResponse")
    if spoken is None:
        spoken = "Okay."
    if trigger.get("speak") is False:
        return ""
    if trigger.get("duplicateSpeech") and not str(trigger.get("spokenResponse") or "").strip():
        return ""
    if not spoken:
        spoken = "Okay."
    if spoken == CHECKING_READINGS_SPEECH:
        return "" if acknowledgement_spoken else spoken
    return str(spoken)


def _speak_now(conn: Any, text: str, log_turn: bool = True, generation: int | None = None) -> bool:
    speak = getattr(conn, "_cc_speak_now", None)
    if not text or not callable(speak) or generation is None:
        return False
    try:
        result = speak(text, log_turn=log_turn, generation=generation)
    except TypeError:
        return False
    except Exception:
        return False
    return result is not False


def _begin_open_speech(conn: Any, generation: int | None = None) -> bool:
    begin = getattr(conn, "_cc_begin_open_speech", None)
    if not callable(begin) or generation is None:
        return False
    try:
        return bool(begin(generation=generation))
    except TypeError:
        return False


def _speak_open_segment(
    conn: Any, text: str, log_turn: bool = True, generation: int | None = None
) -> bool:
    speak = getattr(conn, "_cc_speak_open_segment", None)
    if not text or not callable(speak) or generation is None:
        return False
    try:
        result = speak(text, log_turn=log_turn, generation=generation)
    except TypeError:
        return False
    except Exception:
        return False
    return result is not False


def _finish_open_speech(conn: Any, generation: int | None = None) -> bool:
    finish = getattr(conn, "_cc_finish_open_speech", None)
    if not callable(finish) or generation is None:
        return False
    try:
        result = finish(generation=generation)
    except TypeError:
        return False
    except Exception:
        return False
    return result is not False


def _capture_originating_turn(conn: Any, generation: int | None) -> tuple[int | None, str | None]:
    """Keep the submitted originating generation. Do not adopt a newer shared value."""
    session_id = getattr(conn, "session_id", None)
    return generation, session_id


async def start_delayed_portal_acknowledgement(
    conn: Any,
    chat_text: str,
    turn_id: str,
    send_stt_message: SendStt,
    generation: int | None = None,
) -> bool:
    """Start one speech session and speak the acknowledgement without closing it.

    tts start is sent before any acknowledgement audio. The turn stays pending
    until the Portal answer arrives or the session is cancelled.
    """
    originating, session_id = _capture_originating_turn(conn, generation)
    if originating is None or not originating_turn_owns(conn, originating, session_id):
        return False
    await send_stt_message(conn, chat_text)
    if not originating_turn_owns(conn, originating, session_id):
        return False
    if not _begin_open_speech(conn, originating):
        return False
    begin_pending_portal_turn(conn, turn_id, originating)
    conn.cc_portal_speech_generation = originating
    try:
        _speak_open_segment(conn, CHECKING_READINGS_SPEECH, log_turn=False, generation=originating)
    except Exception:
        pass
    return True


async def finish_pending_portal_turn(
    conn: Any,
    turn_id: str,
    trigger: dict | None,
    acknowledgement_spoken: bool,
    generation: int | None = None,
) -> bool:
    """Speak the validated answer in the open session, then close that session.

    Returns True when this function owned the pending turn, including cancelled
    turns that must stay silent.
    """
    originating, session_id = _capture_originating_turn(
        conn, generation if generation is not None else getattr(conn, "cc_portal_speech_generation", None)
    )
    if getattr(conn, "cc_portal_turn_id", None) != turn_id:
        return False
    if not getattr(conn, "cc_portal_pending", False) and not getattr(
        conn, "cc_open_speech", False
    ):
        return False

    open_generation = getattr(conn, "cc_open_speech_generation", None)
    if open_generation is not None and originating is not None and int(open_generation) != int(originating):
        return False

    if originating is None or not pending_portal_turn_valid(conn, turn_id) or not originating_turn_owns(
        conn, originating, session_id
    ):
        # Cancelled, interrupted, disconnected, or superseded: do not speak.
        # An obsolete turn must not close a newer speech session.
        if getattr(conn, "cc_portal_turn_id", None) == turn_id:
            if open_generation is None or originating is None or int(open_generation) == int(originating):
                clear_portal_turn(conn)
        return True

    spoken = portal_answer_text(trigger, acknowledgement_spoken)
    queued = True
    try:
        if spoken:
            queued = _speak_open_segment(conn, spoken, log_turn=True, generation=originating)
    except Exception:
        queued = False
    finished = False
    try:
        finished = _finish_open_speech(conn, originating)
    except Exception:
        finished = False
    if getattr(conn, "cc_portal_turn_id", None) == turn_id:
        clear_portal_turn(conn)
    if spoken and queued and finished and trigger and isinstance(trigger, dict):
        outcome = await wait_for_owned_transmission(conn, originating)
        if outcome == SPEECH_TRANSMITTED:
            _mark_portal_speech_if_owned(conn, trigger, originating, session_id)
    return True


async def speak_completed_trigger(
    conn: Any,
    chat_text: str,
    trigger: dict,
    send_stt_message: SendStt,
    acknowledgement_spoken: bool = False,
    generation: int | None = None,
) -> None:
    """Speak a completed non-pending trigger with the existing one-shot session."""
    originating, session_id = _capture_originating_turn(conn, generation)
    if originating is None or not originating_turn_owns(conn, originating, session_id):
        return
    await send_stt_message(conn, chat_text)
    if not originating_turn_owns(conn, originating, session_id):
        return
    spoken = portal_answer_text(trigger, acknowledgement_spoken)
    if spoken == "":
        raw = trigger.get("spokenResponse")
        if trigger.get("speak") is False:
            return
        if trigger.get("duplicateSpeech") and not str(trigger.get("spokenResponse") or "").strip():
            return
        if raw == CHECKING_READINGS_SPEECH and acknowledgement_spoken:
            return
    queued = False
    try:
        queued = _speak_now(conn, spoken or "Okay.", generation=originating)
    except Exception:
        queued = False
    if spoken and queued:
        outcome = await wait_for_owned_transmission(conn, originating)
        if outcome == SPEECH_TRANSMITTED:
            _mark_portal_speech_if_owned(conn, trigger, originating, session_id)


def _mark_portal_speech_if_owned(
    conn: Any,
    trigger: dict,
    generation: int | None,
    session_id: str | None,
) -> None:
    if not originating_turn_owns(conn, generation, session_id):
        return
    portal = trigger.get("portalInformation") if isinstance(trigger, dict) else None
    request_id = None
    if isinstance(portal, dict):
        context = portal.get("context") if isinstance(portal.get("context"), dict) else {}
        request_id = context.get("requestId") or portal.get("requestId")
    if not request_id:
        return
    marker = getattr(conn, "_cc_mark_portal_speech", None)
    if callable(marker):
        try:
            marker(str(request_id), session_id)
        except Exception:
            pass
