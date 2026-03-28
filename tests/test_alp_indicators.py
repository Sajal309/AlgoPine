from __future__ import annotations

import unittest
from datetime import datetime

from alp.indicators import AtrIndicator, SessionVwapIndicator
from alp.models import Candle


class IndicatorTests(unittest.TestCase):
    def test_atr_indicator_bootstraps_with_simple_average(self) -> None:
        indicator = AtrIndicator(3)
        candles = [
            Candle(datetime(2026, 3, 1, 9, 15), 100, 105, 99, 104, 10),
            Candle(datetime(2026, 3, 1, 9, 20), 104, 108, 102, 107, 12),
            Candle(datetime(2026, 3, 1, 9, 25), 107, 109, 104, 105, 15),
        ]
        values = [indicator.update(candle) for candle in candles]
        self.assertIsNone(values[0])
        self.assertIsNone(values[1])
        self.assertAlmostEqual(values[2] or 0.0, (6 + 6 + 5) / 3, places=4)

    def test_session_vwap_resets_each_day(self) -> None:
        indicator = SessionVwapIndicator()
        day_one = Candle(datetime(2026, 3, 1, 9, 15), 100, 102, 99, 101, 10)
        day_two = Candle(datetime(2026, 3, 2, 9, 15), 200, 202, 198, 201, 5)
        indicator.update(day_one)
        value = indicator.update(day_two)
        self.assertAlmostEqual(value or 0.0, (202 + 198 + 201) / 3, places=4)


if __name__ == "__main__":
    unittest.main()
