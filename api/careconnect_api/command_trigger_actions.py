"""Structured trigger actions. Administrators send fields; this module builds payloads."""
from __future__ import annotations

import json
from typing import Any

from .command_trigger import INTEGRATION_REVEL, parse_arguments
from .portal_information_metrics import (
    PERIODS,
    SUPPORTED_INFORMATION_TYPES,
    normalize_portal_selectors,
    normalize_request_mode,
)
from .trigger_command_payload import default_trigger_arguments

LIBRARY_DEVICE = "device_interaction"
LIBRARY_CARE = "care_wellness"
LIBRARY_TYPES = (LIBRARY_DEVICE, LIBRARY_CARE)

ACTION_SPOKEN = "spoken_response"
ACTION_DEVICE = "device_command"
ACTION_ASSESSMENT = "care_wellness_assessment"
ACTION_NOTIFY = "caregiver_notification"
ACTION_PORTAL = "portal_information"
ACTION_PORTAL_REQUEST = "portal_information_request"
ACTION_TYPES = (
    ACTION_SPOKEN,
    ACTION_DEVICE,
    ACTION_ASSESSMENT,
    ACTION_NOTIFY,
    ACTION_PORTAL,
    ACTION_PORTAL_REQUEST,
)
FUTURE_ACTION_TYPES = ("external_integration",)

SEVERITY_RANK = {"low": 1, "moderate": 2, "elevated": 3, "urgent": 4}
CONDITIONS = ("always", "after_assessment", "min_severity")

DEVICE_ACTIONS = {ACTION_SPOKEN, ACTION_DEVICE}
CARE_ACTIONS = {ACTION_SPOKEN, ACTION_ASSESSMENT, ACTION_NOTIFY, ACTION_PORTAL, ACTION_PORTAL_REQUEST}
PROVISIONAL_INFORMATION_TYPES = SUPPORTED_INFORMATION_TYPES


def parse_library_type(raw: Any) -> str:
    value = str(raw or LIBRARY_DEVICE).strip() or LIBRARY_DEVICE
    if value not in LIBRARY_TYPES:
        raise ValueError("library type must be device_interaction or care_wellness")
    return value


def allowed_actions(library_type: str) -> set[str]:
    if library_type == LIBRARY_CARE:
        return set(CARE_ACTIONS)
    return set(DEVICE_ACTIONS)


def _text(raw: Any, limit: int) -> str:
    return str(raw or "").strip()[:limit]


def synthesize_actions(item: dict[str, Any]) -> list[dict[str, Any]]:
    """Build actions from stored actions or from the legacy Revel columns."""
    raw = item.get("actions")
    if isinstance(raw, list) and raw:
        return [dict(action) for action in raw if isinstance(action, dict)]
    actions: list[dict[str, Any]] = []
    spoken = _text(item.get("spokenResponse"), 240)
    if spoken:
        actions.append(
            {
                "type": ACTION_SPOKEN,
                "order": 10,
                "condition": "always",
                "text": spoken,
            }
        )
    command = _text(item.get("commandName"), 64)
    if command and command not in {"none", "care_wellness"}:
        actions.append(
            {
                "type": ACTION_DEVICE,
                "order": 20,
                "condition": "always",
                "commandName": command,
                "arguments": item.get("arguments") if isinstance(item.get("arguments"), dict) else {},
            }
        )
    return actions


def _device_arguments(command: str, action: dict[str, Any]) -> dict[str, Any]:
    if "arguments" in action and action.get("arguments") not in (None, ""):
        payload = parse_arguments(action.get("arguments"))
    else:
        payload = default_trigger_arguments(command)
    if action.get("messageText") is not None:
        payload = dict(payload)
        payload["v"] = payload.get("v", 1)
        payload["text"] = _text(action.get("messageText"), 240)
    if action.get("mediaId") is not None:
        payload = dict(payload)
        payload["v"] = payload.get("v", 1)
        payload["mediaId"] = _text(action.get("mediaId"), 80)
    return payload


