"""Validate and apply optional device_registration metadata.

Shared rules for OTA check-in, WebSocket hello, and the API helper.
Keep in lockstep with ``xiaozhi-server/config/device_registration.py``.

Registration metadata is untrusted. It is not proof of device identity,
not authorization, and never grants Portal access, resident information,
assessments, or other privileged capabilities. Device identity remains
the existing Device-Id / MAC lookup.

Wi-Fi SSID and password are never part of this contract. If those keys
appear, they are ignored and never stored.
"""
from __future__ import annotations

import re
from typing import Any

DEVICE_CATEGORIES: dict[str, str] = {
    "thirdreality": "Third Reality Voice Assistant",
    "m5stack": "M5Stack CoreS3",
    "sensecap": "SenseCAP Watcher",
    "other": "Other",
    "unknown": "Unknown / Legacy Device",
}

NAME_MAX_LEN = 64
FIRMWARE_MAX_LEN = 20

_NAME_RE = re.compile(r"^[^\W_][\w .,'’\-]{0,63}$", re.UNICODE)
_FIRMWARE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,19}$")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_WIFI_KEYS = frozenset(
    {
        "ssid",
        "password",
        "passwd",
        "wifi",
        "wifi_ssid",
        "wifi_password",
        "wpa",
        "psk",
    }
)


def category_label(category: str | None) -> str:
    """Display label. NULL / blank historical rows stay Unknown / Legacy."""
    key = (category or "").strip().lower()
    if not key:
        return DEVICE_CATEGORIES["unknown"]
    return DEVICE_CATEGORIES.get(key, DEVICE_CATEGORIES["unknown"])


def normalize_category(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    key = raw.strip().lower()
    if key in DEVICE_CATEGORIES:
        return key
    return None


def normalize_agent_name(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text or len(text) > NAME_MAX_LEN:
        return None
    if _CONTROL_RE.search(text) or "<" in text or ">" in text:
        return None
    if not _NAME_RE.match(text):
        return None
    return text


def normalize_firmware_version(raw: Any) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, (str, int, float)):
        return None
    text = str(raw).strip()
    if not text or len(text) > FIRMWARE_MAX_LEN:
        return None
    if not _FIRMWARE_RE.match(text):
        return None
    return text


def parse_device_registration(raw: Any) -> dict[str, str]:
    """Return only validated registration fields. Invalid values are dropped.

    Extra keys, including Wi-Fi secrets, are ignored. A non-object payload
    yields an empty dict so legacy devices keep operating.
    """
    if not isinstance(raw, dict):
        return {}
    out: dict[str, str] = {}
    name = normalize_agent_name(raw.get("agent_name"))
    if name:
        out["agent_name"] = name
    category = normalize_category(raw.get("device_category"))
    if category:
        out["device_category"] = category
    firmware = normalize_firmware_version(raw.get("firmware_version"))
    if firmware:
        out["firmware_version"] = firmware
    return out


def registration_from_payload(payload: Any) -> dict[str, str]:
    """Extract ``device_registration`` from an OTA or hello JSON object."""
    if not isinstance(payload, dict):
        return {}
    # Never treat top-level Wi-Fi keys as registration metadata.
    cleaned = {
        key: value
        for key, value in payload.items()
        if str(key).strip().lower() not in _WIFI_KEYS
    }
    return parse_device_registration(cleaned.get("device_registration"))


def display_companion_name(
    alias: str | None, requested_name: str | None
) -> str | None:
    assigned = (alias or "").strip()
    if assigned:
        return assigned
    suggested = (requested_name or "").strip()
    return suggested or None


def apply_registration_fields(
    device: Any,
    registration: dict[str, str] | None,
    *,
    firmware_fallback: str | None = None,
) -> None:
    """Mutate an AiDevice-like object with validated registration metadata.

    First-seen name and category are stored when supplied. Administrator
    alias is never overwritten. A locked / admin-approved category is never
    changed by device metadata. Firmware is updated when a valid version is
    supplied. Does not bind agent_id or grant privileges.
    """
    parsed = parse_device_registration(registration) if registration else {}
    # A version the device already reported (OTA application.version) wins
    # over optional commissioning firmware_version.
    firmware = normalize_firmware_version(firmware_fallback) or parsed.get(
        "firmware_version"
    )
    if firmware:
        device.app_version = firmware

    requested = parsed.get("agent_name")
    if requested and not (getattr(device, "requested_name", None) or "").strip():
        device.requested_name = requested

    category = parsed.get("device_category")
    locked = bool(getattr(device, "category_locked", 0) or 0)
    current = (getattr(device, "device_category", None) or "").strip()
    if category and not locked and not current:
        device.device_category = category
