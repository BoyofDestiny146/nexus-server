"""Revel tools are offered only to the agent bound to the authorized MAC."""
from __future__ import annotations

from config.revel_agent_tools import (
    AUTHORIZED_NEXUS_MAC,
    REVEL_ZONE_TOOLS,
    apply_revel_tools_for_agent,
    should_offer_revel_tools,
)

BETTY = "795e977e58784702a3b7e309889fbc61"
OTHER = "62d1a3a6575f4bb8a0f3814f3e29a1ea"


def _lookup(mac: str):
    if mac.strip().lower() == AUTHORIZED_NEXUS_MAC.lower():
        return {"agent_id": BETTY, "bot_name": "Betty"}
    return {"agent_id": OTHER, "bot_name": "Sam"}


def _base_config():
    return {
        "prompt": "You are Betty.",
        "selected_module": {"Intent": "nointent"},
        "Intent": {
            "nointent": {"type": "nointent"},
            "function_call": {
                "type": "function_call",
                "functions": ["get_weather", "play_music", *REVEL_ZONE_TOOLS],
            },
        },
    }


def test_authorized_agent_gets_zone_tools():
    assert should_offer_revel_tools(BETTY, lookup=_lookup) is True
    cfg = _base_config()
    assert apply_revel_tools_for_agent(cfg, BETTY, lookup=_lookup) is True
    assert cfg["selected_module"]["Intent"] == "function_call"
    functions = cfg["Intent"]["function_call"]["functions"]
    for name in REVEL_ZONE_TOOLS:
        assert name in functions
    assert "get_weather" not in functions
    assert "play_music" not in functions
    assert "revel_show_ashely_video" in cfg["prompt"]


def test_other_agent_keeps_nointent():
    assert should_offer_revel_tools(OTHER, lookup=_lookup) is False
    cfg = _base_config()
    assert apply_revel_tools_for_agent(cfg, OTHER, lookup=_lookup) is False
    assert cfg["selected_module"]["Intent"] == "nointent"
    assert cfg["prompt"] == "You are Betty."


def test_unbound_connection_keeps_nointent():
    cfg = _base_config()
    assert apply_revel_tools_for_agent(cfg, None, lookup=_lookup) is False
    assert cfg["selected_module"]["Intent"] == "nointent"
