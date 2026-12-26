"""Dedicated Revel Digital REST connector.

Schemas verified against the official Swagger document at
``https://api.reveldigital.com/swagger/v1/swagger.json`` on 2026-12-26:

* ``GET /devices`` → ``Device[]``
* ``GET /devices/{id}`` → ``Device``
* ``POST /devices/{id}/commands`` body ``Command[]`` ``{name, arg}`` → ``204``
* ``GET /devices/{registrationKey}/snap`` → JPEG, or base64 when ``base64=true``

Auth is the ``X-RevelDigital-ApiKey`` header only. This module never logs the
API key or a device registration key. Bulk ``POST /devices/commands`` is not
implemented.
"""
from __future__ import annotations

import logging
import re
from typing import Any
from urllib.parse import quote

import httpx

from .revel_client import AUTH_HEADER, sanitize_revel_api_key, url_host
from .revel_signage import DEFAULT_API_BASE, load_revel_api_key, load_revel_signage_settings

log = logging.getLogger("revel_rest")

_TIMEOUT = httpx.Timeout(15.0, connect=5.0)
_DEVICE_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_COMMAND_NAME_RE = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")
_SAFE_ERROR_MAX = 180


class RevelRestError(RuntimeError):
    """Transport or schema failure. Message never includes secrets."""

    def __init__(self, message: str, *, status: int | None = None):
        super().__init__(message)
        self.status = status


def _base(url: str | None = None) -> str:
    if url:
        return url.rstrip("/")
    return (load_revel_signage_settings().api_base or DEFAULT_API_BASE).rstrip("/")


def _headers(api_key: str, *, json_body: bool = False) -> dict[str, str]:
    headers = {"Accept": "application/json", AUTH_HEADER: api_key}
    if json_body:
        headers["Content-Type"] = "application/json"
    return headers


def _require_key(api_key: str | None = None) -> str:
    key = sanitize_revel_api_key(api_key if api_key is not None else load_revel_api_key())
    if not key:
        raise RevelRestError("Revel API key is not configured")
    return key


def normalize_device_id(raw: Any) -> str | None:
    text = str(raw or "").strip()
    if not text or not _DEVICE_ID_RE.match(text):
        return None
    return text


def public_device(raw: Any) -> dict[str, Any] | None:
    """Map a Swagger ``Device`` to a secret-free public record."""
    if not isinstance(raw, dict):
        return None
    device_id = normalize_device_id(raw.get("id"))
    if not device_id:
        return None
    registration_present = bool(
        str(raw.get("registration_key") or raw.get("registrationKey") or "").strip()
    )
    online = raw.get("is_online")
    if online is None:
        online = raw.get("isOnline")
    if not isinstance(online, bool):
        online = None
    tags = raw.get("tags")
    if isinstance(tags, list):
        tag_text = ",".join(str(t).strip() for t in tags if str(t).strip())
    else:
        tag_text = str(tags).strip() if tags else ""
    return {
        "id": device_id,
        "name": str(raw.get("name") or device_id).strip(),
        "groupName": raw.get("group_name") or raw.get("groupName"),
        "groupId": raw.get("group_id") or raw.get("groupId"),
        "tags": tag_text or None,
        "isOnline": online,
        "lastUpdate": raw.get("last_update") or raw.get("lastUpdate"),
        "timezone": raw.get("timezone"),
        "model": raw.get("model"),
        "macAddress": raw.get("mac_address") or raw.get("macAddress"),
        "registrationKeySet": registration_present,
    }


def _registration_key(raw: Any) -> str:
    if not isinstance(raw, dict):
        return ""
    return str(raw.get("registration_key") or raw.get("registrationKey") or "").strip()


def validate_commands(commands: Any) -> list[dict[str, str | None]]:
    """Accept only Swagger ``Command`` objects: ``{name, arg}``."""
    if not isinstance(commands, list) or not commands:
        raise RevelRestError("commands must be a non-empty array")
    if len(commands) > 1:
        raise RevelRestError("only one command may be sent to one player")
    out: list[dict[str, str | None]] = []
    for item in commands:
        if not isinstance(item, dict):
            raise RevelRestError("each command must be an object")
        extra = set(item) - {"name", "arg"}
        if extra:
            raise RevelRestError("command objects may only contain name and arg")
        name = str(item.get("name") or "").strip()
        if not _COMMAND_NAME_RE.match(name):
            raise RevelRestError("command name is invalid")
        arg = item.get("arg")
        if arg is None:
            arg_text = None
        else:
            arg_text = str(arg)
            if len(arg_text) > 1024:
                raise RevelRestError("command arg is too long")
        out.append({"name": name, "arg": arg_text})
    return out


async def _request(
    method: str,
    path: str,
    *,
    api_key: str,
    api_base_url: str | None = None,
    params: dict[str, Any] | None = None,
    json_body: Any = None,
    accept: str = "application/json",
) -> httpx.Response:
    base = _base(api_base_url)
    headers = _headers(api_key, json_body=json_body is not None)
    headers["Accept"] = accept
    url = f"{base}{path}"
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT, follow_redirects=False) as client:
            resp = await client.request(
                method,
                url,
                headers=headers,
                params=params,
                json=json_body,
            )
    except httpx.HTTPError as exc:
        log.warning("revel rest transport failed host=%s path=%s", url_host(base), path)
        raise RevelRestError("Could not reach Revel") from exc
    return resp


