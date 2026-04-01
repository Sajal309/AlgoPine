from __future__ import annotations

import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

from india_momentum.config import load_config
from india_momentum.models import Candle, UniverseMember
from india_momentum.scanner import scan_universe


class IndiaMomentumScannerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = load_config(Path("/Users/sajal/Documents/AlgoPine/india_momentum/example.toml"))
        self.scan_date = date(2026, 3, 10)
        self.execution_date = date(2026, 3, 11)
        self.member = UniverseMember(
            company_name="Test Co",
            industry="Capital Goods",
            symbol="TESTCO",
            series="EQ",
            isin_code="INE000000001",
            security_id="1234",
            exchange_segment="NSE_EQ",
            instrument="EQUITY",
        )

    def test_scan_universe_detects_inside_day_candidate(self) -> None:
        benchmark = self._benchmark_history()
        bars = self._stock_history()
        regime, candidates = scan_universe(
            self.config,
            [self.member],
            {"TESTCO": bars},
            benchmark,
            self.scan_date,
            self.execution_date,
        )
        self.assertEqual(regime.label, "strong")
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].symbol, "TESTCO")
        self.assertEqual(candidates[0].setup_type, "inside_day")

    def _benchmark_history(self) -> list[Candle]:
        bars: list[Candle] = []
        start = self.scan_date - timedelta(days=70)
        for offset in range(71):
            trade_date = start + timedelta(days=offset)
            value = 200 + offset
            bars.append(
                Candle(
                    timestamp=datetime.combine(trade_date, datetime.min.time()),
                    open=value - 1,
                    high=value + 1,
                    low=value - 2,
                    close=value,
                    volume=1_000_000,
                    symbol="NIFTY",
                    source="test",
                )
            )
        return bars

    def _stock_history(self) -> list[Candle]:
        bars: list[Candle] = []
        start = self.scan_date - timedelta(days=70)
        for offset in range(68):
            trade_date = start + timedelta(days=offset)
            value = 100 + offset * 0.05
            bars.append(
                Candle(
                    timestamp=datetime.combine(trade_date, datetime.min.time()),
                    open=value - 0.4,
                    high=value + 0.8,
                    low=value - 0.8,
                    close=value + 0.4,
                    volume=1_500_000,
                    symbol="TESTCO",
                    source="test",
                )
            )
        previous_date = self.scan_date - timedelta(days=1)
        bars.append(
            Candle(
                timestamp=datetime.combine(previous_date, datetime.min.time()),
                open=108.0,
                high=111.0,
                low=107.0,
                close=109.5,
                volume=2_000_000,
                symbol="TESTCO",
                source="test",
            )
        )
        bars.append(
            Candle(
                timestamp=datetime.combine(self.scan_date, datetime.min.time()),
                open=109.0,
                high=110.0,
                low=108.0,
                close=109.8,
                volume=2_100_000,
                symbol="TESTCO",
                source="test",
            )
        )
        return bars


if __name__ == "__main__":
    unittest.main()
