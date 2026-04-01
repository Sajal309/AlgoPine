from __future__ import annotations

import unittest
from datetime import date, datetime
from pathlib import Path

from india_momentum.config import load_config
from india_momentum.models import Candle, ScanCandidate
from india_momentum.portfolio import PaperPortfolio
from india_momentum.signals import locate_entry, process_position_day


class IndiaMomentumSignalsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = load_config(Path("/Users/sajal/Documents/AlgoPine/india_momentum/example.toml"))
        self.portfolio = PaperPortfolio(self.config.risk.account_equity)
        self.candidate = ScanCandidate(
            scan_date=date(2026, 3, 10),
            execution_date=date(2026, 3, 11),
            symbol="TESTCO",
            company_name="Test Co",
            industry="Capital Goods",
            security_id="1234",
            exchange_segment="NSE_EQ",
            instrument="EQUITY",
            setup_type="inside_day",
            score=0.99,
            rs20=0.25,
            rs60=0.45,
            relative_volume=1.8,
            trigger_price=110.0,
            structural_stop=108.0,
            previous_high=110.0,
            previous_low=108.0,
            setup_close=109.8,
            regime="strong",
            risk_multiplier=1.0,
            notes={},
        )

    def test_locate_entry_uses_next_bar_open_for_fill(self) -> None:
        bars = self._intraday_bars()
        position, signals, fill_index = locate_entry(self.config, self.portfolio, self.candidate, bars)
        self.assertIsNotNone(position)
        self.assertEqual(fill_index, 16)
        self.assertEqual(signals[0].signal_type, "entry")
        self.assertAlmostEqual(position.entry_price, 110.2, places=4)

    def test_process_position_day_partials_then_force_closes(self) -> None:
        bars = self._intraday_bars()
        position, _, fill_index = locate_entry(self.config, self.portfolio, self.candidate, bars)
        assert position is not None
        processed, signals, trade = process_position_day(
            self.config,
            position,
            bars,
            daily_ema9=109.0,
            start_index=fill_index or 0,
            force_close=True,
        )
        self.assertIsNotNone(trade)
        self.assertTrue(any(signal.signal_type == "partial_exit" for signal in signals))
        self.assertEqual(trade.reason, "force_close")
        self.assertGreater(processed.realized_pnl, 0.0)

    def _intraday_bars(self) -> list[Candle]:
        values = [
            ("09:15", 109.1, 109.3, 109.0, 109.2),
            ("09:16", 109.2, 109.4, 109.1, 109.3),
            ("09:17", 109.3, 109.5, 109.2, 109.4),
            ("09:18", 109.3, 109.4, 109.2, 109.3),
            ("09:19", 109.2, 109.5, 109.1, 109.4),
            ("09:20", 109.3, 109.6, 109.2, 109.5),
            ("09:21", 109.4, 109.7, 109.3, 109.6),
            ("09:22", 109.4, 109.7, 109.4, 109.6),
            ("09:23", 109.5, 109.8, 109.4, 109.7),
            ("09:24", 109.6, 109.8, 109.5, 109.7),
            ("09:25", 109.7, 109.9, 109.6, 109.8),
            ("09:26", 109.8, 109.9, 109.6, 109.8),
            ("09:27", 109.7, 109.9, 109.6, 109.8),
            ("09:28", 109.8, 109.9, 109.7, 109.8),
            ("09:29", 109.8, 109.9, 109.7, 109.8),
            ("09:30", 109.9, 110.1, 109.8, 110.0),
            ("09:31", 110.2, 110.6, 110.0, 110.4),
            ("09:32", 110.5, 117.0, 110.4, 116.5),
            ("15:20", 116.4, 116.6, 116.1, 116.2),
        ]
        bars: list[Candle] = []
        for raw_time, open_, high, low, close in values:
            hour, minute = raw_time.split(":")
            bars.append(
                Candle(
                    timestamp=datetime(2026, 3, 11, int(hour), int(minute)),
                    open=open_,
                    high=high,
                    low=low,
                    close=close,
                    volume=50_000,
                    symbol="TESTCO",
                    source="test",
                )
            )
        return bars


if __name__ == "__main__":
    unittest.main()
