from __future__ import annotations

import math
import uuid
from datetime import UTC, date, datetime
from typing import Any

from .market_data import download_dhan_data_api_bars, download_yahoo_finance_bars, load_bars, load_dataset_bars, load_option_rows, lookup_row_by_timestamp
from .metrics import build_analytics_series, build_benchmark_points, compute_detailed_metrics, compute_headline_metrics
from .models import BacktestBundle, BacktestRequest, IndicatorInstanceRecord, IndicatorVersionRecord, OptionLegRequest, StrategyVersionRecord
from .robustness import build_robustness_report
from .runtime_api import Bar
from .strategy_runtime import compile_indicator, compile_strategy
from .tradingview_service import build_tradingview_chart_url, build_tradingview_widget_url


def sort_chart_items_by_time(items: list[dict[str, Any]], key: str = "time") -> list[dict[str, Any]]:
    return sorted(items, key=lambda item: str(item.get(key, "")))


def dedupe_position_spans(spans: list[dict[str, Any]]) -> list[dict[str, Any]]:
    deduped: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for span in spans:
        key = (
            str(span.get("trade_no", "")),
            str(span.get("start", "")),
            str(span.get("end", "")),
        )
        if key in seen:
            continue
        seen.add(key)
        deduped.append(span)
    return deduped


