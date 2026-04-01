from __future__ import annotations

import asyncio
from dataclasses import asdict
from datetime import datetime, timedelta
from typing import Any

from .backfill import load_daily_dataset, load_intraday_dataset
from .config import AppConfig
from .dhan_client import DhanClient
from .models import Candle, PaperFill, PaperOrder, PositionState, ScanCandidate, SignalEvent, Tick
from .portfolio import PaperPortfolio
from .scanner import ema_series, previous_trading_date, scan_universe
from .signals import locate_entry, process_position_day
from .storage import SqliteStore
from .universe import benchmark_member, resolve_universe_members


class MinuteBuilder:
    def __init__(self, symbol: str) -> None:
        self.symbol = symbol
        self._active_minute: datetime | None = None
        self._open = 0.0
        self._high = 0.0
        self._low = 0.0
        self._close = 0.0
        self._volume = 0.0

    def add_tick(self, tick: Tick) -> Candle | None:
        current_minute = tick.timestamp.replace(second=0, microsecond=0)
        if self._active_minute is None:
            self._start(current_minute, tick)
            return None
        if current_minute != self._active_minute:
            completed = Candle(
                timestamp=self._active_minute,
                open=self._open,
                high=self._high,
                low=self._low,
                close=self._close,
                volume=self._volume,
                symbol=self.symbol,
                source="live_tick_1m",
            )
            self._start(current_minute, tick)
            return completed
        self._high = max(self._high, tick.price)
        self._low = min(self._low, tick.price)
        self._close = tick.price
        self._volume += tick.volume
        return None

    def flush(self) -> Candle | None:
        if self._active_minute is None:
            return None
        return Candle(
            timestamp=self._active_minute,
            open=self._open,
            high=self._high,
            low=self._low,
            close=self._close,
            volume=self._volume,
            symbol=self.symbol,
            source="live_tick_1m",
        )

    def _start(self, minute: datetime, tick: Tick) -> None:
        self._active_minute = minute
        self._open = tick.price
        self._high = tick.price
        self._low = tick.price
        self._close = tick.price
        self._volume = tick.volume


def run_paper_session(
    config: AppConfig,
    trade_date,
    client: DhanClient | None,
) -> dict[str, Any]:
    current_ist = datetime.now(config.timezone).date()
    if trade_date == current_ist and client is not None:
        return asyncio.run(run_live_paper_session(config, trade_date, client))
    return run_historical_paper_session(config, trade_date, client)


