"""Ashley Revel display tools. Credentials never enter the LLM prompt."""
from __future__ import annotations

import os

import httpx
from config.logger import setup_logging
from plugins_func.register import Action, ActionResponse, ToolType, register_function

TAG = __name__
logger = setup_logging()

_TOOLS = (
    (
        "revel_get_status",
        "Read the authorized Revel display status for this Nexus device.",
        {},
        [],
    ),
    (
        "revel_show_message",
        "Show a short approved message on the associated Revel display. Do not include patient or medical information.",
        {
            "text": {
                "type": "string",
                "description": "Short message text. No URLs, no patient or medical details.",
            }
        },
        ["text"],
    ),
    (
        "revel_show_image",
        "Show an approved Revel media image on the associated display. Use only an approved media identifier.",
        {
            "mediaId": {
                "type": "string",
                "description": "Approved Revel media identifier. Not a URL.",
            }
        },
        ["mediaId"],
    ),
    (
        "revel_play_video",
        "Play an approved Revel media video on the associated display. Use only an approved media identifier.",
        {
            "mediaId": {
                "type": "string",
                "description": "Approved Revel media identifier. Not a URL.",
            }
        },
        ["mediaId"],
    ),
    (
        "revel_restore_default",
        "Restore the associated Revel display to its default home content.",
        {},
        [],
    ),
    (
        "revel_show_default_content",
        "Show the default content zone on the associated Revel display.",
        {},
        [],
    ),
    (
        "revel_show_ashely_video",
        "Show the Ashley video zone on the associated Revel display.",
        {},
        [],
    ),
    (
        "revel_show_ashely_images",
        "Show the Ashley images zone on the associated Revel display.",
        {},
        [],
    ),
    (
        "revel_get_screenshot",
        "Capture a screenshot of the associated Revel display to check whether a command ran.",
        {},
        [],
    ),
)


def _desc(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
            },
        },
    }


def _internal_url() -> str:
    return (
        os.environ.get("CC_REVEL_ASHLEY_URL")
        or "http://api:8080/api/internal/revel/ashley"
    )


def _token() -> str:
    path = os.environ.get("CC_INTERNAL_TOKEN_FILE") or "/run/secrets/api-internal-token"
    try:
        return open(path, encoding="utf-8").read().strip()
    except OSError:
        return (os.environ.get("CC_INTERNAL_TOKEN") or "").strip()


def _call(tool: str, conn, text: str | None = None, media_id: str | None = None) -> ActionResponse:
    token = _token()
    if not token:
        return ActionResponse(Action.REQLLM, "Revel display control is not configured.", None)
    mac = getattr(conn, "device_id", None) or ""
    payload = {"tool": tool, "nexusMac": mac}
    if text:
        payload["text"] = text
    if media_id:
        payload["mediaId"] = media_id
    try:
        resp = httpx.post(
            _internal_url(),
            json=payload,
            headers={"X-Internal-Token": token},
            timeout=12.0,
        )
    except Exception as exc:
        logger.bind(tag=TAG).warning("revel ashley transport failed tool=%s", tool)
        return ActionResponse(Action.REQLLM, f"Revel display request failed: {type(exc).__name__}", None)
    try:
        body = resp.json()
    except Exception:
        body = {}
    data = body.get("data") if isinstance(body, dict) and isinstance(body.get("data"), dict) else body
    if not isinstance(data, dict):
        data = {"reason": "invalid_response"}
    summary = (
        f"tool={tool} reason={data.get('reason')} "
        f"apiAccepted={data.get('apiAccepted')} "
        f"playerExecuted={data.get('playerExecuted')} "
        f"evidence={data.get('executionEvidence')}"
    )
    logger.bind(tag=TAG).info("revel ashley %s", summary)
    return ActionResponse(Action.REQLLM, summary, None)


def _register(name: str, description: str, properties: dict, required: list[str]):
    desc = _desc(name, description, properties, required)

    @register_function(name, desc, ToolType.SYSTEM_CTL)
    def _fn(conn, text: str | None = None, mediaId: str | None = None):
        return _call(name, conn, text=text, media_id=mediaId)

    _fn.__name__ = name
    return _fn


for _name, _description, _properties, _required in _TOOLS:
    _register(_name, _description, _properties, _required)
