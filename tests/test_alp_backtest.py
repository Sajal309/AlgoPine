from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from datetime import datetime

from alp.backtest import evaluate_historical_exit, parse_tradingview_export_csv, parse_tradingview_pivot_lookup
from alp.config import StrategyConfig
from alp.models import Candle
from alp.strategy_engine import BankNiftyFibStrategy
from alp.security_mapper import HigherTimeframeMapper, closes_interval_bucket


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

    def test_parse_export_csv_builds_daily_pivot_lookup(self) -> None:
        content = """time,open,high,low,close,Fib R1,Fib R2,Fib R3,Fib S1,Fib S2,Fib S3,VWAP,Volume
1757303100,54216.55,54233.55,54093.25,54177.05,54272.19033333334,54411.07633333334,54635.88333333334,53822.57633333334,53683.69033333334,53458.88333333334,54167.95,3445834
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "tv.csv"
            path.write_text(content, encoding="utf-8")
            pivots = parse_tradingview_pivot_lookup(path)
        pivot = pivots[datetime(2025, 9, 8).date()]
        self.assertAlmostEqual(pivot.pivot, 54047.38333333334)
        self.assertAlmostEqual(pivot.r1, 54272.19033333334)
        self.assertAlmostEqual(pivot.s1, 53822.57633333334)


class AggregationTimingTests(unittest.TestCase):
    def test_15m_from_5m_closes_on_last_sub_bar(self) -> None:
        self.assertFalse(closes_interval_bucket(datetime(2025, 9, 29, 11, 5), 15, 5))
        self.assertTrue(closes_interval_bucket(datetime(2025, 9, 29, 11, 10), 15, 5))

    def test_5m_from_1m_closes_on_last_sub_bar(self) -> None:
        self.assertFalse(closes_interval_bucket(datetime(2025, 9, 29, 11, 18), 5, 1))
        self.assertTrue(closes_interval_bucket(datetime(2025, 9, 29, 11, 19), 5, 1))

    def test_historical_mapper_exposes_confirmed_15m_on_next_5m_bar(self) -> None:
        mapper = HigherTimeframeMapper(15, 5, mode="historical")
        candles = [
            Candle(timestamp=datetime(2025, 9, 29, 11, 0), open=100, high=102, low=99, close=101, volume=10),
            Candle(timestamp=datetime(2025, 9, 29, 11, 5), open=101, high=103, low=100, close=102, volume=11),
            Candle(timestamp=datetime(2025, 9, 29, 11, 10), open=102, high=104, low=101, close=103, volume=12),
            Candle(timestamp=datetime(2025, 9, 29, 11, 15), open=103, high=105, low=102, close=104, volume=13),
        ]
        snapshots = [mapper.advance(candle) for candle in candles]
        self.assertIsNone(snapshots[0].visible_close)
        self.assertIsNone(snapshots[1].visible_close)
        self.assertIsNone(snapshots[2].visible_close)
        self.assertEqual(snapshots[2].raw_close, 103)
        self.assertEqual(snapshots[3].visible_close, 103)

    def test_historical_mapper_carries_forward_last_confirmed_value(self) -> None:
        mapper = HigherTimeframeMapper(15, 5, mode="historical")
        candles = [
            Candle(timestamp=datetime(2025, 9, 29, 11, 0), open=100, high=102, low=99, close=101, volume=10),
            Candle(timestamp=datetime(2025, 9, 29, 11, 5), open=101, high=103, low=100, close=102, volume=11),
            Candle(timestamp=datetime(2025, 9, 29, 11, 10), open=102, high=104, low=101, close=103, volume=12),
            Candle(timestamp=datetime(2025, 9, 29, 11, 15), open=103, high=105, low=102, close=104, volume=13),
            Candle(timestamp=datetime(2025, 9, 29, 11, 20), open=104, high=106, low=103, close=105, volume=14),
        ]
        snapshots = [mapper.advance(candle) for candle in candles]
        self.assertEqual(snapshots[3].visible_close, 103)
        self.assertEqual(snapshots[4].visible_close, 103)


class HistoricalExitTests(unittest.TestCase):
    def test_entry_bar_does_not_stop_out_with_new_position(self) -> None:
        strategy = BankNiftyFibStrategy(StrategyConfig(enable_fib_gap_filter=False))
        pending = strategy.plan_touch_entry(
            timestamp=datetime(2025, 9, 8, 11, 50),
            low=99,
            high=101,
            reference_price=100,
            contract_expiry="2025-09-11",
            contract_security_id="dummy",
        )
        self.assertIsNone(pending)

        strategy.state.position = None
        from alp.models import PositionState

        strategy.state.position = PositionState(
            direction="long",
            entry_time=datetime(2025, 9, 8, 11, 55),
            entry_underlying_price=100,
            entry_pivot_price=100,
            selected_strike=100,
            selected_option_type="CE",
            selected_expiry="2025-09-11",
            selected_security_id="dummy",
            quantity=1,
            initial_atr_stop=95,
            extreme_since_entry=105,
            active_stop=95,
            correlation_id="corr",
        )
        signal = evaluate_historical_exit(
            strategy=strategy,
            timestamp=datetime(2025, 9, 8, 11, 55),
            low=94,
            high=106,
            close=101,
            active_stop_order=95,
            just_filled_entry=True,
        )
        self.assertIsNone(signal)
        self.assertIsNotNone(strategy.state.position)

    def test_previous_bar_stop_can_exit_current_bar(self) -> None:
        from alp.models import PositionState

        strategy = BankNiftyFibStrategy(StrategyConfig(enable_fib_gap_filter=False))
        strategy.state.position = PositionState(
            direction="short",
            entry_time=datetime(2025, 10, 21, 13, 50),
            entry_underlying_price=58086.6,
            entry_pivot_price=58080,
            selected_strike=58100,
            selected_option_type="PE",
            selected_expiry="2025-10-23",
            selected_security_id="dummy",
            quantity=1,
            initial_atr_stop=58110,
            extreme_since_entry=58060,
            active_stop=58061.35,
            correlation_id="corr-short",
        )
        signal = evaluate_historical_exit(
            strategy=strategy,
            timestamp=datetime(2025, 10, 21, 13, 55),
            low=58040,
            high=58070,
            close=58050,
            active_stop_order=58061.35,
            just_filled_entry=False,
        )
        self.assertIsNotNone(signal)
        assert signal is not None
        self.assertEqual(signal.signal_type, "exit_short")
        self.assertEqual(signal.underlying_price, 58061.35)
        self.assertEqual(signal.details["reason"], "stop")


if __name__ == "__main__":
    unittest.main()
