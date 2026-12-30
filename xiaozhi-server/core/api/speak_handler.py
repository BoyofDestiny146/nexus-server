"""Internal XiaoZhi HTTP: speak a server-initiated sentence on a live Watcher.

POST /internal/device/speak
Body: {"mac"|"deviceId", "text"}
Auth: X-Internal-Token (same secret as CareConnect internal API)

Looks up ``WebSocketServer.active_connections`` and calls
``ConnectionHandler._cc_speak_now(text, log_turn=False)`` — existing TTS
/ audio path, no LLM, no firmware, no MCP. Offline Watchers return
spoken=0. Chat persistence is owned by CareConnect API (system timeline
row after a successful speak), not by this handler.
"""
from __future__ import annotations

import logging
from typing import Any, Iterable

from aiohttp import web

from core.device_session import handler_matches

log = logging.getLogger("internal_speak")

_MAX_TEXT = 4000


def _expected_internal_token() -> str | None:
    try:
        from config.careconnect_db import _token

        return _token()
    except Exception:
        return None


def _matching_handlers(
    ws_server: Any,
    *,
    mac: str | None,
    device_id: str | None,
    session_id: str | None,
    agent_id: str | None,
) -> list[Any]:
    if ws_server is None:
        return []
    conns: Iterable[Any] = getattr(ws_server, "active_connections", None) or ()
    matched: list[Any] = []
    for handler in list(conns):
        if not handler_matches(handler, mac, device_id):
            continue
        if session_id and str(getattr(handler, "session_id", "") or "") != str(session_id):
            continue
        if agent_id:
            handler_agent = str(getattr(handler, "cc_agent_id", "") or "")
            if handler_agent and handler_agent != str(agent_id):
                continue
        matched.append(handler)
    return matched


def _queue_server_speech(handler: Any, text: str) -> int | None:
    speak = getattr(handler, "_cc_speak_now", None)
    if not callable(speak):
        return None
    begin = getattr(handler, "_cc_begin_server_speech", None)
    generation = begin() if callable(begin) else None
    if generation is None:
        return None
    queued = speak(text, log_turn=False, generation=generation)
    if queued is False:
        queued_generation = getattr(handler, "cc_last_queued_speech_generation", None)
        fully_queued = (
            queued_generation is not None and int(queued_generation) == int(generation)
        )
        from core.handle.portal_speech_turn import speech_transmission_started

        if not fully_queued and not speech_transmission_started(handler, generation):
            return None
    handler._cc_last_speak_generation = int(generation)
    return int(generation)


def speak_on_matching_handlers(
    ws_server: Any,
    *,
    mac: str | None,
    device_id: str | None,
    text: str,
    session_id: str | None = None,
    agent_id: str | None = None,
) -> int:
    """Call ``_cc_speak_now`` on matching live connections. Never raises.

    When ``session_id`` or ``agent_id`` is supplied, speech stays on that
    originating conversation. Unrelated Agents are never spoken to.
    Queued speech is not counted. ``spoken`` requires owned transmission.
    """
    if ws_server is None or not text:
        return 0
    spoken = 0
    for handler in _matching_handlers(
        ws_server,
        mac=mac,
        device_id=device_id,
        session_id=session_id,
        agent_id=agent_id,
    ):
        try:
            generation = _queue_server_speech(handler, text)
            if generation is None:
                continue
            from core.handle.portal_speech_turn import (
                SPEECH_TRANSMITTED,
                wait_for_owned_transmission_sync,
            )

            outcome = wait_for_owned_transmission_sync(handler, generation)
            if outcome == SPEECH_TRANSMITTED:
                spoken += 1
            handler._cc_last_speak_outcome = outcome
            handler._cc_last_speak_generation = int(generation)
        except Exception as exc:
            log.warning(
                "internal speak failed device=%s err=%s",
                getattr(handler, "device_id", None),
                type(exc).__name__,
            )
    return spoken