def normalize_actions(
    raw_actions: Any,
    *,
    library_type: str,
    legacy: dict[str, Any],
    allowed_commands: list[str],
) -> list[dict[str, Any]]:
    library_type = parse_library_type(library_type)
    allowed = allowed_actions(library_type)
    source = raw_actions if isinstance(raw_actions, list) and raw_actions else synthesize_actions(legacy)
    if not source:
        raise ValueError("at least one action is required")
    cleaned: list[dict[str, Any]] = []
    seen_orders: set[int] = set()
    for index, raw in enumerate(source):
        if not isinstance(raw, dict):
            raise ValueError("each action must be an object")
        action_type = _text(raw.get("type") or raw.get("actionType"), 32)
        if action_type in FUTURE_ACTION_TYPES:
            raise ValueError("external integrations are not available yet")
        if action_type not in ACTION_TYPES:
            raise ValueError("unknown action type")
        if action_type not in allowed:
            raise ValueError(f"{action_type} is not allowed on a {library_type} library")
        order = int(raw.get("order") if raw.get("order") is not None else (index + 1) * 10)
        if order in seen_orders:
            raise ValueError("action order must be unique")
        seen_orders.add(order)
        condition = _text(raw.get("condition") or "always", 32) or "always"
        if condition not in CONDITIONS:
            raise ValueError("condition must be always, after_assessment, or min_severity")
        action: dict[str, Any] = {
            "type": action_type,
            "order": order,
            "condition": condition,
        }
        if condition == "min_severity":
            severity = _text(raw.get("minSeverity") or "elevated", 16).lower()
            if severity not in SEVERITY_RANK:
                raise ValueError("severity must be low, moderate, elevated, or urgent")
            action["minSeverity"] = severity
        if action_type == ACTION_SPOKEN:
            text = _text(raw.get("text") or legacy.get("spokenResponse"), 240)
            if not text:
                raise ValueError("spoken response is required")
            action["text"] = text
        elif action_type == ACTION_DEVICE:
            command = _text(raw.get("commandName") or legacy.get("commandName"), 64)
            if command not in allowed_commands:
                raise ValueError("command is not on the approved list")
            action["commandName"] = command
            action["arguments"] = _device_arguments(command, {**legacy, **raw})
            if raw.get("messageText") is not None:
                action["messageText"] = _text(raw.get("messageText"), 240)
            if raw.get("mediaId") is not None:
                action["mediaId"] = _text(raw.get("mediaId"), 80)
        elif action_type == ACTION_ASSESSMENT:
            action["runAssessment"] = bool(raw.get("runAssessment", True))
        elif action_type == ACTION_NOTIFY:
            message = _text(raw.get("message"), 240)
            if not message:
                raise ValueError("notification message is required")
            severity = _text(raw.get("severity") or "elevated", 16).lower()
            if severity not in SEVERITY_RANK:
                raise ValueError("severity must be low, moderate, elevated, or urgent")
            action["message"] = message
            action["severity"] = severity
            action["simulate"] = True
            if condition == "always" and any(item.get("type") == ACTION_ASSESSMENT for item in source if isinstance(item, dict)):
                action["condition"] = "after_assessment"
        elif action_type == ACTION_PORTAL:
            ids = raw.get("knowledgeBaseIds") or []
            if isinstance(ids, str):
                ids = [part.strip() for part in ids.split(",") if part.strip()]
            clean_ids = []
            for item in ids:
                try:
                    value = int(item)
                except (TypeError, ValueError) as exc:
                    raise ValueError("knowledge base id is invalid") from exc
                if value > 0 and value not in clean_ids:
                    clean_ids.append(value)
            action["knowledgeBaseIds"] = clean_ids
            action["question"] = _text(raw.get("question"), 240)
        elif action_type == ACTION_PORTAL_REQUEST:
            selectors = normalize_portal_selectors(
                information_type=raw.get("informationType") or raw.get("information_type"),
                metric=raw.get("metric"),
                sensor_type=raw.get("sensorType") or raw.get("sensor_type"),
                registered_device_id=raw.get("registeredDeviceId") or raw.get("registered_device_id"),
                device_id=raw.get("deviceId") or raw.get("device_id"),
            )
            action["informationType"] = selectors["informationType"]
            request_mode = normalize_request_mode(raw.get("requestMode") or raw.get("request_mode"))
            if request_mode == "conversational":
                action["requestMode"] = "conversational"
            if selectors.get("metric"):
                action["metric"] = selectors["metric"]
            if selectors.get("sensorType"):
                action["sensorType"] = selectors["sensorType"]
            if selectors.get("registeredDeviceId"):
                action["registeredDeviceId"] = selectors["registeredDeviceId"]
            if request_mode == "conversational":
                if "includeLatest" in raw or "include_latest" in raw:
                    action["includeLatest"] = bool(raw.get("includeLatest", raw.get("include_latest")))
                period = str(raw.get("period") or "").strip()
                if period:
                    if period not in PERIODS:
                        raise ValueError("period is not a supported conversational window")
                    action["period"] = period
                period_from = str(raw.get("periodFrom") or raw.get("period_from") or "").strip()
                period_to = str(raw.get("periodTo") or raw.get("period_to") or "").strip()
                if period_from or period_to:
                    if not period_from or not period_to:
                        raise ValueError("periodFrom and periodTo must be configured together")
                    action["periodFrom"] = period_from
                    action["periodTo"] = period_to
        cleaned.append(action)
    cleaned.sort(key=lambda item: int(item["order"]))
    if library_type == LIBRARY_CARE and not any(
        item["type"] in {ACTION_ASSESSMENT, ACTION_PORTAL_REQUEST} for item in cleaned
    ):
        raise ValueError("a Care & Wellness trigger needs an assessment action or a Portal information request")
    if library_type == LIBRARY_DEVICE and not any(item["type"] == ACTION_DEVICE for item in cleaned):
        raise ValueError("a Device Interaction trigger needs a device command")
    assessment_orders = [int(item["order"]) for item in cleaned if item["type"] == ACTION_ASSESSMENT]
    for item in cleaned:
        if item["type"] != ACTION_NOTIFY:
            continue
        if item.get("condition") in {"after_assessment", "min_severity"}:
            if not assessment_orders or min(assessment_orders) >= int(item["order"]):
                raise ValueError("a notification that depends on an assessment must run after the assessment")
    return cleaned


def legacy_fields_from_actions(actions: list[dict[str, Any]], library_type: str) -> dict[str, Any]:
    spoken = next((item.get("text") for item in actions if item.get("type") == ACTION_SPOKEN), None)
    device = next((item for item in actions if item.get("type") == ACTION_DEVICE), None)
    if device:
        return {
            "integration": INTEGRATION_REVEL,
            "commandName": device["commandName"],
            "arguments": device.get("arguments") or {},
            "spokenResponse": spoken,
        }
    return {
        "integration": LIBRARY_CARE if library_type == LIBRARY_CARE else INTEGRATION_REVEL,
        "commandName": "care_wellness" if library_type == LIBRARY_CARE else "none",
        "arguments": {},
        "spokenResponse": spoken,
    }


def dump_actions(actions: list[dict[str, Any]]) -> str:
    return json.dumps(actions, separators=(",", ":"))


def load_actions(raw: str | None, item: dict[str, Any]) -> list[dict[str, Any]]:
    if raw:
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, list) and parsed:
            return [dict(action) for action in parsed if isinstance(action, dict)]
    return synthesize_actions(item)
