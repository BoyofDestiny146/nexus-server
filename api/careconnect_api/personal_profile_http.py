"""BridgingCare personal-profile HTTP adapter.

Live POST stays disabled. This development phase uses synthetic responses
only. The adapter never calls the live personal-profile endpoint unless a
later authorization sets both the enable flag and a dedicated secret file.
Credentials are never logged.
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable
from uuid import uuid4

import httpx

from .settings import settings

log = logging.getLogger("personal_profile_http")

PERSONAL_PROFILE_PATH = "/registration/integrations/nexus/personal-profile"
CONTRACT_VERSION = "1.0"
REQUEST_LIFETIME_S = 60
MAX_REQUEST_LIFETIME_S = 300

Fetcher = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]
_fetcher: Fetcher | None = None


def set_personal_profile_fetcher(fetcher: Fetcher | None) -> None:
    """Install a synthetic fetcher for tests. None restores the default."""
    global _fetcher
    _fetcher = fetcher


def personal_profile_execute_enabled() -> bool:
    raw = os.environ.get("BRIDGINGCARE_PERSONAL_PROFILE_EXECUTE_ENABLED")
    if raw is None:
        raw = os.environ.get("CC_BRIDGINGCARE_PERSONAL_PROFILE_EXECUTE_ENABLED")
    if raw is None:
        raw = str(getattr(settings, "bridgingcare_personal_profile_execute_enabled", False))
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def personal_profile_url() -> str:
    return (getattr(settings, "bridgingcare_personal_profile_url", "") or "").strip()


def personal_profile_secret() -> str:
    path = Path(getattr(settings, "nexus_personal_profile_secret_file"))
    try:
        if path.is_file():
            return path.read_text().strip()
    except OSError:
        return ""
    return ""


def _utc_z(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_personal_profile_request(
    *,
    companion_id: str,
    account_id: str,
    client_id: str,
    known_revision: int | None = None,
    request_id: str | None = None,
    correlation_id: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Build the exact contract 1.0 request. Unknown fields are never added."""
    generated = now or datetime.now(timezone.utc)
    expires = generated + timedelta(seconds=REQUEST_LIFETIME_S)
    body: dict[str, Any] = {
        "contractVersion": CONTRACT_VERSION,
        "requestId": (request_id or f"req-{uuid4().hex[:16]}")[:64],
        "correlationId": (correlation_id or f"corr-{uuid4().hex[:16]}")[:64],
        "companionId": companion_id,
        "accountId": account_id,
        "clientId": client_id,
        "generatedAt": _utc_z(generated),
        "expiresAt": _utc_z(expires),
    }
    if known_revision is not None:
        body["knownRevision"] = int(known_revision)
    return body


def disabled_envelope(request: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = request or {}
    return {
        "httpStatus": 503,
        "contractVersion": CONTRACT_VERSION,
        "requestId": payload.get("requestId"),
        "correlationId": payload.get("correlationId"),
        "status": "disabled",
        "generatedAt": _utc_z(datetime.now(timezone.utc)),
        "association": None,
        "profile": None,
    }


async def fetch_personal_profile(request: dict[str, Any]) -> dict[str, Any]:
    """Return a contract envelope. Default is disabled with no network call."""
    if _fetcher is not None:
        return await _fetcher(request)
    if not personal_profile_execute_enabled():
        return disabled_envelope(request)
    url = personal_profile_url()
    secret = personal_profile_secret()
    if not url or not secret:
        log.info("personal profile live transfer refused: missing url or dedicated secret")
        return disabled_envelope(request)
    dest = url.rstrip("/")
    if not dest.endswith(PERSONAL_PROFILE_PATH):
        dest = dest + PERSONAL_PROFILE_PATH
    try:
        timeout = httpx.Timeout(float(getattr(settings, "bridgingcare_timeout_s", 5.0)))
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(
                dest,
                json=request,
                headers={"Authorization": f"x-api-key {secret}"},
            )
        body = response.json() if response.content else {}
        if not isinstance(body, dict):
            body = {}
        body["httpStatus"] = response.status_code
        if "status" not in body:
            body["status"] = "unavailable"
        return body
    except Exception as exc:
        log.warning("personal profile request failed category=%s", type(exc).__name__)
        failed = disabled_envelope(request)
        failed["status"] = "unavailable"
        failed["httpStatus"] = 503
        return failed
