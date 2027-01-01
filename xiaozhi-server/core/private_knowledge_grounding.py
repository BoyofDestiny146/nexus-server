"""Private Client Knowledge grounding for XiaoZhi. Fail-open.

Authorization is enforced by the API before retrieval. This module only
appends a bounded companion-visible section to the current LLM call.
"""
from __future__ import annotations

from typing import Any, Callable

MAX_RESULTS = 3
MAX_CHARS = 1200


def format_private_section(payload: dict[str, Any] | None) -> str:
    if not isinstance(payload, dict) or not payload.get("allowed"):
        return ""
    results = payload.get("results") or []
    if not isinstance(results, list) or not results:
        return ""
    lines = ["Private client knowledge (authorized companion-visible records only):"]
    used = 0
    for item in results[:MAX_RESULTS]:
        if not isinstance(item, dict):
            continue
        line = (
            f"- [{item.get('category') or ''}] {item.get('title') or ''}: "
            f"{item.get('content') or ''}"
        ).strip()
        if used + len(line) > MAX_CHARS:
            break
        lines.append(line)
        used += len(line)
    if len(lines) == 1:
        return ""
    lines.append(
        "Use this only as personal context. Do not treat historical observations as current medical conditions. "
        "Do not provide medical reassurance from these notes. Do not present inferences as established facts. "
        "BridgingCare remains the source for recorded sensor measurements."
    )
    return "\n".join(lines)


def apply_private_grounding(messages: list[dict[str, Any]], section: str) -> list[dict[str, Any]]:
    if not section:
        return messages
    out = [dict(m) for m in messages]
    for row in out:
        if row.get("role") == "system":
            row["content"] = ((row.get("content") or "").rstrip() + "\n\n" + section).strip()
            return out
    out.insert(0, {"role": "system", "content": section})
    return out


def ground_private_messages(
    *,
    mac: str,
    query: str,
    messages: list[dict[str, Any]],
    search: Callable[..., dict[str, Any] | None],
    logger=None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    meta = {"grounding_applied": False, "results": 0, "skipped": None}
    try:
        payload = search(mac, query, limit=MAX_RESULTS)
        section = format_private_section(payload)
        if not section:
            meta["skipped"] = "empty_or_denied"
            return messages, meta
        meta["grounding_applied"] = True
        meta["results"] = min(len((payload or {}).get("results") or []), MAX_RESULTS)
        if logger is not None:
            logger.info(
                f"private knowledge lookup mac={mac} results={meta['results']} grounding_applied=true"
            )
        return apply_private_grounding(messages, section), meta
    except Exception as exc:
        meta["skipped"] = "error"
        if logger is not None:
            logger.warning(f"private knowledge grounding failed (non-fatal): {type(exc).__name__}")
        return messages, meta
