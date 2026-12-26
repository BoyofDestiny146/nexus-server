"""Offline Nexus/Revel association, allowlist, and dry-run tests."""
from __future__ import annotations

import json

import pytest

from careconnect_api.revel_nexus import (
    build_custom_command,
    configuration_status,
    dispatch_command,
    resolve_player_for_mac,
    save_device_map,
)
from careconnect_api.revel_rest import RevelRestError


@pytest.fixture
def revel_env(tmp_path, monkeypatch):
    map_path = tmp_path / "map.json"
    media_path = tmp_path / "media.json"
    media_path.write_text(
        json.dumps({"images": ["img-approved"], "videos": ["vid-approved"]}),
        encoding="utf-8",
    )
    monkeypatch.setenv("REVEL_NEXUS_DEVICE_MAP_FILE", str(map_path))
    monkeypatch.setenv("REVEL_APPROVED_MEDIA_FILE", str(media_path))
    monkeypatch.delenv("REVEL_AUTHORIZED_PLAYER_ID", raising=False)
    monkeypatch.delenv("REVEL_EXECUTE_ENABLED", raising=False)
    monkeypatch.delenv("REVEL_APPROVED_MEDIA_IDS", raising=False)
    return {"map": map_path, "media": media_path}


def test_custom_command_payloads(revel_env):
    msg = build_custom_command("revel_show_message", {"text": "Welcome"})
    assert msg["name"] == "nexus_show_message"
    assert json.loads(msg["arg"]) == {"v": 1, "text": "Welcome"}

    image = build_custom_command("nexus_show_image", {"mediaId": "img-approved"})
    assert image["name"] == "nexus_show_image"
    assert json.loads(image["arg"]) == {"v": 1, "mediaId": "img-approved"}

    video = build_custom_command("revel_play_video", {"mediaId": "vid-approved"})
    assert video["name"] == "nexus_play_video"
    assert json.loads(video["arg"]) == {"v": 1, "mediaId": "vid-approved"}

    home = build_custom_command("nexus_home", {})
    assert home["name"] == "nexus_home"
    assert json.loads(home["arg"]) == {"v": 1}

    default_zone = build_custom_command("revel_show_default_content", {})
    assert default_zone["name"] == "nexus_show_default_content"
    assert json.loads(default_zone["arg"]) == {"v": 1}

    video_zone = build_custom_command("revel_show_ashely_video", {})
    assert video_zone["name"] == "nexus_show_ashely_video"
    assert json.loads(video_zone["arg"]) == {"v": 1}

    image_zone = build_custom_command("nexus_show_ashely_images", {})
    assert image_zone["name"] == "nexus_show_ashely_images"
    assert json.loads(image_zone["arg"]) == {"v": 1}


def test_rejects_urls_unapproved_media_and_phi(revel_env):
    with pytest.raises(RevelRestError):
        build_custom_command("revel_show_image", {"mediaId": "https://example.com/a.jpg"})
    with pytest.raises(RevelRestError):
        build_custom_command("revel_show_image", {"mediaId": "not-approved"})
    with pytest.raises(RevelRestError):
        build_custom_command("revel_show_message", {"text": "Patient diagnosis update"})


def test_association_restricted_to_authorized_player(revel_env, monkeypatch):
    monkeypatch.setenv("REVEL_AUTHORIZED_PLAYER_ID", "player-dev-1")
    saved = save_device_map({"80:45:6B:4D:5D:74": "player-dev-1"})
    assert saved == {"80:45:6B:4D:5D:74": "player-dev-1"}
    assert resolve_player_for_mac("80:45:6b:4d:5d:74") == "player-dev-1"
    with pytest.raises(ValueError):
        save_device_map({"80:45:6B:4D:5D:74": "some-other-player"})
    with pytest.raises(RevelRestError):
        resolve_player_for_mac("44:1B:F6:81:A6:84")


@pytest.mark.asyncio
async def test_dispatch_dry_run_without_credentials(revel_env, monkeypatch):
    monkeypatch.setattr("careconnect_api.revel_nexus.load_revel_api_key", lambda: "")
    result = await dispatch_command(
        "nexus_show_message",
        {"text": "Welcome"},
        mac="80:45:6B:4D:5D:74",
    )
    assert result["dryRun"] is True
    assert result["apiAccepted"] is False
    assert result["playerExecuted"] is False
    assert result["reason"] == "not_configured"
    assert result["preview"]["command"]["name"] == "nexus_show_message"


@pytest.mark.asyncio
async def test_dispatch_does_not_treat_api_accept_as_execution(revel_env, monkeypatch):
    monkeypatch.setenv("REVEL_AUTHORIZED_PLAYER_ID", "player-dev-1")
    monkeypatch.setenv("REVEL_EXECUTE_ENABLED", "true")
    monkeypatch.setattr("careconnect_api.revel_nexus.load_revel_api_key", lambda: "test-key")
    save_device_map({"80:45:6B:4D:5D:74": "player-dev-1"})

    async def fake_send(device_id, commands, **kwargs):
        assert device_id == "player-dev-1"
        assert commands[0]["name"] == "nexus_home"
        return {"apiAccepted": True, "httpStatus": 204, "deviceId": device_id, "commandCount": 1}

    async def fake_screenshot(mac=None):
        return {
            "executionEvidence": "screenshot_captured",
            "screenshot": {"byteLength": 12, "contentType": "image/jpeg"},
        }

    monkeypatch.setattr("careconnect_api.revel_nexus.send_device_commands", fake_send)
    monkeypatch.setattr("careconnect_api.revel_nexus.get_screenshot", fake_screenshot)
    result = await dispatch_command("revel_restore_default", {}, mac="80:45:6B:4D:5D:74")
    assert result["apiAccepted"] is True
    assert result["playerExecuted"] is None
    assert result["reason"] == "accepted_execution_unconfirmed"
    assert result["executionEvidence"] == "screenshot_captured"


def test_configuration_reports_missing_operator_inputs(revel_env, monkeypatch):
    monkeypatch.setattr("careconnect_api.revel_nexus.load_revel_api_key", lambda: "")
    status = configuration_status()
    assert status["apiKeyConfigured"] is False
    assert status["authorizedPlayerConfigured"] is False
    assert any("API key" in item for item in status["missing"])
    assert any("REVEL_AUTHORIZED_PLAYER_ID" in item for item in status["missing"])
