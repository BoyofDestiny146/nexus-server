"""Finalized BridgingCare Portal information types, metrics, and sensor types.

Appointments, daily schedules, reminders, and caregiver duty stay off this
route. Google Calendar and local reminders remain the Nexus source.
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
    "caregiver_shift",
    "caregiver_on_duty",
)

SENSOR_TYPES = (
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
)

SENSOR_TYPE_LABELS = {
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
}

JSTYLE_METRICS = (
    "heartRate",
    "bloodPressure",
    "spo2",
    "skinTemperatureC",
    "hrv",
    "steps",
    "battery",
    "calories",
    "distance",
    "charging",
    "activity",
    "sleep",
)
BRIEF_METRICS = (
    "briefTemperature",
    "briefHumidity",
    "sensorTemperature",
    "remainingBattery",
    "positionForwardBackward",
    "positionLeftRight",
    "positionRotation",
    "activityStatus",
    "nh3DensityPpm",
    "fallDetected",
    "minG",
    "impactG",
    "lowGDurationMs",
    "impactAfterLowGMs",
    "pitchDelta",
    "rollDelta",
    "settleDelayMs",
    "settledMeanG",
    "settledStdG",
    "settledPitch",
    "settledRoll",
)
HOMEY_METRICS = (
    "measure_temperature",
    "measure_humidity",
    "measure_battery",
    "alarm_motion",
    "alarm_contact",
    "alarm_smoke",
    "alarm_heat",
    "alarm_water",
    "alarm_tamper",
    "alarm_generic",
    "measure_luminance",
    "measure_pressure",
    "measure_co2",
    "measure_pm25",
    "measure_tvoc",
    "measure_noise",
    "measure_gust_strength",
    "measure_wind_strength",
    "measure_ultraviolet",
    "measure_gust_angle",
    "measure_wind_angle",
    "measure_rain",
)
ALL_METRICS = JSTYLE_METRICS + BRIEF_METRICS + HOMEY_METRICS

HOMEY_SENSOR_TYPES = {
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
}

METRICS_BY_SENSOR = {
    "j_style": JSTYLE_METRICS,
    "bio_ev": BRIEF_METRICS,
    "brief": BRIEF_METRICS,
    **{sensor: HOMEY_METRICS for sensor in HOMEY_SENSOR_TYPES},
    "unknown": (),
}

METRIC_LABELS = {
    "heartRate": "heart rate",
    "bloodPressure": "blood pressure",
    "spo2": "blood oxygen",
    "skinTemperatureC": "skin temperature",
    "hrv": "HRV",
    "steps": "steps",
    "battery": "battery",
    "calories": "calories",
    "distance": "distance",
    "charging": "charging state",
    "activity": "activity",
    "sleep": "sleep",
    "briefTemperature": "brief temperature",
    "briefHumidity": "brief humidity",
    "sensorTemperature": "sensor temperature",
    "remainingBattery": "remaining battery",
    "positionForwardBackward": "forward or backward position",
    "positionLeftRight": "left or right position",
    "positionRotation": "rotation position",
    "activityStatus": "activity status",
    "nh3DensityPpm": "ammonia density",
    "fallDetected": "recorded fall flag",
    "minG": "minimum g",
    "impactG": "impact g",
    "lowGDurationMs": "low-g duration",
    "impactAfterLowGMs": "impact after low-g",
    "pitchDelta": "pitch delta",
    "rollDelta": "roll delta",
    "settleDelayMs": "settle delay",
    "settledMeanG": "settled mean g",
    "settledStdG": "settled standard g",
    "settledPitch": "settled pitch",
    "settledRoll": "settled roll",
    "measure_temperature": "temperature",
    "measure_humidity": "humidity",
    "measure_battery": "battery",
    "alarm_motion": "recorded motion alarm state",
    "alarm_contact": "recorded contact alarm state",
    "alarm_smoke": "recorded smoke alarm state",
    "alarm_heat": "recorded heat alarm state",
    "alarm_water": "recorded water alarm state",
    "alarm_tamper": "recorded tamper alarm state",
    "alarm_generic": "recorded alarm state",
    "measure_luminance": "luminance",
    "measure_pressure": "pressure",
    "measure_co2": "carbon dioxide",
    "measure_pm25": "PM2.5",
    "measure_tvoc": "TVOC",
    "measure_noise": "noise",
    "measure_gust_strength": "gust strength",
    "measure_wind_strength": "wind strength",
    "measure_ultraviolet": "ultraviolet",
    "measure_gust_angle": "gust angle",
    "measure_wind_angle": "wind angle",
    "measure_rain": "rain",
}

METRIC_UNITS = {
    "heartRate": "bpm",
    "bloodPressure": "mmHg",
    "spo2": "%",
    "skinTemperatureC": "°C",
    "hrv": "ms",
    "steps": "steps",
    "battery": "%",
    "calories": "kcal",
    "briefTemperature": "°F",
    "briefHumidity": "%",
    "sensorTemperature": "°F",
    "remainingBattery": "%",
    "nh3DensityPpm": "ppm",
    "minG": "g",
    "impactG": "g",
    "lowGDurationMs": "ms",
    "impactAfterLowGMs": "ms",
    "settleDelayMs": "ms",
    "settledMeanG": "g",
    "settledStdG": "g",
    "measure_temperature": "°C",
    "measure_humidity": "%",
    "measure_battery": "%",
    "measure_luminance": "lux",
    "measure_co2": "ppm",
    "measure_pm25": "µg/m³",
    "measure_noise": "dB",
}

# Freshness window is 24 hours. Outdated does not mean present condition.
OUTDATED_AFTER_S = 24 * 60 * 60

# Request lifetime from the finalized contract example.
REQUEST_TTL_S = 30
CONVERSATIONAL_TTL_S = 25
# Bounded local validation and speech after a timely conversational acceptance.
CONVERSATIONAL_LOCAL_MARGIN_S = 3
# XiaoZhi and Virtual Agent waits must cover the conversational window.
CONVERSATIONAL_WAIT_S = CONVERSATIONAL_TTL_S + CONVERSATIONAL_LOCAL_MARGIN_S
CHECKING_READINGS_SPEECH = "Let me check your recorded readings."
QUESTION_MAX = 500
STRUCTURED_SPOKEN_MAX = 500
CONVERSATIONAL_SPOKEN_MAX = 800
REQUEST_ID_MAX = 64
COMPANION_ID_MAX = 64
REGISTERED_DEVICE_ID_MAX = 128
REQUEST_MODES = ("structured", "conversational")
PERIODS = ("latest", "today", "yesterday", "24h", "7d", "14d", "30d")


def normalize_request_mode(raw: Any) -> str:
    value = str(raw or "").strip().lower()
    if not value or value == "structured":
        return "structured"
    if value == "conversational":
        return "conversational"
    raise ValueError("requestMode must be structured or conversational")


def _text(raw: Any, limit: int) -> str:
    return str(raw or "").strip()[:limit]


def normalize_information_type(raw: Any) -> str:
    value = _text(raw, 64)
    if value in UNSUPPORTED_PORTAL_TYPES:
        raise ValueError(
            "appointments, daily schedules, reminders, and caregiver duty are not BridgingCare Portal information"
        )
    if value not in SUPPORTED_INFORMATION_TYPES:
        raise ValueError("information type must be latest_sensor_measurement or caregiver_assignment")
    return value


def normalize_sensor_type(raw: Any) -> str | None:
    value = str(raw or "").strip()
    if not value:
        return None
    if value not in SENSOR_TYPES:
        raise ValueError("sensor type is not a supported BridgingCare sensor type")
    return value


def metrics_for_sensor(sensor_type: str | None) -> tuple[str, ...]:
    if not sensor_type:
        return ALL_METRICS
    return METRICS_BY_SENSOR.get(sensor_type) or ()


def normalize_metric(raw: Any, sensor_type: str | None) -> str | None:
    value = str(raw or "").strip()
    if not value:
        return None
    allowed = metrics_for_sensor(sensor_type)
    if value not in ALL_METRICS:
        raise ValueError("metric is not a supported BridgingCare metric")
    if sensor_type and value not in allowed:
        raise ValueError("metric is not supported for that sensor type")
    return value


def normalize_registered_device_id(raw: Any) -> str | None:
    value = str(raw or "").strip()
    if not value:
        return None
    if len(value) > REGISTERED_DEVICE_ID_MAX:
        raise ValueError("registered device id is too long")
    return value


def normalize_companion_id(raw: Any) -> str | None:
    """Return the stored companion registeredDeviceId. Do not invent an Nx- prefix."""
    from .bridgingcare_mapping import is_stored_companion_id

    value = str(raw or "").strip()
    if not value:
        return None
    if len(value) > COMPANION_ID_MAX:
        raise ValueError("companion id is too long")
    if not is_stored_companion_id(value):
        raise ValueError("companion id is malformed")
    return value


def sensor_type_matches_device(requested: str | None, device_type: str | None) -> bool:
    if not requested:
        return True
    got = str(device_type or "").strip()
    if not got:
        return False
    if requested == got:
        return True
    if requested in {"bio_ev", "brief"} and got in {"bio_ev", "brief"}:
        return True
    if requested == "homey" and (got in HOMEY_SENSOR_TYPES or got == "homey"):
        return True
    if requested in HOMEY_SENSOR_TYPES and got in {requested, "homey"}:
        return True
    return False


def normalize_portal_selectors(
    *,
    information_type: Any,
    metric: Any = None,
    sensor_type: Any = None,
    registered_device_id: Any = None,
    device_id: Any = None,
) -> dict[str, str | None]:
    info_type = normalize_information_type(information_type)
    device = registered_device_id if registered_device_id not in (None, "") else device_id
    if info_type == "caregiver_assignment":
        if _text(metric, 64) or str(sensor_type or "").strip() or str(device or "").strip():
            raise ValueError("caregiver assignment does not take a metric or sensor selector")
        return {
            "informationType": info_type,
            "metric": None,
            "sensorType": None,
            "registeredDeviceId": None,
        }
    sensor = normalize_sensor_type(sensor_type)
    chosen_metric = normalize_metric(metric, sensor)
    return {
        "informationType": info_type,
        "metric": chosen_metric,
        "sensorType": sensor,
        "registeredDeviceId": normalize_registered_device_id(device),
    }


def metric_label(metric: str | None) -> str:
    if not metric:
        return "measurement"
    return METRIC_LABELS.get(metric, metric)


def metric_unit(metric: str | None, recorded_unit: str | None = None) -> str:
    recorded = str(recorded_unit or "").strip()
    if recorded and recorded not in {"recorded", "state"}:
        return recorded
    return METRIC_UNITS.get(metric or "", recorded if recorded != "recorded" else "")
