"""Ashley Revel tool registration and secret isolation."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = (ROOT / "plugins_func/functions/revel_ashley.py").read_text(encoding="utf-8")
CONFIG = (ROOT / "config.yaml").read_text(encoding="utf-8")


def test_ashley_tools_are_registered_and_allowlisted():
    for name in (
        "revel_get_status",
        "revel_show_message",
        "revel_show_image",
        "revel_play_video",
        "revel_restore_default",
        "revel_show_default_content",
        "revel_show_ashely_video",
        "revel_show_ashely_images",
        "revel_get_screenshot",
    ):
        assert name in PLUGIN
        assert f"- {name}" in CONFIG


def test_plugin_never_embeds_revel_credentials_or_direct_api_calls():
    assert "X-RevelDigital-ApiKey" not in PLUGIN
    assert "api.reveldigital.com" not in PLUGIN
    assert "registration_key" not in PLUGIN
    assert "X-Internal-Token" in PLUGIN
    assert "/api/internal/revel/ashley" in PLUGIN
