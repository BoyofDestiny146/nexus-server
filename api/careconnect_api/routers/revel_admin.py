"""Admin and internal Revel display-control endpoints.

Root admins can inspect configuration and dry-run the four custom commands
without voice. XiaoZhi Ashley tools call the internal routes with
``X-Internal-Token``. Secrets never leave the server.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from ..auth import CurrentUser, require_root
from ..envelope import APIException
from ..revel_nexus import (
    ASHLEY_TOOLS,
    configuration_status,
    dispatch_command,
    get_screenshot,
    get_status,
    list_authorized_devices,
    save_device_map,
)
from ..revel_rest import RevelRestError
from .internal import require_internal_token

router = APIRouter(tags=["revel-admin"])


class AssociationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    associations: dict[str, str] = Field(default_factory=dict)


class CommandTestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    command: str = Field(min_length=1, max_length=64)
    nexusMac: str | None = Field(default=None, max_length=32)
    text: str | None = Field(default=None, max_length=200)
    mediaId: str | None = Field(default=None, max_length=128)


class AshleyToolIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool: str = Field(min_length=1, max_length=64)
    nexusMac: str | None = Field(default=None, max_length=32)
    text: str | None = Field(default=None, max_length=200)
    mediaId: str | None = Field(default=None, max_length=128)


def _args(payload: CommandTestIn | AshleyToolIn) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if payload.text:
        out["text"] = payload.text
    if payload.mediaId:
        out["mediaId"] = payload.mediaId
    return out


def _http_error(exc: RevelRestError) -> APIException:
    status = 400
    if exc.status in (401, 403):
        status = 401
    elif exc.status and exc.status >= 500:
        status = 502
    return APIException(status, str(exc))


@router.get("/admin/revel/status", response_model=None)
async def admin_revel_status(_user: CurrentUser = Depends(require_root)) -> dict[str, Any]:
    return configuration_status()


@router.get("/admin/revel/devices", response_model=None)
async def admin_revel_devices(_user: CurrentUser = Depends(require_root)) -> dict[str, Any]:
    try:
        devices = await list_authorized_devices()
    except RevelRestError as exc:
        if "not configured" in str(exc):
            return {"devices": [], "reason": "not_configured", "configuration": configuration_status()}
        raise _http_error(exc) from exc
    return {"devices": devices, "reason": "ok"}


@router.put("/admin/revel/association", response_model=None)
async def admin_revel_association(
    payload: AssociationIn,
    _user: CurrentUser = Depends(require_root),
) -> dict[str, Any]:
    try:
        saved = save_device_map(payload.associations)
    except ValueError as exc:
        raise APIException(400, str(exc)) from exc
    return {"associations": saved, "count": len(saved)}


@router.post("/admin/revel/test", response_model=None)
async def admin_revel_test(
    payload: CommandTestIn,
    _user: CurrentUser = Depends(require_root),
) -> dict[str, Any]:
    """Voice-free test of one custom command against the authorized player."""
    try:
        if payload.command in {"revel_get_status", "status"}:
            return await get_status(payload.nexusMac)
        if payload.command in {"revel_get_screenshot", "screenshot"}:
            return await get_screenshot(payload.nexusMac)
        return await dispatch_command(payload.command, _args(payload), mac=payload.nexusMac)
    except RevelRestError as exc:
        raise _http_error(exc) from exc


@router.post(
    "/internal/revel/ashley",
    response_model=None,
    dependencies=[Depends(require_internal_token)],
)
async def internal_revel_ashley(payload: AshleyToolIn) -> dict[str, Any]:
    if payload.tool not in ASHLEY_TOOLS:
        raise APIException(400, "tool is not allowlisted")
    try:
        if payload.tool == "revel_get_status":
            return await get_status(payload.nexusMac)
        if payload.tool == "revel_get_screenshot":
            result = await get_screenshot(payload.nexusMac)
            screenshot = result.get("screenshot")
            if isinstance(screenshot, dict):
                screenshot.pop("imageBase64", None)
            return result
        return await dispatch_command(payload.tool, _args(payload), mac=payload.nexusMac)
    except RevelRestError as exc:
        raise _http_error(exc) from exc
