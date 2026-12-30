"""Keep a Conversational Portal acknowledgement and answer in one speech turn.

The device protocol supports one continuous TTS session: tts start, one or more
sentence segments, then tts stop. Firmware does not send a playback
acknowledgement. Successful transmission is not confirmed speaker playback.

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
    """Drop queued speech that belongs to a superseded originating turn."""
    if message_generation is None:
        return True
    current = getattr(conn, "cc_speech_generation", None)
    if current is None:
        return True
    if int(current) != int(message_generation):
        return False
    originating_session = getattr(conn, "cc_speech_session_id", None)
    if originating_session and getattr(conn, "session_id", None) != originating_session:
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
    conn.cc_speech_session_id = getattr(conn, "session_id", None)
    conn.cc_cancelled_generation = None
    if getattr(conn, "cc_portal_pending", False) or getattr(conn, "cc_open_speech", False):
        clear_portal_turn(conn)
    return generation


def cancel_speech_turn(conn: Any) -> None:
    """Mark the current conversation cancelled. Later turns start a new generation."""
    cancelled = int(getattr(conn, "cc_speech_generation", 0) or 0)
    conn.client_abort = True
    conn.cc_cancelled_generation = cancelled
    conn.cc_speech_generation = cancelled + 1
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


def _speak_now(conn: Any, text: str, log_turn: bool = True, generation: int | None = None) -> None:
    speak = getattr(conn, "_cc_speak_now", None)
    if text and callable(speak):
        try:
            speak(text, log_turn=log_turn, generation=generation)
        except TypeError:
            speak(text, log_turn=log_turn)


def _begin_open_speech(conn: Any, generation: int | None = None) -> bool:
    begin = getattr(conn, "_cc_begin_open_speech", None)
    if callable(begin):
        try:
            return bool(begin(generation=generation))
        except TypeError:
            return bool(begin())
    return False


def _speak_open_segment(
    conn: Any, text: str, log_turn: bool = True, generation: int | None = None
) -> None:
    speak = getattr(conn, "_cc_speak_open_segment", None)
    if text and callable(speak):
        try:
            speak(text, log_turn=log_turn, generation=generation)
        except TypeError:
            speak(text, log_turn=log_turn)


def _finish_open_speech(conn: Any, generation: int | None = None) -> None:
    finish = getattr(conn, "_cc_finish_open_speech", None)
    if callable(finish):
        try:
            finish(generation=generation)
        except TypeError:
            finish()


def _capture_originating_turn(conn: Any, generation: int | None) -> tuple[int | None, str | None]:
    originating = generation
    if originating is None:
        current = getattr(conn, "cc_speech_generation", None)
        originating = int(current) if current is not None else None
    session_id = getattr(conn, "session_id", None)
    return originating, session_id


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
    if not originating_turn_owns(conn, originating, session_id):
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

    if not pending_portal_turn_valid(conn, turn_id) or not originating_turn_owns(
        conn, originating, session_id
    ):
        # Cancelled, interrupted, disconnected, or superseded: do not speak.
        # An obsolete turn must not close a newer speech session.
        if getattr(conn, "cc_portal_turn_id", None) == turn_id:
            if open_generation is None or originating is None or int(open_generation) == int(originating):
                clear_portal_turn(conn)
        return True

    spoken = portal_answer_text(trigger, acknowledgement_spoken)
    try:
        if spoken:
            _speak_open_segment(conn, spoken, log_turn=True, generation=originating)
    except Exception:
        pass
    try:
        _finish_open_speech(conn, originating)
    except Exception:
        pass
    if getattr(conn, "cc_portal_turn_id", None) == turn_id:
        clear_portal_turn(conn)
    if spoken and trigger and isinstance(trigger, dict):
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
    if not originating_turn_owns(conn, originating, session_id):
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
    try:
        _speak_now(conn, spoken or "Okay.", generation=originating)
    except Exception:
        pass
    if spoken:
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
