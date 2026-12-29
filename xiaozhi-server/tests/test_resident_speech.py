"""Provider errors, ASR language, and camera failure stay resident-safe."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.utils.resident_speech import (  # noqa: E402
    SAFE_ASR_RETRY,
    SAFE_CAMERA_UNAVAILABLE,
    SAFE_PROVIDER_FAILURE,
    looks_like_provider_error,
    recognition_decision,
    safe_spoken_reply,
)


RAW_ERROR = (
    "cdb9beadbbb293e85803c569b01bd37ed059d2715faa7bb405f31caa6', "
    "'type': 'api_error', 'param': None, 'code': None}}"
)


class ResidentSpeechTest(unittest.TestCase):
    def test_http_200_error_body_is_not_spoken(self):
        self.assertTrue(looks_like_provider_error(RAW_ERROR))
        spoken = safe_spoken_reply(RAW_ERROR)
        self.assertEqual(spoken, SAFE_PROVIDER_FAILURE)
        self.assertNotIn("api_error", spoken)
        self.assertNotIn("cdb9bead", spoken)

    def test_normal_reply_is_unchanged(self):
        text = "I'm here, Henry. How can I help?"
        self.assertEqual(safe_spoken_reply(text), text)

    def test_english_agent_rejects_chinese_transcript(self):
        decision = recognition_decision(
            "咩嗰啲嘢翻。",
            agent_language="English",
            asr_language="en",
            confidence=None,
        )
        self.assertFalse(decision["accept"])
        self.assertEqual(decision["reason"], "language_mismatch")
        self.assertEqual(decision["speak"], SAFE_ASR_RETRY)

    def test_chinese_agent_keeps_chinese_transcript(self):
        decision = recognition_decision(
            "你好吗",
            agent_language="zh-CN",
            asr_language="auto",
            confidence=None,
        )
        self.assertTrue(decision["accept"])

    def test_low_confidence_asks_to_repeat(self):
        decision = recognition_decision(
            "What's my oxygen level?",
            agent_language="en",
            confidence=0.1,
        )
        self.assertFalse(decision["accept"])
        self.assertEqual(decision["speak"], SAFE_ASR_RETRY)

    def test_camera_failure_line_has_no_internal_error(self):
        self.assertNotIn("MCP", SAFE_CAMERA_UNAVAILABLE)
        self.assertNotIn("upload", SAFE_CAMERA_UNAVAILABLE.lower())
        source = (ROOT / "core" / "connection.py").read_text()
        self.assertIn("SAFE_CAMERA_UNAVAILABLE", source)
        self.assertNotIn('describe\\s+(what|this|the|it)', source)
        self.assertIn("describe\\s+(this|that|what\\s+you\\s+see)", source)


if __name__ == "__main__":
    unittest.main()
