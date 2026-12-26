"""Nexus ↔ Revel display association and allowlisted Ashley actions.

Credentials stay on the Nexus server. Callers never supply a Revel URL,
GraphQL document, API key, registration key, or arbitrary media URL.
Initial testing is restricted to one configured development player.
"""
from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from typing import Any

from .revel_rest import (
    RevelRestError,
    get_device,
    get_snapshot,
    list_devices,
    normalize_device_id,
    send_device_commands,
)
from .revel_signage import load_revel_api_key, load_revel_signage_settings

log = logging.getLogger("revel_nexus")

CUSTOM_COMMANDS = (
    "nexus_show_message",
    "nexus_show_image",
    "nexus_play_video",
    "nexus_home",
    "nexus_show_default_content",
    "nexus_show_ashely_video",
    "nexus_show_ashely_images",
    "nexus_show_zone",
)

ASHLEY_TOOLS = (
    "revel_get_status",
    "revel_show_message",
    "revel_show_image",
    "revel_play_video",
    "revel_restore_default",
    "revel_get_screenshot",
    "revel_show_default_content",
    "revel_show_ashely_video",
    "revel_show_ashely_images",
)

ZONE_COMMANDS = {
    "revel_show_default_content": "nexus_show_default_content",
    "revel_show_ashely_video": "nexus_show_ashely_video",
    "revel_show_ashely_images": "nexus_show_ashely_images",
    "nexus_show_default_content": "nexus_show_default_content",
    "nexus_show_ashely_video": "nexus_show_ashely_video",
    "nexus_show_ashely_images": "nexus_show_ashely_images",
}

_MAC_RE = re.compile(r"^([0-9A-F]{2}:){5}[0-9A-F]{2}$")
_MEDIA_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_ZONE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.-]{0,63}$")
_MESSAGE_RE = re.compile(r"^[\w\s.,!?'\":;()\-]{1,200}$", re.UNICODE)
_PHI_HINTS = (
    "patient",
    "diagnosis",
    "medication",
    "prescription",
    "mrn",
    "ssn",
    "date of birth",
    "dob",
    "medical record",
)
_DEFAULT_MAP_FILE = Path("/run/secrets/revel-nexus-device-map.json")
_DEFAULT_MEDIA_FILE = Path("/run/secrets/revel-approved-media.json")


def _truthy(raw: str | None) -> bool:
    return str(raw or "").strip().lower() in {"1", "true", "yes", "on"}


def execute_enabled() -> bool:
    return _truthy(os.environ.get("REVEL_EXECUTE_ENABLED") or os.environ.get("CC_REVEL_EXECUTE_ENABLED"))


def authorized_player_id() -> str | None:
    return normalize_device_id(
        os.environ.get("REVEL_AUTHORIZED_PLAYER_ID")
        or os.environ.get("CC_REVEL_AUTHORIZED_PLAYER_ID")
        or ""
    )


def map_file() -> Path:
    raw = os.environ.get("REVEL_NEXUS_DEVICE_MAP_FILE") or os.environ.get(
        "CC_REVEL_NEXUS_DEVICE_MAP_FILE"
    )
    return Path(raw) if raw else _DEFAULT_MAP_FILE


def media_file() -> Path:
    raw = os.environ.get("REVEL_APPROVED_MEDIA_FILE") or os.environ.get(
        "CC_REVEL_APPROVED_MEDIA_FILE"
    )
    return Path(raw) if raw else _DEFAULT_MEDIA_FILE


def normalize_mac(raw: Any) -> str | None:
    text = str(raw or "").strip().upper().replace("-", ":")
    if _MAC_RE.match(text):
        return text
    hex_only = re.sub(r"[^0-9A-F]", "", text)
    if len(hex_only) == 12:
        return ":".join(hex_only[i : i + 2] for i in range(0, 12, 2))
    return None


def load_device_map() -> dict[str, str]:
    path = map_file()
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        log.warning("revel nexus device map unreadable")
        return {}
    if not isinstance(payload, dict):
        return {}
    out: dict[str, str] = {}
    for mac_raw, player_raw in payload.items():
        mac = normalize_mac(mac_raw)
        player = normalize_device_id(player_raw)
        if mac and player:
            out[mac] = player
    return out


def save_device_map(mapping: dict[str, str]) -> dict[str, str]:
    cleaned: dict[str, str] = {}
    authorized = authorized_player_id()
    for mac_raw, player_raw in mapping.items():
        mac = normalize_mac(mac_raw)
        player = normalize_device_id(player_raw)
        if not mac or not player:
            raise ValueError("association requires a Nexus MAC and a Revel player id")
        if authorized and player != authorized:
            raise ValueError("initial testing allows only the authorized development player")
        cleaned[mac] = player
    path = map_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cleaned, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return cleaned


