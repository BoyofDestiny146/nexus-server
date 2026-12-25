"""OTA application.version normalization for ai_device.app_version."""
from __future__ import annotations

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load_normalize():
    src = (ROOT / "config/careconnect_db.py").read_text()
    tree = ast.parse(src)
    wanted = None
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "normalize_app_version":
            wanted = ast.Module(body=[node], type_ignores=[])
            ast.fix_missing_locations(wanted)
            break
    if wanted is None:
        raise AssertionError("normalize_app_version not found")
    ns: dict = {}
    exec("from typing import Optional", ns)
    exec(compile(wanted, "careconnect_db.py", "exec"), ns)
    return ns["normalize_app_version"]


normalize_app_version = _load_normalize()


class OtaAppVersionTests(unittest.TestCase):
    def test_keeps_reported_version(self):
        self.assertEqual(normalize_app_version("2.0.3"), "2.0.3")

    def test_strips_and_caps_length(self):
        self.assertEqual(normalize_app_version("  1.2.3  "), "1.2.3")
        self.assertEqual(normalize_app_version("v" * 25), "v" * 20)

    def test_empty_is_ignored(self):
        self.assertIsNone(normalize_app_version(None))
        self.assertIsNone(normalize_app_version("  "))

    def test_ota_handler_persists_version_fail_open(self):
        src = (ROOT / "core/api/ota_handler.py").read_text()
        self.assertIn("record_ota_checkin", src)
        self.assertIn("OTA version persist failed (non-fatal)", src)


if __name__ == "__main__":
    unittest.main()
