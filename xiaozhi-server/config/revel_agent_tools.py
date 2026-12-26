"""Offer Revel tools only to the agent bound to the authorized Nexus MAC.

Global Intent stays ``nointent``. A connection switches to ``function_call``
only when its bound agent is the agent currently bound to that MAC.
"""
from __future__ import annotations

from typing import Any, Callable, Optional

AUTHORIZED_NEXUS_MAC = "80:45:6B:4D:5D:74"

REVEL_ZONE_TOOLS = (
    "revel_show_default_content",
    "revel_show_ashely_video",
    "revel_show_ashely_images",
)

REVEL_AGENT_TOOLS = (
    "revel_get_status",
    "revel_show_message",
    "revel_show_image",
    "revel_play_video",
    "revel_restore_default",
    *REVEL_ZONE_TOOLS,
    "revel_get_screenshot",
)

REVEL_PROMPT = (
    "\n\n# REVEL DISPLAY\n"
    "You can change the associated Revel screen. "
    "If asked to show the video zone, call revel_show_ashely_video. "
    "If asked to show the images zone, call revel_show_ashely_images. "
    "If asked to show the default content, call revel_show_default_content. "
    "Reply in English."
)


def normalize_mac(mac: str | None) -> str:
    return (mac or "").strip().lower()


def agent_id_for_mac(
    mac: str,
    lookup: Optional[Callable[[str], Optional[dict]]] = None,
) -> Optional[str]:
    if lookup is None:
        from config.careconnect_db import lookup_agent_persona

        lookup = lookup_agent_persona
    persona = lookup(mac) or {}
    agent_id = persona.get("agent_id")
    return str(agent_id) if agent_id else None


def should_offer_revel_tools(
    agent_id: str | None,
    *,
    authorized_mac: str = AUTHORIZED_NEXUS_MAC,
    lookup: Optional[Callable[[str], Optional[dict]]] = None,
) -> bool:
    if not agent_id:
        return False
    target = agent_id_for_mac(authorized_mac, lookup=lookup)
    return bool(target) and str(agent_id) == target


def apply_revel_tools_for_agent(
    config: dict[str, Any],
    agent_id: str | None,
    *,
    authorized_mac: str = AUTHORIZED_NEXUS_MAC,
    lookup: Optional[Callable[[str], Optional[dict]]] = None,
) -> bool:
    """Switch this connection to function_call with Revel tools only.

    Returns True when the connection should offer the tools.
    """
    if not should_offer_revel_tools(
        agent_id, authorized_mac=authorized_mac, lookup=lookup
    ):
        return False
    selected = config.setdefault("selected_module", {})
    selected["Intent"] = "function_call"
    intent = config.setdefault("Intent", {})
    function_call = dict(intent.get("function_call") or {})
    function_call["type"] = "function_call"
    function_call["functions"] = list(REVEL_AGENT_TOOLS)
    intent["function_call"] = function_call
    prompt = config.get("prompt") or ""
    if "revel_show_ashely_video" not in prompt:
        config["prompt"] = prompt.rstrip() + REVEL_PROMPT
    return True