def load_approved_media() -> dict[str, set[str]]:
    images: set[str] = set()
    videos: set[str] = set()
    env_ids = os.environ.get("REVEL_APPROVED_MEDIA_IDS") or os.environ.get(
        "CC_REVEL_APPROVED_MEDIA_IDS"
    )
    if env_ids:
        for item in env_ids.split(","):
            media_id = item.strip()
            if _MEDIA_ID_RE.match(media_id):
                images.add(media_id)
                videos.add(media_id)
    path = media_file()
    if path.is_file():
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            log.warning("revel approved media file unreadable")
            payload = {}
        if isinstance(payload, dict):
            for key, dest in (("images", images), ("videos", videos)):
                rows = payload.get(key) or []
                if isinstance(rows, list):
                    for item in rows:
                        media_id = str(item).strip()
                        if _MEDIA_ID_RE.match(media_id):
                            dest.add(media_id)
    return {"images": images, "videos": videos}


def resolve_player_for_mac(mac: str | None) -> str:
    authorized = authorized_player_id()
    if not authorized:
        raise RevelRestError("authorized Revel development player is not configured")
    normalized = normalize_mac(mac) if mac else None
    mapping = load_device_map()
    if normalized:
        player = mapping.get(normalized)
        if not player:
            raise RevelRestError("this Nexus device is not associated with a Revel display")
        if player != authorized:
            raise RevelRestError("associated Revel player is not the authorized development player")
        return player
    return authorized


def _reject_phi(text: str) -> None:
    lower = text.casefold()
    if "http://" in lower or "https://" in lower or "://" in lower:
        raise RevelRestError("external URLs are not allowed")
    if any(hint in lower for hint in _PHI_HINTS):
        raise RevelRestError("patient or medical information must not be sent to a display")


def build_custom_command(tool_or_command: str, arguments: dict[str, Any] | None) -> dict[str, str | None]:
    """Return one Swagger Command ``{name, arg}`` for George's template."""
    args = arguments or {}
    name = {
        "revel_show_message": "nexus_show_message",
        "revel_show_image": "nexus_show_image",
        "revel_play_video": "nexus_play_video",
        "revel_restore_default": "nexus_home",
        "nexus_show_message": "nexus_show_message",
        "nexus_show_image": "nexus_show_image",
        "nexus_play_video": "nexus_play_video",
        "nexus_home": "nexus_home",
        "nexus_show_zone": "nexus_show_zone",
        **ZONE_COMMANDS,
    }.get(tool_or_command)
    if not name:
        raise RevelRestError("command is not allowlisted")
    if name == "nexus_show_zone":
        zone = str(args.get("zone") or args.get("zoneName") or "").strip()
        if not _ZONE_RE.match(zone):
            raise RevelRestError("zone name is empty or contains unsupported characters")
        return {
            "name": name,
            "arg": json.dumps({"v": 1, "zone": zone}, separators=(",", ":"), ensure_ascii=True),
        }
    if name == "nexus_home" or name in ZONE_COMMANDS.values():
        return {"name": name, "arg": json.dumps({"v": 1}, separators=(",", ":"))}
    if name == "nexus_show_message":
        text = str(args.get("text") or args.get("message") or "").strip()
        _reject_phi(text)
        if not _MESSAGE_RE.match(text):
            raise RevelRestError("message text is empty or contains unsupported characters")
        return {
            "name": name,
            "arg": json.dumps({"v": 1, "text": text}, separators=(",", ":"), ensure_ascii=True),
        }
    media_id = str(args.get("mediaId") or args.get("media_id") or "").strip()
    if not _MEDIA_ID_RE.match(media_id):
        raise RevelRestError("approved media identifier is required")
    approved = load_approved_media()
    bucket = "images" if name == "nexus_show_image" else "videos"
    if media_id not in approved[bucket]:
        raise RevelRestError("media identifier is not on the approved list")
    return {
        "name": name,
        "arg": json.dumps({"v": 1, "mediaId": media_id}, separators=(",", ":")),
    }


def configuration_status() -> dict[str, Any]:
    key_present = bool(load_revel_api_key())
    player = authorized_player_id()
    media = load_approved_media()
    mapping = load_device_map()
    missing: list[str] = []
    if not key_present:
        missing.append("Revel Developer API key in /run/secrets/revel-api-key")
    if not player:
        missing.append("REVEL_AUTHORIZED_PLAYER_ID for the one development player")
    if not mapping:
        missing.append("Nexus MAC to Revel player association map")
    if not media["images"] and not media["videos"]:
        missing.append("approved Revel media identifiers for image and video commands")
    return {
        "apiKeyConfigured": key_present,
        "authorizedPlayerConfigured": bool(player),
        "authorizedPlayerId": player,
        "executeEnabled": execute_enabled(),
        "associationCount": len(mapping),
        "associations": [{"nexusMac": mac, "revelDeviceId": player_id} for mac, player_id in sorted(mapping.items())],
        "approvedImageCount": len(media["images"]),
        "approvedVideoCount": len(media["videos"]),
        "customCommands": list(CUSTOM_COMMANDS),
        "ashleyTools": list(ASHLEY_TOOLS),
        "missing": missing,
        "apiBase": load_revel_signage_settings().api_base,
    }