def run_historical_paper_session(
    config: AppConfig,
    trade_date,
    client: DhanClient | None,
) -> dict[str, Any]:
    store = SqliteStore(config.paths.sqlite_path)
    run_id = store.start_run("paper", {"trade_date": trade_date.isoformat(), "mode": "historical"})
    members = resolve_universe_members(config, client or DhanClient(config))
    benchmark = benchmark_member(config)
    daily_bars_by_symbol, benchmark_bars = load_daily_dataset(config, client, members, benchmark, trade_date)
    scan_date = previous_trading_date(benchmark_bars, trade_date)
    if scan_date is None:
        raise ValueError(f"No previous trading date available for {trade_date.isoformat()}")
    regime, candidates = scan_universe(config, members, daily_bars_by_symbol, benchmark_bars, scan_date, trade_date)
    store.record_candidates(run_id, candidates)
    members_by_symbol = {member.symbol: member for member in members}
    portfolio = _load_paper_portfolio(store, config, scan_date)
    intraday_bars = load_intraday_dataset(
        config,
        client,
        members_by_symbol,
        sorted({candidate.symbol for candidate in candidates} | set(portfolio.positions)),
        trade_date,
        trade_date,
    )
    ema9_lookup = {symbol: ema_series(bars, 9) for symbol, bars in daily_bars_by_symbol.items()}
    orders: list[dict[str, Any]] = []
    fills: list[dict[str, Any]] = []
    trades: list[dict[str, Any]] = []
    signals_rows: list[dict[str, Any]] = []

    for symbol in list(portfolio.positions):
        bars = intraday_bars.get(symbol, {}).get(trade_date, [])
        position = portfolio.positions[symbol]
        store.save_position(run_id, position)
        processed, day_signals, trade = process_position_day(
            config,
            position,
            bars,
            daily_ema9=ema9_lookup.get(symbol, {}).get(trade_date),
            start_index=0,
            force_close=config.runtime.paper_force_close_end_of_day,
        )
        for signal in day_signals:
            store.record_signal(run_id, signal)
            signals_rows.append(_signal_row(signal))
            _record_sell_activity(store, run_id, processed, signal, orders, fills)
        if trade:
            store.record_trade(run_id, trade)
            store.close_position(run_id, processed.correlation_id)
            trades.append(asdict(trade))
            portfolio.close_position(symbol)
        else:
            portfolio.update_position(processed)
            store.save_position(run_id, processed)

    for candidate in candidates:
        if candidate.risk_multiplier <= 0:
            continue
        if portfolio.open_positions_count() >= config.risk.max_positions:
            break
        if portfolio.new_positions_today(trade_date) >= config.risk.max_new_positions_per_day:
            break
        if portfolio.has_symbol(candidate.symbol):
            continue
        bars = intraday_bars.get(candidate.symbol, {}).get(trade_date, [])
        position, entry_signals, fill_index = locate_entry(config, portfolio, candidate, bars)
        for signal in entry_signals:
            store.record_signal(run_id, signal)
            signals_rows.append(_signal_row(signal))
        if position is None or fill_index is None:
            continue
        portfolio.add_position(position)
        store.save_position(run_id, position)
        entry_order = _make_order(position, position.entry_time, position.entry_price, position.quantity, "BUY", "FILLED")
        entry_fill = _make_fill(position, entry_order.order_id, position.entry_time, position.entry_price, position.quantity)
        store.record_order(run_id, entry_order)
        store.record_fill(run_id, entry_fill)
        orders.append(asdict(entry_order))
        fills.append(asdict(entry_fill))

        processed, day_signals, trade = process_position_day(
            config,
            position,
            bars,
            daily_ema9=ema9_lookup.get(candidate.symbol, {}).get(trade_date),
            start_index=fill_index,
            force_close=config.runtime.paper_force_close_end_of_day,
        )
        for signal in day_signals:
            store.record_signal(run_id, signal)
            signals_rows.append(_signal_row(signal))
            _record_sell_activity(store, run_id, processed, signal, orders, fills)
        if trade:
            store.record_trade(run_id, trade)
            store.close_position(run_id, processed.correlation_id)
            trades.append(asdict(trade))
            portfolio.close_position(candidate.symbol)
        else:
            portfolio.update_position(processed)
            store.save_position(run_id, processed)

    payload = {
        "metadata": {
            "run_id": run_id,
            "trade_date": trade_date.isoformat(),
            "scan_date": scan_date.isoformat(),
            "regime": asdict(regime),
            "candidate_count": len(candidates),
            "trades": len(trades),
            "signals": len(signals_rows),
        },
        "candidates": [asdict(candidate) for candidate in candidates],
        "signals": signals_rows,
        "trades": trades,
        "orders": orders,
        "fills": fills,
        "positions": [asdict(position) for position in portfolio.positions.values()],
        "run_id": run_id,
    }
    store.finish_run(run_id, "completed", payload["metadata"])
    return payload


