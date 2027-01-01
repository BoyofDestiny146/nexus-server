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
    BRIEF_METRICS,
    HOMEY_METRICS,
    JSTYLE_METRICS,
    METRIC_UNITS,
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
            ("j_style", "distance"): _fact(
                "distance",
                value=820,
                unit="recorded",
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


_STRING_METRICS = {
    "positionForwardBackward",
    "positionLeftRight",
    "positionRotation",
    "activityStatus",
}
_BOOL_METRICS = {"charging"}
_DEFAULT_VALUES = {
    "battery": 91,
    "calories": 340,
    "distance": 820,
    "remainingBattery": 77,
    "sensorTemperature": 97.4,
    "nh3DensityPpm": 0.4,
    "minG": 0.2,
    "impactG": 1.1,
    "lowGDurationMs": 40,
    "impactAfterLowGMs": 12,
    "pitchDelta": 3,
    "rollDelta": 2,
    "settleDelayMs": 80,
    "settledMeanG": 1.0,
    "settledStdG": 0.02,
    "settledPitch": 4,
    "settledRoll": 1,
    "measure_humidity": 44,
    "measure_luminance": 120,
    "measure_pressure": 1012,
    "measure_co2": 610,
    "measure_pm25": 8,
    "measure_tvoc": 90,
    "measure_noise": 38,
    "measure_gust_strength": 2,
    "measure_wind_strength": 1,
    "measure_ultraviolet": 1,
    "measure_gust_angle": 180,
    "measure_wind_angle": 170,
    "measure_rain": 0,
}


def _synthetic_value(metric: str) -> Any:
    if metric in _BOOL_METRICS or metric.startswith("alarm_"):
        return False
    if metric == "fallDetected":
        return 0
    if metric in _STRING_METRICS:
        return "recorded"
    return _DEFAULT_VALUES.get(metric, 1)


def _synthetic_unit(metric: str) -> str:
    if metric in METRIC_UNITS:
        return METRIC_UNITS[metric]
    if metric in _BOOL_METRICS or metric.startswith("alarm_"):
        return "state"
    return "recorded"


def _complete_metric_catalog(
    catalog: dict[str, Any],
    *,
    jstyle_device: str,
    brief_device: str,
    homey_device: str,
    recorded_at: str,
) -> None:
    metrics = catalog.setdefault("metrics", {})
    families = (
        (JSTYLE_METRICS, "j_style", "j_style", jstyle_device),
        (BRIEF_METRICS, "bio_ev", "bio_ev", brief_device),
        (HOMEY_METRICS, "homey", "homey", homey_device),
    )
    for family, sensor, device_type, device_id in families:
        for metric in family:
            if (sensor, metric) in metrics:
                continue
            if metric == "bloodPressure":
                metrics[(sensor, metric)] = _fact(
                    metric,
                    unit="mmHg",
                    recorded_at=recorded_at,
                    device_type=device_type,
                    registered_device_id=device_id,
                    systolic=120,
                    diastolic=80,
                )
                continue
            stored_device_type = "motionDetector" if metric == "alarm_motion" else device_type
            metrics[(sensor, metric)] = _fact(
                metric,
                value=_synthetic_value(metric),
                unit=_synthetic_unit(metric),
                recorded_at=recorded_at,
                device_type=stored_device_type,
                registered_device_id=device_id,
            )


_complete_metric_catalog(
    SYNTHETIC_FACTS[(ACCOUNT_A, CLIENT_A)],
    jstyle_device="SYNTH-JSTYLE-1",
    brief_device="SYNTH-BRIEF-1",
    homey_device="homey:cloud-synth:sensor:temp-1",
    recorded_at="2026-12-28T15:00:00Z",
)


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

    if "metricHint" in request:
        return 400, _envelope(request, "unavailable", error_code="invalid_request"), "unavailable"
    request_mode = str(request.get("requestMode") or "").strip()
    if request_mode == "conversational":
        return _mock_conversational(request)
    if request.get("question") or request.get("includeLatest") is not None or request.get("period") or request.get("periodFrom") or request.get("periodTo"):
        return 400, _envelope(request, "unavailable", error_code="invalid_request"), "unavailable"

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


def _conversational_facts(metric_fact: dict[str, Any], *, intent: str, period: str | None = None) -> dict[str, Any]:
    facts: dict[str, Any] = {
        "requestMode": "conversational",
        "answerKind": "recorded" if intent == "latest" else "calculated",
        "interpretedIntent": intent,
        "latestKind": "latest_recorded_measurement",
        "measurements": [deepcopy(metric_fact)],
        "aiInvoked": False,
        "aiUsed": False,
        "aiStatus": "not_requested",
    }
    if period:
        facts["period"] = period
        facts["latestKind"] = "latest_recorded_and_period_summary"
    return facts


def _mock_conversational(request: dict[str, Any]) -> tuple[int | None, Any, str | None]:
    question = str(request.get("question") or "").strip()
    if not question or len(question) > 500:
        return 400, _envelope(request, "unavailable", error_code="invalid_request"), "unavailable"
    info_type = str(request.get("informationType") or "")
    if info_type in UNSUPPORTED_PORTAL_TYPES or info_type not in SUPPORTED_INFORMATION_TYPES:
        return 200, _unavailable(request), None
    key = (str(request.get("accountId") or ""), str(request.get("clientId") or ""))
    catalog = SYNTHETIC_FACTS.get(key) or {}
    lowered = question.casefold()
    if info_type == "caregiver_assignment" or "caregiver" in lowered:
        entry = catalog.get("caregiver_assignment") or {}
        facts = deepcopy(entry.get("facts") if isinstance(entry, dict) else {}) or {}
        facts.update(
            {
                "requestMode": "conversational",
                "answerKind": "recorded",
                "interpretedIntent": "caregiver_assignment",
                "aiInvoked": False,
                "aiUsed": False,
                "aiStatus": "not_requested",
            }
        )
        names: list[str] = []
        raw_caregivers = facts.get("caregivers")
        if isinstance(raw_caregivers, list):
            for item in raw_caregivers:
                if isinstance(item, dict):
                    name = str(item.get("displayName") or "").strip()
                else:
                    name = str(item).strip()
                if name and name not in names:
                    names.append(name)
        if not names:
            return 200, _unavailable(request), None
        body = build_success_response(request, facts)
        body["spoken"] = "Assigned caregivers: " + ", ".join(names) + "."
        return 200, body, None
    metrics = catalog.get("metrics") or {}
    spo2 = metrics.get(("j_style", "spo2"))
    heart = metrics.get(("j_style", "heartRate"))
    mentions_heart = any(token in lowered for token in ("heart rate", "pulse", "heartrate"))
    mentions_oxygen = any(token in lowered for token in ("oxygen", "spo2", "o2", "saturation"))
    mentions_pressure = "blood pressure" in lowered
    mentions_distance = any(token in lowered for token in ("walking distance", "how far", "walked"))
    pressure = metrics.get(("j_style", "bloodPressure"))
    distance = metrics.get(("j_style", "distance"))
    if mentions_pressure and pressure and ("compare" in lowered or "last week" in lowered or "week" in lowered):
        facts = _conversational_facts(pressure, intent="comparison", period="7d")
        body = build_success_response(request, facts)
        body["spoken"] = "Your recorded blood pressure this week is similar to last week, near 120 over 80."
        return 200, body, None
    if mentions_pressure and pressure and "yesterday" in lowered:
        facts = _conversational_facts(pressure, intent="history", period="yesterday")
        body = build_success_response(request, facts)
        body["spoken"] = "Your recorded blood pressure yesterday was 120 over 80."
        return 200, body, None
    if mentions_pressure and pressure and "highest" in lowered:
        facts = _conversational_facts(pressure, intent="history", period="7d")
        body = build_success_response(request, facts)
        body["spoken"] = "Your highest recorded blood pressure in the available history was 120 over 80."
        return 200, body, None
    if mentions_pressure and pressure:
        facts = _conversational_facts(pressure, intent="latest")
        body = build_success_response(request, facts)
        body["spoken"] = "Your latest recorded blood pressure was 120 over 80."
        return 200, body, None
    if mentions_distance and distance:
        facts = _conversational_facts(distance, intent="latest")
        body = build_success_response(request, facts)
        body["spoken"] = "Your latest recorded walking distance is 820."
        return 200, body, None
    if (("explain" in lowered or "compare" in lowered or " and " in lowered) and mentions_heart and mentions_oxygen and heart and spo2):
        facts = {
            "requestMode": "conversational",
            "answerKind": "calculated",
            "interpretedIntent": "explanation" if "explain" in lowered else "comparison",
            "measurements": [deepcopy(heart), deepcopy(spo2)],
            "aiInvoked": False,
            "aiUsed": False,
            "aiStatus": "not_requested",
        }
        body = build_success_response(request, facts)
        body["spoken"] = (
            "Your latest recorded heart rate is 72 beats per minute and blood oxygen is 97 percent."
        )
        return 200, body, None
    if mentions_heart and heart and ("two weeks" in lowered or "14" in lowered or "fourteen" in lowered):
        facts = _conversational_facts(heart, intent="history", period="14d")
        body = build_success_response(request, facts)
        body["spoken"] = "Your recorded heart rate over the last two weeks stayed near 72 beats per minute."
        return 200, body, None
    if mentions_heart and heart and ("week" in lowered or "changed" in lowered or "lately" in lowered):
        facts = _conversational_facts(heart, intent="history", period="7d")
        body = build_success_response(request, facts)
        body["spoken"] = "Your recorded heart rate over the last week stayed near 72 beats per minute."
        return 200, body, None
    if mentions_heart and heart:
        facts = _conversational_facts(heart, intent="latest")
        body = build_success_response(request, facts)
        body["spoken"] = "Your latest recorded heart rate is 72 beats per minute."
        return 200, body, None
    if ("14" in lowered or "fourteen" in lowered) and spo2:
        facts = _conversational_facts(spo2, intent="history", period="14d")
        body = build_success_response(request, facts)
        body["spoken"] = "Your recorded blood oxygen over the last 14 days stayed near 97 percent."
        return 200, body, None
    if "compare" in lowered and spo2:
        facts = _conversational_facts(spo2, intent="comparison", period="7d")
        facts["comparisons"] = [{"metric": "spo2", "current": 97, "previous": 96}]
        body = build_success_response(request, facts)
        body["spoken"] = "Your recorded blood oxygen is similar to the previous week, near 97 percent."
        return 200, body, None
    if ("week" in lowered or "changed" in lowered) and spo2:
        facts = _conversational_facts(spo2, intent="history", period="7d")
        body = build_success_response(request, facts)
        body["spoken"] = "Your recorded blood oxygen over the last week stayed near 97 percent."
        return 200, body, None
    if spo2 and mentions_oxygen:
        facts = _conversational_facts(spo2, intent="latest")
        body = build_success_response(request, facts)
        body["spoken"] = "Of course. Your most recent blood oxygen reading was 97 percent, recorded December 28 at 3:30 PM UTC."
        return 200, body, None
    if "calorie" in lowered:
        return 200, _unavailable(request), None
    selected = _select_metric_fact(catalog, request)
    if not selected:
        return 200, _unavailable(request), None
    if isinstance(selected, dict) and "measurements" in selected:
        measurement = (selected.get("measurements") or [None])[0]
    else:
        measurement = selected
    if not isinstance(measurement, dict):
        return 200, _unavailable(request), None
    facts = _conversational_facts(measurement, intent="latest")
    body = build_success_response(request, facts)
    metric = str(measurement.get("metric") or "measurement")
    value = measurement.get("value")
    body["spoken"] = f"Your latest recorded {metric} is {value}."
    return 200, body, None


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
