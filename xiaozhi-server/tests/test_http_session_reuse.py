"""CustomTTS and local memory reuse one HTTP session per provider instance."""
from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class HttpSessionReuseTests(unittest.TestCase):
    def test_custom_tts_reuses_session(self):
        src = (ROOT / "core/providers/tts/custom.py").read_text()
        self.assertIn("self._http = requests.Session()", src)
        self.assertIn("self._http.post(", src)
        self.assertIn("self._http.get(", src)
        self.assertNotIn("requests.post(self.url", src)
        self.assertNotIn("requests.get(self.url", src)

    def test_memory_embed_reuses_session(self):
        src = (ROOT / "core/providers/memory/mem_local_vector/mem_local_vector.py").read_text()
        self.assertIn("self._http = requests.Session()", src)
        self.assertIn("self._http.post(", src)
        self.assertIn("/api/embeddings", src)


if __name__ == "__main__":
    unittest.main()
