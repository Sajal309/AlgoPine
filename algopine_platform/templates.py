from __future__ import annotations

PYTHON_TEMPLATE = """from algopine_platform.models import InputField
from algopine_platform.runtime_api import StrategyDefinition, ema, crossover, crossunder


def build_strategy():
    schema = [
        InputField(name="fast", label="Fast EMA", type="int", default=9),
        InputField(name="slow", label="Slow EMA", type="int", default=21),
    ]

    def run(bars, params):
        closes = [bar.close for bar in bars]
        fast = ema(closes, int(params["fast"]))
        slow = ema(closes, int(params["slow"]))
        return {
            "indicator_series": [
                {"id": "fast", "label": "Fast EMA", "color": "#d1495b", "values": fast},
                {"id": "slow", "label": "Slow EMA", "color": "#2e6f95", "values": slow},
            ],
            "long_entries": crossover(fast, slow),
            "long_exits": crossunder(fast, slow),
            "short_entries": crossunder(fast, slow),
            "short_exits": crossover(fast, slow),
            "annotations": [],
        }

    return StrategyDefinition(
        name="EMA Crossover",
        description="Reference Python strategy template for AlgoPine V1.",
        input_schema=schema,
        run=run,
    )
"""


PINE_TEMPLATE = """//@version=5
strategy("EMA Crossover", overlay=true)

fast = input.int(9, "Fast EMA")
slow = input.int(21, "Slow EMA")

fast_ma = ta.ema(close, fast)
slow_ma = ta.ema(close, slow)

longCondition = ta.crossover(fast_ma, slow_ma)
shortCondition = ta.crossunder(fast_ma, slow_ma)

if longCondition
    strategy.entry("Long", strategy.long)

if shortCondition
    strategy.entry("Short", strategy.short)
"""

