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


PINE_INDICATOR_TEMPLATE = """//@version=5
indicator("EMA Overlay", overlay=true)

fast = input.int(9, "Fast EMA")
slow = input.int(21, "Slow EMA")

fast_ma = ta.ema(close, fast)
slow_ma = ta.ema(close, slow)

plot(fast_ma, "Fast EMA", color=color.teal)
plot(slow_ma, "Slow EMA", color=color.blue)
"""


SEEDED_INDICATOR_TEMPLATES = [
    {
        "name": "EMA Overlay",
        "description": "Source-visible moving average overlay for the current runtime.",
        "source": PINE_INDICATOR_TEMPLATE,
    },
    {
        "name": "Bollinger Bands",
        "description": "Source-visible bands overlay using SMA and standard deviation.",
        "source": """//@version=5
indicator("Bollinger Bands", overlay=true)

length = input.int(20, "Length")
mult = input.float(2.0, "Std Dev")

basis = ta.sma(close, length)
deviation = ta.stdev(close, length) * mult
upper = basis + deviation
lower = basis - deviation

plot(basis, "Basis", color=color.orange)
plot(upper, "Upper Band", color=color.blue)
plot(lower, "Lower Band", color=color.purple)
""",
    },
    {
        "name": "RSI Oscillator",
        "description": "Source-visible RSI indicator for the current runtime.",
        "source": """//@version=5
indicator("RSI Oscillator", overlay=false)

length = input.int(14, "Length")
rsi_value = ta.rsi(close, length)

plot(rsi_value, "RSI", color=color.aqua)
hline(70, "Overbought", color=color.red)
hline(30, "Oversold", color=color.green)
""",
    },
    {
        "name": "VWAP",
        "description": "Source-visible VWAP indicator for the current runtime.",
        "source": """//@version=5
indicator("VWAP", overlay=true)

vwap_value = ta.vwap(close)
plot(vwap_value, "VWAP", color=color.yellow)
""",
    },
    {
        "name": "TWAP",
        "description": "Time Weighted Average Price indicator.",
        "source": """//@version=6
indicator(title="Time Weighted Average Price", shorttitle="TWAP", overlay=true, timeframe="", timeframe_gaps=true)

anchor = input.timeframe(defval = "1D", title = "Anchor Period")
src = input(title = "Source", defval = ohlc4)
offset = input(0, title = "Offset", display = display.none)

twap(source, anchorChange) =>
    var prices = 0.0
    var count = 0

    if anchorChange
        prices := 0
        count := 0

    prices += source
    count += 1

    prices / count

twapValue = twap(src, timeframe.change(anchor))

plot(twapValue, title = "TWAP", color = #dd7a28, offset = offset)
""",
    },
    {
        "name": "Supertrend",
        "description": "Supertrend indicator calculated locally.",
        "source": """//@version=5
indicator("Supertrend", overlay=true)

factor = input.int(10, "ATR Length")
multiplier = input.float(3.0, "Factor")

[supertrend, direction] = ta.supertrend(factor, multiplier)

plot(supertrend, "Supertrend", color=color.green)
""",
    },
]


SEEDED_STRATEGY_FAMILIES = [
    {
        "family_name": "EMA Crossover",
        "python": {
            "name": "EMA Crossover Python",
            "description": "Seeded Python strategy template for AlgoPine V1.",
            "source": PYTHON_TEMPLATE,
        },
        "pine": {
            "name": "EMA Crossover Pine",
            "description": "Seeded Pine subset strategy template for AlgoPine V1.",
            "source": PINE_TEMPLATE,
        },
    },
    {
        "family_name": "Momentum Flip",
        "python": {
            "name": "Momentum Flip Python",
            "description": "Fast/slow SMA momentum flip sample strategy.",
            "source": """from algopine_platform.models import InputField
from algopine_platform.runtime_api import StrategyDefinition, sma, crossover, crossunder


def build_strategy():
    schema = [
        InputField(name="fast", label="Fast SMA", type="int", default=10),
        InputField(name="slow", label="Slow SMA", type="int", default=34),
    ]

    def run(bars, params):
        closes = [bar.close for bar in bars]
        fast = sma(closes, int(params["fast"]))
        slow = sma(closes, int(params["slow"]))
        return {
            "indicator_series": [
                {"id": "fast", "label": "Fast SMA", "color": "#f97315", "values": fast},
                {"id": "slow", "label": "Slow SMA", "color": "#9ca3af", "values": slow},
            ],
            "long_entries": crossover(fast, slow),
            "long_exits": crossunder(fast, slow),
            "short_entries": crossunder(fast, slow),
            "short_exits": crossover(fast, slow),
            "annotations": [],
        }

    return StrategyDefinition(
        name="Momentum Flip",
        description="Seeded SMA flip strategy.",
        input_schema=schema,
        run=run,
    )
""",
        },
        "pine": {
            "name": "Momentum Flip Pine",
            "description": "Fast/slow SMA momentum flip sample strategy.",
            "source": """//@version=5
strategy("Momentum Flip", overlay=true)

fast = input.int(10, "Fast SMA")
slow = input.int(34, "Slow SMA")

fast_ma = ta.sma(close, fast)
slow_ma = ta.sma(close, slow)

if ta.crossover(fast_ma, slow_ma)
    strategy.entry("Long", strategy.long)

if ta.crossunder(fast_ma, slow_ma)
    strategy.entry("Short", strategy.short)
""",
        },
    },
    {
        "family_name": "VWAP Bias",
        "python": {
            "name": "VWAP Bias Python",
            "description": "Simple VWAP bias sample strategy.",
            "source": """from algopine_platform.models import InputField
from algopine_platform.runtime_api import StrategyDefinition, sma


def build_strategy():
    schema = [
        InputField(name="baseline", label="Baseline", type="int", default=20),
    ]

    def run(bars, params):
        closes = [bar.close for bar in bars]
        baseline = sma(closes, int(params["baseline"]))
        long_entries = []
        long_exits = []
        short_entries = []
        short_exits = []
        for index, bar in enumerate(bars):
            base = baseline[index]
            if base is None:
                long_entries.append(False)
                long_exits.append(False)
                short_entries.append(False)
                short_exits.append(False)
                continue
            above = bar.close > base
            below = bar.close < base
            long_entries.append(above)
            long_exits.append(below)
            short_entries.append(below)
            short_exits.append(above)
        return {
            "indicator_series": [
                {"id": "baseline", "label": "Bias Line", "color": "#22ab94", "values": baseline},
            ],
            "long_entries": long_entries,
            "long_exits": long_exits,
            "short_entries": short_entries,
            "short_exits": short_exits,
            "annotations": [],
        }

    return StrategyDefinition(
        name="VWAP Bias",
        description="Seeded directional bias strategy.",
        input_schema=schema,
        run=run,
    )
""",
        },
        "pine": {
            "name": "VWAP Bias Pine",
            "description": "Simple baseline bias sample strategy.",
            "source": """//@version=5
strategy("VWAP Bias", overlay=true)

baseline = input.int(20, "Baseline")
line = ta.sma(close, baseline)

if close > line
    strategy.entry("Long", strategy.long)

if close < line
    strategy.entry("Short", strategy.short)
""",
        },
    },
]
