"""OTA and WebSocket hello registration metadata wiring.

Synthetic payloads only. Does not contact live Nexus.
"""
from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config.device_registration import (  # noqa: E402
    parse_device_registration,
    registration_from_payload,
)


class DeviceRegistrationValidationTests(unittest.TestCase):
    def test_accepts_commissioning_payload(self):
        parsed = registration_from_payload(
            {
                "application": {"version": "2.0.0"},
                "device_registration": {
                    "agent_name": "Betty",
                    "device_category": "ThirdReality",
                    "firmware_version": "2.0.0",
                },
            }
        )
        self.assertEqual(parsed["agent_name"], "Betty")
        self.assertEqual(parsed["device_category"], "thirdreality")
        self.assertEqual(parsed["firmware_version"], "2.0.0")

    def test_legacy_payload_without_metadata(self):
        self.assertEqual(
            registration_from_payload({"application": {"version": "1.8.0"}}),
            {},
        )

    def test_invalid_metadata_is_dropped(self):
        self.assertEqual(
            parse_device_registration(
                {
                    "agent_name": "bad\nname",
                    "device_category": "watch",
                    "firmware_version": "v" * 30,
                }
            ),
            {},
        )

    def test_wifi_secrets_are_ignored(self):
        parsed = registration_from_payload(
            {
                "ssid": "ExampleNetwork",
                "password": "example-password",
                "device_registration": {
                    "agent_name": "Betty",
                    "device_category": "thirdreality",
                    "ssid": "ExampleNetwork",
                    "password": "example-password",
                },
            }
        )
        self.assertEqual(
            parsed,
            {"agent_name": "Betty", "device_category": "thirdreality"},
        )
        self.assertNotIn("ssid", parsed)
        self.assertNotIn("password", parsed)


class DeviceRegistrationWiringTests(unittest.TestCase):
    def test_ota_handler_passes_registration_fail_open(self):
        src = (ROOT / "core/api/ota_handler.py").read_text()
        self.assertIn("registration_from_payload", src)
        self.assertIn("record_ota_checkin(device_id, version, registration=registration or None)", src)
        self.assertIn("OTA version persist failed (non-fatal)", src)

    def test_hello_applies_same_registration_path(self):
        src = (ROOT / "core/handle/helloHandle.py").read_text()
        self.assertIn("registration_from_payload", src)
        self.assertIn("ensure_watcher_device, mac, registration", src)
        self.assertIn("negotiate_delivery_ack", src)
        hello_fn = src.split("async def handleHelloMessage", 1)[1]
        send_at = hello_fn.index("await conn.websocket.send")
        register_at = hello_fn.index("_cc_apply_hello_registration")
        self.assertLess(send_at, register_at)

    def test_connect_path_still_registers_by_mac_only(self):
        src = (ROOT / "core/connection.py").read_text()
        self.assertIn("ensure_watcher_device(self.device_id or \"\")", src)

    def test_persist_helpers_accept_registration(self):
        src = (ROOT / "config/careconnect_db.py").read_text()
        tree = ast.parse(src)
        names = {
            node.name: node
            for node in tree.body
            if isinstance(node, ast.FunctionDef)
        }
        self.assertIn("registration", [a.arg for a in names["ensure_watcher_device"].args.args])
        self.assertIn("registration", [a.arg for a in names["record_ota_checkin"].args.args])
        self.assertIn("_apply_registration_sql", src)
        self.assertIn("concurrent administrator", src)
        self.assertIn("pymysql.err.IntegrityError", src)
        self.assertIn("Do not let optional", src)


if __name__ == "__main__":
    unittest.main()
