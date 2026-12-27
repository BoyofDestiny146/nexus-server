"""Read-only calendar brief for the conversation agent.

Never returns the private iCal URL. Fail-open callers should treat errors as
"calendar unavailable" rather than inventing appointments.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, time, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .calendar_poller import load_meta
from .gcal_ical import (
    CalendarError,
    fallback_tz,
    fetch_ics,
    parse_ics,
)
from .integration_crypto import decrypt_secret
from .models import AiDevice, ClientIntegration
from .settings import settings
from .watcher_device import get_watcher_device

log = logging.getLogger("calendar_brief")

PROVIDER = "google_calendar"
_FETCH_TIMEOUT_S = 4.0
_DESC_LIMIT = 160
_EVENT_LIMIT = 12


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _clip(text: str, limit: int = _DESC_LIMIT) -> str:
    value = (text or "").strip()
    if len(value) <= limit:
        return value
    return value[: limit - 1].rstrip() + "…"


def _event_preview(occ) -> dict[str, Any]:
    preview = occ.public_preview()
    preview["description"] = _clip(occ.description)
    return preview


def _local_today_window(now: datetime) -> tuple[datetime, datetime, datetime]:
    tz = fallback_tz()
    local = now.astimezone(tz)
    day_start = datetime.combine(local.date(), time.min, tzinfo=tz)
    day_end = day_start + timedelta(days=1)
    horizon = day_start + timedelta(days=max(1, int(settings.gcal_upcoming_days)))
    return day_start, day_end, horizon


def _is_today(occ, day_start: datetime, day_end: datetime) -> bool:
    start = occ.start
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    local = start.astimezone(day_start.tzinfo)
    if occ.all_day:
        return day_start <= local < day_end
    end = occ.end
    if end is not None:
        if end.tzinfo is None:
            end = end.replace(tzinfo=timezone.utc)
        return local < day_end and end.astimezone(day_start.tzinfo) > day_start
    return day_start <= local < day_end


def brief_from_occurrences(occurrences, now: datetime) -> dict[str, Any]:
    day_start, day_end, horizon = _local_today_window(now)
    today = []
    upcoming = []
    for occ in occurrences:
        start = occ.start
        if start.tzinfo is None:
            start = start.replace(tzinfo=timezone.utc)
        if start.astimezone(day_start.tzinfo) >= horizon:
            continue
        preview = _event_preview(occ)
        if _is_today(occ, day_start, day_end):
            today.append(preview)
        elif start >= now - timedelta(minutes=1):
            upcoming.append(preview)
    return {
        "connected": True,
        "today": today[:_EVENT_LIMIT],
        "upcoming": upcoming[:_EVENT_LIMIT],
        "source": "live",
    }


def brief_from_meta(meta: dict[str, Any]) -> dict[str, Any]:
    upcoming = meta.get("upcoming") if isinstance(meta.get("upcoming"), list) else []
    cleaned = []
    for row in upcoming:
        if not isinstance(row, dict):
            continue
        cleaned.append(
            {
                "title": str(row.get("title") or "").strip(),
                "start": row.get("start"),
                "end": row.get("end"),
                "allDay": bool(row.get("allDay")),
                "location": str(row.get("location") or "").strip(),
            }
        )
    return {
        "connected": True,
        "today": [],
        "upcoming": cleaned[:_EVENT_LIMIT],
        "source": "cache",
        "lastSuccessfulSync": meta.get("lastSuccessfulSync"),
        "lastSyncError": meta.get("lastSyncError"),
    }


async def _row_for_agent(db: AsyncSession, agent_id: str) -> ClientIntegration | None:
    return (
        await db.execute(
            select(ClientIntegration).where(
                ClientIntegration.agent_id == agent_id,
                ClientIntegration.provider == PROVIDER,
            )
        )
    ).scalar_one_or_none()


async def calendar_brief_for_agent(
    db: AsyncSession,
    agent_id: str,
    *,
    now: datetime | None = None,
    fetch_fn=None,
) -> dict[str, Any]:
    now = now or _now()
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    row = await _row_for_agent(db, agent_id)
    if row is None or not row.secret_enc:
        return {
            "connected": False,
            "today": [],
            "upcoming": [],
            "source": "none",
        }

    meta = load_meta(row)
    try:
        url = decrypt_secret(row.secret_enc)
    except Exception:
        log.warning("calendar brief decrypt failed agent=%s", agent_id)
        cached = brief_from_meta(meta)
        cached["error"] = "decrypt_failed"
        return cached

    fetch = fetch_fn or fetch_ics
    try:
        ics = await asyncio.wait_for(fetch(url), timeout=_FETCH_TIMEOUT_S)
        day_start, _day_end, horizon = _local_today_window(now)
        occurrences = parse_ics(
            ics,
            now=now,
            window_start=day_start,
            window_end=horizon,
        )
        brief = brief_from_occurrences(occurrences, now)
        brief["lastSuccessfulSync"] = now.isoformat()
        return brief
    except (CalendarError, asyncio.TimeoutError, Exception) as exc:
        err = exc.code if isinstance(exc, CalendarError) else type(exc).__name__
        log.warning("calendar brief fetch failed agent=%s err=%s", agent_id, err)
        cached = brief_from_meta(meta)
        cached["error"] = err
        return cached


async def calendar_brief_for_device(
    db: AsyncSession,
    mac: str,
    *,
    now: datetime | None = None,
    fetch_fn=None,
) -> dict[str, Any]:
    device: AiDevice | None = await get_watcher_device(db, mac)
    if device is None or not device.agent_id:
        return {
            "connected": False,
            "today": [],
            "upcoming": [],
            "source": "unbound",
        }
    brief = await calendar_brief_for_agent(
        db, device.agent_id, now=now, fetch_fn=fetch_fn
    )
    brief["agentId"] = device.agent_id
    return brief
