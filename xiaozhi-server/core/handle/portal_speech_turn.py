"""Keep a Conversational Portal acknowledgement and answer in one speech turn.

The device protocol supports one continuous TTS session: tts start, one or more
sentence segments, then tts stop. Firmware does not send a playback
acknowledgement. Successful transmission is not confirmed speaker playback.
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


def begin_new_speech_turn(conn: Any) -> int:
    """Start a new user turn. Leftover abort from a previous conversation is obsolete.

    A cancellation that belongs to this new turn will set client_abort again after
    this boundary. Do not call this to recover a cancelled current turn.
    """
    conn.client_abort = False
    generation = int(getattr(conn, "cc_speech_generation", 0) or 0) + 1
    conn.cc_speech_generation = generation
    if getattr(conn, "cc_portal_pending", False) or getattr(conn, "cc_open_speech", False):
        clear_portal_turn(conn)
    return generation


def cancel_speech_turn(conn: Any) -> None:
    """Mark the current conversation cancelled. Later turns start a new generation."""
    conn.client_abort = True
    conn.cc_speech_generation = int(getattr(conn, "cc_speech_generation", 0) or 0) + 1
    clear_portal_turn(conn)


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


def begin_pending_portal_turn(conn: Any, turn_id: str) -> None:
    conn.cc_portal_pending = True
    conn.cc_portal_turn_id = turn_id
    conn.cc_open_speech = True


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


def portal_answer_text(trigger: dict | None, acknowledgement_spoken: bool) -> str:
    """Return the validated spoken Portal text, or empty when speech is suppressed."""
    if not trigger:
        return UNAVAILABLE_SPEECH
    spoken = trigger.get("spokenResponse")
    if spoken is None:
        spoken = "Okay."
    if trigger.get("duplicateSpeech") or trigger.get("speak") is False:
        return ""
    if not spoken:
        spoken = "Okay."
    if spoken == CHECKING_READINGS_SPEECH:
        return "" if acknowledgement_spoken else spoken
    return str(spoken)


def _speak_now(conn: Any, text: str, log_turn: bool = True) -> None:
    speak = getattr(conn, "_cc_speak_now", None)
    if text and callable(speak):
        speak(text, log_turn=log_turn)


def _begin_open_speech(conn: Any) -> bool:
    begin = getattr(conn, "_cc_begin_open_speech", None)
    if callable(begin):
        return bool(begin())
    return False


def _speak_open_segment(conn: Any, text: str, log_turn: bool = True) -> None:
    speak = getattr(conn, "_cc_speak_open_segment", None)
    if text and callable(speak):
        speak(text, log_turn=log_turn)


def _finish_open_speech(conn: Any) -> None:
    finish = getattr(conn, "_cc_finish_open_speech", None)
    if callable(finish):
        finish()


async def start_delayed_portal_acknowledgement(
    conn: Any,
    chat_text: str,
    turn_id: str,
    send_stt_message: SendStt,
) -> bool:
    """Start one speech session and speak the acknowledgement without closing it.

    tts start is sent before any acknowledgement audio. The turn stays pending
    until the Portal answer arrives or the session is cancelled.
    """
    if not session_can_speak(conn):
        return False
    await send_stt_message(conn, chat_text)
    if not session_can_speak(conn):
        return False
    if not _begin_open_speech(conn):
        return False
    begin_pending_portal_turn(conn, turn_id)
    conn.cc_portal_speech_generation = getattr(conn, "cc_speech_generation", None)
    try:
        _speak_open_segment(conn, CHECKING_READINGS_SPEECH, log_turn=False)
    except Exception:
        pass
    return True


async def finish_pending_portal_turn(
    conn: Any,
    turn_id: str,
    trigger: dict | None,
    acknowledgement_spoken: bool,
) -> bool:
    """Speak the validated answer in the open session, then close that session.

    Returns True when this function owned the pending turn, including cancelled
    turns that must stay silent.
    """
    if getattr(conn, "cc_portal_turn_id", None) != turn_id:
        return False
    if not getattr(conn, "cc_portal_pending", False) and not getattr(
        conn, "cc_open_speech", False
    ):
        return False

    if not pending_portal_turn_valid(conn, turn_id):
        # Cancelled, interrupted, or disconnected: do not speak a stale answer.
        clear_portal_turn(conn)
        return True

    spoken = portal_answer_text(trigger, acknowledgement_spoken)
    try:
        if spoken:
            _speak_open_segment(conn, spoken, log_turn=True)
    except Exception:
        pass
    try:
        _finish_open_speech(conn)
    except Exception:
        pass
    clear_portal_turn(conn)
    return True


async def speak_completed_trigger(
    conn: Any,
    chat_text: str,
    trigger: dict,
    send_stt_message: SendStt,
    acknowledgement_spoken: bool = False,
) -> None:
    """Speak a completed non-pending trigger with the existing one-shot session."""
    if not session_can_speak(conn):
        return
    await send_stt_message(conn, chat_text)
    if not session_can_speak(conn):
        return
    spoken = portal_answer_text(trigger, acknowledgement_spoken)
    if spoken == "":
        raw = trigger.get("spokenResponse")
        if trigger.get("duplicateSpeech") or trigger.get("speak") is False:
            return
        if raw == CHECKING_READINGS_SPEECH and acknowledgement_spoken:
            return
    try:
        _speak_now(conn, spoken or "Okay.")
    except Exception:
        pass
