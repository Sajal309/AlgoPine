from __future__ import annotations

import unittest
from datetime import datetime

from alp.config import StrategyConfig
from alp.models import Candle, DailyOHLC
from alp.strategy_engine import BankNiftyFibStrategy


class StrategyEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.strategy = BankNiftyFibStrategy(
            StrategyConfig(
                enable_fib_gap_filter=False,
                max_pivot_vwap_gap_pct=1.0,
            )
        )
        self.strategy.set_previous_day(
            DailyOHLC(
                trade_date=datetime(2026, 3, 27).date(),
                open=52000,
                high=53000,
                low=52000,
                close=52500,
                volume=1000,
            )
        )
        for index, price in enumerate([52300, 52350, 52400, 52450, 52500, 52550, 52600, 52650, 52700, 52750], start=1):
            candle = Candle(
                timestamp=datetime(2026, 3, 28, 10, (index - 1) * 5),
                open=price,
                high=price + 20,
                low=price - 20,
                close=price + 10,
                volume=100,
            )
            self.strategy.update_5m_bar(candle)
        first_fifteen = Candle(
            timestamp=datetime(2026, 3, 28, 10, 45),
            open=52150,
            high=52250,
            low=52100,
            close=52200,
            volume=3000,
        )
        self.strategy.update_15m_bar(first_fifteen)
        second_fifteen = Candle(
            timestamp=datetime(2026, 3, 28, 11, 0),
            open=52800,
            high=53100,
            low=52780,
            close=52980,
            volume=1500,
        )
        self.strategy.update_15m_bar(second_fifteen)

    def test_refresh_armed_pivot_sets_long_when_filters_match(self) -> None:
        events = self.strategy.refresh_armed_pivot(datetime(2026, 3, 28, 11, 5))
        self.assertTrue(events)
        self.assertEqual(events[0].signal_type, "armed_long")
        self.assertIsNotNone(self.strategy.state.armed_pivot)

    def test_touch_entry_creates_position(self) -> None:
        self.strategy.refresh_armed_pivot(datetime(2026, 3, 28, 11, 5))
        pivot = self.strategy.state.armed_pivot
        self.assertIsNotNone(pivot)
        event = self.strategy.evaluate_touch_entry(
            datetime(2026, 3, 28, 11, 6),
            low=(pivot or 0.0) - 5,
            high=(pivot or 0.0) + 5,
            reference_price=pivot or 0.0,
            contract_expiry="2026-04-02",
            contract_security_id="12345",
        )
        self.assertIsNotNone(event)
        self.assertEqual(event.signal_type, "entry_long")
        self.assertIsNotNone(self.strategy.state.position)

    def test_exit_triggers_on_eod(self) -> None:
        self.strategy.refresh_armed_pivot(datetime(2026, 3, 28, 11, 5))
        pivot = self.strategy.state.armed_pivot or 0.0
        self.strategy.evaluate_touch_entry(
            datetime(2026, 3, 28, 11, 6),
            low=pivot - 5,
            high=pivot + 5,
            reference_price=pivot,
            contract_expiry="2026-04-02",
            contract_security_id="12345",
        )
        exit_event = self.strategy.evaluate_exit(
            datetime(2026, 3, 28, 15, 15),
            low=pivot - 10,
            high=pivot + 30,
            close=pivot + 20,
        )
        self.assertIsNotNone(exit_event)
        self.assertEqual(exit_event.details["reason"], "eod")
        self.assertIsNone(self.strategy.state.position)


if __name__ == "__main__":
    unittest.main()
