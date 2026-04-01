from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from india_momentum.config import load_config, parse_session_window


class IndiaMomentumConfigTests(unittest.TestCase):
    def test_parse_session_window(self) -> None:
        session = parse_session_window("0915-1030")
        self.assertEqual(session.start.hour, 9)
        self.assertEqual(session.start.minute, 15)
        self.assertEqual(session.end.hour, 10)
        self.assertEqual(session.end.minute, 30)

    def test_load_config_with_custom_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "config.toml"
            path.write_text(
                """
[dhan]
client_id = "abc"

[universe]
exclusions = ["FOO", "BAR"]

[runtime]
watchlist_symbols = ["AAPL", "MSFT"]

[paths]
root = "/tmp/india-momentum"
                """.strip(),
                encoding="utf-8",
            )
            config = load_config(path)
            self.assertEqual(config.dhan.client_id, "abc")
            self.assertEqual(config.universe.exclusions, ("FOO", "BAR"))
            self.assertEqual(config.runtime.watchlist_symbols, ("AAPL", "MSFT"))
            self.assertEqual(str(config.paths.root), "/tmp/india-momentum")


if __name__ == "__main__":
    unittest.main()
