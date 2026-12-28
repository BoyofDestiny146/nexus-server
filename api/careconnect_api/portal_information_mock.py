"""Reusable mock BridgingCare adapter for Portal information requests.

Until BridgingCare Henry agrees the live contract, Nexus never POSTs these
requests to a Portal endpoint. Synthetic data only. No live resident facts.
"""
from __future__ import annotations

import asyncio
import json
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any

PROVISIONAL_CATEGORIES = (
    "next_appointment",
    "daily_schedule",
    "latest_sensor_measurement",
    "caregiver_assignment",
    "reminders",
)

# Test harness controls. Production code leaves these at defaults.
MOCK_MODE = "ok"
MOCK_DELAY_S = 0.0
MOCK_RAW_BODY: str | None = None

# Synthetic residents. Keys are BridgingCare accountId + clientId from the
# verified map, never Nexus organization id and never a model-supplied id.
SYNTHETIC_FACTS: dict[tuple[str, str], dict[str, dict[str, Any]]] = {
    (
        "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
    ): {
        "next_appointment": {
            "spoken": "Your next appointment is tomorrow at 10:30 AM.",
            "facts": {"when": "tomorrow", "time": "10:30 AM", "title": "Clinic visit"},
        },
        "daily_schedule": {
            "spoken": "Today you have breakfast at 8:00 AM and a walk at 3:00 PM.",
            "facts": {"items": ["breakfast 8:00 AM", "walk 3:00 PM"]},
        },
        "latest_sensor_measurement": {
            "spoken": "Your latest recorded measurement is a synthetic reading from this morning.",
            "facts": {"kind": "synthetic", "recorded": "this morning"},
        },
        "caregiver_assignment": {
            "spoken": "Your assigned caregiver today is the synthetic day nurse.",
            "facts": {"caregiver": "synthetic day nurse"},
        },
        "reminders": {
            "spoken": "You have one reminder: take a walk at 3:00 PM.",
            "facts": {"items": ["take a walk at 3:00 PM"]},
        },
    },
    (
        "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
        "dddddddd-dddd-4ddd-8ddd-dddddddddddd",
    ): {
        "next_appointment": {
            "spoken": "Your next appointment is Wednesday at 2:00 PM.",
            "facts": {"when": "Wednesday", "time": "2:00 PM", "title": "Therapy"},
        },
        "daily_schedule": {
            "spoken": "Today you have lunch at noon.",
            "facts": {"items": ["lunch noon"]},
        },
        "latest_sensor_measurement": {
            "spoken": "Your latest recorded measurement is a synthetic evening reading.",
            "facts": {"kind": "synthetic", "recorded": "evening"},
        },
        "caregiver_assignment": {
            "spoken": "Your assigned caregiver today is the synthetic evening aide.",
            "facts": {"caregiver": "synthetic evening aide"},
        },
        "reminders": {
            "spoken": "You have one reminder: rest after lunch.",
            "facts": {"items": ["rest after lunch"]},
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
        "spoken": facts["spoken"],
        "facts": deepcopy(facts.get("facts") or {}),
        "error": None,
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
    if mode == "invalid_json":
        return 200, MOCK_RAW_BODY or "not-json", None
    if mode == "bad_correlation":
        body = build_success_response(request, {"spoken": "Your next appointment is tomorrow at 10:30 AM.", "facts": {}})
        body["correlationId"] = "corr-mismatch"
        return 200, body, None
    if mode == "wrong_resident":
        body = build_success_response(request, {"spoken": "Your next appointment is tomorrow at 10:30 AM.", "facts": {}})
        body["clientId"] = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"
        return 200, body, None
    if mode == "expired":
        body = build_success_response(request, {"spoken": "Your next appointment is tomorrow at 10:30 AM.", "facts": {}})
        body["generatedAt"] = "2020-01-01T00:00:00Z"
        return 200, body, None

    key = (str(request.get("accountId") or ""), str(request.get("clientId") or ""))
    catalog = SYNTHETIC_FACTS.get(key) or {}
    info_type = str(request.get("informationType") or "")
    facts = catalog.get(info_type)
    if not facts:
        return 200, {
            "schemaVersion": "1.0",
            "requestId": request.get("requestId"),
            "correlationId": request.get("correlationId"),
            "accountId": request.get("accountId"),
            "clientId": request.get("clientId"),
            "informationType": info_type,
            "status": "unavailable",
            "generatedAt": _now_z(),
            "spoken": "",
            "facts": {},
            "error": {"code": "unavailable", "message": "Portal information is unavailable."},
        }, None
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
