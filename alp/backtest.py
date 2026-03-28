from __future__ import annotations

from collections import defaultdict
import csv
from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .backfill import backfill_option_rolling_atm, backfill_spot_1m, load_candles_from_parquet
from .bar_builder import CandleAggregator, fill_missing_minute_bars
from .config import AppConfig
from .dhan_market_data import DhanHistoricalClient
from .models import BacktestResult, BacktestTrade, Candle, DailyOHLC, SignalEvent
from .strategy_engine import BankNiftyFibStrategy


def run_backtest(
    config: AppConfig,
    client: DhanHistoricalClient,
    start: date,
    end: date,
    signal_candles: list[Candle] | None = None,
    signal_source: str = "dhan_spot_1m",
    include_options: bool = True,
) -> BacktestResult:
    ce_by_time: dict[datetime, Candle] = {}
    pe_by_time: dict[datetime, Candle] = {}
    if include_options:
        ce_paths = backfill_option_rolling_atm(config, client, start, end, "CE")
        pe_paths = backfill_option_rolling_atm(config, client, start, end, "PE")
        ce_by_time = {candle.timestamp: candle for candle in load_candles_from_parquet(ce_paths, "rolling_ce")}
        pe_by_time = {candle.timestamp: candle for candle in load_candles_from_parquet(pe_paths, "rolling_pe")}
    if signal_candles is None:
        spot_paths = backfill_spot_1m(config, client, start, end)
        spot_candles = fill_missing_minute_bars(load_candles_from_parquet(spot_paths, "spot_1m"))
        base_interval_minutes = 1
    else:
        spot_candles = [candle for candle in signal_candles if start <= candle.trade_date <= end]
        base_interval_minutes = 5

    strategy = BankNiftyFibStrategy(config.strategy)
    five_min_builder = CandleAggregator(5, "spot_5m") if base_interval_minutes != 5 else None
    fifteen_min_builder = CandleAggregator(15, "spot_15m")
    signals: list[SignalEvent] = []
    trades: list[BacktestTrade] = []
    bars: list[dict] = []
    daily_lookup = build_daily_lookup(spot_candles)
    entry_option_candle: Candle | None = None

    for candle in spot_candles:
        signals.extend(strategy.on_new_trade_day(candle.timestamp))
        previous_daily = latest_previous_daily(daily_lookup, candle.trade_date)
        if previous_daily:
            strategy.set_previous_day(previous_daily)
        if base_interval_minutes == 5:
            strategy.update_5m_bar(candle)
        else:
            assert five_min_builder is not None
            completed_5m = five_min_builder.add_candle(candle)
            if completed_5m:
                strategy.update_5m_bar(completed_5m)
        completed_15m = fifteen_min_builder.add_candle(candle)
        if completed_15m:
            strategy.update_15m_bar(completed_15m)

        signals.extend(strategy.refresh_armed_pivot(candle.timestamp))
        bars.append(
            {
                "timestamp": candle.timestamp.isoformat(),
                "source": candle.source,
                "open": candle.open,
                "high": candle.high,
                "low": candle.low,
                "close": candle.close,
                "volume": candle.volume,
                "overlay_vwap": candle.vwap,
                "atr_5m": strategy.state.indicators.atr_5m,
                "vwap_15m": strategy.state.indicators.vwap_15m,
                "close_15m": strategy.state.indicators.close_15m,
                "candidate_long_pivot": strategy.state.indicators.candidate_long_pivot,
                "candidate_short_pivot": strategy.state.indicators.candidate_short_pivot,
                "armed_direction": strategy.state.armed_direction,
                "armed_pivot": strategy.state.armed_pivot,
                "active_stop": strategy.state.active_stop,
            }
        )
        if strategy.state.position is None:
            entry_signal = strategy.evaluate_touch_entry(
                candle.timestamp,
                candle.low,
                candle.high,
                candle.close,
                contract_expiry=candle.timestamp.date().isoformat(),
                contract_security_id=f"rolling-{strategy.state.last_trade_date}-{config.strategy.underlying_symbol}",
            )
            if entry_signal:
                signals.append(entry_signal)
                if include_options:
                    entry_option_candle = ce_by_time.get(candle.timestamp) if strategy.state.position and strategy.state.position.direction == "long" else pe_by_time.get(candle.timestamp)
                if strategy.state.position and entry_option_candle:
                    strategy.state.position.option_entry_price = entry_option_candle.close
        else:
            exit_signal = strategy.evaluate_exit(candle.timestamp, candle.low, candle.high, candle.close)
            if exit_signal:
                signals.append(exit_signal)
                option_entry_price = None
                option_exit_price = None
                option_pnl_points = None
                if include_options:
                    option_lookup = ce_by_time if exit_signal.signal_type == "exit_long" else pe_by_time
                    option_exit_candle = option_lookup.get(candle.timestamp)
                    option_exit_price = option_exit_candle.close if option_exit_candle else None
                    option_entry_price = entry_option_candle.close if entry_option_candle else None
                    if option_entry_price is not None and option_exit_price is not None:
                        signed_points = option_exit_price - option_entry_price
                        option_pnl_points = round(signed_points if exit_signal.signal_type == "exit_long" else signed_points, 4)
                entry_underlying = find_underlying_entry(signals, exit_signal.details["correlation_id"])
                underlying_pnl_points = round(
                    (exit_signal.underlying_price - entry_underlying)
                    if exit_signal.signal_type == "exit_long"
                    else (entry_underlying - exit_signal.underlying_price),
                    4,
                )
                trades.append(
                    BacktestTrade(
                        entry_time=entry_signal_timestamp(signals, exit_signal.details["correlation_id"], "entry"),
                        exit_time=exit_signal.timestamp,
                        direction="long" if exit_signal.signal_type == "exit_long" else "short",
                        underlying_entry=entry_underlying,
                        underlying_exit=exit_signal.underlying_price,
                        underlying_pnl_points=underlying_pnl_points,
                        strike=int(exit_signal.details["strike"]) if include_options else None,
                        option_type=exit_signal.details["option_type"] if include_options else None,
                        expiry=exit_signal.details["expiry"] if include_options else None,
                        option_entry_price=option_entry_price,
                        option_exit_price=option_exit_price,
                        option_pnl_points=option_pnl_points,
                        reason=str(exit_signal.details["reason"]),
                    )
                )
                entry_option_candle = None

    equity_curve = build_equity_curve(trades, pnl_basis="option" if include_options else "underlying")
    return BacktestResult(
        trades=trades,
        signals=signals,
        equity_curve=equity_curve,
        metadata={
            "from": start.isoformat(),
            "to": end.isoformat(),
            "trades": len(trades),
            "signals": len(signals),
            "signal_source": signal_source,
            "execution_model": "options" if include_options else "index",
        },
        bars=bars,
    )


