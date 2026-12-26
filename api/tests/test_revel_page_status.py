"""Client Revel page status follows the file key and MAC association."""
from __future__ import annotations

import json

import pytest

from careconnect_api.revel_page_status import file_revel_overlay_for_agent


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return self

    def all(self):
        return self._rows


class _DB:
    def __init__(self, macs):
        self.macs = macs

    async def execute(self, _stmt):
        return _Result(self.macs)


@pytest.fixture
def revel_files(tmp_path, monkeypatch):
    key = tmp_path / "revel-api-key"
    key.write_text("x" * 48, encoding="utf-8")
    mapping = tmp_path / "map.json"
    mapping.write_text(
        json.dumps({"80:45:6B:4D:5D:74": "JRO9FmWuiyzGzdHfuQkn-w"}),
        encoding="utf-8",
    )
    media = tmp_path / "media.json"
    media.write_text(json.dumps({"images": [], "videos": []}), encoding="utf-8")
    monkeypatch.setenv("REVEL_API_KEY_FILE", str(key))
    monkeypatch.setenv("REVEL_NEXUS_DEVICE_MAP_FILE", str(mapping))
    monkeypatch.setenv("REVEL_APPROVED_MEDIA_FILE", str(media))
    monkeypatch.setenv("REVEL_AUTHORIZED_PLAYER_ID", "JRO9FmWuiyzGzdHfuQkn-w")
    monkeypatch.setenv("REVEL_EXECUTE_ENABLED", "true")
    return tmp_path


@pytest.mark.asyncio
async def test_associated_agent_reports_configured(revel_files, monkeypatch):
    async def _devices():
        return [
            {
                "id": "JRO9FmWuiyzGzdHfuQkn-w",
                "name": "W-13 AI-demo",
                "isOnline": True,
            }
        ]

    monkeypatch.setattr(
        "careconnect_api.revel_page_status.list_authorized_devices", _devices
    )
    overlay = await file_revel_overlay_for_agent(
        _DB(["80:45:6B:4D:5D:74"]), "betty"
    )
    assert overlay is not None
    assert overlay["connected"] is True
    assert overlay["apiKeyConfigured"] is True
    assert overlay["deviceId"] == "JRO9FmWuiyzGzdHfuQkn-w"
    assert overlay["deviceName"] == "W-13 AI-demo"
    assert overlay["discoveredDevices"][0]["name"] == "W-13 AI-demo"
    assert overlay["lastDiscoverAt"]
    dumped = json.dumps(overlay)
    assert "x" * 48 not in dumped


@pytest.mark.asyncio
async def test_unassociated_agent_has_no_overlay(revel_files):
    overlay = await file_revel_overlay_for_agent(_DB(["44:1B:F6:81:A6:EC"]), "other")
    assert overlay is None