async def speak_on_matching_handlers_async(
    ws_server: Any,
    *,
    mac: str | None,
    device_id: str | None,
    text: str,
    session_id: str | None = None,
    agent_id: str | None = None,
) -> int:
    """Queue server speech, then await owned transmission without blocking the loop."""
    if ws_server is None or not text:
        return 0
    spoken = 0
    for handler in _matching_handlers(
        ws_server,
        mac=mac,
        device_id=device_id,
        session_id=session_id,
        agent_id=agent_id,
    ):
        try:
            generation = _queue_server_speech(handler, text)
            if generation is None:
                continue
            from core.handle.portal_speech_turn import (
                SPEECH_TRANSMITTED,
                wait_for_owned_transmission,
            )

            outcome = await wait_for_owned_transmission(handler, generation)
            if outcome == SPEECH_TRANSMITTED:
                spoken += 1
            handler._cc_last_speak_outcome = outcome
            handler._cc_last_speak_generation = int(generation)
        except Exception as exc:
            log.warning(
                "internal speak failed device=%s err=%s",
                getattr(handler, "device_id", None),
                type(exc).__name__,
            )
    return spoken


async def handle_device_speak(request: web.Request) -> web.Response:
    expected = _expected_internal_token()
    provided = request.headers.get("X-Internal-Token")
    if not expected or provided != expected:
        return web.json_response({"ok": False, "error": "unauthorized"}, status=401)

    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}

    mac = body.get("mac") or body.get("macAddress") or body.get("eui")
    device_id = body.get("deviceId") or body.get("device_id")
    text = body.get("text")
    if text is None:
        text = ""
    if not isinstance(text, str):
        text = str(text)
    text = text.strip()
    if len(text) > _MAX_TEXT:
        text = text[:_MAX_TEXT]

    if not mac and not device_id:
        return web.json_response(
            {"ok": False, "error": "mac or deviceId required"},
            status=400,
        )
    if not text:
        return web.json_response(
            {"ok": False, "error": "text required"},
            status=400,
        )

    ws_server = request.app.get("websocket_server")
    matched = _matching_handlers(
        ws_server, mac=mac, device_id=device_id, session_id=None, agent_id=None
    )
    for handler in matched:
        handler._cc_last_speak_outcome = None
        handler._cc_last_speak_generation = None
    spoken = await speak_on_matching_handlers_async(
        ws_server, mac=mac, device_id=device_id, text=text
    )
    transmitting = False
    accepted = spoken > 0
    retry = spoken == 0
    uncertain = False
    succeeded = spoken > 0
    retryable_failure = False
    from core.handle.portal_speech_turn import speech_transmission_started

    for handler in matched:
        outcome = getattr(handler, "_cc_last_speak_outcome", None)
        generation = getattr(handler, "_cc_last_speak_generation", None)
        started = speech_transmission_started(handler, generation)
        if outcome == "transmitted" or started or outcome == "transmitting":
            succeeded = True
            accepted = True
            retry = False
            if outcome == "transmitting" or (started and outcome != "transmitted"):
                transmitting = True
            continue
        if outcome == "uncertain":
            uncertain = True
            continue
        if outcome == "superseded":
            continue
        if outcome in {"queued", "dequeued", "cancelled", "failed"}:
            retryable_failure = True
    if succeeded:
        accepted = True
        retry = False
    elif uncertain:
        # Playback is uncertain. Do not retry while the original utterance may
        # still transmit. This is not physical playback acknowledgement.
        accepted = True
        retry = False
    elif retryable_failure:
        accepted = False
        retry = True
    elif any(
        getattr(handler, "_cc_last_speak_outcome", None) == "superseded"
        for handler in matched
    ):
        accepted = False
        retry = False
    return web.json_response(
        {
            "ok": True,
            "spoken": int(spoken),
            "matched": int(spoken),
            "accepted": accepted,
            "transmitting": transmitting,
            "uncertain": uncertain,
            "retry": retry,
        }
    )
