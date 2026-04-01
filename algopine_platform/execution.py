from __future__ import annotations

import math
import uuid
from datetime import UTC, datetime
from typing import Any

from .market_data import load_bars, load_option_rows, lookup_row_by_timestamp
from .metrics import build_analytics_series, build_benchmark_points, compute_detailed_metrics, compute_headline_metrics
from .models import BacktestBundle, BacktestRequest, OptionLegRequest, StrategyVersionRecord
from .robustness import build_robustness_report
from .runtime_api import Bar
from .strategy_runtime import compile_strategy


def run_backtest(version: StrategyVersionRecord, request: BacktestRequest) -> BacktestBundle:
    bars = load_bars(request.instrument.segment, request.instrument.symbol, request.start_date, request.end_date, request.timeframe)
    strategy = compile_strategy(version)
    params = {**version.default_inputs, **request.input_values}
    base_result = evaluate_strategy_run(
        strategy=strategy,
        bars=bars,
        params=params,
        initial_capital=request.execution_settings.initial_capital,
        order_size_pct=request.execution_settings.order_size_pct,
        segment=request.instrument.segment,
        symbol=request.instrument.symbol,
        option_legs=request.option_legs,
    )
    robustness_settings = request.robustness_settings.model_copy(deep=True)
    if request.instrument.segment == "OPTION":
        robustness_settings.parameter_sensitivity = False
        robustness_settings.walk_forward = False
    robustness_report = build_robustness_report(
        input_schema=version.input_schema,
        base_params=params,
        trade_ledger=base_result["trade_ledger"],
        bars=bars,
        initial_capital=request.execution_settings.initial_capital,
        settings=robustness_settings,
        evaluate=lambda next_params, subset_bars: evaluate_strategy_run(
            strategy=strategy,
            bars=subset_bars or bars,
            params=next_params,
            initial_capital=request.execution_settings.initial_capital,
            order_size_pct=request.execution_settings.order_size_pct,
            segment=request.instrument.segment,
            symbol=request.instrument.symbol,
            option_legs=request.option_legs,
            include_chart=False,
            include_analytics=False,
        ),
    )
    return BacktestBundle(
        id=str(uuid.uuid4()),
        run_context={
            "strategy_id": version.strategy_id,
            "strategy_version_id": version.id,
            "language": "pine" if version.source.lstrip().startswith("//@version") or version.source.lstrip().startswith("strategy(") else "python",
            "underlying_segment": request.instrument.segment,
            "instrument_selection": request.instrument.model_dump(),
            "timeframe": request.timeframe,
            "date_range": {"start": request.start_date.isoformat(), "end": request.end_date.isoformat()},
            "chart_timezone": "Asia/Kolkata",
            "execution_model": "options" if request.instrument.segment == "OPTION" else "cash",
            "benchmark_symbol": request.instrument.benchmark_symbol or ("NIFTY" if request.instrument.segment == "EQUITY" else request.instrument.symbol),
            "robustness_settings": robustness_settings.model_dump(),
        },
        strategy_snapshot={
            "source_hash": version.source_hash,
            "version": version.version,
            "normalized_input_schema": [field.model_dump() for field in version.input_schema],
            "input_values": params,
            "source_preview": version.source[:3000],
        },
        headline_metrics=base_result["headline_metrics"],
        detailed_metrics=base_result["detailed_metrics"],
        analytics_series=base_result["analytics_series"],
        robustness_report=robustness_report,
        trade_ledger=base_result["trade_ledger"],
        chart_payload=base_result["chart_payload"],
        created_at=datetime.now(UTC),
    )


def evaluate_strategy_run(
    *,
    strategy: Any,
    bars: list[dict[str, Any]],
    params: dict[str, Any],
    initial_capital: float,
    order_size_pct: float,
    segment: str,
    symbol: str,
    option_legs: list[OptionLegRequest],
    include_chart: bool = True,
    include_analytics: bool = True,
) -> dict[str, Any]:
    runtime_bars = [Bar(**bar) for bar in bars]
    raw = strategy.run(runtime_bars, params)
    trade_ledger = simulate_trades(
        bars,
        raw,
        initial_capital,
        order_size_pct,
        segment,
        symbol,
        option_legs,
    )
    benchmark_points = build_benchmark_points(bars, initial_capital)
    benchmark_return = benchmark_points[-1]["equity"] - initial_capital if benchmark_points else 0.0
    headline = compute_headline_metrics(trade_ledger, initial_capital)
    detailed = compute_detailed_metrics(trade_ledger, initial_capital, benchmark_return)
    analytics = build_analytics_series(trade_ledger, initial_capital, benchmark_points) if include_analytics else {}
    chart_payload = build_chart_payload(bars, raw, trade_ledger) if include_chart else {}
    return {
        "raw": raw,
        "trade_ledger": trade_ledger,
        "headline_metrics": headline,
        "detailed_metrics": detailed,
        "analytics_series": analytics,
        "chart_payload": chart_payload,
    }


