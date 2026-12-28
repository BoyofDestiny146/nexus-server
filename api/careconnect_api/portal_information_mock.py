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

from .portal_information_metrics import (
    SUPPORTED_INFORMATION_TYPES,
    UNSUPPORTED_PORTAL_TYPES,
    sensor_type_matches_device,
)

# Test harness controls. Production code leaves these at defaults.
MOCK_MODE = "ok"
MOCK_DELAY_S = 0.0
MOCK_RAW_BODY: str | None = None

ACCOUNT_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
CLIENT_A = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
ACCOUNT_B = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
CLIENT_B = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"


def _fact(
    metric: str,
    *,
    value: Any = None,
    unit: str,
    recorded_at: str,
    device_type: str,
    registered_device_id: str,
    freshness: str = "current",
    systolic: int | None = None,
    diastolic: int | None = None,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "metric": metric,
        "unit": unit,
        "recordedAt": recorded_at,
        "freshness": freshness,
        "deviceType": device_type,
        "registeredDeviceId": registered_device_id,
        "source": "recorded",
    }
    if metric == "bloodPressure":
        row["systolic"] = systolic
        row["diastolic"] = diastolic
    else:
        row["value"] = value
    return row


# Synthetic residents. Keys are BridgingCare accountId + clientId from the
# verified map, never Nexus organization id and never a model-supplied id.
SYNTHETIC_FACTS: dict[tuple[str, str], dict[str, Any]] = {
    (ACCOUNT_A, CLIENT_A): {
        "caregiver_assignment": {
            "facts": {
                "caregivers": [
                    {"personId": "person-synth-1", "displayName": "Alex Rivera"},
                ],
                "assignment": "assigned",
            }
        },
        "metrics": {
            ("j_style", "heartRate"): _fact(
                "heartRate",
                value=72,
                unit="bpm",
                recorded_at="2026-12-28T15:30:00Z",
                device_type="j_style",
                registered_device_id="SYNTH-JSTYLE-1",
            ),
            ("j_style", "bloodPressure"): _fact(
                "bloodPressure",
                unit="mmHg",
                recorded_at="2026-12-28T15:30:00Z",
                device_type="j_style",
                registered_device_id="SYNTH-JSTYLE-1",
                systolic=120,
                diastolic=80,
            ),
            ("j_style", "spo2"): _fact(
                "spo2",
                value=97,
                unit="%",
                recorded_at="2026-12-28T15:30:00Z",
                device_type="j_style",
                registered_device_id="SYNTH-JSTYLE-1",
            ),
            ("j_style", "skinTemperatureC"): _fact(
                "skinTemperatureC",
                value=36.5,
                unit="°C",
                recorded_at="2026-12-28T15:30:00Z",
                device_type="j_style",
                registered_device_id="SYNTH-JSTYLE-1",
            ),
            ("j_style", "hrv"): _fact(
                "hrv",
                value=45,
                unit="ms",
                recorded_at="2026-12-28T15:30:00Z",
                device_type="j_style",
                registered_device_id="SYNTH-JSTYLE-1",
            ),
            ("j_style", "steps"): _fact(
                "steps",
                value=1250,
                unit="steps",
                recorded_at="2026-12-28T15:30:00Z",
                device_type="j_style",
                registered_device_id="SYNTH-JSTYLE-1",
            ),
            ("j_style", "activity"): _fact(
                "activity",
                value=820,
                unit="steps",
                recorded_at="2026-12-28T15:00:00Z",
                device_type="j_style",
                registered_device_id="SYNTH-JSTYLE-1",
            ),
            ("j_style", "sleep"): _fact(
                "sleep",
                value=6,
                unit="recorded",
                recorded_at="2026-12-28T12:00:00Z",
                device_type="j_style",
                registered_device_id="SYNTH-JSTYLE-1",
            ),
            ("bio_ev", "briefTemperature"): _fact(
                "briefTemperature",
                value=98.1,
                unit="°F",
                recorded_at="2026-12-28T15:10:00Z",
                device_type="bio_ev",
                registered_device_id="SYNTH-BRIEF-1",
            ),
            ("bio_ev", "briefHumidity"): _fact(
                "briefHumidity",
                value=61,
                unit="%",
                recorded_at="2026-12-28T15:10:00Z",
                device_type="bio_ev",
                registered_device_id="SYNTH-BRIEF-1",
            ),
            ("bio_ev", "fallDetected"): _fact(
                "fallDetected",
                value=0,
                unit="recorded",
                recorded_at="2026-12-28T15:10:00Z",
                device_type="bio_ev",
                registered_device_id="SYNTH-BRIEF-1",
            ),
            ("homey", "measure_temperature"): _fact(
                "measure_temperature",
                value=21.4,
                unit="°C",
                recorded_at="2026-12-28T15:05:00Z",
                device_type="homey",
                registered_device_id="homey:cloud-synth:sensor:temp-1",
            ),
            ("homey", "alarm_motion"): _fact(
                "alarm_motion",
                value=False,
                unit="state",
                recorded_at="2026-12-28T15:05:00Z",
                device_type="motionDetector",
                registered_device_id="homey:cloud-synth:sensor:motion-1",
            ),
            ("homey", "measure_battery"): _fact(
                "measure_battery",
                value=88,
                unit="%",
                recorded_at="2026-12-28T15:05:00Z",
                device_type="homey",
                registered_device_id="homey:cloud-synth:sensor:motion-1",
            ),
        },
    },
    (ACCOUNT_B, CLIENT_B): {
        "caregiver_assignment": {
            "facts": {
                "caregivers": [
                    {"personId": "person-synth-2", "displayName": "Jordan Lee"},
                ],
                "assignment": "assigned",
            }
        },
        "metrics": {
            ("j_style", "heartRate"): _fact(
                "heartRate",
                value=68,
                unit="bpm",
                recorded_at="2026-12-28T16:00:00Z",
                device_type="j_style",
                registered_device_id="SYNTH-JSTYLE-B",
            ),
            ("j_style", "bloodPressure"): _fact(
                "bloodPressure",
                unit="mmHg",
                recorded_at="2026-12-28T16:00:00Z",
                device_type="j_style",
                registered_device_id="SYNTH-JSTYLE-B",
                systolic=118,
                diastolic=76,
            ),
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
    return {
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


def _envelope(request: dict[str, Any], status: str, *, error_code: str, facts: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "schemaVersion": "1.0",
        "requestId": request.get("requestId"),
        "correlationId": request.get("correlationId"),
        "accountId": request.get("accountId"),
        "clientId": request.get("clientId"),
        "informationType": request.get("informationType"),
        "status": status,
        "generatedAt": _now_z(),
        "spoken": "",
        "facts": facts or {},
        "error": {"code": error_code, "message": "Portal information is unavailable."},
    }


def _unavailable(request: dict[str, Any]) -> dict[str, Any]:
    return _envelope(request, "unavailable", error_code="unavailable")


def _select_metric_fact(catalog: dict[str, Any], request: dict[str, Any]) -> dict[str, Any] | None:
    metrics = catalog.get("metrics") or {}
    wanted_metric = str(request.get("metric") or "")
    wanted_sensor = str(request.get("sensorType") or "")
    wanted_device = str(request.get("registeredDeviceId") or "")
    matches: list[dict[str, Any]] = []
    for (sensor, metric), fact in metrics.items():
        if wanted_metric and metric != wanted_metric:
            continue
        if wanted_sensor and not sensor_type_matches_device(wanted_sensor, fact.get("deviceType") or sensor):
            continue
        if wanted_device and str(fact.get("registeredDeviceId") or "") != wanted_device:
            continue
        matches.append(fact)
    if not matches:
        return None
    if wanted_metric:
        matches.sort(key=lambda item: (str(item.get("recordedAt") or ""), str(item.get("registeredDeviceId") or "")), reverse=True)
        newest = matches[0]["recordedAt"]
        tied = [item for item in matches if item.get("recordedAt") == newest]
        tied.sort(key=lambda item: str(item.get("registeredDeviceId") or ""))
        return tied[0]
    by_metric: dict[str, dict[str, Any]] = {}
    for fact in matches:
        metric = str(fact.get("metric") or "")
        current = by_metric.get(metric)
        if current is None or str(fact.get("recordedAt") or "") > str(current.get("recordedAt") or ""):
            by_metric[metric] = fact
    selected = [by_metric[key] for key in sorted(by_metric)]
    return {"measurements": selected}


async def mock_portal_information(request: dict[str, Any]) -> tuple[int | None, Any, str | None]:
    """Return ``(http_status, body_or_raw, error)``. Never opens a network socket."""
    if MOCK_DELAY_S > 0:
        await asyncio.sleep(MOCK_DELAY_S)
    mode = MOCK_MODE
    if mode == "unavailable":
        return 200, _unavailable(request), None
    if mode == "disconnect":
        return None, {}, "disconnect"
    if mode == "timeout":
        return None, {}, "timeout"
    if mode == "unauthorized":
        return 401, _envelope(request, "unauthorized", error_code="unauthorized"), "unauthorized"
    if mode == "forbidden":
        return 403, _envelope(request, "unauthorized", error_code="unauthorized"), "unauthorized"
    if mode == "not_found":
        return 404, _envelope(request, "unavailable", error_code="unavailable"), "unavailable"
    if mode == "conflict":
        return 409, _envelope(request, "unauthorized", error_code="unauthorized"), "unauthorized"
    if mode == "duplicate_conflict":
        return 409, _envelope(request, "unavailable", error_code="duplicate_request"), "duplicate_request"
    if mode == "rate_limited":
        return 429, _envelope(request, "unavailable", error_code="rate_limited"), "rate_limited"
    if mode == "secret_missing":
        return 503, _envelope(request, "unavailable", error_code="unavailable"), "unavailable"
    if mode == "invalid_request":
        return 400, _envelope(request, "unavailable", error_code="invalid_request"), "unavailable"
    if mode == "gateway_non_json":
        return 502, MOCK_RAW_BODY or "<html>Bad Gateway</html>", "unavailable"
    if mode == "invalid_json":
        return 200, MOCK_RAW_BODY or "not-json", None
    if mode == "bad_correlation":
        body = build_success_response(request, {"metric": "heartRate", "value": 72, "unit": "bpm", "recordedAt": "2026-12-28T15:30:00Z"})
        body["correlationId"] = "corr-mismatch"
        return 200, body, None
    if mode == "wrong_resident":
        body = build_success_response(request, {"metric": "heartRate", "value": 72, "unit": "bpm", "recordedAt": "2026-12-28T15:30:00Z"})
        body["clientId"] = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"
        return 200, body, None
    if mode == "wrong_metric":
        body = build_success_response(
            request,
            _fact(
                "spo2",
                value=97,
                unit="%",
                recorded_at="2026-12-28T15:30:00Z",
                device_type="j_style",
                registered_device_id="SYNTH-JSTYLE-1",
            ),
        )
        return 200, body, None
    if mode == "expired":
        return 200, _envelope(request, "expired", error_code="expired"), None
    if mode == "duplicate":
        body = build_success_response(
            request,
            _fact(
                "heartRate",
                value=72,
                unit="bpm",
                recorded_at="2026-12-28T15:30:00Z",
                device_type="j_style",
                registered_device_id="SYNTH-JSTYLE-1",
            ),
        )
        return 200, body, None

    info_type = str(request.get("informationType") or "")
    if info_type in UNSUPPORTED_PORTAL_TYPES or info_type not in SUPPORTED_INFORMATION_TYPES:
        return 200, _unavailable(request), None
    key = (str(request.get("accountId") or ""), str(request.get("clientId") or ""))
    catalog = SYNTHETIC_FACTS.get(key) or {}
    facts: dict[str, Any] | None = None
    if info_type == "caregiver_assignment":
        entry = catalog.get("caregiver_assignment") or {}
        facts = entry.get("facts") if isinstance(entry, dict) else None
    else:
        facts = _select_metric_fact(catalog, request)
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