async def run_live_paper_session(
    config: AppConfig,
    trade_date,
    client: DhanClient,
) -> dict[str, Any]:
    store = SqliteStore(config.paths.sqlite_path)
    run_id = store.start_run("paper", {"trade_date": trade_date.isoformat(), "mode": "live"})
    members = resolve_universe_members(config, client)
    benchmark = benchmark_member(config)
    daily_bars_by_symbol, benchmark_bars = load_daily_dataset(config, client, members, benchmark, trade_date)
    scan_date = previous_trading_date(benchmark_bars, trade_date)
    if scan_date is None:
        raise ValueError(f"No previous trading date available for {trade_date.isoformat()}")
    regime, candidates = scan_universe(config, members, daily_bars_by_symbol, benchmark_bars, scan_date, trade_date)
    store.record_candidates(run_id, candidates)
    candidate_by_symbol = {candidate.symbol: candidate for candidate in candidates}
    members_by_symbol = {member.symbol: member for member in members}
    portfolio = _load_paper_portfolio(store, config, scan_date)
    active_symbols = set(candidate_by_symbol) | set(portfolio.positions)
    security_to_symbol = {member.security_id: member.symbol for member in members if member.symbol in active_symbols}
    builders = {symbol: MinuteBuilder(symbol) for symbol in active_symbols}
    bars_by_symbol: dict[str, list[Candle]] = {symbol: [] for symbol in active_symbols}
    ema9_lookup = {symbol: ema_series(bars, 9) for symbol, bars in daily_bars_by_symbol.items()}
    signals_rows: list[dict[str, Any]] = []
    orders: list[dict[str, Any]] = []
    fills: list[dict[str, Any]] = []
    trades: list[dict[str, Any]] = []

    for position in portfolio.positions.values():
        store.save_position(run_id, position)

    async for tick in client.stream_ticks(
        [
            (members_by_symbol[symbol].exchange_segment, members_by_symbol[symbol].security_id)
            for symbol in sorted(active_symbols)
        ]
    ):
        symbol = security_to_symbol.get(tick.security_id)
        if symbol is None:
            continue
        completed = builders[symbol].add_tick(tick)
        if completed is None:
            continue
        bars_by_symbol[symbol].append(completed)
        current_time = completed.timestamp.time()
        candidate = candidate_by_symbol.get(symbol)
        if candidate is not None and not portfolio.has_symbol(symbol) and current_time <= config.runtime.entry_window.end:
            position, entry_signals, _ = locate_entry(config, portfolio, candidate, bars_by_symbol[symbol])
            for signal in entry_signals:
                if signal.signal_type == "skip" and signal.details.get("reason") == "no_breakout_in_window":
                    continue
                store.record_signal(run_id, signal)
                signals_rows.append(_signal_row(signal))
            if position is not None:
                portfolio.add_position(position)
                store.save_position(run_id, position)
                order = _make_order(position, position.entry_time, position.entry_price, position.quantity, "BUY", "FILLED")
                fill = _make_fill(position, order.order_id, position.entry_time, position.entry_price, position.quantity)
                store.record_order(run_id, order)
                store.record_fill(run_id, fill)
                orders.append(asdict(order))
                fills.append(asdict(fill))
        elif portfolio.has_symbol(symbol):
            position = portfolio.positions[symbol]
            processed, new_signals, trade = process_position_day(
                config,
                position,
                [completed],
                daily_ema9=ema9_lookup.get(symbol, {}).get(trade_date),
                start_index=0,
                force_close=False,
            )
            for signal in new_signals:
                store.record_signal(run_id, signal)
                signals_rows.append(_signal_row(signal))
                _record_sell_activity(store, run_id, processed, signal, orders, fills)
            if trade:
                trades.append(asdict(trade))
                store.record_trade(run_id, trade)
                store.close_position(run_id, processed.correlation_id)
                portfolio.close_position(symbol)
            else:
                portfolio.update_position(processed)
                store.save_position(run_id, processed)

        if current_time >= _force_exit_time(config):
            break

    if config.runtime.paper_force_close_end_of_day:
        for symbol, position in list(portfolio.positions.items()):
            candles = bars_by_symbol.get(symbol, [])
            if not candles:
                continue
            processed, new_signals, trade = process_position_day(
                config,
                position,
                candles[-1:],
                daily_ema9=ema9_lookup.get(symbol, {}).get(trade_date),
                force_close=True,
            )
            for signal in new_signals:
                store.record_signal(run_id, signal)
                signals_rows.append(_signal_row(signal))
                _record_sell_activity(store, run_id, processed, signal, orders, fills)
            if trade:
                trades.append(asdict(trade))
                store.record_trade(run_id, trade)
                store.close_position(run_id, processed.correlation_id)
                portfolio.close_position(symbol)
            else:
                portfolio.update_position(processed)
                store.save_position(run_id, processed)
    else:
        for position in portfolio.positions.values():
            store.save_position(run_id, position)

    payload = {
        "metadata": {
            "run_id": run_id,
            "trade_date": trade_date.isoformat(),
            "scan_date": scan_date.isoformat(),
            "regime": asdict(regime),
            "candidate_count": len(candidates),
            "trades": len(trades),
            "signals": len(signals_rows),
            "mode": "live",
        },
        "candidates": [asdict(candidate) for candidate in candidates],
        "signals": signals_rows,
        "trades": trades,
        "orders": orders,
        "fills": fills,
        "positions": [asdict(position) for position in portfolio.positions.values()],
        "run_id": run_id,
    }
    store.finish_run(run_id, "completed", payload["metadata"])
    return payload