def simulate_trades(
    bars: list[dict[str, Any]],
    raw: dict[str, Any],
    initial_capital: float,
    order_size_pct: float,
    segment: str,
    symbol: str,
    option_legs: list[OptionLegRequest],
) -> list[dict[str, Any]]:
    trades: list[dict[str, Any]] = []
    position: dict[str, Any] | None = None
    cumulative_pnl = 0.0
    long_entries = raw.get("long_entries", [False] * len(bars))
    long_exits = raw.get("long_exits", [False] * len(bars))
    short_entries = raw.get("short_entries", [False] * len(bars))
    short_exits = raw.get("short_exits", [False] * len(bars))
    for index in range(len(bars) - 1):
        current = bars[index]
        next_bar = bars[index + 1]
        if position is None:
            if long_entries[index]:
                quantity = max(math.floor((initial_capital * (order_size_pct / 100)) / float(next_bar["open"])), 1)
                position = {"side": "long", "entry_index": index + 1, "entry_bar": next_bar, "quantity": quantity, "entry_signal": "Long"}
            elif short_entries[index]:
                quantity = max(math.floor((initial_capital * (order_size_pct / 100)) / float(next_bar["open"])), 1)
                position = {"side": "short", "entry_index": index + 1, "entry_bar": next_bar, "quantity": quantity, "entry_signal": "Short"}
            continue
        should_exit = False
        if position["side"] == "long" and (long_exits[index] or short_entries[index]):
            should_exit = True
        if position["side"] == "short" and (short_exits[index] or long_entries[index]):
            should_exit = True
        if index == len(bars) - 2:
            should_exit = True
        if not should_exit:
            continue
        trade_bars = bars[position["entry_index"] : index + 2]
        trade = build_trade(
            len(trades) + 1,
            position,
            next_bar,
            trade_bars,
            initial_capital,
            segment,
            symbol,
            option_legs,
            cumulative_pnl,
        )
        cumulative_pnl = float(trade["cumulative_pnl_amount"])
        trades.append(trade)
        position = None
    return trades


def build_trade(
    trade_no: int,
    position: dict[str, Any],
    exit_bar: dict[str, Any],
    trade_bars: list[dict[str, Any]],
    initial_capital: float,
    segment: str,
    symbol: str,
    option_legs: list[OptionLegRequest],
    previous_cumulative_pnl: float,
) -> dict[str, Any]:
    entry_bar = position["entry_bar"]
    quantity = int(position["quantity"])
    if segment == "OPTION":
        option_payload = price_option_trade(symbol, option_legs, entry_bar["timestamp"], exit_bar["timestamp"], trade_bars)
        net_pnl = option_payload["basket_pnl_amount"]
        position_size = option_payload["position_size"]
        favorable = option_payload["favorable_excursion_amount"]
        adverse = option_payload["adverse_excursion_amount"]
        per_leg = option_payload["per_leg"]
    else:
        entry_price = float(entry_bar["open"])
        exit_price = float(exit_bar["open"])
        price_diff = exit_price - entry_price
        if position["side"] == "short":
            price_diff = -price_diff
        net_pnl = price_diff * quantity
        highs = [float(bar["high"]) for bar in trade_bars]
        lows = [float(bar["low"]) for bar in trade_bars]
        if position["side"] == "long":
            favorable = (max(highs) - entry_price) * quantity
            adverse = max((entry_price - min(lows)) * quantity, 0.0)
        else:
            favorable = (entry_price - min(lows)) * quantity
            adverse = max((max(highs) - entry_price) * quantity, 0.0)
        position_size = entry_price * quantity
        per_leg = []
    cumulative = previous_cumulative_pnl + net_pnl
    bars_held = max(len(trade_bars), 1)
    entry_price = float(entry_bar["open"])
    exit_price = float(exit_bar["open"])
    trade = {
        "trade_no": trade_no,
        "side": position["side"],
        "entry_timestamp": entry_bar["timestamp"],
        "exit_timestamp": exit_bar["timestamp"],
        "entry_signal": position["entry_signal"],
        "exit_reason": "Signal Exit",
        "entry_price": round(entry_price, 4),
        "exit_price": round(exit_price, 4),
        "position_size": round(position_size, 2),
        "net_pnl_amount": round(net_pnl, 2),
        "net_pnl_percent": round((net_pnl / position_size) * 100, 2) if position_size else 0.0,
        "favorable_excursion_amount": round(favorable, 2),
        "favorable_excursion_percent": round((favorable / position_size) * 100, 2) if position_size else 0.0,
        "adverse_excursion_amount": round(adverse, 2),
        "adverse_excursion_percent": round((adverse / position_size) * 100, 2) if position_size else 0.0,
        "cumulative_pnl_amount": round(cumulative, 2),
        "cumulative_pnl_percent": round((cumulative / initial_capital) * 100, 2) if initial_capital else 0.0,
        "bars_held": bars_held,
        "per_leg": per_leg,
    }
    return trade


