"""Supported Portal information types and Ted-named metrics.

BridgingCare currently answers latest_sensor_measurement and
caregiver_assignment only. Appointments, daily itineraries, and general
reminders stay on Nexus Google Calendar and Calendar Display / Revel.

No finalized BridgingCare Henry metric enum was found in Nexus docs or
read-only BridgingCare source. The names below are the metrics Ted named,
aligned to recorded BridgingCare field names where those records exist.
They remain pending Henry confirmation.
"""
from __future__ import annotations

from typing import Any

SUPPORTED_INFORMATION_TYPES = (
    "latest_sensor_measurement",
    "caregiver_assignment",
)
UNSUPPORTED_PORTAL_TYPES = (
    "next_appointment",
    "daily_schedule",
    "reminders",
)

SENSOR_JSTYLE = "jstyle"
SENSOR_BIO_EV = "bio_ev"
SENSOR_HOMEY = "homey"
SENSOR_TYPES = (SENSOR_JSTYLE, SENSOR_BIO_EV, SENSOR_HOMEY)

# Ted-named J-Style metrics. Recorded BridgingCare fields include heartRate,
# systolicBp/diastolicBp, spo2, skinTemperatureC, hrv, steps, activityDetail.
JSTYLE_METRICS = (
    "heartRate",
    "bloodPressure",
    "spo2",
    "skinTemperature",
    "hrv",
    "steps",
    "activity",
)
# Recorded Bio-EV brief sensor properties. Forensic fall fields are omitted.
BIO_EV_METRICS = (
    "briefTemperature",
    "briefHumidity",
    "sensorTemperature",
    "activityStatus",
    "fallDetected",
)
# Homey: ask only for available recorded measurements or activity.
HOMEY_METRICS = (
    "measurement",
    "activity",
)

METRICS_BY_SENSOR = {
    SENSOR_JSTYLE: JSTYLE_METRICS,
    SENSOR_BIO_EV: BIO_EV_METRICS,
    SENSOR_HOMEY: HOMEY_METRICS,
}

METRIC_LABELS = {
    "heartRate": "heart rate",
    "bloodPressure": "blood pressure",
    "spo2": "blood oxygen",
    "skinTemperature": "skin temperature",
    "hrv": "HRV",
    "steps": "steps",
    "activity": "activity",
    "briefTemperature": "brief temperature",
    "briefHumidity": "brief humidity",
    "sensorTemperature": "sensor temperature",
    "activityStatus": "activity status",
    "fallDetected": "fall detection",
    "measurement": "sensor measurement",
}

METRIC_UNITS = {
    "heartRate": "bpm",
    "bloodPressure": "mmHg",
    "spo2": "%",
    "skinTemperature": "°C",
    "hrv": "ms",
    "steps": "steps",
    "briefTemperature": "°F",
    "briefHumidity": "%",
    "sensorTemperature": "°F",
}

# Outdated if the recorded timestamp is older than this many seconds.
OUTDATED_AFTER_S = 24 * 60 * 60


def _text(raw: Any, limit: int) -> str:
    return str(raw or "").strip()[:limit]


def normalize_information_type(raw: Any) -> str:
    value = _text(raw, 64)
    if value in UNSUPPORTED_PORTAL_TYPES:
        raise ValueError(
            "appointments, daily schedules, and reminders are not BridgingCare Portal information"
        )
    if value not in SUPPORTED_INFORMATION_TYPES:
        raise ValueError("information type must be latest_sensor_measurement or caregiver_assignment")
    return value


def normalize_sensor_type(raw: Any) -> str | None:
    value = _text(raw, 32)
    if not value:
        return None
    if value not in SENSOR_TYPES:
        raise ValueError("sensor type must be jstyle, bio_ev, or homey")
    return value


def normalize_metric(raw: Any, sensor_type: str | None) -> str | None:
    value = _text(raw, 64)
    if not value:
        return None
    if not sensor_type:
        raise ValueError("a metric requires a sensor type")
    allowed = METRICS_BY_SENSOR.get(sensor_type) or ()
    if value not in allowed:
        raise ValueError("metric is not supported for that sensor type")
    return value


def normalize_device_id(raw: Any) -> str | None:
    value = _text(raw, 80)
    return value or None


def normalize_portal_selectors(
    *,
    information_type: Any,
    metric: Any = None,
    sensor_type: Any = None,
    device_id: Any = None,
) -> dict[str, str | None]:
    info_type = normalize_information_type(information_type)
    if info_type == "caregiver_assignment":
        if _text(metric, 64) or _text(sensor_type, 32) or _text(device_id, 80):
            raise ValueError("caregiver assignment does not take a metric or sensor selector")
        return {
            "informationType": info_type,
            "metric": None,
            "sensorType": None,
            "deviceId": None,
        }
    sensor = normalize_sensor_type(sensor_type)
    if not sensor:
        raise ValueError("latest sensor measurement requires a sensor type")
    chosen_metric = normalize_metric(metric, sensor)
    if not chosen_metric:
        raise ValueError("latest sensor measurement requires a metric")
    return {
        "informationType": info_type,
        "metric": chosen_metric,
        "sensorType": sensor,
        "deviceId": normalize_device_id(device_id),
    }


def metric_label(metric: str | None) -> str:
    if not metric:
        return "measurement"
    return METRIC_LABELS.get(metric, metric)
