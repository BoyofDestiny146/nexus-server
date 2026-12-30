"""Master trigger libraries, agent assignment, and internal evaluation."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import CurrentUser, get_current_user, require_root
from ..command_trigger import (
    add_approved_command,
    approved_commands,
    evaluate_utterance,
    list_history,
)
from ..command_trigger_library import (
    agent_trigger_section,
    assign_library,
    copy_library,
    create_agent_trigger,
    create_library,
    create_library_item,
    delete_agent_trigger,
    delete_library,
    delete_library_item,
    duplicate_library,
    library_detail,
    list_libraries,
    review_assignment,
    save_override,
    set_assignment_enabled,
    unassign_library,
    update_agent_trigger,
    update_library,
    update_library_item,
)
from ..db import get_db
from ..envelope import APIException
from ..rbac import assert_can_access_agent
from .internal import require_internal_token

router = APIRouter(tags=["command-triggers"])


class LibraryIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=512)
    enabled: bool = True
    libraryType: str = Field(default="device_interaction", max_length=32)


class LibraryPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=128)
    description: str | None = Field(default=None, max_length=512)
    enabled: bool | None = None


class TriggerIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=512)
    phrases: list[str] = Field(min_length=1)
    matchingMethod: str = Field(min_length=1, max_length=16)
    integration: str = Field(default="revel", max_length=32)
    commandName: str | None = Field(default=None, max_length=64)
    arguments: dict[str, Any] | str | None = None
    spokenResponse: str | None = Field(default=None, max_length=240)
    priority: int = 0
    cooldownSeconds: int = Field(default=0, ge=0, le=86400)
    enabled: bool = True
    deviceMac: str | None = None
    targetDisplay: str | None = None
    agentId: str | None = None
    libraryType: str | None = Field(default=None, max_length=32)
    actions: list[dict[str, Any]] | None = None
    messageText: str | None = Field(default=None, max_length=240)
    mediaId: str | None = Field(default=None, max_length=80)
    zoneName: str | None = Field(default=None, max_length=64)


class TriggerPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=128)
    description: str | None = Field(default=None, max_length=512)
    phrases: list[str] | None = None
    matchingMethod: str | None = Field(default=None, max_length=16)
    integration: str | None = Field(default=None, max_length=32)
    commandName: str | None = Field(default=None, max_length=64)
    arguments: dict[str, Any] | str | None = None
    spokenResponse: str | None = Field(default=None, max_length=240)
    priority: int | None = None
    cooldownSeconds: int | None = Field(default=None, ge=0, le=86400)
    enabled: bool | None = None
    actions: list[dict[str, Any]] | None = None
    messageText: str | None = Field(default=None, max_length=240)
    mediaId: str | None = Field(default=None, max_length=80)
    zoneName: str | None = Field(default=None, max_length=64)


class AssignIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agentId: str = Field(min_length=1, max_length=32)


class TestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    utterance: str = Field(min_length=1, max_length=1024)
    agentId: str = Field(min_length=1, max_length=32)
    deviceMac: str | None = Field(default=None, max_length=32)
    dryRun: bool = True
    messageId: int | None = None
    sessionId: str | None = Field(default=None, max_length=80)
    sessionConnected: bool = True


class ApproveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    integration: str = Field(default="revel", max_length=32)
    commandName: str = Field(min_length=1, max_length=64)


class VoiceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    utterance: str = Field(min_length=1, max_length=1024)
    agentId: str = Field(min_length=1, max_length=32)
    deviceMac: str | None = Field(default=None, max_length=32)
    messageId: int | None = None
    sessionId: str | None = Field(default=None, max_length=80)
    sessionConnected: bool = True
    previewOnly: bool = False


class EnabledIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool


def _bad(exc: Exception) -> APIException:
    return APIException(400, str(exc))


def _require_admin(user: CurrentUser) -> None:
    if not user.is_admin:
        raise APIException(403, "admin required")


@router.get("/trigger-libraries/meta", response_model=None)
async def library_meta(
    db: AsyncSession = Depends(get_db),
    _user: CurrentUser = Depends(get_current_user),
) -> dict[str, Any]:
    return {
        "integrations": ["revel"],
        "matchingMethods": ["exact", "keyword", "ai_intent"],
        "commands": await approved_commands(db, "revel"),
        "laterIntegrations": ["homey", "plugs", "lighting", "bridgingcare", "mcp", "reminders"],
        "libraryTypes": ["device_interaction", "care_wellness"],
        "actionTypes": [
            "spoken_response",
            "device_command",
            "care_wellness_assessment",
            "caregiver_notification",
            "portal_information",
            "portal_information_request",
        ],
        "portalInformationTypes": [
            "latest_sensor_measurement",
            "caregiver_assignment",
        ],
        "portalInformationTypesProvisional": False,
        "portalSensorTypes": [
            "j_style",
            "bio_ev",
            "brief",
            "homey",
            "smokeAlarm",
            "doorWindow",
            "motionDetector",
            "heatDetector",
            "airQualitySensor",
            "tempHumidity",
            "vibrationSensor",
            "waterLeakSensor",
            "smartButton",
            "unknown",
        ],
        "portalSensorTypeLabels": {
            "j_style": "J-Style",
            "bio_ev": "Bio-EV",
            "brief": "Brief",
            "homey": "Homey",
            "smokeAlarm": "Smoke alarm",
            "doorWindow": "Door / window",
            "motionDetector": "Motion detector",
            "heatDetector": "Heat detector",
            "airQualitySensor": "Air quality sensor",
            "tempHumidity": "Temperature / humidity",
            "vibrationSensor": "Vibration sensor",
            "waterLeakSensor": "Water leak sensor",
            "smartButton": "Smart button",
            "unknown": "Unknown",
        },
        "portalMetrics": {
            "j_style": [
                "heartRate", "bloodPressure", "spo2", "skinTemperatureC", "hrv", "steps",
                "battery", "calories", "distance", "charging", "activity", "sleep",
            ],
            "bio_ev": [
                "briefTemperature", "briefHumidity", "sensorTemperature", "remainingBattery",
                "positionForwardBackward", "positionLeftRight", "positionRotation", "activityStatus",
                "nh3DensityPpm", "fallDetected", "minG", "impactG", "lowGDurationMs",
                "impactAfterLowGMs", "pitchDelta", "rollDelta", "settleDelayMs", "settledMeanG",
                "settledStdG", "settledPitch", "settledRoll",
            ],
            "brief": [
                "briefTemperature", "briefHumidity", "sensorTemperature", "remainingBattery",
                "positionForwardBackward", "positionLeftRight", "positionRotation", "activityStatus",
                "nh3DensityPpm", "fallDetected", "minG", "impactG", "lowGDurationMs",
                "impactAfterLowGMs", "pitchDelta", "rollDelta", "settleDelayMs", "settledMeanG",
                "settledStdG", "settledPitch", "settledRoll",
            ],
            "homey": [
                "measure_temperature", "measure_humidity", "measure_battery", "alarm_motion",
                "alarm_contact", "alarm_smoke", "alarm_heat", "alarm_water", "alarm_tamper",
                "alarm_generic", "measure_luminance", "measure_pressure", "measure_co2",
                "measure_pm25", "measure_tvoc", "measure_noise", "measure_gust_strength",
                "measure_wind_strength", "measure_ultraviolet", "measure_gust_angle",
                "measure_wind_angle", "measure_rain",
            ],
        },
        "portalMetricsPendingHenry": False,
        "futureActionTypes": ["external_integration"],
    }


@router.post("/trigger-libraries/approved", response_model=None)
async def approve_command(
    payload: ApproveIn,
    db: AsyncSession = Depends(get_db),
    _user: CurrentUser = Depends(require_root),
) -> dict[str, Any]:
    try:
        return await add_approved_command(db, payload.integration, payload.commandName)
    except ValueError as exc:
        raise _bad(exc) from exc


@router.get("/trigger-libraries/history/executions", response_model=None)
async def trigger_history(
    limit: int = Query(default=50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    _user: CurrentUser = Depends(require_root),
) -> dict[str, Any]:
    items = await list_history(db, limit=limit)
    return {"list": items, "total": len(items)}


@router.get("/trigger-libraries", response_model=None)
async def list_trigger_libraries(
    q: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    _user: CurrentUser = Depends(get_current_user),
) -> dict[str, Any]:
    items = await list_libraries(db, query=q)
    return {"list": items, "total": len(items)}


@router.post("/trigger-libraries", response_model=None)
async def create_trigger_library(
    payload: LibraryIn,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(require_root),
) -> dict[str, Any]:
    _ = user
    try:
        return await create_library(db, payload.model_dump())
    except ValueError as exc:
        raise _bad(exc) from exc


@router.get("/trigger-libraries/{library_id}", response_model=None)
async def get_trigger_library(
    library_id: int,
    db: AsyncSession = Depends(get_db),
    _user: CurrentUser = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        return await library_detail(db, library_id)
    except KeyError as exc:
        raise APIException(404, "library not found") from exc


@router.put("/trigger-libraries/{library_id}", response_model=None)
async def update_trigger_library(
    library_id: int,
    payload: LibraryPatch,
    db: AsyncSession = Depends(get_db),
    _user: CurrentUser = Depends(require_root),
) -> dict[str, Any]:
    try:
        data = {k: v for k, v in payload.model_dump().items() if v is not None}
        return await update_library(db, library_id, data)
    except KeyError as exc:
        raise APIException(404, "library not found") from exc
    except ValueError as exc:
        raise _bad(exc) from exc


@router.post("/trigger-libraries/{library_id}/duplicate", response_model=None)
async def duplicate_trigger_library(
    library_id: int,
    db: AsyncSession = Depends(get_db),
    _user: CurrentUser = Depends(require_root),
) -> dict[str, Any]:
    try:
        return await duplicate_library(db, library_id)
    except KeyError as exc:
        raise APIException(404, "library not found") from exc


@router.delete("/trigger-libraries/{library_id}", response_model=None)
async def delete_trigger_library(
    library_id: int,
    confirm: bool = Query(default=False),
    db: AsyncSession = Depends(get_db),
    _user: CurrentUser = Depends(require_root),
) -> dict[str, Any]:
    try:
        return await delete_library(db, library_id, confirm=confirm)
    except KeyError as exc:
        raise APIException(404, "library not found") from exc
    except ValueError as exc:
        raise _bad(exc) from exc


@router.post("/trigger-libraries/{library_id}/triggers", response_model=None)
async def create_library_trigger(
    library_id: int,
    payload: TriggerIn,
    db: AsyncSession = Depends(get_db),
    _user: CurrentUser = Depends(require_root),
) -> dict[str, Any]:
    try:
        return await create_library_item(db, library_id, payload.model_dump())
    except KeyError as exc:
        raise APIException(404, "library not found") from exc
    except ValueError as exc:
        raise _bad(exc) from exc


@router.put("/trigger-libraries/{library_id}/triggers/{item_id}", response_model=None)
async def update_library_trigger(
    library_id: int,
    item_id: int,
    payload: TriggerPatch,
    db: AsyncSession = Depends(get_db),
    _user: CurrentUser = Depends(require_root),
) -> dict[str, Any]:
    try:
        data = {k: v for k, v in payload.model_dump().items() if v is not None}
        return await update_library_item(db, library_id, item_id, data)
    except KeyError as exc:
        raise APIException(404, "trigger not found") from exc
    except ValueError as exc:
        raise _bad(exc) from exc


@router.delete("/trigger-libraries/{library_id}/triggers/{item_id}", response_model=None)
async def delete_library_trigger(
    library_id: int,
    item_id: int,
    db: AsyncSession = Depends(get_db),
    _user: CurrentUser = Depends(require_root),
) -> dict[str, Any]:
    try:
        await delete_library_item(db, library_id, item_id)
    except KeyError as exc:
        raise APIException(404, "trigger not found") from exc
    return {"deleted": True, "id": item_id}


@router.post("/trigger-libraries/{library_id}/assign", response_model=None)
async def assign_trigger_library(
    library_id: int,
    payload: AssignIn,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> dict[str, Any]:
    _require_admin(user)
    await assert_can_access_agent(db, user, payload.agentId)
    try:
        return await assign_library(db, library_id, payload.agentId)
    except KeyError as exc:
        raise APIException(404, "library not found") from exc
    except ValueError as exc:
        raise _bad(exc) from exc


@router.post("/trigger-libraries/{library_id}/copy", response_model=None)
async def copy_trigger_library(
    library_id: int,
    payload: AssignIn,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> dict[str, Any]:
    _require_admin(user)
    await assert_can_access_agent(db, user, payload.agentId)
    try:
        return await copy_library(db, library_id, payload.agentId)
    except KeyError as exc:
        raise APIException(404, "library not found") from exc
    except ValueError as exc:
        raise _bad(exc) from exc


@router.post("/trigger-libraries/{library_id}/unassign", response_model=None)
async def unassign_trigger_library(
    library_id: int,
    payload: AssignIn,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> dict[str, Any]:
    _require_admin(user)
    await assert_can_access_agent(db, user, payload.agentId)
    try:
        return await unassign_library(db, library_id, payload.agentId)
    except KeyError as exc:
        raise APIException(404, "assignment not found") from exc


@router.post("/trigger-libraries/{library_id}/review", response_model=None)
async def review_trigger_library(
    library_id: int,
    payload: AssignIn,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> dict[str, Any]:
    _require_admin(user)
    await assert_can_access_agent(db, user, payload.agentId)
    try:
        return await review_assignment(db, library_id, payload.agentId)
    except KeyError as exc:
        raise APIException(404, "assignment not found") from exc


@router.put("/trigger-libraries/{library_id}/assignments/{agent_id}", response_model=None)
async def enable_assignment(
    library_id: int,
    agent_id: str,
    payload: EnabledIn,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> dict[str, Any]:
    _require_admin(user)
    await assert_can_access_agent(db, user, agent_id)
    try:
        return await set_assignment_enabled(db, library_id, agent_id, payload.enabled)
    except KeyError as exc:
        raise APIException(404, "assignment not found") from exc


@router.get("/agent/{agent_id}/triggers", response_model=None)
async def get_agent_triggers(
    agent_id: str,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> dict[str, Any]:
    await assert_can_access_agent(db, user, agent_id)
    return await agent_trigger_section(db, agent_id)


@router.put("/agent/{agent_id}/triggers/libraries/{library_id}/items/{item_id}", response_model=None)
async def override_assigned_trigger(
    agent_id: str,
    library_id: int,
    item_id: int,
    payload: TriggerPatch,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> dict[str, Any]:
    _require_admin(user)
    await assert_can_access_agent(db, user, agent_id)
    try:
        data = {k: v for k, v in payload.model_dump().items() if v is not None}
        return await save_override(db, agent_id, library_id, item_id, data)
    except KeyError as exc:
        raise APIException(404, "assignment not found") from exc
    except ValueError as exc:
        raise _bad(exc) from exc


@router.post("/agent/{agent_id}/triggers/test", response_model=None)
async def test_agent_triggers(
    agent_id: str,
    payload: TestIn,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> dict[str, Any]:
    await assert_can_access_agent(db, user, agent_id)
    from ..conversation_triggers import evaluate_conversation_turn

    return await evaluate_conversation_turn(
        db,
        utterance=payload.utterance,
        agent_id=agent_id,
        session_id=payload.sessionId,
        device_mac=payload.deviceMac,
        source="admin_test",
        dry_run=payload.dryRun,
        execute=True,
        message_id=payload.messageId,
        session_connected=payload.sessionConnected,
    )


@router.post("/agent/{agent_id}/triggers", response_model=None)
async def create_agent_owned_trigger(
    agent_id: str,
    payload: TriggerIn,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> dict[str, Any]:
    _require_admin(user)
    await assert_can_access_agent(db, user, agent_id)
    try:
        return await create_agent_trigger(db, agent_id, payload.model_dump())
    except ValueError as exc:
        raise _bad(exc) from exc


@router.put("/agent/{agent_id}/triggers/{trigger_id}", response_model=None)
async def update_agent_owned_trigger(
    agent_id: str,
    trigger_id: int,
    payload: TriggerPatch,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> dict[str, Any]:
    _require_admin(user)
    await assert_can_access_agent(db, user, agent_id)
    try:
        data = {k: v for k, v in payload.model_dump().items() if v is not None}
        return await update_agent_trigger(db, agent_id, trigger_id, data)
    except KeyError as exc:
        raise APIException(404, "trigger not found") from exc
    except ValueError as exc:
        raise _bad(exc) from exc


@router.delete("/agent/{agent_id}/triggers/{trigger_id}", response_model=None)
async def delete_agent_owned_trigger(
    agent_id: str,
    trigger_id: int,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> dict[str, Any]:
    _require_admin(user)
    await assert_can_access_agent(db, user, agent_id)
    try:
        await delete_agent_trigger(db, agent_id, trigger_id)
    except KeyError as exc:
        raise APIException(404, "trigger not found") from exc
    return {"deleted": True, "id": trigger_id}


@router.post(
    "/internal/command-triggers/evaluate",
    response_model=None,
    dependencies=[Depends(require_internal_token)],
)
async def internal_evaluate_trigger(
    payload: VoiceIn,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    from ..conversation_triggers import evaluate_conversation_turn

    return await evaluate_conversation_turn(
        db,
        utterance=payload.utterance,
        agent_id=payload.agentId,
        session_id=payload.sessionId,
        device_mac=payload.deviceMac,
        source="voice",
        dry_run=bool(payload.previewOnly),
        execute=not bool(payload.previewOnly),
        message_id=payload.messageId,
        session_connected=payload.sessionConnected,
        preview_only=bool(payload.previewOnly),
    )


class PortalSpeechDeliveredIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agentId: str = Field(min_length=1, max_length=32)
    requestId: str = Field(min_length=1, max_length=64)
    sessionId: str | None = Field(default=None, max_length=80)


@router.post(
    "/internal/portal-information/speech-delivered",
    response_model=None,
    dependencies=[Depends(require_internal_token)],
)
async def internal_portal_speech_delivered(
    payload: PortalSpeechDeliveredIn,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    from ..portal_information_request import mark_portal_speech_delivered

    result = await mark_portal_speech_delivered(
        db,
        request_id=payload.requestId,
        agent_id=payload.agentId,
        session_id=payload.sessionId,
    )
    await db.commit()
    return result


class ConversationTurnIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    utterance: str = Field(min_length=1, max_length=1024)
    agentId: str = Field(min_length=1, max_length=32)
    sessionId: str | None = Field(default=None, max_length=80)
    deviceMac: str | None = Field(default=None, max_length=32)
    messageId: int | None = None
    sessionConnected: bool = True
    agentType: str | None = Field(default=None, max_length=16)


@router.post(
    "/internal/conversation/turn",
    response_model=None,
    dependencies=[Depends(require_internal_token)],
)
async def internal_conversation_turn(
    payload: ConversationTurnIn,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    from ..conversation_triggers import evaluate_conversation_turn

    return await evaluate_conversation_turn(
        db,
        utterance=payload.utterance,
        agent_id=payload.agentId,
        session_id=payload.sessionId,
        device_mac=payload.deviceMac,
        source="conversation",
        dry_run=False,
        execute=True,
        message_id=payload.messageId,
        agent_type=payload.agentType,
        session_connected=payload.sessionConnected,
    )
