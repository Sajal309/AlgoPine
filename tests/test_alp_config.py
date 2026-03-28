from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from alp.config import load_config, parse_session_window


class AlpConfigTests(unittest.TestCase):
    def test_parse_session_window(self) -> None:
        session = parse_session_window("1100-1200")
        self.assertEqual(session.start.hour, 11)
        self.assertEqual(session.end.minute, 0)

    def test_load_config_from_toml(self) -> None:
        content = """
[dhan]
client_id = "abc"
underlying_security_id = "13"

[runtime]
mode = "paper"
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "config.toml"
            path.write_text(content, encoding="utf-8")
            config = load_config(path)
        self.assertEqual(config.dhan.client_id, "abc")
        self.assertEqual(config.dhan.underlying_security_id, "13")
        self.assertEqual(config.runtime.mode, "paper")


if __name__ == "__main__":
    unittest.main()