def _raise_for_status(resp: httpx.Response, *, action: str) -> None:
    if resp.status_code in (401, 403):
        raise RevelRestError("Revel authentication failed", status=resp.status_code)
    if resp.status_code >= 400:
        log.warning("revel rest %s failed status=%s", action, resp.status_code)
        raise RevelRestError(f"Revel {action} failed", status=resp.status_code)


async def list_devices(
    *,
    api_key: str | None = None,
    api_base_url: str | None = None,
    take: int | None = None,
    page: int | None = None,
    is_online: bool | None = None,
) -> list[dict[str, Any]]:
    """``GET /devices``. Query names match Swagger."""
    key = _require_key(api_key)
    params: dict[str, Any] = {}
    if take is not None:
        params["take"] = int(take)
    if page is not None:
        params["page"] = int(page)
    if is_online is not None:
        params["is_online"] = bool(is_online)
    resp = await _request("GET", "/devices", api_key=key, api_base_url=api_base_url, params=params)
    _raise_for_status(resp, action="list devices")
    try:
        payload = resp.json()
    except Exception as exc:
        raise RevelRestError("Revel device list was not JSON") from exc
    if not isinstance(payload, list):
        raise RevelRestError("Revel device list schema mismatch")
    devices: list[dict[str, Any]] = []
    for item in payload:
        pub = public_device(item)
        if pub:
            devices.append(pub)
    return devices


async def get_device(
    device_id: str,
    *,
    api_key: str | None = None,
    api_base_url: str | None = None,
    include_registration_key: bool = False,
) -> dict[str, Any]:
    """``GET /devices/{id}``. Registration key stays server-side unless requested."""
    key = _require_key(api_key)
    normalized = normalize_device_id(device_id)
    if not normalized:
        raise RevelRestError("device id is invalid")
    resp = await _request(
        "GET",
        f"/devices/{quote(normalized, safe='')}",
        api_key=key,
        api_base_url=api_base_url,
    )
    _raise_for_status(resp, action="get device")
    try:
        payload = resp.json()
    except Exception as exc:
        raise RevelRestError("Revel device was not JSON") from exc
    pub = public_device(payload)
    if not pub:
        raise RevelRestError("Revel device schema mismatch")
    if include_registration_key:
        pub = dict(pub)
        pub["_registrationKey"] = _registration_key(payload)
    return pub


async def send_device_commands(
    device_id: str,
    commands: list[dict[str, Any]],
    *,
    api_key: str | None = None,
    api_base_url: str | None = None,
) -> dict[str, Any]:
    """``POST /devices/{id}/commands``. HTTP 204 means the API accepted the command."""
    key = _require_key(api_key)
    normalized = normalize_device_id(device_id)
    if not normalized:
        raise RevelRestError("device id is invalid")
    body = validate_commands(commands)
    resp = await _request(
        "POST",
        f"/devices/{quote(normalized, safe='')}/commands",
        api_key=key,
        api_base_url=api_base_url,
        json_body=body,
    )
    if resp.status_code == 204:
        return {
            "apiAccepted": True,
            "httpStatus": 204,
            "deviceId": normalized,
            "commandCount": len(body),
        }
    _raise_for_status(resp, action="send commands")
    raise RevelRestError("Revel command response schema mismatch", status=resp.status_code)


async def get_snapshot(
    registration_key: str,
    *,
    api_key: str | None = None,
    api_base_url: str | None = None,
    as_base64: bool = True,
) -> dict[str, Any]:
    """``GET /devices/{registrationKey}/snap``. Never logs the registration key."""
    key = _require_key(api_key)
    reg = (registration_key or "").strip()
    if not reg or len(reg) > 256:
        raise RevelRestError("registration key is missing")
    resp = await _request(
        "GET",
        f"/devices/{quote(reg, safe='')}/snap",
        api_key=key,
        api_base_url=api_base_url,
        params={"base64": True} if as_base64 else None,
        accept="application/json" if as_base64 else "image/jpeg",
    )
    _raise_for_status(resp, action="get snapshot")
    content_type = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
    if as_base64:
        text = (resp.text or "").strip().strip('"')
        if not text:
            raise RevelRestError("Revel snapshot was empty")
        return {
            "contentType": "image/jpeg",
            "encoding": "base64",
            "byteLength": len(text),
            "imageBase64": text,
        }
    data = resp.content or b""
    if not data:
        raise RevelRestError("Revel snapshot was empty")
    if content_type and content_type not in {"image/jpeg", "image/jpg", "application/octet-stream"}:
        raise RevelRestError("Revel snapshot content type mismatch")
    return {
        "contentType": "image/jpeg",
        "encoding": "binary",
        "byteLength": len(data),
        "jpeg": data,
    }
