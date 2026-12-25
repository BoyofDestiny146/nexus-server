"""Dual MCP payload helpers keep legacy devices on 2024-11-05."""
from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location(
    "mcp_protocol",
    ROOT / "core/providers/tools/device_mcp/mcp_protocol.py",
)
_MOD = importlib.util.module_from_spec(_SPEC)
assert _SPEC.loader is not None
_SPEC.loader.exec_module(_MOD)
attach_modern_call_meta = _MOD.attach_modern_call_meta
discover_payload = _MOD.discover_payload
discovery_supports_modern = _MOD.discovery_supports_modern
modern_tools_list_payload = _MOD.modern_tools_list_payload
wants_modern_mcp = _MOD.wants_modern_mcp


class McpProtocolTests(unittest.TestCase):
    def test_legacy_hello_does_not_select_modern(self):
        self.assertFalse(wants_modern_mcp(None))
        self.assertFalse(wants_modern_mcp({"mcp": True}))
        self.assertFalse(wants_modern_mcp({"mcp": True, "mcp_20260728": False}))

    def test_modern_flag_selects_modern(self):
        self.assertTrue(wants_modern_mcp({"mcp": True, "mcp_20260728": True}))

    def test_discover_payload_uses_integer_id_and_modern_meta(self):
        payload = discover_payload()
        self.assertEqual(payload["id"], 3)
        self.assertEqual(payload["method"], "server/discover")
        self.assertEqual(
            payload["params"]["_meta"]["io.modelcontextprotocol/protocolVersion"],
            "2026-07-28",
        )

    def test_modern_list_keeps_cursor(self):
        payload = modern_tools_list_payload(cursor="page-2")
        self.assertEqual(payload["params"]["cursor"], "page-2")
        self.assertIn("_meta", payload["params"])

    def test_discovery_requires_modern_version(self):
        self.assertTrue(discovery_supports_modern({"supportedVersions": ["2026-07-28"]}))
        self.assertFalse(discovery_supports_modern({"supportedVersions": ["2024-11-05"]}))

    def test_photo_call_carries_vision_only_in_meta(self):
        params = attach_modern_call_meta(
            {"name": "self.camera.take_photo", "arguments": {"question": "what"}},
            vision={"url": "http://vision.local/explain", "token": "secret"},
        )
        self.assertNotIn("token", params["arguments"])
        vision = params["_meta"]["io.modelcontextprotocol/clientCapabilities"]["extensions"][
            "me.xiaozhi/vision"
        ]
        self.assertEqual(vision["url"], "http://vision.local/explain")


if __name__ == "__main__":
    unittest.main()
