"""Offline Revel REST connector tests. No live player is contacted."""
from __future__ import annotations

import json

import httpx
import pytest

from careconnect_api import revel_rest
from careconnect_api.revel_rest import (
    RevelRestError,
    get_device,
    get_snapshot,
    list_devices,
    public_device,
    send_device_commands,
    validate_commands,
)


DEVICE = {
    "id": "player-dev-1",
    "name": "Dev Player",
    "group_name": "Lab",
    "group_id": "g1",
    "tags": "nexus,dev",
    "is_online": True,
    "registration_key": "reg-secret-should-not-leak",
    "last_update": "2026-12-26T14:00:00Z",
}


class _FakeResponse:
    def __init__(self, status_code: int, payload=None, content: bytes = b"", headers=None, text=None):
        self.status_code = status_code
        self._payload = payload
        self.content = content
        self.headers = headers or {"content-type": "application/json"}
        self.text = text if text is not None else (json.dumps(payload) if payload is not None else "")

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


class _FakeClient:
    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def request(self, method, url, headers=None, params=None, json=None):
        self.calls.append(
            {
                "method": method,
                "url": url,
                "headers": headers,
                "params": params,
                "json": json,
            }
        )
        return self.handler(method, url, headers, params, json)


@pytest.fixture
def fake_http(monkeypatch):
    holder = {}

    def factory(handler):
        client = _FakeClient(handler)
        holder["client"] = client

        def _ctor(*args, **kwargs):
            return client

        monkeypatch.setattr(revel_rest.httpx, "AsyncClient", _ctor)
        return client

    return factory


def test_public_device_strips_registration_key():
    pub = public_device(DEVICE)
    assert pub is not None
    assert pub["id"] == "player-dev-1"
    assert pub["isOnline"] is True
    assert pub["registrationKeySet"] is True
    blob = json.dumps(pub)
    assert "reg-secret-should-not-leak" not in blob
    assert "registration_key" not in pub


def test_validate_commands_matches_swagger_command_schema():
    out = validate_commands([{"name": "nexus_home", "arg": '{"v":1}'}])
    assert out == [{"name": "nexus_home", "arg": '{"v":1}'}]
    with pytest.raises(RevelRestError):
        validate_commands([{"command": "nexus_home", "arg": "1"}])
    with pytest.raises(RevelRestError):
        validate_commands(
            [
                {"name": "nexus_home", "arg": None},
                {"name": "nexus_show_message", "arg": "{}"},
            ]
        )


@pytest.mark.asyncio
async def test_list_devices_uses_header_auth_and_swagger_array(fake_http):
    def handler(method, url, headers, params, json_body):
        assert method == "GET"
        assert url.endswith("/devices")
        assert headers["X-RevelDigital-ApiKey"] == "test-key"
        assert "api_key" not in (params or {})
        return _FakeResponse(200, [DEVICE])

    fake_http(handler)
    devices = await list_devices(api_key="test-key", api_base_url="https://api.reveldigital.com")
    assert devices[0]["id"] == "player-dev-1"
    assert "registration_key" not in devices[0]


@pytest.mark.asyncio
async def test_get_device_by_id(fake_http):
    def handler(method, url, headers, params, json_body):
        assert method == "GET"
        assert url.endswith("/devices/player-dev-1")
        return _FakeResponse(200, DEVICE)

    fake_http(handler)
    device = await get_device(
        "player-dev-1", api_key="test-key", api_base_url="https://api.reveldigital.com"
    )
    assert device["name"] == "Dev Player"
    assert "_registrationKey" not in device


@pytest.mark.asyncio
async def test_send_commands_posts_command_array_and_treats_204_as_accepted(fake_http):
    def handler(method, url, headers, params, json_body):
        assert method == "POST"
        assert url.endswith("/devices/player-dev-1/commands")
        assert headers["Content-Type"] == "application/json"
        assert json_body == [{"name": "nexus_show_message", "arg": '{"v":1,"text":"Hello"}'}]
        return _FakeResponse(204, None, text="")

    fake_http(handler)
    result = await send_device_commands(
        "player-dev-1",
        [{"name": "nexus_show_message", "arg": '{"v":1,"text":"Hello"}'}],
        api_key="test-key",
        api_base_url="https://api.reveldigital.com",
    )
    assert result["apiAccepted"] is True
    assert result["httpStatus"] == 204


@pytest.mark.asyncio
async def test_snapshot_uses_registration_key_path_and_base64_query(fake_http):
    def handler(method, url, headers, params, json_body):
        assert method == "GET"
        assert "/devices/reg-secret-should-not-leak/snap" in url
        assert params == {"base64": True}
        return _FakeResponse(200, None, text="ZmFrZS1qcGVn")

    fake_http(handler)
    snap = await get_snapshot(
        "reg-secret-should-not-leak",
        api_key="test-key",
        api_base_url="https://api.reveldigital.com",
        as_base64=True,
    )
    assert snap["encoding"] == "base64"
    assert snap["imageBase64"] == "ZmFrZS1qcGVn"


@pytest.mark.asyncio
async def test_missing_api_key_does_not_call_revel(monkeypatch):
    monkeypatch.setattr(revel_rest, "load_revel_api_key", lambda: "")
    with pytest.raises(RevelRestError, match="not configured"):
        await list_devices()
