from __future__ import annotations

import unittest
from pathlib import Path

from goc_backtest.tradingview import infer_underlying, parse_tradingview_csv


CSV_PATH = Path("/Users/sajal/Downloads/fib_gap_edit_NSE_BANKNIFTY_2026-03-26_06826.csv")


class TradingViewCsvTests(unittest.TestCase):
    def test_infer_underlying_from_filename(self) -> None:
        self.assertEqual(infer_underlying(CSV_PATH), "BANKNIFTY")

    def test_parse_pairs_entry_and_exit_rows(self) -> None:
        trades = parse_tradingview_csv(CSV_PATH, underlying="BANKNIFTY")
        self.assertEqual(len(trades), 38)
        first = trades[0]
        self.assertEqual(first.trade_no, 1)
        self.assertEqual(first.direction, "LONG")
        self.assertEqual(first.option_side, "CE")
        self.assertEqual(first.quantity, 18)
        self.assertEqual(first.entry_time.strftime("%Y-%m-%d %H:%M"), "2025-09-08 11:55")
        self.assertEqual(first.exit_time.strftime("%Y-%m-%d %H:%M"), "2025-09-08 12:10")


if __name__ == "__main__":
    unittest.main()
