"""Typed Device Interaction zone names placed into the display payload."""
from __future__ import annotations

import re
from typing import Any

ZONE_COMMAND = "nexus_show_zone"
_ZONE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.-]{0,63}$")


def normalize_zone_name(raw: Any) -> str:
    zone = str(raw or "").strip()
    if not zone:
        raise ValueError("zone name is required")
    if not _ZONE_RE.match(zone):
        raise ValueError("zone name contains unsupported characters")
    return zone


def zone_from_arguments(arguments: Any) -> str | None:
    if not isinstance(arguments, dict):
        return None
    zone = str(arguments.get("zone") or arguments.get("zoneName") or "").strip()
    return zone or None


def zone_arguments(zone_name: str) -> dict[str, Any]:
    return {"v": 1, "zone": normalize_zone_name(zone_name)}


def apply_zone_name(payload: dict[str, Any]) -> dict[str, Any]:
    """Put the typed zone name into the command JSON. Do not map it to a hardcoded zone."""
    if "zoneName" not in payload or payload.get("zoneName") in (None, ""):
        return payload
    zone = normalize_zone_name(payload.get("zoneName"))
    arguments = zone_arguments(zone)
    updated = dict(payload)
    updated["zoneName"] = zone
    updated["commandName"] = ZONE_COMMAND
    updated["integration"] = "revel"
    updated["arguments"] = arguments
    actions = payload.get("actions")
    if isinstance(actions, list) and actions:
        rewritten = []
        for action in actions:
            if isinstance(action, dict) and str(action.get("type") or "") == "device_command":
                next_action = dict(action)
                next_action["commandName"] = ZONE_COMMAND
                next_action["arguments"] = dict(arguments)
                rewritten.append(next_action)
            else:
                rewritten.append(action)
        updated["actions"] = rewritten
    return updated
