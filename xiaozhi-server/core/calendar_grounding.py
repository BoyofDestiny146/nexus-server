"""Watch-time Google Calendar grounding for XiaoZhi.

Fail-open: lookup errors leave the existing persona alone. Never logs or
speaks the private iCal URL.
"""
from __future__ import annotations

import re
from typing import Any, Callable

from core.knowledge_grounding import apply_grounding

_CALENDAR_QUERY = re.compile(
    r"\b("
    r"appointments?|calendar|schedule[d]?|meetings?|reminders?|"
    r"what(?:'s| is) on|do i have|anything today|events? today"
    r")\b",
    re.IGNORECASE,
)

CalendarFn = Callable[[str], dict[str, Any] | None]


def should_ground_calendar(query: str) -> bool:
    text = (query or "").strip()
    if not text:
        return False
    return bool(_CALENDAR_QUERY.search(text))


def _format_event(row: dict[str, Any]) -> str:
    title = str(row.get("title") or "(untitled)").strip() or "(untitled)"
    start = str(row.get("start") or "").strip()
    when = "all day" if row.get("allDay") else start
    desc = str(row.get("description") or "").strip()
    line = f"- {title}"
    if when:
        line += f" — {when}"
    if desc and desc != title:
        line += f". {desc}"
    return line


def format_calendar_section(brief: dict[str, Any] | None) -> str:
    if not brief:
        return (
            "GOOGLE CALENDAR:\n"
            "Calendar lookup failed. Do not invent appointments. "
            "Say you could not check the calendar just now."
        )
    if not brief.get("connected"):
        return (
            "GOOGLE CALENDAR:\n"
            "No Google Calendar is stored for this client. "
            "Do not invent appointments. Say the calendar is not connected."
        )
    today = brief.get("today") if isinstance(brief.get("today"), list) else []
    upcoming = brief.get("upcoming") if isinstance(brief.get("upcoming"), list) else []
    lines = [
        "GOOGLE CALENDAR:",
        "Use only these stored calendar events. Do not invent appointments.",
        "If the person asks about today, answer from TODAY first.",
        "TODAY:",
    ]
    if today:
        lines.extend(_format_event(row) for row in today if isinstance(row, dict))
    else:
        lines.append("- none")
    lines.append("UPCOMING:")
    if upcoming:
        lines.extend(_format_event(row) for row in upcoming if isinstance(row, dict))
    else:
        lines.append("- none")
    if brief.get("error") and brief.get("source") == "cache":
        lines.append("Live calendar refresh failed; this list may be stale.")
    return "\n".join(lines)


def ground_calendar_messages(
    *,
    mac: str,
    query: str,
    messages: list[dict[str, Any]],
    lookup: CalendarFn,
    logger=None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    meta = {"grounding_applied": False, "skipped": None}
    try:
        if not should_ground_calendar(query):
            meta["skipped"] = "not_calendar"
            return messages, meta
        brief = lookup(mac)
        section = format_calendar_section(brief)
        meta["grounding_applied"] = True
        meta["connected"] = bool(brief and brief.get("connected"))
        if logger is not None:
            logger.info(
                "calendar grounding mac=%s connected=%s today=%s upcoming=%s",
                mac,
                meta["connected"],
                len((brief or {}).get("today") or []),
                len((brief or {}).get("upcoming") or []),
            )
        return apply_grounding(messages, section), meta
    except Exception as exc:
        meta["skipped"] = "error"
        if logger is not None:
            logger.warning("calendar grounding failed (non-fatal): %s", type(exc).__name__)
        return messages, meta