def price_option_trade(
    symbol: str,
    option_legs: list[OptionLegRequest],
    entry_timestamp: str,
    exit_timestamp: str,
    trade_bars: list[dict[str, Any]],
) -> dict[str, Any]:
    legs = option_legs or [OptionLegRequest(id="default-ce", side="buy", option_type="CE", quantity=1)]
    per_leg: list[dict[str, Any]] = []
    basket_pnl = 0.0
    basket_size = 0.0
    basket_path: list[float] = []
    for leg in legs:
        rows = load_option_rows(symbol, leg.option_type, datetime.fromisoformat(entry_timestamp).date(), datetime.fromisoformat(exit_timestamp).date())
        entry_row = lookup_row_by_timestamp(rows, entry_timestamp)
        exit_row = lookup_row_by_timestamp(rows, exit_timestamp)
        if not entry_row or not exit_row:
            continue
        trade_rows = [row for row in rows if entry_timestamp <= row["timestamp"] <= exit_timestamp]
        entry_price = float(entry_row["open"])
        exit_price = float(exit_row["open"])
        sign = 1 if leg.side == "buy" else -1
        pnl = (exit_price - entry_price) * sign * leg.quantity
        basket_pnl += pnl
        basket_size += abs(entry_price * leg.quantity)
        per_leg.append(
            {
                "id": leg.id,
                "side": leg.side,
                "option_type": leg.option_type,
                "quantity": leg.quantity,
                "entry_price": round(entry_price, 4),
                "exit_price": round(exit_price, 4),
                "strike_selector": leg.strike_selector,
                "strike_offset_steps": leg.strike_offset_steps,
                "manual_strike": leg.manual_strike,
                "expiry_selector": leg.expiry_selector,
                "pnl_amount": round(pnl, 2),
                "note": "Priced from locally cached rolling option series.",
            }
        )
        path_points: list[float] = []
        for row in trade_rows:
            current_price = float(row["close"])
            path_points.append((current_price - entry_price) * sign * leg.quantity)
        if not basket_path:
            basket_path = path_points
        else:
            basket_path = [left + right for left, right in zip(basket_path, path_points, strict=False)]
    favorable = max([value for value in basket_path], default=0.0)
    adverse = abs(min([value for value in basket_path], default=0.0))
    return {
        "basket_pnl_amount": round(basket_pnl, 2),
        "position_size": round(basket_size, 2),
        "favorable_excursion_amount": round(favorable, 2),
        "adverse_excursion_amount": round(adverse, 2),
        "per_leg": per_leg,
    }


def build_chart_payload(bars: list[dict[str, Any]], raw: dict[str, Any], trades: list[dict[str, Any]]) -> dict[str, Any]:
    markers: list[dict[str, Any]] = []
    spans: list[dict[str, Any]] = []
    for trade in trades:
        markers.append(
            {"id": f"{trade['trade_no']}-entry", "time": trade["entry_timestamp"], "position": "belowBar", "shape": "arrowUp" if trade["side"] == "long" else "arrowDown", "color": "#0f8b6d" if trade["side"] == "long" else "#d1495b", "text": f"Entry {trade['trade_no']}"}
        )
        markers.append(
            {"id": f"{trade['trade_no']}-exit", "time": trade["exit_timestamp"], "position": "aboveBar", "shape": "circle", "color": "#3d405b", "text": f"Exit {trade['trade_no']}"}
        )
        spans.append(
            {"trade_no": trade["trade_no"], "side": trade["side"], "start": trade["entry_timestamp"], "end": trade["exit_timestamp"]}
        )
    return {
        "candles": bars,
        "volume": [{"time": bar["timestamp"], "value": float(bar.get("volume", 0.0))} for bar in bars],
        "overlay_indicator_series": [
            {
                "id": series["id"],
                "label": series["label"],
                "color": series.get("color", "#2e6f95"),
                "points": [
                    {"time": bar["timestamp"], "value": value}
                    for bar, value in zip(bars, series["values"], strict=False)
                    if value is not None
                ],
            }
            for series in raw.get("indicator_series", [])
        ],
        "horizontal_levels": raw.get("annotations", []),
        "entry_exit_markers": markers,
        "position_spans": spans,
        "stop_target_markers": [],
        "highlighted_trade_window": None,
    }
