from algopine_platform.models import InputField
from algopine_platform.runtime_api import StrategyDefinition
from datetime import datetime

from scripts.swing_impulse_dhan_backtest import (
    Bar as EngineBar,
    StrategyConfig,
    SwingImpulseBacktester,
    build_visual_diagnostics,
)


def build_strategy():
    schema = [
        InputField(name="initial_capital", label="Initial Capital", type="float", default=25000.0),
        InputField(name="capital_per_trade", label="Capital Per Trade", type="float", default=20000.0),
        InputField(name="min_impulse_pct", label="Minimum Impulse %", type="float", default=10.0),
        InputField(name="entry_zone_pct", label="Entry Zone %", type="float", default=3.0),
        InputField(name="base_low_sl_pct", label="SL % Below Impulse Low", type="float", default=0.5),
        InputField(name="validity_days", label="Setup Validity Days", type="int", default=21),
        InputField(name="use_atr_trail", label="Use ATR Trail", type="bool", default=True),
        InputField(name="trail_atr_len", label="Trail ATR Length", type="int", default=14),
        InputField(name="trail_atr_mult", label="Trail ATR Multiplier", type="float", default=2.0),
        InputField(name="move_sl_to_cost", label="Move SL To Cost At 2R", type="bool", default=True),
        InputField(name="require_retest_after_zone_touch", label="Require Retest After Zone Touch", type="bool", default=True),
        InputField(name="fill_touch_reversal_bar", label="Fill Touch-Reversal Bar", type="bool", default=True),
        InputField(name="cancel_if_sl_hit_before_fill", label="Cancel If SL Hit Before Fill", type="bool", default=True),
        InputField(name="same_bar_priority", label="Same Bar Priority stop/target", type="string", default="stop"),
        InputField(name="allow_setup_bar_entry", label="Allow Setup Bar Entry", type="bool", default=False),
    ]

    def run(bars, params):
        if not bars:
            return empty_result()
        assert_daily_bars(bars)

        engine_bars = [
            EngineBar(
                symbol="CHART",
                timestamp=parse_time(bar.timestamp),
                open=bar.open,
                high=bar.high,
                low=bar.low,
                close=bar.close,
                volume=bar.volume,
            )
            for bar in bars
        ]
        config = StrategyConfig(
            initial_capital=float(params.get("initial_capital", 25000.0)),
            capital_per_trade=float(params.get("capital_per_trade", 20000.0)),
            commission_pct=0.0,
            min_impulse_pct=float(params.get("min_impulse_pct", 10.0)),
            entry_zone_pct=float(params.get("entry_zone_pct", 3.0)),
            base_low_sl_pct=float(params.get("base_low_sl_pct", 0.5)),
            validity_days=int(params.get("validity_days", 21)),
            use_atr_trail=bool(params.get("use_atr_trail", True)),
            trail_atr_len=int(params.get("trail_atr_len", 14)),
            trail_atr_mult=float(params.get("trail_atr_mult", 2.0)),
            move_sl_to_cost_at_2rr=bool(params.get("move_sl_to_cost", True)),
            require_retest_after_zone_touch=bool(params.get("require_retest_after_zone_touch", True)),
            fill_touch_reversal_bar=bool(params.get("fill_touch_reversal_bar", True)),
            cancel_if_sl_hit_before_fill=bool(params.get("cancel_if_sl_hit_before_fill", True)),
            same_bar_priority=str(params.get("same_bar_priority", "stop")),
            allow_setup_bar_entry=bool(params.get("allow_setup_bar_entry", False)),
        )
        result = SwingImpulseBacktester("CHART", engine_bars, config).run(close_open_on_end=False)
        diagnostics = build_visual_diagnostics("CHART", engine_bars, config, result.trades)
        return {
            "indicator_series": [],
            "annotations": [],
            "closed_trades": [trade_to_closed_trade(index, trade) for index, trade in enumerate(result.trades, start=1)],
            "custom_markers": diagnostics["custom_markers"],
            "zone_annotations": diagnostics["zone_annotations"],
            "custom_spans": [
                {"trade_no": index, "side": "long", "start": trade.entry_time, "end": trade.exit_time}
                for index, trade in enumerate(result.trades, start=1)
            ],
            "stop_target_markers": diagnostics["stop_target_markers"],
            "metadata": {
                "family": "swing_impulse_upgrade_daily",
                "timeframe": "1d",
            },
        }

    return StrategyDefinition(
        name="Swing Impulse Upgrade Daily",
        description="Daily-bar Swing Impulse Upgrade strategy for Dhan/Yahoo OHLCV backtests.",
        input_schema=schema,
        run=run,
        metadata={"family": "swing_impulse_upgrade_daily", "timeframe": "1d"},
    )


def empty_result():
    return {
        "indicator_series": [],
        "annotations": [],
        "closed_trades": [],
        "custom_markers": [],
        "zone_annotations": [],
        "custom_spans": [],
        "stop_target_markers": [],
    }


def assert_daily_bars(bars):
    if len(bars) < 2:
        return
    deltas = sorted(
        int((parse_time(bars[index].timestamp) - parse_time(bars[index - 1].timestamp)).total_seconds() // 60)
        for index in range(1, len(bars))
        if parse_time(bars[index].timestamp) > parse_time(bars[index - 1].timestamp)
    )
    if not deltas:
        return
    median_minutes = deltas[len(deltas) // 2]
    if median_minutes < 720:
        raise ValueError("Swing Impulse Upgrade Daily must be run on 1d bars. Select timeframe 1d before running.")


def parse_time(value):
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).replace(tzinfo=None)


def trade_to_closed_trade(trade_no, trade):
    turnover = trade.entry_notional + trade.exit_notional
    return {
        "trade_no": trade_no,
        "side": "long",
        "entry_timestamp": trade.entry_time,
        "order_placed_timestamp": trade.order_placed_time,
        "exit_timestamp": trade.exit_time,
        "entry_signal": "Zone-touch retest limit",
        "exit_signal": trade.exit_reason,
        "exit_reason": trade.exit_reason,
        "entry_price": trade.entry_price,
        "exit_price": trade.exit_price,
        "quantity": int(trade.quantity),
        "position_size": trade.entry_notional,
        "turnover_amount": turnover,
        "gross_pnl_amount": trade.gross_pnl,
        "favorable_excursion_amount": max(trade.gross_pnl, 0.0),
        "adverse_excursion_amount": abs(min(trade.gross_pnl, 0.0)),
        "bars_held": trade.bars_held,
        "initial_stop": trade.initial_stop,
        "target_price": trade.target_price,
        "base_low": trade.base_low,
        "impulse_count": trade.impulse_count,
    }


def build_stop_target_markers(trades):
    markers = []
    for trade in trades:
        markers.append({"time": trade.entry_time, "value": trade.entry_price, "label": "Entry", "color": "#0f8b6d"})
        markers.append({"time": trade.entry_time, "value": trade.initial_stop, "label": "Initial SL", "color": "#d1495b"})
        if trade.target_price is not None:
            markers.append({"time": trade.entry_time, "value": trade.target_price, "label": "Target", "color": "#22ab94"})
    return markers
