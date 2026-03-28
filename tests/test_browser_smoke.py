from __future__ import annotations

import os
import unittest
from pathlib import Path

from goc_backtest.browser import GoChartingBrowser


@unittest.skipUnless(os.environ.get("GOCHARTING_SMOKE"), "Set GOCHARTING_SMOKE=1 to run live browser smoke tests.")
class BrowserSmokeTests(unittest.TestCase):
    def test_load_chart_state_from_public_symbol(self) -> None:
        auth_state = os.environ.get("GOCHARTING_AUTH_STATE")
        browser = GoChartingBrowser(
            session="gocharting-smoke",
            auth_state=Path(auth_state) if auth_state else None,
            headful=bool(os.environ.get("GOCHARTING_HEADFUL")),
        )
        browser.ensure_open()
        browser._goto("NSE", "NIFTY2632425550CE")
        state = browser._chart_state()
        self.assertIn("bars", state)
        self.assertGreater(len(state["bars"]), 0)


if __name__ == "__main__":
    unittest.main()