def _result(
    *,
    action: str,
    api_accepted: bool,
    player_executed: bool | None,
    evidence: str,
    reason: str,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    out = {
        "action": action,
        "apiAccepted": api_accepted,
        "playerExecuted": player_executed,
        "executionEvidence": evidence,
        "reason": reason,
        "executeEnabled": execute_enabled(),
    }
    if extra:
        out.update(extra)
    return out


async def get_status(mac: str | None = None) -> dict[str, Any]:
    cfg = configuration_status()
    if not cfg["apiKeyConfigured"] or not cfg["authorizedPlayerConfigured"]:
        return _result(
            action="revel_get_status",
            api_accepted=False,
            player_executed=None,
            evidence="none",
            reason="not_configured",
            extra={"configuration": cfg},
        )
    player = resolve_player_for_mac(mac)
    device = await get_device(player)
    return _result(
        action="revel_get_status",
        api_accepted=True,
        player_executed=None,
        evidence="device_record",
        reason="ok",
        extra={
            "device": device,
            "nexusMac": normalize_mac(mac) if mac else None,
            "configuration": {k: cfg[k] for k in ("executeEnabled", "authorizedPlayerId")},
        },
    )


async def get_screenshot(mac: str | None = None) -> dict[str, Any]:
    cfg = configuration_status()
    if not cfg["apiKeyConfigured"] or not cfg["authorizedPlayerConfigured"]:
        return _result(
            action="revel_get_screenshot",
            api_accepted=False,
            player_executed=None,
            evidence="none",
            reason="not_configured",
            extra={"configuration": cfg},
        )
    player = resolve_player_for_mac(mac)
    device = await get_device(player, include_registration_key=True)
    registration_key = str(device.pop("_registrationKey", "") or "")
    if not registration_key:
        return _result(
            action="revel_get_screenshot",
            api_accepted=True,
            player_executed=None,
            evidence="none",
            reason="registration_key_unavailable",
            extra={"device": {k: v for k, v in device.items() if k != "_registrationKey"}},
        )
    snap = await get_snapshot(registration_key, as_base64=True)
    return _result(
        action="revel_get_screenshot",
        api_accepted=True,
        player_executed=None,
        evidence="screenshot_captured",
        reason="ok",
        extra={
            "deviceId": device.get("id"),
            "screenshot": {
                "contentType": snap["contentType"],
                "encoding": snap["encoding"],
                "byteLength": snap["byteLength"],
                "imageBase64": snap["imageBase64"],
            },
        },
    )


async def dispatch_command(
    action: str,
    arguments: dict[str, Any] | None = None,
    *,
    mac: str | None = None,
    verify_with_screenshot: bool = True,
) -> dict[str, Any]:
    command = build_custom_command(action, arguments)
    cfg = configuration_status()
    preview = {
        "command": command,
        "authorizedPlayerId": cfg["authorizedPlayerId"],
        "nexusMac": normalize_mac(mac) if mac else None,
    }
    if not cfg["apiKeyConfigured"] or not cfg["authorizedPlayerConfigured"]:
        return _result(
            action=action,
            api_accepted=False,
            player_executed=False,
            evidence="none",
            reason="not_configured",
            extra={"preview": preview, "configuration": cfg, "dryRun": True},
        )
    if not execute_enabled():
        return _result(
            action=action,
            api_accepted=False,
            player_executed=False,
            evidence="none",
            reason="execute_not_enabled",
            extra={"preview": preview, "dryRun": True},
        )
    player = resolve_player_for_mac(mac)
    accepted = await send_device_commands(player, [command])
    evidence = "api_204"
    player_executed: bool | None = None
    screenshot_meta = None
    if verify_with_screenshot:
        try:
            snap = await get_screenshot(mac)
            if snap.get("executionEvidence") == "screenshot_captured":
                evidence = "screenshot_captured"
                screenshot_meta = {
                    "byteLength": (snap.get("screenshot") or {}).get("byteLength"),
                    "contentType": "image/jpeg",
                }
        except RevelRestError:
            evidence = "api_204_screenshot_unavailable"
    return _result(
        action=action,
        api_accepted=bool(accepted.get("apiAccepted")),
        player_executed=player_executed,
        evidence=evidence,
        reason="accepted_execution_unconfirmed",
        extra={
            "deviceId": player,
            "command": command,
            "httpStatus": accepted.get("httpStatus"),
            "screenshot": screenshot_meta,
        },
    )


async def list_authorized_devices() -> list[dict[str, Any]]:
    """List devices, then keep only the authorized development player when set."""
    devices = await list_devices()
    player = authorized_player_id()
    if not player:
        return []
    return [d for d in devices if d.get("id") == player]
