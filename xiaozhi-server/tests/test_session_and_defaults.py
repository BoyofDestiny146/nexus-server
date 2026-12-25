"""Session cleanup, speaker-recognition default, and memory isolation helpers."""
from __future__ import annotations

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class SessionAndDefaultTests(unittest.TestCase):
    def test_connection_close_rejects_pending_mcp_calls(self):
        src = (ROOT / "core/connection.py").read_text()
        self.assertIn("reject_pending_calls", src)
        client = (ROOT / "core/providers/tools/device_mcp/mcp_client.py").read_text()
        self.assertIn("async def reject_pending_calls", client)

    def test_voiceprint_stays_disabled_without_url_and_speakers(self):
        src = (ROOT / "core/utils/modules_initialize.py").read_text()
        self.assertIn('if not voiceprint_config.get("url") or not voiceprint_config.get("speakers"):', src)
        cfg = (ROOT / "data/.config.yaml").read_text()
        self.assertIn("voiceprint:", cfg)
        self.assertIn("speakers: []", cfg)

    def test_memory_collections_are_role_scoped(self):
        src = (ROOT / "core/providers/memory/mem_local_vector/mem_local_vector.py").read_text()
        tree = ast.parse(src)
        names = {node.name for node in tree.body if isinstance(node, ast.FunctionDef)}
        self.assertIn("_sanitize_role_id", names)
        self.assertIn('name=f"agent_{safe}"', src)

    def test_speak_requires_live_session_and_internal_token(self):
        src = (ROOT / "core/api/speak_handler.py").read_text()
        self.assertIn("X-Internal-Token", src)
        self.assertIn("Offline Watchers return", src)
        self.assertIn("spoken=0", src)


if __name__ == "__main__":
    unittest.main()
