from __future__ import annotations

from collections import defaultdict
import csv
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .backfill import backfill_option_rolling_atm, backfill_spot_1m, load_candles_from_parquet
from .bar_builder import CandleAggregator, fill_missing_minute_bars
from .config import AppConfig
from .dhan_market_data import DhanHistoricalClient
from .models import BacktestResult, BacktestTrade, Candle, DailyOHLC, PendingEntryOrder, PivotLevels, SignalEvent
from .security_mapper import HigherTimeframeMapper, aggregate_on_source_close
from .strategy_engine import BankNiftyFibStrategy


def run_backtest(
    config: AppConfig,
    client: DhanHistoricalClient,
    start: date,
    end: date,
    signal_candles: list[Candle] | None = None,
    signal_source: str = "dhan_spot_1m",
    include_options: bool = True,
    pivot_lookup: dict[date, PivotLevels] | None = None,
) -> BacktestResult:
    warmup_start = start - timedelta(days=14)
    ce_by_time: dict[datetime, Candle] = {}
    pe_by_time: dict[datetime, Candle] = {}
    if include_options:
        ce_paths = backfill_option_rolling_atm(config, client, start, end, "CE")
        pe_paths = backfill_option_rolling_atm(config, client, start, end, "PE")
        ce_by_time = {candle.timestamp: candle for candle in load_candles_from_parquet(ce_paths, "rolling_ce")}
        pe_by_time = {candle.timestamp: candle for candle in load_candles_from_parquet(pe_paths, "rolling_pe")}
    if signal_candles is None:
        spot_paths = backfill_spot_1m(config, client, warmup_start, end)
        spot_1m = fill_missing_minute_bars(load_candles_from_parquet(spot_paths, "spot_1m"))
        spot_candles = aggregate_candles(spot_1m, 5, "dhan_spot_5m", 1)
    else:
        spot_candles = [candle for candle in signal_candles if warmup_start <= candle.trade_date <= end]

    strategy = BankNiftyFibStrategy(config.strategy)
    fifteen_min_mapper = HigherTimeframeMapper(
        target_interval_minutes=15,
        source_interval_minutes=5,
        mode="realtime",
        source="raw_15m",
    )
    signals: list[SignalEvent] = []
    trades: list[BacktestTrade] = []
    bars: list[dict] = []
    daily_lookup = build_daily_lookup(spot_candles)
    entry_option_candle: Candle | None = None
    pending_entry: PendingEntryOrder | None = None
    active_stop_order: float | None = None

    for candle in spot_candles:
        day_reset_signals = strategy.on_new_trade_day(candle.timestamp)
        if start <= candle.trade_date <= end:
            signals.extend(day_reset_signals)
        pivot_source = "dhan_daily"
        if pivot_lookup and candle.trade_date in pivot_lookup:
            strategy.set_pivots(pivot_lookup[candle.trade_date])
            pivot_source = "tradingview"
        else:
            previous_daily = latest_previous_daily(daily_lookup, candle.trade_date)
            if previous_daily:
                strategy.set_previous_day(previous_daily)

        just_filled_entry = False
        if pending_entry is not None:
            entry_signal = strategy.activate_pending_entry(
                pending_entry,
                fill_timestamp=candle.timestamp,
                fill_price=candle.open,
                bar_high=candle.high,
                bar_low=candle.low,
            )
            if start <= candle.trade_date <= end:
                signals.append(entry_signal)
                if include_options:
                    entry_option_candle = ce_by_time.get(candle.timestamp) if strategy.state.position and strategy.state.position.direction == "long" else pe_by_time.get(candle.timestamp)
                if strategy.state.position and entry_option_candle:
                    strategy.state.position.option_entry_price = entry_option_candle.close
            active_stop_order = None
            pending_entry = None
            just_filled_entry = True

        strategy.update_5m_bar(candle)
        mapped_15m = fifteen_min_mapper.advance(candle)
        strategy.set_15m_context(
            close_15m=mapped_15m.visible_close,
            vwap_15m=mapped_15m.visible_vwap,
        )

        exited_this_bar = False
        if strategy.state.position is not None:
            exit_signal = evaluate_historical_exit(
                strategy=strategy,
                timestamp=candle.timestamp,
                low=candle.low,
                high=candle.high,
                close=candle.close,
                active_stop_order=active_stop_order,
                just_filled_entry=just_filled_entry,
            )
            if exit_signal and start <= candle.trade_date <= end:
                exited_this_bar = True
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
                active_stop_order = None

        new_signals = strategy.refresh_armed_pivot(candle.timestamp)
        if start <= candle.trade_date <= end:
            signals.extend(new_signals)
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
                    "raw_15m_close": mapped_15m.raw_close,
                    "raw_15m_vwap": mapped_15m.raw_vwap,
                    "raw_15m_timestamp": mapped_15m.raw_timestamp.isoformat() if mapped_15m.raw_timestamp else None,
                    "mapped_15m_close": strategy.state.indicators.close_15m,
                    "mapped_15m_vwap": strategy.state.indicators.vwap_15m,
                    "candidate_long_pivot": strategy.state.indicators.candidate_long_pivot,
                    "candidate_short_pivot": strategy.state.indicators.candidate_short_pivot,
                    "armed_direction": strategy.state.armed_direction,
                    "armed_pivot": strategy.state.armed_pivot,
                    "active_stop": active_stop_order,
                    "pivot_source": pivot_source,
                    "pivot_center": strategy.state.pivots.pivot if strategy.state.pivots else None,
                    "pivot_r1": strategy.state.pivots.r1 if strategy.state.pivots else None,
                    "pivot_s1": strategy.state.pivots.s1 if strategy.state.pivots else None,
                }
            )
        if strategy.state.position is not None:
            active_stop_order = strategy.update_active_stop(high=candle.high, low=candle.low)
        if strategy.state.position is None and pending_entry is None and not exited_this_bar:
            pending_entry = strategy.plan_touch_entry(
                candle.timestamp,
                candle.low,
                candle.high,
                candle.close,
                contract_expiry=candle.timestamp.date().isoformat(),
                contract_security_id=f"rolling-{strategy.state.last_trade_date}-{config.strategy.underlying_symbol}",
            )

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