def _make_order(
    position: PositionState,
    timestamp: datetime,
    price: float,
    quantity: int,
    side: str,
    status: str,
) -> PaperOrder:
    return PaperOrder(
        order_id=f"{position.correlation_id}-{side.lower()}-{timestamp.strftime('%H%M%S')}",
        correlation_id=position.correlation_id,
        symbol=position.symbol,
        side=side,
        quantity=quantity,
        status=status,
        price=price,
        created_at=timestamp,
        details={"setup_type": position.setup_type},
    )


def _make_fill(
    position: PositionState,
    order_id: str,
    timestamp: datetime,
    price: float,
    quantity: int,
) -> PaperFill:
    return PaperFill(
        order_id=order_id,
        correlation_id=position.correlation_id,
        symbol=position.symbol,
        quantity=quantity,
        price=price,
        filled_at=timestamp,
        details={"setup_type": position.setup_type},
    )


def _signal_row(signal: SignalEvent) -> dict[str, Any]:
    return {
        "signal_type": signal.signal_type,
        "timestamp": signal.timestamp.isoformat(),
        "symbol": signal.symbol,
        "price": signal.price,
        "details": signal.details,
    }


def _force_exit_time(config: AppConfig):
    hour, minute = config.runtime.force_exit_time.split(":", maxsplit=1)
    from datetime import time

    return time(hour=int(hour), minute=int(minute))


def _load_paper_portfolio(store: SqliteStore, config: AppConfig, through_date) -> PaperPortfolio:
    portfolio = PaperPortfolio(config.risk.account_equity)
    portfolio.realized_pnl = store.load_paper_realized_pnl(through_date)
    for position in store.load_open_paper_positions(through_date):
        portfolio.positions[position.symbol] = position
    return portfolio


def _record_sell_activity(
    store: SqliteStore,
    run_id: str,
    position: PositionState,
    signal: SignalEvent,
    orders: list[dict[str, Any]],
    fills: list[dict[str, Any]],
) -> None:
    if signal.signal_type not in {"partial_exit", "exit"}:
        return
    sell_qty = (
        int(signal.details.get("quantity", 0))
        if signal.signal_type == "partial_exit"
        else position.quantity - position.partial_exit_quantity
    )
    if sell_qty <= 0:
        return
    order = _make_order(position, signal.timestamp, signal.price, sell_qty, "SELL", "FILLED")
    fill = _make_fill(position, order.order_id, signal.timestamp, signal.price, sell_qty)
    store.record_order(run_id, order)
    store.record_fill(run_id, fill)
    orders.append(asdict(order))
    fills.append(asdict(fill))
