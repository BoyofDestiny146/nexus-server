"""Legacy and modern MCP payload helpers.

Older devices keep initialize + 2024-11-05. Devices that advertise
features.mcp_20260728 use server/discover and per-request metadata.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

LEGACY_PROTOCOL = "2024-11-05"
MODERN_PROTOCOL = "2026-07-28"
DISCOVER_ID = 3
TOOLS_LIST_ID = 2
INITIALIZE_ID = 1


def wants_modern_mcp(features: Optional[dict]) -> bool:
    return isinstance(features, dict) and features.get("mcp_20260728") is True


def modern_meta(client_name: str = "XiaozhiClient", client_version: str = "1.0.0") -> Dict[str, Any]:
    return {
        "io.modelcontextprotocol/protocolVersion": MODERN_PROTOCOL,
        "io.modelcontextprotocol/clientInfo": {
            "name": client_name,
            "version": client_version,
        },
        "io.modelcontextprotocol/clientCapabilities": {},
    }


def discover_payload(msg_id: int = DISCOVER_ID) -> Dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "method": "server/discover",
        "params": {"_meta": modern_meta()},
    }


def modern_tools_list_payload(msg_id: int = TOOLS_LIST_ID, cursor: Optional[str] = None) -> Dict[str, Any]:
    params: Dict[str, Any] = {"_meta": modern_meta()}
    if cursor:
        params["cursor"] = cursor
    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "method": "tools/list",
        "params": params,
    }


def attach_modern_call_meta(params: Dict[str, Any], vision: Optional[dict] = None) -> Dict[str, Any]:
    meta = modern_meta()
    if vision:
        meta["io.modelcontextprotocol/clientCapabilities"] = {
            "extensions": {"me.xiaozhi/vision": vision}
        }
    out = dict(params)
    out["_meta"] = meta
    return out


def discovery_supports_modern(result: Any) -> bool:
    if not isinstance(result, dict):
        return False
    versions = result.get("supportedVersions") or []
    return MODERN_PROTOCOL in versions