def run_backtest(
    version: StrategyVersionRecord,
    request: BacktestRequest,
    indicator_versions: list[IndicatorVersionRecord] | None = None,
    indicator_instances: list[IndicatorInstanceRecord] | None = None,
    store=None,
) -> BacktestBundle:
    bars = load_request_bars(request, store)
    source_symbol = request.yahoo_symbol or request.instrument.symbol
    if request.data_source == "manual_dataset" and request.dataset_id and store:
        dataset = store.get_dataset(request.dataset_id)
        if dataset and dataset.symbol_hint:
            source_symbol = dataset.symbol_hint
    if request.data_source == "dhan_data_api" and request.dhan_security_id:
        source_symbol = request.dhan_security_id
    strategy = compile_strategy(version)
    compiled_indicators = []
    local_instances = [instance for instance in (indicator_instances or []) if instance.engine == "local_pine_subset"]
    remote_instances = [instance for instance in (indicator_instances or []) if instance.engine == "tradingview_remote"]
    local_indicator_versions = indicator_versions or []
    version_map = {indicator_version.id: indicator_version for indicator_version in local_indicator_versions}
    if local_instances and not local_indicator_versions:
        raise ValueError("Local indicator instances require resolved indicator versions.")

    attached_local_snapshots: list[dict[str, Any]] = []
    indicator_inputs: dict[str, dict[str, Any]] = {}

    for instance in local_instances:
        if not instance.indicator_version_id:
            raise ValueError(f"Local indicator instance is missing a version: {instance.id}")
        indicator_version = version_map.get(instance.indicator_version_id)
        if not indicator_version:
            raise ValueError(f"Resolved local indicator version missing: {instance.indicator_version_id}")
        compiled = compile_indicator(indicator_version)
        compiled.metadata["input_key"] = instance.id
        compiled.metadata["instance_id"] = instance.id
        compiled.metadata["version_id"] = indicator_version.id
        compiled.metadata["indicator_id"] = indicator_version.indicator_id
        compiled.metadata["version"] = indicator_version.version
        compiled.metadata["display_name"] = instance.display_name
        compiled_indicators.append(compiled)
        indicator_inputs[instance.id] = {
            **indicator_version.default_inputs,
            **request.indicator_input_values.get(indicator_version.id, {}),
            **instance.input_values,
        }
        attached_local_snapshots.append(
            {
                "indicator_id": indicator_version.indicator_id,
                "indicator_instance_id": instance.id,
                "indicator_version_id": indicator_version.id,
                "version": indicator_version.version,
                "source_hash": indicator_version.source_hash,
                "input_schema": [field.model_dump() for field in indicator_version.input_schema],
                "input_values": indicator_inputs[instance.id],
                "display_name": instance.display_name,
                "engine": instance.engine,
                "source_type": instance.source_type,
            }
        )

    attached_legacy_version_ids = {
        instance.indicator_version_id
        for instance in local_instances
        if instance.indicator_version_id
    }
    for indicator_version in local_indicator_versions:
        if indicator_version.id in attached_legacy_version_ids:
            continue
        compiled = compile_indicator(indicator_version)
        compiled.metadata["input_key"] = indicator_version.id
        compiled.metadata["version_id"] = indicator_version.id
        compiled.metadata["indicator_id"] = indicator_version.indicator_id
        compiled.metadata["version"] = indicator_version.version
        compiled_indicators.append(compiled)
        indicator_inputs[indicator_version.id] = {
            **indicator_version.default_inputs,
            **request.indicator_input_values.get(indicator_version.id, {}),
        }
        attached_local_snapshots.append(
            {
                "indicator_id": indicator_version.indicator_id,
                "indicator_version_id": indicator_version.id,
                "version": indicator_version.version,
                "source_hash": indicator_version.source_hash,
                "input_schema": [field.model_dump() for field in indicator_version.input_schema],
                "input_values": indicator_inputs[indicator_version.id],
                "engine": "local_pine_subset",
                "source_type": "source_visible",
            }
        )
    # Normalize execution settings fallbacks
    exec_settings = request.execution_settings.model_copy()
    if exec_settings.order_size_pct is not None and exec_settings.order_size_value == 100.0:
        exec_settings.order_size_value = exec_settings.order_size_pct
    if exec_settings.transaction_cost_percent is not None and exec_settings.commission_value == 0.0:
        exec_settings.commission_value = exec_settings.transaction_cost_percent
        exec_settings.commission_type = "percent_of_value"
    if exec_settings.commission_per_trade is not None and exec_settings.commission_per_trade > 0.0:
        if exec_settings.commission_value == 0.0:
            exec_settings.commission_value = exec_settings.commission_per_trade
            exec_settings.commission_type = "cash_per_order"

    params = {
        **version.default_inputs,
        **request.input_values,
        "__initial_capital": exec_settings.initial_capital,
        "__order_size_pct": exec_settings.order_size_value,
    }
    base_result = evaluate_strategy_run(
        strategy=strategy,
        bars=bars,
        params=params,
        indicators=compiled_indicators,
        indicator_inputs=indicator_inputs,
        execution_settings=exec_settings,
        segment=request.instrument.segment,
        symbol=source_symbol,
        option_legs=request.option_legs,
        remote_indicator_instances=remote_instances,
        timeframe=request.timeframe,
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
        initial_capital=exec_settings.initial_capital,
        settings=robustness_settings,
        evaluate=lambda next_params, subset_bars: evaluate_strategy_run(
            strategy=strategy,
            bars=subset_bars or bars,
            params=next_params,
            indicators=compiled_indicators,
            indicator_inputs=indicator_inputs,
            execution_settings=exec_settings,
            segment=request.instrument.segment,
            symbol=source_symbol,
            option_legs=request.option_legs,
            include_chart=False,
            include_analytics=False,
            remote_indicator_instances=remote_instances,
            timeframe=request.timeframe,
        ),
    )
    return BacktestBundle(
        id=str(uuid.uuid4()),
        run_context={
            "strategy_id": version.strategy_id,
            "strategy_version_id": version.id,
            "language": "pine" if version.source.lstrip().startswith("//@version") or version.source.lstrip().startswith("strategy(") else "python",
            "engine": version.strategy_engine,
            "underlying_segment": request.instrument.segment,
            "instrument_selection": request.instrument.model_dump(),
            "data_source": request.data_source,
            "source_symbol": source_symbol,
            "dataset_id": request.dataset_id,
            "yahoo_symbol": request.yahoo_symbol,
            "yahoo_period": request.yahoo_period,
            "dhan_security_id": request.dhan_security_id,
            "dhan_exchange_segment": request.dhan_exchange_segment,
            "dhan_instrument": request.dhan_instrument,
            "timeframe": request.timeframe,
            "date_range": {"start": request.start_date.isoformat(), "end": request.end_date.isoformat()},
            "chart_timezone": "Asia/Kolkata",
            "execution_model": "options" if request.instrument.segment == "OPTION" else "cash",
            "benchmark_symbol": request.instrument.benchmark_symbol or ("NIFTY" if request.instrument.segment == "EQUITY" else request.instrument.symbol),
            "robustness_settings": robustness_settings.model_dump(),
            "execution_settings": exec_settings.model_dump(),
            "attached_indicator_version_ids": request.indicator_version_ids,
            "attached_indicator_instance_ids": request.indicator_instance_ids,
            "chart_mode": base_result["chart_payload"].get("chart_mode", "algopine_local_chart"),
        },
        strategy_snapshot={
            "source_hash": version.source_hash,
            "version": version.version,
            "strategy_engine": version.strategy_engine,
            "source_class": version.source_class,
            "pine_runnable": version.pine_runnable,
            "python_runnable": version.python_runnable,
            "tradingview_runnable": version.tradingview_runnable,
            "preferred_engine": version.preferred_engine,
            "compatibility_issues": version.compatibility_issues,
            "normalized_input_schema": [field.model_dump() for field in version.input_schema],
            "input_values": params,
            "attached_indicators": attached_local_snapshots + [
                {
                    "indicator_id": instance.indicator_id,
                    "indicator_instance_id": instance.id,
                    "indicator_version_id": instance.indicator_version_id,
                    "display_name": instance.display_name,
                    "engine": instance.engine,
                    "source_type": instance.source_type,
                    "input_values": instance.input_values,
                    "style_values": instance.style_values,
                    "visibility_values": instance.visibility_values,
                    "timeframe_override": instance.timeframe_override,
                    "wait_for_timeframe_closes": instance.wait_for_timeframe_closes,
                    "remote_binding_id": instance.remote_binding_id,
                    "last_synced_at": instance.last_synced_at.isoformat() if instance.last_synced_at else None,
                }
                for instance in remote_instances
            ],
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


YAHOO_TIMEFRAME_INTERVALS = {
    "1m": "1m",
    "5m": "5m",
    "15m": "15m",
    "30m": "30m",
    "1h": "1h",
    "1d": "1d",
}

DHAN_TIMEFRAME_INTERVALS = {
    "1m": "1",
    "5m": "5",
    "15m": "15",
    "1h": "60",
    "1d": "1d",
}


def load_request_bars(request: BacktestRequest, store=None) -> list[dict[str, Any]]:
    if request.data_source == "manual_dataset":
        if not request.dataset_id:
            raise ValueError("Manual dataset source requires a selected dataset.")
        if not store:
            raise ValueError("Dataset store is unavailable.")
        bars = load_dataset_bars(request.dataset_id, store)
        return filter_bars_by_date(bars, request.start_date, request.end_date, source_label="manual dataset")

    if request.data_source == "built_in":
        return load_bars(request.instrument.segment, request.instrument.symbol, request.start_date, request.end_date, request.timeframe)

    if request.data_source == "dhan_data_api":
        interval = DHAN_TIMEFRAME_INTERVALS.get(request.timeframe)
        if not interval:
            supported = ", ".join(DHAN_TIMEFRAME_INTERVALS)
            raise ValueError(f"Dhan Data API backtests support these timeframes: {supported}.")
        if not request.dhan_security_id:
            raise ValueError("Dhan Data API source requires a security ID.")
        bars = download_dhan_data_api_bars(
            security_id=request.dhan_security_id,
            exchange_segment=request.dhan_exchange_segment,
            instrument=request.dhan_instrument,
            interval=interval,
            from_date=request.start_date,
            to_date=request.end_date,
            oi=request.dhan_oi,
            use_saved_credentials=request.dhan_use_saved_credentials,
        )
        return filter_bars_by_date(bars, request.start_date, request.end_date, source_label=f"Dhan Data API {request.dhan_security_id}")

    interval = YAHOO_TIMEFRAME_INTERVALS.get(request.timeframe)
    if not interval:
        supported = ", ".join(YAHOO_TIMEFRAME_INTERVALS)
        raise ValueError(f"Yahoo Finance backtests support these timeframes: {supported}.")
    yahoo_symbol = (request.yahoo_symbol or request.instrument.symbol).strip()
    yahoo_period = request.yahoo_period or "selected_dates"
    if yahoo_period == "selected_dates":
        bars = download_yahoo_finance_bars(
            yahoo_symbol,
            yahoo_period,
            interval,
            start=request.start_date,
            end=request.end_date,
        )
    else:
        bars = download_yahoo_finance_bars(yahoo_symbol, yahoo_period, interval)
    return filter_bars_by_date(bars, request.start_date, request.end_date, source_label=f"Yahoo Finance {yahoo_symbol}")


def filter_bars_by_date(bars: list[dict[str, Any]], start_date: date, end_date: date, *, source_label: str) -> list[dict[str, Any]]:
    filtered: list[dict[str, Any]] = []
    for bar in bars:
        timestamp = datetime.fromisoformat(str(bar["timestamp"]))
        bar_date = timestamp.date()
        if start_date <= bar_date <= end_date:
            filtered.append(bar)
    if not filtered:
        coverage = ""
        if bars:
            dates = [datetime.fromisoformat(str(bar["timestamp"])).date() for bar in bars]
            coverage = f" Downloaded coverage is {min(dates).isoformat()} to {max(dates).isoformat()}."
        provider_note = ""
        if source_label.startswith("Yahoo Finance"):
            provider_note = " Yahoo daily history varies by symbol/listing. Intraday intervals are limited to recent Yahoo history, documented as the last 60 days."
        if source_label.startswith("Dhan Data API"):
            provider_note = " Dhan intraday history is available for the last 5 years and must be fetched in 90-day chunks; daily data is available from instrument inception."
        raise ValueError(f"{source_label} has no bars between {start_date.isoformat()} and {end_date.isoformat()}.{coverage}{provider_note}")
    return sorted(filtered, key=lambda bar: str(bar["timestamp"]))


def evaluate_strategy_run(
    *,
    strategy: Any,
    bars: list[dict[str, Any]],
    params: dict[str, Any],
    indicators: list[Any],
    indicator_inputs: dict[str, dict[str, Any]],
    execution_settings: ExecutionSettings,
    segment: str,
    symbol: str,
    option_legs: list[OptionLegRequest],
    include_chart: bool = True,
    include_analytics: bool = True,
    remote_indicator_instances: list[IndicatorInstanceRecord] | None = None,
    timeframe: str = "5m",
) -> dict[str, Any]:
    runtime_bars = [Bar(**bar) for bar in bars]
    raw = strategy.run(runtime_bars, params)
    indicator_payloads = [
        indicator.run(runtime_bars, indicator_inputs.get(indicator.metadata.get("input_key", indicator.metadata.get("version_id", "")), {}))
        for indicator in indicators
    ]
    if raw.get("closed_trades"):
        trade_ledger = materialize_closed_trades(
            raw["closed_trades"],
            execution_settings,
        )
    else:
        trade_ledger = simulate_trades(
            bars,
            raw,
            execution_settings,
            segment,
            symbol,
            option_legs,
        )
    initial_capital = execution_settings.initial_capital
    benchmark_points = build_benchmark_points(bars, initial_capital)
    benchmark_return = benchmark_points[-1]["equity"] - initial_capital if benchmark_points else 0.0
    headline = compute_headline_metrics(trade_ledger, initial_capital)
    detailed = compute_detailed_metrics(trade_ledger, initial_capital, benchmark_return)
    analytics = build_analytics_series(trade_ledger, initial_capital, benchmark_points) if include_analytics else {}
    chart_payload = build_chart_payload(
        bars,
        raw,
        trade_ledger,
        indicator_payloads,
        remote_indicator_instances=remote_indicator_instances or [],
        symbol=symbol,
        timeframe=timeframe,
    ) if include_chart else {}
    return {
        "raw": raw,
        "indicator_payloads": indicator_payloads,
        "trade_ledger": trade_ledger,
        "headline_metrics": headline,
        "detailed_metrics": detailed,
        "analytics_series": analytics,
        "chart_payload": chart_payload,
    }


def simulate_trades(
    bars: list[dict[str, Any]],
    raw: dict[str, Any],
    execution_settings: ExecutionSettings,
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

    # Pre-calculate slippage amount
    slippage_ticks = execution_settings.slippage
    tick_size = 0.01 if execution_settings.currency == "USD" or "US" in symbol.upper() else 0.05
    slippage_amount = slippage_ticks * tick_size

    for index in range(len(bars) - 1):
        current = bars[index]
        next_bar = bars[index + 1]
        if position is None:
            if long_entries[index]:
                entry_price = float(next_bar["open"])
                entry_price_slipped = entry_price + slippage_amount
                
                initial_capital = execution_settings.initial_capital
                size_value = execution_settings.order_size_value
                size_type = execution_settings.order_size_type
                
                if size_type == "percent_of_equity":
                    current_equity = initial_capital + cumulative_pnl
                    quantity = max(math.floor((current_equity * (size_value / 100)) / entry_price_slipped), 1)
                elif size_type == "cash":
                    quantity = max(math.floor(size_value / entry_price_slipped), 1)
                else:  # contracts
                    quantity = max(int(size_value), 1)

                position = {"side": "long", "entry_index": index + 1, "entry_bar": next_bar, "quantity": quantity, "entry_signal": "Long"}
            elif short_entries[index]:
                entry_price = float(next_bar["open"])
                entry_price_slipped = entry_price - slippage_amount
                
                initial_capital = execution_settings.initial_capital
                size_value = execution_settings.order_size_value
                size_type = execution_settings.order_size_type
                
                if size_type == "percent_of_equity":
                    current_equity = initial_capital + cumulative_pnl
                    quantity = max(math.floor((current_equity * (size_value / 100)) / entry_price_slipped), 1)
                elif size_type == "cash":
                    quantity = max(math.floor(size_value / entry_price_slipped), 1)
                else:  # contracts
                    quantity = max(int(size_value), 1)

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
            execution_settings,
            segment,
            symbol,
            option_legs,
            cumulative_pnl,
        )
        cumulative_pnl = float(trade["cumulative_pnl_amount"])
        trades.append(trade)
        position = None
    return trades


def materialize_closed_trades(
    closed_trades: list[dict[str, Any]],
    execution_settings: ExecutionSettings,
) -> list[dict[str, Any]]:
    trades: list[dict[str, Any]] = []
    cumulative = 0.0
    initial_capital = execution_settings.initial_capital
    comm_val = execution_settings.commission_value
    comm_type = execution_settings.commission_type

    for index, raw_trade in enumerate(closed_trades, start=1):
        turnover = float(raw_trade.get("turnover_amount", 0.0))
        quantity = int(raw_trade.get("quantity", 0) or 0)
        
        if comm_type == "percent_of_value":
            transaction_cost_amount = turnover * (max(comm_val, 0.0) / 100.0)
        elif comm_type == "cash_per_contract":
            transaction_cost_amount = 2 * quantity * max(comm_val, 0.0)
        else: # cash_per_order
            transaction_cost_amount = 2 * max(comm_val, 0.0)

        gross_pnl_amount = float(raw_trade.get("gross_pnl_amount", 0.0))
        net_pnl_amount = gross_pnl_amount - transaction_cost_amount
        cumulative += net_pnl_amount
        position_size = max(float(raw_trade.get("position_size", 0.0)), 1.0)
        favorable = float(raw_trade.get("favorable_excursion_amount", 0.0))
        adverse = float(raw_trade.get("adverse_excursion_amount", 0.0))
        trade = {
            "trade_no": int(raw_trade.get("trade_no", index) or index),
            "side": raw_trade.get("side", "long"),
            "entry_timestamp": raw_trade["entry_timestamp"],
            "exit_timestamp": raw_trade["exit_timestamp"],
            "entry_signal": raw_trade.get("entry_signal", "Entry"),
            "exit_signal": raw_trade.get("exit_signal", "Exit"),
            "entry_price": round(float(raw_trade.get("entry_price", 0.0)), 2),
            "exit_price": round(float(raw_trade.get("exit_price", 0.0)), 2),
            "position_size": round(position_size, 2),
            "quantity": quantity,
            "transaction_cost_amount": round(transaction_cost_amount, 2),
            "turnover_amount": round(turnover, 2),
            "gross_pnl_amount": round(gross_pnl_amount, 2),
            "net_pnl_amount": round(net_pnl_amount, 2),
            "net_pnl_percent": round((net_pnl_amount / initial_capital) * 100, 2) if initial_capital else 0.0,
            "favorable_excursion_amount": round(favorable, 2),
            "favorable_excursion_percent": round((favorable / position_size) * 100, 2) if position_size else 0.0,
            "adverse_excursion_amount": round(adverse, 2),
            "adverse_excursion_percent": round((adverse / position_size) * 100, 2) if position_size else 0.0,
            "cumulative_pnl_amount": round(cumulative, 2),
            "cumulative_pnl_percent": round((cumulative / initial_capital) * 100, 2) if initial_capital else 0.0,
            "bars_held": int(raw_trade.get("bars_held", 1) or 1),
            "per_leg": raw_trade.get("per_leg", []),
        }
        for passthrough_key in ("exit_reason", "initial_stop", "target_price", "base_low", "impulse_count", "order_placed_timestamp"):
            if passthrough_key in raw_trade:
                trade[passthrough_key] = raw_trade[passthrough_key]
        trades.append(trade)
    return trades


def build_trade(
    trade_no: int,
    position: dict[str, Any],
    exit_bar: dict[str, Any],
    trade_bars: list[dict[str, Any]],
    execution_settings: ExecutionSettings,
    segment: str,
    symbol: str,
    option_legs: list[OptionLegRequest],
    previous_cumulative_pnl: float,
) -> dict[str, Any]:
    entry_bar = position["entry_bar"]
    quantity = int(position["quantity"])
    slippage_ticks = execution_settings.slippage
    tick_size = 0.01 if execution_settings.currency == "USD" or "US" in symbol.upper() else 0.05
    slippage_amount = slippage_ticks * tick_size
    
    if segment == "OPTION":
        option_payload = price_option_trade(symbol, option_legs, entry_bar["timestamp"], exit_bar["timestamp"], trade_bars)
        gross_pnl = option_payload["basket_pnl_amount"]
        total_opt_qty = sum(leg.quantity for leg in option_legs) if option_legs else 1
        gross_pnl -= slippage_amount * total_opt_qty
        position_size = option_payload["position_size"]
        favorable = option_payload["favorable_excursion_amount"]
        adverse = option_payload["adverse_excursion_amount"]
        per_leg = option_payload["per_leg"]
        turnover_amount = option_payload["turnover_amount"]
    else:
        entry_price = float(entry_bar["open"])
        exit_price = float(exit_bar["open"])
        
        if position["side"] == "long":
            entry_price_slipped = entry_price + slippage_amount
            exit_price_slipped = exit_price - slippage_amount
        else:
            entry_price_slipped = entry_price - slippage_amount
            exit_price_slipped = exit_price + slippage_amount

        price_diff = exit_price_slipped - entry_price_slipped
        if position["side"] == "short":
            price_diff = -price_diff
        gross_pnl = price_diff * quantity
        
        highs = [float(bar["high"]) for bar in trade_bars]
        lows = [float(bar["low"]) for bar in trade_bars]
        if position["side"] == "long":
            favorable = (max(highs) - entry_price_slipped) * quantity
            adverse = max((entry_price_slipped - min(lows)) * quantity, 0.0)
        else:
            favorable = (entry_price_slipped - min(lows)) * quantity
            adverse = max((max(highs) - entry_price_slipped) * quantity, 0.0)
        
        position_size = entry_price_slipped * quantity
        per_leg = []
        turnover_amount = (entry_price_slipped * quantity) + (exit_price_slipped * quantity)

    comm_val = execution_settings.commission_value
    comm_type = execution_settings.commission_type
    
    if comm_type == "percent_of_value":
        transaction_cost_amount = turnover_amount * (max(comm_val, 0.0) / 100.0)
    elif comm_type == "cash_per_contract":
        transaction_cost_amount = 2 * quantity * max(comm_val, 0.0)
    else: # cash_per_order
        transaction_cost_amount = 2 * max(comm_val, 0.0)

    net_pnl = gross_pnl - transaction_cost_amount
    cumulative = previous_cumulative_pnl + net_pnl
    bars_held = max(len(trade_bars), 1)
    
    entry_price_final = entry_price_slipped if segment != "OPTION" else float(entry_bar["open"])
    exit_price_final = exit_price_slipped if segment != "OPTION" else float(exit_bar["open"])
    
    trade = {
        "trade_no": trade_no,
        "side": position["side"],
        "entry_timestamp": entry_bar["timestamp"],
        "exit_timestamp": exit_bar["timestamp"],
        "entry_signal": position["entry_signal"],
        "exit_reason": "Signal Exit",
        "entry_price": round(entry_price_final, 4),
        "exit_price": round(exit_price_final, 4),
        "position_size": round(position_size, 2),
        "gross_pnl_amount": round(gross_pnl, 2),
        "transaction_cost_amount": round(transaction_cost_amount, 2),
        "net_pnl_amount": round(net_pnl, 2),
        "net_pnl_percent": round((net_pnl / position_size) * 100, 2) if position_size else 0.0,
        "favorable_excursion_amount": round(favorable, 2),
        "favorable_excursion_percent": round((favorable / position_size) * 100, 2) if position_size else 0.0,
        "adverse_excursion_amount": round(adverse, 2),
        "adverse_excursion_percent": round((adverse / position_size) * 100, 2) if position_size else 0.0,
        "cumulative_pnl_amount": round(cumulative, 2),
        "cumulative_pnl_percent": round((cumulative / execution_settings.initial_capital) * 100, 2) if execution_settings.initial_capital else 0.0,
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
    turnover_amount = 0.0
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
        turnover_amount += abs(entry_price * leg.quantity) + abs(exit_price * leg.quantity)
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
        "turnover_amount": round(turnover_amount, 2),
        "favorable_excursion_amount": round(favorable, 2),
        "adverse_excursion_amount": round(adverse, 2),
        "per_leg": per_leg,
    }


def build_chart_payload(
    bars: list[dict[str, Any]],
    raw: dict[str, Any],
    trades: list[dict[str, Any]],
    indicator_payloads: list[dict[str, Any]] | None = None,
    *,
    remote_indicator_instances: list[IndicatorInstanceRecord],
    symbol: str,
    timeframe: str,
) -> dict[str, Any]:
    markers: list[dict[str, Any]] = list(raw.get("custom_markers", []))
    spans: list[dict[str, Any]] = list(raw.get("custom_spans", []))
    for trade in trades:
        order_placed_time = trade.get("order_placed_timestamp")
        if order_placed_time:
            order_time = snap_chart_time(order_placed_time, bars)
            markers.append(
                {"id": f"{trade['trade_no']}-order", "time": order_time, "position": "belowBar", "shape": "circle", "color": "#f5c542", "text": f"Order {trade['trade_no']}"}
            )
        entry_time = snap_chart_time(trade["entry_timestamp"], bars)
        exit_time = snap_chart_time(trade["exit_timestamp"], bars)
        markers.append(
            {"id": f"{trade['trade_no']}-entry", "time": entry_time, "position": "belowBar", "shape": "arrowUp" if trade["side"] == "long" else "arrowDown", "color": "#0f8b6d" if trade["side"] == "long" else "#d1495b", "text": f"Entry {trade['trade_no']}"}
        )
        markers.append(
            {"id": f"{trade['trade_no']}-exit", "time": exit_time, "position": "aboveBar", "shape": "circle", "color": "#3d405b", "text": f"Exit {trade['trade_no']}"}
        )
        spans.append(
            {"trade_no": trade["trade_no"], "side": trade["side"], "start": entry_time, "end": exit_time}
        )
    overlay_series = [
        {
            "id": series["id"],
            "label": series["label"],
            "color": series.get("color", "#2e6f95"),
            "points": sort_chart_items_by_time(series.get("points", [
                {"time": bar["timestamp"], "value": value}
                for bar, value in zip(bars, series["values"], strict=False)
                if value is not None
            ])),
        }
        for series in raw.get("indicator_series", [])
    ]
    horizontal_levels = list(raw.get("annotations", []))
    zone_annotations = list(raw.get("zone_annotations", []))
    for payload in indicator_payloads or []:
        overlay_series.extend(
            {
                "id": series["id"],
                "label": series["label"],
                "color": series.get("color", "#2e6f95"),
                "points": sort_chart_items_by_time([
                    {"time": bar["timestamp"], "value": value}
                    for bar, value in zip(bars, series["values"], strict=False)
                    if value is not None
                ]),
            }
            for series in payload.get("indicator_series", [])
        )
        horizontal_levels.extend(payload.get("annotations", []))
    chart_mode = "tradingview_linked_chart" if remote_indicator_instances else "algopine_local_chart"
    return {
        "chart_mode": chart_mode,
        "candles": bars,
        "volume": sort_chart_items_by_time([{"time": bar["timestamp"], "value": float(bar.get("volume", 0.0))} for bar in bars]),
        "overlay_indicator_series": overlay_series,
        "horizontal_levels": horizontal_levels,
        "zone_annotations": zone_annotations,
        "entry_exit_markers": sort_chart_items_by_time(markers),
        "position_spans": dedupe_position_spans(spans),
        "stop_target_markers": sort_chart_items_by_time(list(raw.get("stop_target_markers", []))),
        "highlighted_trade_window": None,
        "remote_indicator_instances": [
            {
                "id": instance.id,
                "indicator_id": instance.indicator_id,
                "display_name": instance.display_name,
                "engine": instance.engine,
                "source_type": instance.source_type,
                "input_values": instance.input_values,
                "style_values": instance.style_values,
                "visibility_values": instance.visibility_values,
                "timeframe_override": instance.timeframe_override,
                "wait_for_timeframe_closes": instance.wait_for_timeframe_closes,
                "remote_binding_id": instance.remote_binding_id,
                "last_synced_at": instance.last_synced_at.isoformat() if instance.last_synced_at else None,
            }
            for instance in remote_indicator_instances
        ],
        "tradingview_link_status": "ready" if remote_indicator_instances else "not_required",
        "tradingview_chart_url": build_tradingview_chart_url(symbol, timeframe),
        "tradingview_widget_url": build_tradingview_widget_url(symbol, timeframe),
    }


def snap_chart_time(timestamp: str, bars: list[dict[str, Any]]) -> str:
    row = lookup_row_by_timestamp(bars, timestamp)
    return row["timestamp"] if row else timestamp
