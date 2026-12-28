"""Authenticated BridgingCare HTTP adapter for Portal information.

Live POST stays disabled until Ted authorizes integration testing.
The mock adapter remains the default. Credentials are never logged.
Existing assessment, escalation, and trigger-report contracts are unchanged.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urlunparse

import httpx

from .settings import settings

log = logging.getLogger("portal_information_http")

PORTAL_INFORMATION_PATH = "/registration/integrations/nexus/portal-information"


def portal_information_execute_enabled() -> bool:
    raw = os.environ.get("BRIDGINGCARE_PORTAL_INFORMATION_EXECUTE_ENABLED")
    if raw is None:
        raw = os.environ.get("CC_BRIDGINGCARE_PORTAL_INFORMATION_EXECUTE_ENABLED")
    if raw is None:
        raw = str(getattr(settings, "bridgingcare_portal_information_execute_enabled", False))
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def _ingest_url() -> str:
    return (getattr(settings, "bridgingcare_ingest_url", "") or "").strip().rstrip("/")


def portal_information_url() -> str:
    ingest = _ingest_url()
    if not ingest:
        return ""
    parsed = urlparse(ingest if "://" in ingest else f"https://{ingest}")
    path = parsed.path.rstrip("/")
    if path.endswith("/assessments"):
        path = path[: -len("/assessments")]
    if path.endswith("/portal-information"):
        dest_path = path
    elif path.endswith("/nexus"):
        dest_path = f"{path}/portal-information"
    elif "/registration/integrations/nexus" in path:
        dest_path = PORTAL_INFORMATION_PATH
    else:
        dest_path = f"{path}{PORTAL_INFORMATION_PATH}" if path else PORTAL_INFORMATION_PATH
    return urlunparse((parsed.scheme, parsed.netloc, dest_path, "", "", ""))


def _api_key() -> str | None:
    path = getattr(settings, "bridgingcare_api_key_file", None)
    if path is None:
        return None
    file_path = Path(path)
    if not file_path.exists():
        return None
    value = file_path.read_text().strip()
    return value or None


async def post_portal_information(
    payload: dict[str, Any],
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[int | None, Any, str | None]:
    """POST the request envelope. Returns (http_status, body_or_raw, error)."""
    if not portal_information_execute_enabled() and transport is None:
        return None, {}, "live_disabled"
    dest = portal_information_url()
    if not dest and transport is None:
        return None, {}, "no_ingest_url"
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    key = _api_key()
    if key:
        headers["Authorization"] = f"x-api-key {key}"
    timeout = float(getattr(settings, "bridgingcare_timeout_s", 5.0) or 5.0)
    try:
        async with httpx.AsyncClient(timeout=timeout, transport=transport) as client:
            resp = await client.post(dest or "https://portal-information.test/disabled", json=payload, headers=headers)
    except httpx.TimeoutException:
        log.info("portal information timeout")
        return None, {}, "timeout"
    except httpx.HTTPError:
        log.info("portal information transport failure")
        return None, {}, "network"
    raw: Any
    try:
        raw = resp.json()
    except Exception:
        raw = resp.text
    if resp.status_code in {401, 403}:
        return resp.status_code, raw if isinstance(raw, dict) else {}, "http_401"
    if resp.status_code == 429:
        return resp.status_code, raw if isinstance(raw, dict) else {}, "rate_limited"
    if resp.status_code == 404 or resp.status_code == 503:
        return resp.status_code, raw if isinstance(raw, dict) else {}, "unavailable"
    if 200 <= resp.status_code < 300:
        return resp.status_code, raw, None
    return resp.status_code, raw if isinstance(raw, dict) else {}, f"http_{resp.status_code}"
