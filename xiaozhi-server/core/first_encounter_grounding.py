"""First Encounter grounding for XiaoZhi. Fail-open.

Does not start an introduction on connection. Does not mark completion
because speech was generated or queued.
"""
from __future__ import annotations

from typing import Any, Callable


def apply_first_encounter_grounding(messages: list[dict[str, Any]], section: str) -> list[dict[str, Any]]:
    if not section:
        return messages
    out = [dict(m) for m in messages]
    for row in out:
        if row.get("role") == "system":
            row["content"] = ((row.get("content") or "").rstrip() + "\n\n" + section).strip()
            return out
    out.insert(0, {"role": "system", "content": section})
    return out


def ground_first_encounter_messages(
    *,
    mac: str,
    query: str,
    messages: list[dict[str, Any]],
    prepare: Callable[..., dict[str, Any] | None],
    logger=None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    meta = {"applied": False, "status": None, "skipped": None}
    try:
        payload = prepare(mac, query)
        if not isinstance(payload, dict) or not payload.get("active"):
            meta["skipped"] = (payload or {}).get("reason") if isinstance(payload, dict) else "empty"
            meta["status"] = (payload or {}).get("status") if isinstance(payload, dict) else None
            return messages, meta
        section = str(payload.get("instructions") or "").strip()
        if not section:
            meta["skipped"] = "empty_instructions"
            return messages, meta
        meta["applied"] = True
        meta["status"] = payload.get("status")
        if logger is not None:
            logger.info("first encounter grounding mac=%s status=%s", mac, meta["status"])
        return apply_first_encounter_grounding(messages, section), meta
    except Exception as exc:
        meta["skipped"] = "error"
        if logger is not None:
            logger.warning("first encounter grounding failed (non-fatal): %s", type(exc).__name__)
        return messages, meta
