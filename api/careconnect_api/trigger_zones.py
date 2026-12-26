"""Live W-13 zone names mapped to existing Nexus display commands."""
from __future__ import annotations

from typing import Any

ZONE_COMMANDS = {
    "Ashely_Video": "nexus_show_ashely_video",
    "Ashely_Images": "nexus_show_ashely_images",
    "Default_Content": "nexus_show_default_content",
}

COMMAND_ZONES = {
    "nexus_show_ashely_video": "Ashely_Video",
    "revel_show_ashely_video": "Ashely_Video",
    "nexus_show_ashely_images": "Ashely_Images",
    "revel_show_ashely_images": "Ashely_Images",
    "nexus_show_default_content": "Default_Content",
    "revel_show_default_content": "Default_Content",
}

ZONE_ARGUMENTS = {"v": 1}


def zone_names() -> list[str]:
    return list(ZONE_COMMANDS)


def command_for_zone(zone_name: str) -> str:
    zone = str(zone_name or "").strip()
    command = ZONE_COMMANDS.get(zone)
    if not command:
        raise ValueError("zone name must be Ashely_Video, Ashely_Images, or Default_Content")
    return command


def zone_for_command(command_name: str | None) -> str | None:
    return COMMAND_ZONES.get(str(command_name or "").strip())


def apply_zone_name(payload: dict[str, Any]) -> dict[str, Any]:
    """If a zone name is present, build the command and versioned JSON."""
    zone = str(payload.get("zoneName") or "").strip()
    if not zone:
        return payload
    command = command_for_zone(zone)
    updated = dict(payload)
    updated["zoneName"] = zone
    updated["commandName"] = command
    updated["integration"] = "revel"
    if "arguments" not in payload or payload.get("arguments") in (None, ""):
        updated["arguments"] = dict(ZONE_ARGUMENTS)
    actions = payload.get("actions")
    if isinstance(actions, list) and actions:
        rewritten = []
        for action in actions:
            if isinstance(action, dict) and str(action.get("type") or "") == "device_command":
                next_action = dict(action)
                next_action["commandName"] = command
                if "arguments" not in action or action.get("arguments") in (None, ""):
                    next_action["arguments"] = dict(ZONE_ARGUMENTS)
                rewritten.append(next_action)
            else:
                rewritten.append(action)
        updated["actions"] = rewritten
    return updated
