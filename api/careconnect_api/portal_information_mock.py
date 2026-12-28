"""Reusable mock BridgingCare adapter for Portal information requests.

Live Portal POST stays disabled. Synthetic data only. No live resident facts.
Supported types: latest_sensor_measurement and caregiver_assignment.
"""
from __future__ import annotations

import asyncio
import json
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any

from .portal_information_metrics import SUPPORTED_INFORMATION_TYPES

# Test harness controls. Production code leaves these at defaults.
MOCK_MODE = "ok"
MOCK_DELAY_S = 0.0
MOCK_RAW_BODY: str | None = None

# Synthetic residents. Keys are BridgingCare accountId + clientId from the
# verified map, never Nexus organization id and never a model-supplied id.
SYNTHETIC_FACTS: dict[tuple[str, str], dict[str, Any]] = {
    (
        "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
    ): {
        "caregiver_assignment": {
            "facts": {
                "caregivers": ["Alex Rivera"],
                "recordedAt": "2026-12-28T14:00:00Z",
            }
        },
        "metrics": {
            ("jstyle", "heartRate"): {
                "value": 72,
                "unit": "bpm",
                "recordedAt": "2026-12-28T15:30:00Z",
            },
            ("jstyle", "bloodPressure"): {
                "systolic": 120,
                "diastolic": 80,
                "value": "120/80",
                "unit": "mmHg",
                "recordedAt": "2026-12-28T15:30:00Z",
            },
            ("jstyle", "spo2"): {
                "value": 97,
                "unit": "%",
                "recordedAt": "2026-12-28T15:30:00Z",
            },
            ("jstyle", "skinTemperature"): {
                "value": 36.5,
                "unit": "°C",
                "recordedAt": "2026-12-28T15:30:00Z",
            },
            ("jstyle", "hrv"): {
                "value": 45,
                "unit": "ms",
                "recordedAt": "2026-12-28T15:30:00Z",
            },
            ("jstyle", "steps"): {
                "value": 1250,
                "unit": "steps",
                "recordedAt": "2026-12-28T15:30:00Z",
            },
            ("jstyle", "activity"): {
                "value": "walk",
                "recordedAt": "2026-12-28T15:00:00Z",
            },
            ("bio_ev", "briefTemperature"): {
                "value": 98.1,
                "unit": "°F",
                "recordedAt": "2026-12-28T15:10:00Z",
            },
            ("homey", "measurement"): {
                "value": 21.4,
                "unit": "°C",
                "recordedAt": "2026-12-28T15:05:00Z",
            },
            ("homey", "activity"): {
                "value": "motion",
                "recordedAt": "2026-12-28T15:05:00Z",
            },
        },
    },
    (
        "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
        "dddddddd-dddd-4ddd-8ddd-dddddddddddd",
    ): {
        "caregiver_assignment": {
            "facts": {
                "caregivers": ["Jordan Lee"],
                "recordedAt": "2026-12-28T14:00:00Z",
            }
        },
        "metrics": {
            ("jstyle", "heartRate"): {
                "value": 68,
                "unit": "bpm",
                "recordedAt": "2026-12-28T16:00:00Z",
            },
            ("jstyle", "bloodPressure"): {
                "systolic": 118,
                "diastolic": 76,
                "value": "118/76",
                "unit": "mmHg",
                "recordedAt": "2026-12-28T16:00:00Z",
            },
        },
    },
}


def reset_mock() -> None:
    global MOCK_MODE, MOCK_DELAY_S, MOCK_RAW_BODY
    MOCK_MODE = "ok"
    MOCK_DELAY_S = 0.0
    MOCK_RAW_BODY = None


def set_mock_mode(mode: str, *, delay_s: float = 0.0, raw_body: str | None = None) -> None:
    global MOCK_MODE, MOCK_DELAY_S, MOCK_RAW_BODY
    MOCK_MODE = mode
    MOCK_DELAY_S = delay_s
    MOCK_RAW_BODY = raw_body