def parse_tradingview_export_csv(path: Path, timezone: str = "Asia/Kolkata") -> list[Candle]:
    zone = ZoneInfo(timezone)
    candles: list[Candle] = []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            timestamp_utc = datetime.fromtimestamp(int(float(row["time"])), UTC)
            timestamp_local = timestamp_utc.astimezone(zone).replace(tzinfo=None)
            candles.append(
                Candle(
                    timestamp=timestamp_local,
                    open=float(row["open"]),
                    high=float(row["high"]),
                    low=float(row["low"]),
                    close=float(row["close"]),
                    volume=float(row.get("Volume", 0.0) or 0.0),
                    vwap=float(row["VWAP"]) if row.get("VWAP") else None,
                    source="tradingview_5m",
                )
            )
    return candles


def build_dhan_spot_5m_with_tradingview_overlay(
    config: AppConfig,
    client: DhanHistoricalClient,
    start: date,
    end: date,
    overlay_candles: list[Candle],
) -> list[Candle]:
    spot_paths = backfill_spot_1m(config, client, start, end)
    spot_1m = fill_missing_minute_bars(load_candles_from_parquet(spot_paths, "spot_1m"))
    spot_5m = aggregate_candles(spot_1m, 5, "dhan_spot_5m")
    overlay_by_time = {candle.timestamp: candle for candle in overlay_candles if start <= candle.trade_date <= end}
    merged: list[Candle] = []
    for candle in spot_5m:
        overlay = overlay_by_time.get(candle.timestamp)
        merged.append(
            Candle(
                timestamp=candle.timestamp,
                open=candle.open,
                high=candle.high,
                low=candle.low,
                close=candle.close,
                volume=overlay.volume if overlay is not None else candle.volume,
                vwap=overlay.vwap if overlay is not None else None,
                source="dhan_ohlc_tv_volume_5m" if overlay is not None else "dhan_spot_5m",
            )
        )
    return [candle for candle in merged if start <= candle.trade_date <= end]


def aggregate_candles(candles: list[Candle], interval_minutes: int, source: str) -> list[Candle]:
    aggregator = CandleAggregator(interval_minutes, source)
    aggregated: list[Candle] = []
    for candle in candles:
        completed = aggregator.add_candle(candle)
        if completed:
            aggregated.append(completed)
    completed = aggregator.flush()
    if completed:
        aggregated.append(completed)
    return aggregated


def build_daily_lookup(candles: list[Candle]) -> dict[date, DailyOHLC]:
    grouped: dict[date, list[Candle]] = defaultdict(list)
    for candle in candles:
        grouped[candle.trade_date].append(candle)
    daily: dict[date, DailyOHLC] = {}
    for trade_date, items in grouped.items():
        items.sort(key=lambda candle: candle.timestamp)
        daily[trade_date] = DailyOHLC(
            trade_date=trade_date,
            open=items[0].open,
            high=max(item.high for item in items),
            low=min(item.low for item in items),
            close=items[-1].close,
            volume=sum(item.volume for item in items),
        )
    return daily


def latest_previous_daily(daily_lookup: dict[date, DailyOHLC], current_date: date) -> DailyOHLC | None:
    previous_dates = [trade_date for trade_date in daily_lookup if trade_date < current_date]
    if not previous_dates:
        return None
    return daily_lookup[max(previous_dates)]


def entry_signal_timestamp(signals: list[SignalEvent], correlation_id: str, prefix: str) -> datetime:
    for signal in reversed(signals):
        if signal.signal_type.startswith(prefix) and signal.details.get("correlation_id") == correlation_id:
            return signal.timestamp
    raise ValueError(f"Missing entry signal for correlation ID {correlation_id}")


def find_underlying_entry(signals: list[SignalEvent], correlation_id: str) -> float:
    for signal in reversed(signals):
        if signal.signal_type.startswith("entry") and signal.details.get("correlation_id") == correlation_id:
            return signal.underlying_price
    raise ValueError(f"Missing entry price for correlation ID {correlation_id}")


def build_equity_curve(trades: list[BacktestTrade], pnl_basis: str) -> list[dict]:
    cumulative = 0.0
    curve: list[dict] = []
    for trade in trades:
        pnl = trade.option_pnl_points if pnl_basis == "option" else trade.underlying_pnl_points
        pnl = pnl or 0.0
        cumulative += pnl
        curve.append(
            {
                "timestamp": trade.exit_time.isoformat(),
                "trade_pnl_points": pnl,
                "cumulative_pnl_points": cumulative,
                "pnl_basis": pnl_basis,
            }
        )
    return curve
