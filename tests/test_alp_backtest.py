from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from alp.backtest import parse_tradingview_export_csv


class TradingViewExportParsingTests(unittest.TestCase):
    def test_parse_export_csv_converts_utc_unix_to_ist_naive(self) -> None:
        content = """time,open,high,low,close,VWAP,Volume
1757303100,54216.55,54233.55,54093.25,54177.05,54167.95,3445834
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "tv.csv"
            path.write_text(content, encoding="utf-8")
            candles = parse_tradingview_export_csv(path)
        self.assertEqual(len(candles), 1)
        self.assertEqual(candles[0].timestamp.strftime("%Y-%m-%d %H:%M"), "2025-09-08 09:15")
        self.assertEqual(candles[0].volume, 3445834.0)


if __name__ == "__main__":
    unittest.main()