def _now_z() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def build_success_response(request: dict[str, Any], facts: dict[str, Any]) -> dict[str, Any]:
    body = {
        "schemaVersion": "1.0",
        "requestId": request["requestId"],
        "correlationId": request["correlationId"],
        "accountId": request["accountId"],
        "clientId": request["clientId"],
        "informationType": request["informationType"],
        "status": "ok",
        "generatedAt": _now_z(),
        "spoken": "",
        "facts": deepcopy(facts),
        "error": None,
    }
    if request.get("metric"):
        body["metric"] = request["metric"]
        body["facts"]["metric"] = request["metric"]
    if request.get("sensorType"):
        body["sensorType"] = request["sensorType"]
    return body


def _unavailable(request: dict[str, Any]) -> dict[str, Any]:
    return {
        "schemaVersion": "1.0",
        "requestId": request.get("requestId"),
        "correlationId": request.get("correlationId"),
        "accountId": request.get("accountId"),
        "clientId": request.get("clientId"),
        "informationType": request.get("informationType"),
        "status": "unavailable",
        "generatedAt": _now_z(),
        "spoken": "",
        "facts": {},
        "error": {"code": "unavailable", "message": "Portal information is unavailable."},
    }


async def mock_portal_information(request: dict[str, Any]) -> tuple[int | None, Any, str | None]:
    """Return ``(http_status, body_or_raw, error)``. Never opens a network socket."""
    if MOCK_DELAY_S > 0:
        await asyncio.sleep(MOCK_DELAY_S)
    mode = MOCK_MODE
    if mode == "unavailable":
        return None, {}, "unavailable"
    if mode == "disconnect":
        return None, {}, "disconnect"
    if mode == "timeout":
        return None, {}, "timeout"
    if mode == "unauthorized":
        return 401, {"error": {"code": "unauthorized", "message": "unauthorized"}}, "http_401"
    if mode == "rate_limited":
        return 429, {"error": {"code": "rate_limited", "message": "rate limited"}}, "rate_limited"
    if mode == "invalid_json":
        return 200, MOCK_RAW_BODY or "not-json", None
    if mode == "bad_correlation":
        body = build_success_response(request, {"value": 72, "unit": "bpm", "recordedAt": "2026-12-28T15:30:00Z"})
        body["correlationId"] = "corr-mismatch"
        return 200, body, None
    if mode == "wrong_resident":
        body = build_success_response(request, {"value": 72, "unit": "bpm", "recordedAt": "2026-12-28T15:30:00Z"})
        body["clientId"] = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"
        return 200, body, None
    if mode == "wrong_metric":
        body = build_success_response(request, {"value": 72, "unit": "bpm", "recordedAt": "2026-12-28T15:30:00Z"})
        body["metric"] = "spo2"
        return 200, body, None
    if mode == "expired":
        body = build_success_response(request, {"value": 72, "unit": "bpm", "recordedAt": "2026-12-28T15:30:00Z"})
        body["generatedAt"] = "2020-01-01T00:00:00Z"
        return 200, body, None
    if mode == "duplicate":
        body = build_success_response(request, {"value": 72, "unit": "bpm", "recordedAt": "2026-12-28T15:30:00Z"})
        return 200, body, None

    info_type = str(request.get("informationType") or "")
    if info_type not in SUPPORTED_INFORMATION_TYPES:
        return 200, _unavailable(request), None
    key = (str(request.get("accountId") or ""), str(request.get("clientId") or ""))
    catalog = SYNTHETIC_FACTS.get(key) or {}
    facts: dict[str, Any] | None = None
    if info_type == "caregiver_assignment":
        entry = catalog.get("caregiver_assignment") or {}
        facts = entry.get("facts") if isinstance(entry, dict) else None
    else:
        metric_key = (str(request.get("sensorType") or ""), str(request.get("metric") or ""))
        facts = (catalog.get("metrics") or {}).get(metric_key)
    if not facts:
        return 200, _unavailable(request), None
    if MOCK_RAW_BODY is not None:
        return 200, MOCK_RAW_BODY, None
    return 200, build_success_response(request, facts), None


def parse_adapter_body(body: Any) -> tuple[dict[str, Any] | None, str | None]:
    if isinstance(body, dict):
        return body, None
    if isinstance(body, str):
        try:
            parsed = json.loads(body)
        except json.JSONDecodeError:
            return None, "invalid_json"
        if isinstance(parsed, dict):
            return parsed, None
        return None, "invalid_json"
    return None, "invalid_json"
