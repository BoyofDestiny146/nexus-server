"""Default Revel argument objects generated from a command name."""
from __future__ import annotations

STATUS_COMMANDS = {"revel_get_status", "revel_get_screenshot", "status", "screenshot"}
MESSAGE_COMMANDS = {"revel_show_message", "nexus_show_message"}
MEDIA_COMMANDS = {
    "revel_show_image",
    "nexus_show_image",
    "revel_play_video",
    "nexus_play_video",
}


def default_trigger_arguments(command_name: str) -> dict:
    name = (command_name or "").strip()
    if not name or name in STATUS_COMMANDS:
        return {}
    if name in MESSAGE_COMMANDS:
        return {"v": 1, "text": ""}
    if name in MEDIA_COMMANDS:
        return {"v": 1, "mediaId": ""}
    return {"v": 1}
