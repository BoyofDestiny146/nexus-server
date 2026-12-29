"""Authenticated BridgingCare HTTP adapter for Portal information.

Live POST stays disabled until Ted authorizes integration testing.
The mock adapter remains the default. Credentials are never logged.
The assessment ingest secret is not used on this route.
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
PORTAL_INFORMATION_STAGING_URL = (
    "https://6xqctlq0y4.execute-api.us-east-2.amazonaws.com/staging"
    "/registration/integrations/nexus/portal-information"
)


def portal_information_execute_enabled() -> bool:
    raw = os.environ.get("BRIDGINGCARE_PORTAL_INFORMATION_EXECUTE_ENABLED")
    if raw is None:
        raw = os.environ.get("CC_BRIDGINGCARE_PORTAL_INFORMATION_EXECUTE_ENABLED")
    if raw is None:
        raw = str(getattr(settings, "bridgingcare_portal_information_execute_enabled", False))
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def portal_information_url() -> str:
    configured = (getattr(settings, "bridgingcare_portal_information_url", "") or "").strip()
    if configured:
        return configured.rstrip("/")
    ingest = (getattr(settings, "bridgingcare_ingest_url", "") or "").strip().rstrip("/")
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


def _secret_file() -> Path | None:
    path = getattr(settings, "nexus_portal_information_secret_file", None)
    return Path(path) if path is not None else None


def portal_information_secret() -> str | None:
    """Read the dedicated Portal information secret. Never fall back to ingest."""
    env = (os.environ.get("NEXUS_PORTAL_INFORMATION_SECRET") or "").strip()
    if env:
        return env
    path = _secret_file()
    if path is None or not path.exists():
        return None
    value = path.read_text().strip()
    return value or None


def _error_code(body: Any) -> str:
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            return str(err.get("code") or "")
        if isinstance(body.get("status"), str):
            return str(body.get("status") or "")
    return ""


async def post_portal_information(
    payload: dict[str, Any],
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    timeout_s: float | None = None,
) -> tuple[int | None, Any, str | None]:
    """POST the request envelope once. Returns (http_status, body_or_raw, error)."""
    if not portal_information_execute_enabled() and transport is None:
        return None, {}, "live_disabled"
    dest = portal_information_url()
    if not dest and transport is None:
        return None, {}, "no_portal_information_url"
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    key = portal_information_secret()
    if not key and transport is None:
        return None, {}, "credential_not_configured"
    if key:
        headers["Authorization"] = f"x-api-key {key}"
    # Structured requests keep the existing BridgingCare timeout. Conversational
    # callers pass the remaining shared deadline.
    timeout = float(
        timeout_s
        if timeout_s is not None
        else (getattr(settings, "bridgingcare_timeout_s", 5.0) or 5.0)
    )
    try:
        async with httpx.AsyncClient(timeout=timeout, transport=transport) as client:
            resp = await client.post(
                dest or "https://portal-information.test/disabled",
                json=payload,
                headers=headers,
            )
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
        if resp.status_code >= 400 or not isinstance(raw, dict):
            log.info("portal information non-json response status=%s", resp.status_code)
            if resp.status_code in {401, 403}:
                return resp.status_code, {}, "unauthorized"
            if resp.status_code == 429:
                return resp.status_code, {}, "rate_limited"
            return resp.status_code, {}, "unavailable"
    code = _error_code(raw)
    if resp.status_code in {401, 403}:
        return resp.status_code, raw if isinstance(raw, dict) else {}, "unauthorized"
    if resp.status_code == 409:
        if code == "duplicate_request":
            return resp.status_code, raw if isinstance(raw, dict) else {}, "duplicate_request"
        return resp.status_code, raw if isinstance(raw, dict) else {}, "unauthorized"
    if resp.status_code == 429:
        return resp.status_code, raw if isinstance(raw, dict) else {}, "rate_limited"
    if resp.status_code in {400, 404, 503}:
        return resp.status_code, raw if isinstance(raw, dict) else {}, "unavailable"
    if 200 <= resp.status_code < 300:
        return resp.status_code, raw, None
    return resp.status_code, raw if isinstance(raw, dict) else {}, "unavailable"
