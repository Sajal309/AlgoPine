import unittest
from datetime import datetime
from algopine_platform.runtime_api import Bar
from algopine_platform.strategy_runtime import compile_pine_indicator

class TestIndicatorBypass(unittest.TestCase):
    def setUp(self):
        self.bars = [
            Bar(timestamp="2026-06-09T09:15:00", open=100.0, high=102.0, low=99.0, close=101.0, volume=100.0),
            Bar(timestamp="2026-06-09T09:20:00", open=101.0, high=103.0, low=100.0, close=102.0, volume=150.0),
            Bar(timestamp="2026-06-09T09:25:00", open=102.0, high=105.0, low=101.0, close=104.0, volume=200.0),
            Bar(timestamp="2026-06-10T09:15:00", open=105.0, high=106.0, low=103.0, close=104.0, volume=120.0),
            Bar(timestamp="2026-06-10T09:20:00", open=104.0, high=108.0, low=104.0, close=107.0, volume=180.0),
        ]

    def test_twap_compilation_and_execution(self):
        source = """//@version=6
indicator(title="Time Weighted Average Price", shorttitle="TWAP", overlay=true)
plot(close)
"""
        indicator_def = compile_pine_indicator(source)
        self.assertEqual(indicator_def.name, "Time Weighted Average Price")
        
        result = indicator_def.run(self.bars, {})
        series = result["indicator_series"]
        self.assertEqual(len(series), 1)
        self.assertEqual(series[0]["id"], "twap")
        
        # Test values
        # Day 1:
        # Bar 1 ohlc4 = (100+102+99+101)/4 = 100.5. TWAP = 100.5
        # Bar 2 ohlc4 = (101+103+100+102)/4 = 101.5. TWAP = (100.5+101.5)/2 = 101.0
        # Bar 3 ohlc4 = (102+105+101+104)/4 = 103.0. TWAP = (100.5+101.5+103)/3 = 101.6666...
        # Day 2 resets:
        # Bar 4 ohlc4 = (105+106+103+104)/4 = 104.5. TWAP = 104.5
        # Bar 5 ohlc4 = (104+108+104+107)/4 = 105.75. TWAP = (104.5+105.75)/2 = 105.125
        
        values = series[0]["values"]
        self.assertAlmostEqual(values[0], 100.5, places=4)
        self.assertAlmostEqual(values[1], 101.0, places=4)
        self.assertAlmostEqual(values[2], 101.6666666, places=4)
        self.assertAlmostEqual(values[3], 104.5, places=4)
        self.assertAlmostEqual(values[4], 105.125, places=4)

    def test_bollinger_bands_compilation_and_execution(self):
        source = """//@version=5
indicator("Bollinger Bands", overlay=true)
plot(close)
"""
        indicator_def = compile_pine_indicator(source)
        self.assertEqual(indicator_def.name, "Bollinger Bands")
        
        result = indicator_def.run(self.bars, {"length": 3, "mult": 2.0})
        series = result["indicator_series"]
        self.assertEqual(len(series), 3)
        self.assertEqual(series[0]["id"], "basis")
        self.assertEqual(series[1]["id"], "upper-band")
        self.assertEqual(series[2]["id"], "lower-band")
        
        # Test values at index 2 (length = 3)
        # Closes: 101, 102, 104
        # Mean = 102.33333333333333
        # Variance = ((101 - Mean)^2 + (102 - Mean)^2 + (104 - Mean)^2) / 3 = 1.5555555
        # StDev = 1.247219128924647
        # Upper = Mean + 2 * StDev = 104.8277...
        # Lower = Mean - 2 * StDev = 99.8388...
        
        basis_values = series[0]["values"]
        upper_values = series[1]["values"]
        lower_values = series[2]["values"]
        
        self.assertIsNone(basis_values[0])
        self.assertIsNone(basis_values[1])
        self.assertAlmostEqual(basis_values[2], 102.3333, places=4)
        self.assertAlmostEqual(upper_values[2], 104.8278, places=4)
        self.assertAlmostEqual(lower_values[2], 99.8389, places=4)

    def test_supertrend_compilation_and_execution(self):
        source = """//@version=5
indicator("Supertrend", overlay=true)
plot(close)
"""
        indicator_def = compile_pine_indicator(source)
        self.assertEqual(indicator_def.name, "Supertrend")
        
        result = indicator_def.run(self.bars, {"factor": 3, "multiplier": 1.5})
        series = result["indicator_series"]
        self.assertEqual(len(series), 1)
        self.assertEqual(series[0]["id"], "supertrend")
        
        values = series[0]["values"]
        self.assertIsNone(values[0])
        self.assertIsNone(values[1])
        self.assertIsNotNone(values[3])

if __name__ == "__main__":
    unittest.main()