def evaluate_historical_exit(
    strategy: BankNiftyFibStrategy,
    timestamp: datetime,
    low: float,
    high: float,
    close: float,
    active_stop_order: float | None,
    just_filled_entry: bool,
) -> SignalEvent | None:
    position = strategy.state.position
    if position is None:
        return None
    if strategy._is_eod(timestamp):
        return strategy.build_exit_signal(timestamp, close, "eod")
    if just_filled_entry or active_stop_order is None:
        return None
    if position.direction == "long" and low <= active_stop_order:
        return strategy.build_exit_signal(timestamp, active_stop_order, "stop")
    if position.direction == "short" and high >= active_stop_order:
        return strategy.build_exit_signal(timestamp, active_stop_order, "stop")
    return None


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


def parse_tradingview_pivot_lookup(path: Path, timezone: str = "Asia/Kolkata") -> dict[date, PivotLevels]:
    zone = ZoneInfo(timezone)
    pivots: dict[date, PivotLevels] = {}
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            timestamp_utc = datetime.fromtimestamp(int(float(row["time"])), UTC)
            trade_date = timestamp_utc.astimezone(zone).date()
            if trade_date in pivots:
                continue
            r1 = float(row["Fib R1"])
            r2 = float(row["Fib R2"])
            r3 = float(row["Fib R3"])
            s1 = float(row["Fib S1"])
            s2 = float(row["Fib S2"])
            s3 = float(row["Fib S3"])
            pivot = (r1 + s1) / 2.0
            day_range = r3 - pivot
            pivots[trade_date] = PivotLevels(
                pivot=pivot,
                r1=r1,
                r2=r2,
                r3=r3,
                s1=s1,
                s2=s2,
                s3=s3,
                day_range=day_range,
            )
    return pivots


def build_dhan_spot_5m_with_tradingview_overlay(
    config: AppConfig,
    client: DhanHistoricalClient,
    start: date,
    end: date,
    overlay_candles: list[Candle],
) -> list[Candle]:
    warmup_start = start - timedelta(days=14)
    spot_paths = backfill_spot_1m(config, client, warmup_start, end)
    spot_1m = fill_missing_minute_bars(load_candles_from_parquet(spot_paths, "spot_1m"))
    spot_5m = aggregate_candles(spot_1m, 5, "dhan_spot_5m", 1)
    overlay_by_time = {candle.timestamp: candle for candle in overlay_candles if warmup_start <= candle.trade_date <= end}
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
    return [candle for candle in merged if warmup_start <= candle.trade_date <= end]


def aggregate_candles(candles: list[Candle], interval_minutes: int, source: str, source_interval_minutes: int) -> list[Candle]:
    aggregator = CandleAggregator(interval_minutes, source)
    aggregated: list[Candle] = []
    for candle in candles:
        completed = aggregate_on_source_close(aggregator, candle, source_interval_minutes)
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
