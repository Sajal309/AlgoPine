#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterable


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@dataclass(frozen=True)
class Bar:
    symbol: str
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0


@dataclass(frozen=True)
class StrategyConfig:
    initial_capital: float = 25_000.0
    capital_per_trade: float = 20_000.0
    commission_pct: float = 0.03
    whole_shares: bool = True
    cap_trade_to_cash: bool = True

    use_impulse_filter: bool = True
    min_impulse_pct: float = 10.0
    use_1_candle: bool = True
    use_2_candles: bool = True
    use_3_candles: bool = True
    use_4_candles: bool = True
    upgrade_clean_impulse: bool = True
    require_hhhl: bool = True
    require_prev_swing_break: bool = False
    prev_swing_lookback_bars: int = 50

    require_nova_wealth_green: bool = True
    nova_green_threshold: float = 20.0

    entry_zone_pct: float = 3.0
    place_only_in_zone: bool = True
    use_target: bool = True

    use_base_low_sl: bool = True
    base_low_sl_pct: float = 0.5
    use_fixed_sl: bool = False
    fixed_sl_pct: float = 3.0
    use_initial_atr_sl: bool = False
    initial_atr_len: int = 14
    initial_atr_mult: float = 2.0

    use_atr_trail: bool = True
    trail_atr_len: int = 14
    trail_atr_mult: float = 2.0
    move_sl_to_cost_at_2rr: bool = True

    use_sl_buffer: bool = False
    sl_buffer_trigger: float = 3.5
    sl_buffer_pct: float = 0.1

    use_time_invalid: bool = True
    validity_days: int = 21
    cancel_if_sl_hit_before_fill: bool = True
    require_retest_after_zone_touch: bool = True
    fill_touch_reversal_bar: bool = True

    same_bar_priority: str = "stop"
    allow_setup_bar_entry: bool = False


@dataclass
class SetupState:
    active: bool = False
    order_placed: bool = False
    order_placed_bar: int | None = None
    order_placed_time: datetime | None = None
    entry_used: bool = False
    setup_bar: int | None = None
    setup_time: datetime | None = None
    setup_impulse_count: int | None = None
    created_or_updated_bar: int | None = None
    base_low: float | None = None
    entry_price: float | None = None
    target_price: float | None = None
    initial_stop: float | None = None
    active_stop: float | None = None


@dataclass
class Position:
    symbol: str
    order_placed_time: datetime | None
    entry_time: datetime
    entry_bar: int
    entry_price: float
    quantity: float
    entry_notional: float
    entry_commission: float
    initial_stop: float
    active_stop: float
    target_price: float | None
    base_low: float
    impulse_count: int


@dataclass
class Trade:
    symbol: str
    order_placed_time: str | None
    entry_time: str
    exit_time: str
    entry_price: float
    exit_price: float
    quantity: float
    entry_notional: float
    exit_notional: float
    gross_pnl: float
    commission: float
    net_pnl: float
    return_pct_on_deployed: float
    exit_reason: str
    bars_held: int
    impulse_count: int
    base_low: float
    initial_stop: float
    target_price: float | None


@dataclass
class EquityPoint:
    symbol: str
    timestamp: str
    cash: float
    equity: float
    drawdown_pct: float
    position_qty: float
    position_market_value: float


@dataclass
class SymbolResult:
    symbol: str
    bars: int
    first_bar: str | None
    last_bar: str | None
    trades: list[Trade]
    equity_curve: list[EquityPoint]
    open_position: Position | None
    ending_cash: float
    ending_equity: float
    max_drawdown_pct: float


class SwingImpulseBacktester:
    def __init__(self, symbol: str, bars: list[Bar], config: StrategyConfig):
        self.symbol = symbol
        self.bars = sorted(bars, key=lambda bar: bar.timestamp)
        self.config = config
        self.initial_atr = compute_atr(self.bars, config.initial_atr_len)
        self.trail_atr = compute_atr(self.bars, config.trail_atr_len)

    def run(self, *, close_open_on_end: bool = False) -> SymbolResult:
        setup = SetupState()
        position: Position | None = None
        trades: list[Trade] = []
        equity_curve: list[EquityPoint] = []
        cash = self.config.initial_capital
        peak_equity = self.config.initial_capital
        max_drawdown_pct = 0.0

        for index, bar in enumerate(self.bars):
            had_position_at_bar_start = position is not None

            if position is not None:
                exit_hit = self._resolve_exit(bar, position.active_stop, position.target_price)
                if exit_hit is not None:
                    exit_price, exit_reason = exit_hit
                    trade, cash = close_position(position, bar, index, exit_price, exit_reason, cash, self.config)
                    trades.append(trade)
                    position = None
                    setup = SetupState()
                else:
                    position.active_stop = self._updated_active_stop(position, index)
                    if setup.active:
                        setup.active_stop = position.active_stop

            if not had_position_at_bar_start and position is None:
                impulse = self._detect_impulse(index)

                if not setup.active and impulse is not None:
                    candidate = self._build_setup(index, impulse)
                    if candidate is not None:
                        setup = candidate

                if setup.active and self._can_upgrade_setup(setup, impulse):
                    upgraded = self._build_setup(index, impulse)
                    if upgraded is not None:
                        upgraded.order_placed = False
                        upgraded.order_placed_bar = None
                        upgraded.order_placed_time = None
                        setup = upgraded

                if setup.active and self._setup_invalidated(setup, bar):
                    setup = SetupState()

                entry_allowed = (
                    self.config.allow_setup_bar_entry
                    or setup.created_or_updated_bar is None
                    or index > setup.created_or_updated_bar
                )
                if setup.active and not setup.entry_used and setup.entry_price is not None and entry_allowed:
                    should_fill_order = False
                    if self.config.place_only_in_zone:
                        zone_touched = bar.low <= setup.entry_price
                        if zone_touched and not setup.order_placed:
                            setup.order_placed = True
                            setup.order_placed_bar = index
                            setup.order_placed_time = bar.timestamp
                        if setup.order_placed and zone_touched:
                            if self.config.require_retest_after_zone_touch and setup.order_placed_bar == index:
                                should_fill_order = self._touch_reversal_fill_allowed(setup, bar)
                            else:
                                should_fill_order = True
                    else:
                        if not setup.order_placed:
                            setup.order_placed = True
                            setup.order_placed_bar = index
                            setup.order_placed_time = bar.timestamp
                        should_fill_order = True

                    if setup.order_placed and should_fill_order:
                        position, cash = self._open_position(setup, bar, index, cash)
                        if position is not None:
                            setup.entry_used = True
                            setup.order_placed = False
                            setup.active_stop = position.active_stop
                            same_bar_exit = self._resolve_exit(bar, position.active_stop, position.target_price)
                            if same_bar_exit is not None:
                                exit_price, exit_reason = same_bar_exit
                                trade, cash = close_position(
                                    position,
                                    bar,
                                    index,
                                    exit_price,
                                    f"same_bar_{exit_reason}",
                                    cash,
                                    self.config,
                                )
                                trades.append(trade)
                                position = None
                                setup = SetupState()
                            else:
                                position.active_stop = self._updated_active_stop(position, index)
                                setup.active_stop = position.active_stop

            equity = cash + (position.quantity * bar.close if position else 0.0)
            peak_equity = max(peak_equity, equity)
            drawdown_pct = 0.0 if peak_equity <= 0 else (equity - peak_equity) / peak_equity * 100.0
            max_drawdown_pct = min(max_drawdown_pct, drawdown_pct)
            equity_curve.append(
                EquityPoint(
                    symbol=self.symbol,
                    timestamp=bar.timestamp.isoformat(),
                    cash=round(cash, 6),
                    equity=round(equity, 6),
                    drawdown_pct=round(drawdown_pct, 6),
                    position_qty=round(position.quantity, 6) if position else 0.0,
                    position_market_value=round(position.quantity * bar.close, 6) if position else 0.0,
                )
            )

        if position is not None and close_open_on_end and self.bars:
            final_bar = self.bars[-1]
            trade, cash = close_position(position, final_bar, len(self.bars) - 1, final_bar.close, "end_of_data", cash, self.config)
            trades.append(trade)
            position = None
            final_equity = cash
            peak_equity = max(peak_equity, final_equity)
            drawdown_pct = 0.0 if peak_equity <= 0 else (final_equity - peak_equity) / peak_equity * 100.0
            max_drawdown_pct = min(max_drawdown_pct, drawdown_pct)
            equity_curve.append(
                EquityPoint(
                    symbol=self.symbol,
                    timestamp=final_bar.timestamp.isoformat(),
                    cash=round(cash, 6),
                    equity=round(final_equity, 6),
                    drawdown_pct=round(drawdown_pct, 6),
                    position_qty=0.0,
                    position_market_value=0.0,
                )
            )

        ending_equity = equity_curve[-1].equity if equity_curve else cash
        return SymbolResult(
            symbol=self.symbol,
            bars=len(self.bars),
            first_bar=self.bars[0].timestamp.isoformat() if self.bars else None,
            last_bar=self.bars[-1].timestamp.isoformat() if self.bars else None,
            trades=trades,
            equity_curve=equity_curve,
            open_position=position,
            ending_cash=round(cash, 6),
            ending_equity=round(ending_equity, 6),
            max_drawdown_pct=round(max_drawdown_pct, 6),
        )

    def _detect_impulse(self, index: int) -> dict[str, Any] | None:
        if not self.config.use_impulse_filter:
            return None

        checks = (
            (4, self.config.use_4_candles),
            (3, self.config.use_3_candles),
            (2, self.config.use_2_candles),
            (1, self.config.use_1_candle),
        )
        for count, enabled in checks:
            if enabled and self._bull_impulse(index, count) and self._breaks_prev_swing(index, count):
                first_index = index - count + 1
                return {
                    "count": count,
                    "first_low": self.bars[first_index].low,
                    "start_bar": first_index,
                    "impulse_high": self.bars[index].high,
                }
        return None

    def _bull_impulse(self, index: int, count: int) -> bool:
        if index < count - 1:
            return False
        for offset in range(count):
            if not self._clean_bull(index - offset):
                return False
        if not self._hhhl(index, count):
            return False
        first_low = self.bars[index - count + 1].low
        if first_low <= 0:
            return False
        move_pct = (self.bars[index].high - first_low) / first_low * 100.0
        return move_pct >= self.config.min_impulse_pct

    def _clean_bull(self, index: int) -> bool:
        bar = self.bars[index]
        if bar.close <= bar.open:
            return False
        if not self.config.require_nova_wealth_green:
            return True
        candle_range = bar.high - bar.low
        if candle_range <= 0:
            return False
        upper_wick = bar.high - max(bar.open, bar.close)
        upper_wick_pct = upper_wick / candle_range * 100.0
        return upper_wick_pct < self.config.nova_green_threshold

    def _hhhl(self, index: int, count: int) -> bool:
        if not self.config.require_hhhl or count <= 1:
            return True
        for newer_offset in range(count - 2, -1, -1):
            older_offset = newer_offset + 1
            newer = self.bars[index - newer_offset]
            older = self.bars[index - older_offset]
            if newer.high <= older.high or newer.low <= older.low:
                return False
        return True

    def _breaks_prev_swing(self, index: int, count: int) -> bool:
        if not self.config.require_prev_swing_break:
            return True
        previous_high = self._highest_high_before_offset(index, count)
        return previous_high is not None and self.bars[index].high > previous_high

    def _highest_high_before_offset(self, index: int, offset: int) -> float | None:
        end_index = index - offset
        if end_index < 0:
            return None
        start_index = max(0, end_index - self.config.prev_swing_lookback_bars + 1)
        highs = [bar.high for bar in self.bars[start_index : end_index + 1]]
        return max(highs) if highs else None

    def _build_setup(self, index: int, impulse: dict[str, Any] | None) -> SetupState | None:
        if impulse is None:
            return None
        base_low = float(impulse["first_low"])
        entry = base_low * (1.0 + self.config.entry_zone_pct / 100.0)
        target = float(impulse["impulse_high"])
        stop = self._choose_initial_stop(index, base_low, entry)
        if entry < target and stop < entry:
            return SetupState(
                active=True,
                order_placed=False,
                entry_used=False,
                setup_bar=int(impulse["start_bar"]),
                setup_time=self.bars[index].timestamp,
                setup_impulse_count=int(impulse["count"]),
                created_or_updated_bar=index,
                base_low=base_low,
                entry_price=entry,
                target_price=target,
                initial_stop=stop,
                active_stop=stop,
            )
        return None

    def _choose_initial_stop(self, index: int, base_low: float, entry: float) -> float:
        chosen: float | None = None
        base_sl = base_low * (1.0 - self.config.base_low_sl_pct / 100.0)
        fixed_sl = entry * (1.0 - self.config.fixed_sl_pct / 100.0)
        atr = self.initial_atr[index]
        atr_sl = entry - atr * self.config.initial_atr_mult if atr is not None else None

        if self.config.use_base_low_sl:
            chosen = base_sl
        if self.config.use_fixed_sl:
            chosen = fixed_sl if chosen is None else max(chosen, fixed_sl)
        if self.config.use_initial_atr_sl and atr_sl is not None:
            chosen = atr_sl if chosen is None else max(chosen, atr_sl)
        if chosen is None:
            chosen = base_sl
        return self._apply_initial_sl_buffer(entry, chosen)

    def _apply_initial_sl_buffer(self, entry: float, stop: float) -> float:
        if not self.config.use_sl_buffer:
            return stop
        initial_sl_pct = (entry - stop) / entry * 100.0 if entry > 0 else math.nan
        if math.isfinite(initial_sl_pct) and initial_sl_pct <= self.config.sl_buffer_trigger:
            buffered_sl_pct = self.config.sl_buffer_trigger + self.config.sl_buffer_pct
            return entry * (1.0 - buffered_sl_pct / 100.0)
        return stop

    def _can_upgrade_setup(self, setup: SetupState, impulse: dict[str, Any] | None) -> bool:
        return (
            setup.active
            and not setup.entry_used
            and self.config.upgrade_clean_impulse
            and impulse is not None
            and setup.setup_bar is not None
            and int(impulse["start_bar"]) == setup.setup_bar
            and int(impulse["count"]) > (setup.setup_impulse_count or 0)
        )

    def _setup_invalidated(self, setup: SetupState, bar: Bar) -> bool:
        if not setup.active or setup.entry_used:
            return False
        timed_out = False
        if self.config.use_time_invalid and setup.setup_time is not None:
            timed_out = bar.timestamp - setup.setup_time > timedelta(days=self.config.validity_days)
        sl_hit_before_fill = (
            self.config.cancel_if_sl_hit_before_fill
            and setup.initial_stop is not None
            and bar.low <= setup.initial_stop
        )
        return timed_out or sl_hit_before_fill

    def _touch_reversal_fill_allowed(self, setup: SetupState, bar: Bar) -> bool:
        if not self.config.fill_touch_reversal_bar:
            return False
        if setup.entry_price is None or setup.initial_stop is None:
            return False
        return bar.low <= setup.entry_price and bar.low > setup.initial_stop and bar.close >= setup.entry_price

    def _open_position(self, setup: SetupState, bar: Bar, index: int, cash: float) -> tuple[Position | None, float]:
        if setup.entry_price is None or setup.initial_stop is None or setup.base_low is None:
            return None, cash
        entry_price = setup.entry_price
        if entry_price <= 0:
            return None, cash

        commission_rate = self.config.commission_pct / 100.0
        deploy_cash = self.config.capital_per_trade
        if self.config.cap_trade_to_cash:
            deploy_cash = min(deploy_cash, cash / (1.0 + commission_rate))

        quantity = deploy_cash / entry_price
        if self.config.whole_shares:
            quantity = math.floor(quantity)
        if quantity <= 0:
            return None, cash

        notional = quantity * entry_price
        entry_commission = notional * commission_rate
        if self.config.cap_trade_to_cash and notional + entry_commission > cash + 1e-9:
            return None, cash

        cash -= notional + entry_commission
        target = setup.target_price if self.config.use_target else None
        return (
            Position(
                symbol=self.symbol,
                order_placed_time=setup.order_placed_time,
                entry_time=bar.timestamp,
                entry_bar=index,
                entry_price=entry_price,
                quantity=quantity,
                entry_notional=notional,
                entry_commission=entry_commission,
                initial_stop=setup.initial_stop,
                active_stop=setup.initial_stop,
                target_price=target,
                base_low=setup.base_low,
                impulse_count=setup.setup_impulse_count or 0,
            ),
            cash,
        )

    def _resolve_exit(self, bar: Bar, stop: float | None, target: float | None) -> tuple[float, str] | None:
        hit_stop = stop is not None and bar.low <= stop
        hit_target = target is not None and bar.high >= target
        if hit_stop and hit_target:
            if self.config.same_bar_priority == "target":
                return target, "target_and_stop_target_first"
            return stop_fill_price(bar, stop), "target_and_stop_stop_first"
        if hit_stop:
            return stop_fill_price(bar, stop), "stop"
        if hit_target:
            return target, "target"
        return None

    def _updated_active_stop(self, position: Position, index: int) -> float:
        bar = self.bars[index]
        active_stop = position.active_stop

        initial_risk = position.entry_price - position.initial_stop
        rr2_price = position.entry_price + initial_risk * 2.0
        if self.config.move_sl_to_cost_at_2rr and initial_risk > 0 and bar.close >= rr2_price:
            active_stop = max(active_stop, position.entry_price)

        if self.config.use_atr_trail:
            atr = self.trail_atr[index]
            if atr is not None:
                atr_stop = bar.close - atr * self.config.trail_atr_mult
                active_stop = max(active_stop, atr_stop)

        return min(active_stop, bar.close)


def stop_fill_price(bar: Bar, stop: float) -> float:
    return bar.open if bar.open < stop else stop


def close_position(
    position: Position,
    bar: Bar,
    exit_index: int,
    exit_price: float,
    exit_reason: str,
    cash: float,
    config: StrategyConfig,
) -> tuple[Trade, float]:
    exit_notional = position.quantity * exit_price
    exit_commission = exit_notional * (config.commission_pct / 100.0)
    gross_pnl = exit_notional - position.entry_notional
    commission = position.entry_commission + exit_commission
    net_pnl = gross_pnl - commission
    cash += exit_notional - exit_commission
    return (
        Trade(
            symbol=position.symbol,
            order_placed_time=position.order_placed_time.isoformat() if position.order_placed_time else None,
            entry_time=position.entry_time.isoformat(),
            exit_time=bar.timestamp.isoformat(),
            entry_price=round(position.entry_price, 6),
            exit_price=round(exit_price, 6),
            quantity=round(position.quantity, 6),
            entry_notional=round(position.entry_notional, 6),
            exit_notional=round(exit_notional, 6),
            gross_pnl=round(gross_pnl, 6),
            commission=round(commission, 6),
            net_pnl=round(net_pnl, 6),
            return_pct_on_deployed=round(net_pnl / position.entry_notional * 100.0, 6)
            if position.entry_notional
            else 0.0,
            exit_reason=exit_reason,
            bars_held=exit_index - position.entry_bar + 1,
            impulse_count=position.impulse_count,
            base_low=round(position.base_low, 6),
            initial_stop=round(position.initial_stop, 6),
            target_price=round(position.target_price, 6) if position.target_price is not None else None,
        ),
        cash,
    )


def compute_atr(bars: list[Bar], length: int) -> list[float | None]:
    if length <= 0:
        raise ValueError("ATR length must be positive.")
    true_ranges: list[float] = []
    atr_values: list[float | None] = []
    previous_atr: float | None = None
    for index, bar in enumerate(bars):
        if index == 0:
            tr = bar.high - bar.low
        else:
            previous_close = bars[index - 1].close
            tr = max(bar.high - bar.low, abs(bar.high - previous_close), abs(bar.low - previous_close))
        true_ranges.append(tr)
        if index < length - 1:
            atr_values.append(None)
        elif index == length - 1:
            previous_atr = sum(true_ranges[-length:]) / length
            atr_values.append(previous_atr)
        else:
            assert previous_atr is not None
            previous_atr = (previous_atr * (length - 1) + tr) / length
            atr_values.append(previous_atr)
    return atr_values


def load_bars_from_csv(path: Path, symbols: set[str] | None, from_date: date | None, to_date: date | None) -> dict[str, list[Bar]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            return {}
        field_map = {field.lower().strip(): field for field in reader.fieldnames}
        timestamp_field = first_present(field_map, ("timestamp", "time", "date", "datetime"))
        open_field = first_present(field_map, ("open", "o"))
        high_field = first_present(field_map, ("high", "h"))
        low_field = first_present(field_map, ("low", "l"))
        close_field = first_present(field_map, ("close", "c"))
        volume_field = first_present(field_map, ("volume", "vol"))
        symbol_field = first_present(field_map, ("symbol", "ticker", "tradingsymbol"), required=False)
        if not all((timestamp_field, open_field, high_field, low_field, close_field)):
            raise ValueError(f"{path} does not include timestamp/open/high/low/close columns.")

        fallback_symbol = path.stem.upper()
        grouped: dict[str, list[Bar]] = defaultdict(list)
        for row in reader:
            raw_symbol = row.get(symbol_field, fallback_symbol) if symbol_field else fallback_symbol
            symbol = normalize_symbol(str(raw_symbol))
            if symbols and symbol not in symbols:
                continue
            timestamp = parse_timestamp(str(row[timestamp_field]))
            if from_date and timestamp.date() < from_date:
                continue
            if to_date and timestamp.date() > to_date:
                continue
            try:
                bar = Bar(
                    symbol=symbol,
                    timestamp=timestamp,
                    open=parse_float(row[open_field]),
                    high=parse_float(row[high_field]),
                    low=parse_float(row[low_field]),
                    close=parse_float(row[close_field]),
                    volume=parse_float(row[volume_field]) if volume_field and row.get(volume_field) not in (None, "") else 0.0,
                )
            except ValueError:
                continue
            if bar.open > 0 and bar.high >= bar.low and bar.close > 0:
                grouped[symbol].append(bar)
    return {symbol: sorted(rows, key=lambda item: item.timestamp) for symbol, rows in grouped.items()}


def load_bars_from_json(path: Path, symbols: set[str] | None, from_date: date | None, to_date: date | None) -> dict[str, list[Bar]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        raise ValueError(f"{path} must contain a JSON list of OHLCV rows.")
    fallback_symbol = path.stem.upper()
    grouped: dict[str, list[Bar]] = defaultdict(list)
    for row in payload:
        if not isinstance(row, dict):
            continue
        symbol = normalize_symbol(str(row.get("symbol") or row.get("ticker") or fallback_symbol))
        if symbols and symbol not in symbols:
            continue
        timestamp = parse_timestamp(str(row.get("timestamp") or row.get("time") or row.get("date")))
        if from_date and timestamp.date() < from_date:
            continue
        if to_date and timestamp.date() > to_date:
            continue
        grouped[symbol].append(
            Bar(
                symbol=symbol,
                timestamp=timestamp,
                open=parse_float(row["open"]),
                high=parse_float(row["high"]),
                low=parse_float(row["low"]),
                close=parse_float(row["close"]),
                volume=parse_float(row.get("volume", 0.0)),
            )
        )
    return {symbol: sorted(rows, key=lambda item: item.timestamp) for symbol, rows in grouped.items()}


def fetch_dhan_bars(args: argparse.Namespace, symbols: set[str] | None, from_date: date | None, to_date: date | None) -> dict[str, list[Bar]]:
    if not symbols or len(symbols) != 1:
        raise ValueError("--fetch-dhan requires exactly one --symbol.")
    if from_date is None or to_date is None:
        raise ValueError("--fetch-dhan requires --from-date and --to-date.")
    from algopine_platform.market_data import download_dhan_data_api_bars

    symbol = next(iter(symbols))
    rows = download_dhan_data_api_bars(
        security_id=symbol,
        exchange_segment=args.exchange_segment,
        instrument=args.instrument,
        interval=args.interval,
        from_date=from_date,
        to_date=to_date,
        access_token=args.access_token,
        client_id=args.client_id,
        use_saved_credentials=not args.no_saved_credentials,
    )
    bars = [
        Bar(
            symbol=symbol,
            timestamp=parse_timestamp(str(row["timestamp"])),
            open=parse_float(row["open"]),
            high=parse_float(row["high"]),
            low=parse_float(row["low"]),
            close=parse_float(row["close"]),
            volume=parse_float(row.get("volume", 0.0)),
        )
        for row in rows
    ]
    return {symbol: bars}


def first_present(field_map: dict[str, str], candidates: Iterable[str], *, required: bool = True) -> str | None:
    for candidate in candidates:
        if candidate in field_map:
            return field_map[candidate]
    if required:
        raise ValueError(f"Missing required column. Tried: {', '.join(candidates)}")
    return None


def parse_float(value: Any) -> float:
    if value is None:
        raise ValueError("missing number")
    text = str(value).strip().replace(",", "")
    if not text:
        raise ValueError("missing number")
    result = float(text)
    if not math.isfinite(result):
        raise ValueError("non-finite number")
    return result


def parse_timestamp(value: str) -> datetime:
    raw = value.strip()
    if not raw:
        raise ValueError("missing timestamp")
    raw = raw.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
            try:
                parsed = datetime.strptime(raw, fmt)
                break
            except ValueError:
                continue
        else:
            raise
    if parsed.tzinfo is not None:
        parsed = parsed.replace(tzinfo=None)
    return parsed


def normalize_symbol(value: str) -> str:
    symbol = value.strip().upper()
    if ":" in symbol:
        symbol = symbol.split(":", 1)[1]
    if symbol.endswith(".NS") or symbol.endswith(".BO"):
        symbol = symbol[:-3]
    return symbol


def parse_symbols(values: list[str] | None) -> set[str] | None:
    if not values:
        return None
    symbols: set[str] = set()
    for value in values:
        for item in value.split(","):
            item = item.strip()
            if item:
                symbols.add(normalize_symbol(item))
    return symbols or None


def merge_grouped_bars(target: dict[str, list[Bar]], source: dict[str, list[Bar]]) -> None:
    for symbol, rows in source.items():
        target.setdefault(symbol, []).extend(rows)
    for symbol, rows in list(target.items()):
        deduped = {(bar.timestamp, bar.open, bar.high, bar.low, bar.close): bar for bar in rows}
        target[symbol] = sorted(deduped.values(), key=lambda item: item.timestamp)


def summarize_result(result: SymbolResult, config: StrategyConfig) -> dict[str, Any]:
    wins = [trade for trade in result.trades if trade.net_pnl > 0]
    losses = [trade for trade in result.trades if trade.net_pnl < 0]
    gross_profit = sum(trade.net_pnl for trade in wins)
    gross_loss = sum(trade.net_pnl for trade in losses)
    net_pnl = sum(trade.net_pnl for trade in result.trades)
    profit_factor = gross_profit / abs(gross_loss) if gross_loss < 0 else None
    return {
        "symbol": result.symbol,
        "bars": result.bars,
        "first_bar": result.first_bar,
        "last_bar": result.last_bar,
        "trades": len(result.trades),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate_pct": round(len(wins) / len(result.trades) * 100.0, 6) if result.trades else 0.0,
        "net_pnl": round(net_pnl, 6),
        "gross_profit": round(gross_profit, 6),
        "gross_loss": round(gross_loss, 6),
        "profit_factor": round(profit_factor, 6) if profit_factor is not None else None,
        "ending_cash": result.ending_cash,
        "ending_equity": result.ending_equity,
        "return_pct": round((result.ending_equity - config.initial_capital) / config.initial_capital * 100.0, 6)
        if config.initial_capital
        else 0.0,
        "max_drawdown_pct": result.max_drawdown_pct,
        "open_position": result.open_position is not None,
    }


def write_csv(path: Path, rows: list[dict[str, Any]], fieldnames: list[str] | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if fieldnames is None:
        keys: list[str] = []
        for row in rows:
            for key in row:
                if key not in keys:
                    keys.append(key)
        fieldnames = keys
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def write_platform_imports(output_dir: Path, results: list[SymbolResult], grouped_bars: dict[str, list[Bar]], config: StrategyConfig) -> list[str]:
    platform_dir = output_dir / "platform_import"
    platform_dir.mkdir(parents=True, exist_ok=True)
    (platform_dir / "README.txt").write_text(
        "\n".join(
            [
                "Import the per-symbol JSON files in this folder from AlgoPine:",
                "History -> Backtest files -> Import backtest",
                "",
                "Use files like RELIANCE.json, SBIN.json, etc.",
                "Do not import trades.csv for chart review; it contains trades only and no candlestick data.",
                "Each JSON here includes chart_payload.candles plus entry/exit markers.",
                "",
            ]
        ),
        encoding="utf-8",
    )
    written: list[str] = []
    for result in results:
        if not result.trades:
            continue
        bars = grouped_bars.get(result.symbol, [])
        platform_trades = build_platform_trade_ledger(result.trades, config)
        diagnostics = build_visual_diagnostics(result.symbol, bars, config, result.trades)
        payload = {
            "run_context": {
                "language": "python",
                "data_source": "swing_impulse_dhan_backtest",
                "source_format": "algopine_swing_impulse_json",
                "source_symbol": result.symbol,
                "timeframe": infer_timeframe(bars),
                "initial_capital": config.initial_capital,
                "date_range": {"start": result.first_bar[:10] if result.first_bar else "", "end": result.last_bar[:10] if result.last_bar else ""},
                "instrument_selection": {"symbol": result.symbol, "segment": "EQUITY", "exchange": "NSE"},
                "execution_model": "swing_impulse_dhan_backtest",
                "import_label": f"Swing Impulse {result.symbol}",
                "chart_mode": "algopine_local_chart",
            },
            "strategy_snapshot": {
                "source_preview": "Swing Impulse Upgrade Python/Dhan backtest",
                "input_values": asdict(config),
            },
            "trade_ledger": platform_trades,
            "chart_payload": {
                "chart_mode": "algopine_local_chart",
                "candles": [bar_to_chart_row(bar) for bar in bars],
                "volume": [{"time": bar.timestamp.isoformat(), "value": bar.volume} for bar in bars],
                "overlay_indicator_series": [],
                "horizontal_levels": [],
                "zone_annotations": diagnostics["zone_annotations"],
                "entry_exit_markers": sort_chart_markers(
                    [*diagnostics["custom_markers"], *build_platform_markers(platform_trades)]
                ),
                "position_spans": build_platform_spans(platform_trades),
                "stop_target_markers": diagnostics["stop_target_markers"],
                "highlighted_trade_window": None,
                "notes": [
                    "Generated by scripts/swing_impulse_dhan_backtest.py for visual verification in AlgoPine.",
                    "Import this JSON from the platform Backtest files panel while any strategy version is selected.",
                ],
            },
        }
        safe_symbol = "".join(char if char.isalnum() or char in {"-", "_", "."} else "-" for char in result.symbol) or "SYMBOL"
        path = platform_dir / f"{safe_symbol}.json"
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        written.append(str(path))
    return written


def build_visual_diagnostics(
    symbol: str,
    bars: list[Bar],
    config: StrategyConfig,
    trades: list[Trade] | None = None,
    *,
    max_recent_setups: int = 90,
) -> dict[str, list[dict[str, Any]]]:
    engine = SwingImpulseBacktester(symbol, bars, config)
    setup_events: list[dict[str, Any]] = []
    seen: set[tuple[int, int, int, float, float]] = set()

    for index, _bar in enumerate(engine.bars):
        impulse = engine._detect_impulse(index)
        setup = engine._build_setup(index, impulse)
        if setup is None or setup.setup_bar is None or setup.base_low is None or setup.entry_price is None:
            continue
        target_price = setup.target_price if setup.target_price is not None else float(impulse["impulse_high"])
        key = (
            int(setup.setup_bar),
            index,
            int(setup.setup_impulse_count or 0),
            round(float(setup.base_low), 4),
            round(float(target_price), 4),
        )
        if key in seen:
            continue
        seen.add(key)
        trade_no = match_trade_to_setup(setup, trades or [])
        setup_events.append(
            {
                "index": index,
                "setup": setup,
                "target_price": float(target_price),
                "trade_no": trade_no,
            }
        )

    trade_events = [event for event in setup_events if event["trade_no"] is not None]
    selected_ids = {id(event) for event in [*setup_events[-max_recent_setups:], *trade_events]}
    selected_events = [event for event in setup_events if id(event) in selected_ids]

    markers: list[dict[str, Any]] = []
    zones: list[dict[str, Any]] = []
    clean_marker_keys: set[tuple[int, int]] = set()

    for ordinal, event in enumerate(selected_events, start=1):
        setup: SetupState = event["setup"]
        setup_index = int(event["index"])
        setup_bar = int(setup.setup_bar or setup_index)
        impulse_count = int(setup.setup_impulse_count or 0)
        base_low = float(setup.base_low or 0.0)
        entry_price = float(setup.entry_price or 0.0)
        target_price = float(event["target_price"])
        initial_stop = float(setup.initial_stop or 0.0)
        trade_no = event["trade_no"]
        is_trade_setup = trade_no is not None
        setup_time = engine.bars[setup_index].timestamp
        zone_end = setup_zone_end(engine.bars, setup_index, setup_time, config.validity_days)
        color_suffix = "trade" if is_trade_setup else "setup"
        impulse_label = f"T{trade_no} IMP {impulse_count}C" if is_trade_setup else f"IMP {impulse_count}C"

        zones.append(
            {
                "id": f"impulse-{ordinal}",
                "kind": f"impulse_{color_suffix}",
                "start_time": engine.bars[setup_bar].timestamp.isoformat(),
                "end_time": setup_time.isoformat(),
                "top": round(target_price, 6),
                "bottom": round(base_low, 6),
                "label": impulse_label,
                "color": "#2f80ed" if is_trade_setup else "#7db0ff",
            }
        )
        zones.append(
            {
                "id": f"entry-zone-{ordinal}",
                "kind": f"entry_zone_{color_suffix}",
                "start_time": setup_time.isoformat(),
                "end_time": zone_end.isoformat(),
                "top": round(entry_price, 6),
                "bottom": round(base_low, 6),
                "label": f"{config.entry_zone_pct:g}% buy zone",
                "color": "#f5c542" if is_trade_setup else "#ffd166",
            }
        )
        if initial_stop > 0 and base_low > initial_stop:
            zones.append(
                {
                    "id": f"stop-zone-{ordinal}",
                    "kind": f"stop_zone_{color_suffix}",
                    "start_time": setup_time.isoformat(),
                    "end_time": zone_end.isoformat(),
                    "top": round(base_low, 6),
                    "bottom": round(initial_stop, 6),
                    "label": f"SL {config.base_low_sl_pct:g}% below low",
                    "color": "#e0524d" if is_trade_setup else "#f06b66",
                }
            )

        for candle_index in range(setup_bar, setup_index + 1):
            clean_key = (candle_index, setup_bar)
            if clean_key in clean_marker_keys:
                continue
            clean_marker_keys.add(clean_key)
            markers.append(
                {
                    "id": f"setup-{ordinal}-clean-{candle_index}",
                    "time": engine.bars[candle_index].timestamp.isoformat(),
                    "position": "belowBar",
                    "shape": "square",
                    "color": "#52c482" if is_trade_setup else "#8ecf9e",
                    "text": f"C{candle_index - setup_bar + 1}",
                }
            )
        markers.append(
            {
                "id": f"setup-{ordinal}-impulse",
                "time": setup_time.isoformat(),
                "position": "aboveBar",
                "shape": "arrowUp",
                "color": "#2f80ed" if is_trade_setup else "#7db0ff",
                "text": impulse_label,
            }
        )
        markers.append(
            {
                "id": f"setup-{ordinal}-zone",
                "time": setup_time.isoformat(),
                "position": "belowBar",
                "shape": "circle",
                "color": "#f5c542" if is_trade_setup else "#ffd166",
                "text": f"{config.entry_zone_pct:g}%",
            }
        )

    return {
        "custom_markers": sort_chart_markers(markers),
        "zone_annotations": sort_chart_zones(zones),
        "stop_target_markers": build_trade_level_markers(trades or []),
    }


def match_trade_to_setup(setup: SetupState, trades: list[Trade]) -> int | None:
    if setup.base_low is None or setup.target_price is None or setup.setup_time is None:
        return None
    for index, trade in enumerate(trades, start=1):
        entry_time = datetime.fromisoformat(str(trade.entry_time).replace("Z", "+00:00")).replace(tzinfo=None)
        if entry_time < setup.setup_time:
            continue
        if int(trade.impulse_count) != int(setup.setup_impulse_count or 0):
            continue
        if abs(float(trade.base_low) - float(setup.base_low)) > max(0.01, abs(float(setup.base_low)) * 0.0001):
            continue
        if trade.target_price is None:
            continue
        if abs(float(trade.target_price) - float(setup.target_price)) > max(0.01, abs(float(setup.target_price)) * 0.0001):
            continue
        return index
    return None


def setup_zone_end(bars: list[Bar], setup_index: int, setup_time: datetime, validity_days: int) -> datetime:
    valid_until = setup_time + timedelta(days=validity_days)
    end_index = setup_index
    while end_index + 1 < len(bars) and bars[end_index + 1].timestamp <= valid_until:
        end_index += 1
    return bars[end_index].timestamp


def build_trade_level_markers(trades: list[Trade]) -> list[dict[str, Any]]:
    markers: list[dict[str, Any]] = []
    for index, trade in enumerate(trades, start=1):
        markers.append({"time": trade.entry_time, "value": trade.entry_price, "label": f"T{index} entry", "color": "#0f8b6d"})
        markers.append({"time": trade.entry_time, "value": trade.initial_stop, "label": f"T{index} initial SL", "color": "#d1495b"})
        if trade.target_price is not None:
            markers.append({"time": trade.entry_time, "value": trade.target_price, "label": f"T{index} target", "color": "#22ab94"})
    return sorted(markers, key=lambda item: str(item["time"]))


def sort_chart_markers(markers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(markers, key=lambda item: (str(item.get("time", "")), str(item.get("id", ""))))


def sort_chart_zones(zones: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(zones, key=lambda item: (str(item.get("start_time", "")), str(item.get("id", ""))))


def build_platform_trade_ledger(trades: list[Trade], config: StrategyConfig) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    cumulative = 0.0
    for index, trade in enumerate(sorted(trades, key=lambda item: (item.exit_time, item.entry_time)), start=1):
        cumulative += trade.net_pnl
        rows.append(
            {
                "trade_no": index,
                "symbol": trade.symbol,
                "side": "long",
                "order_placed_timestamp": trade.order_placed_time,
                "entry_timestamp": trade.entry_time,
                "exit_timestamp": trade.exit_time,
                "entry_price": trade.entry_price,
                "exit_price": trade.exit_price,
                "quantity": trade.quantity,
                "position_size": trade.entry_notional,
                "gross_pnl_amount": trade.gross_pnl,
                "net_pnl_amount": trade.net_pnl,
                "return_pct": trade.return_pct_on_deployed,
                "cumulative_pnl_amount": round(cumulative, 6),
                "cumulative_pnl_percent": round(cumulative / config.initial_capital * 100.0, 6) if config.initial_capital else 0.0,
                "bars_held": trade.bars_held,
                "entry_label": "Pullback Buy Limit",
                "exit_label": trade.exit_reason,
                "exit_type": trade.exit_reason,
                "transaction_cost_amount": trade.commission,
                "initial_stop": trade.initial_stop,
                "target_price": trade.target_price,
                "base_low": trade.base_low,
                "impulse_count": trade.impulse_count,
            }
        )
    return rows


def bar_to_chart_row(bar: Bar) -> dict[str, Any]:
    return {
        "timestamp": bar.timestamp.isoformat(),
        "open": bar.open,
        "high": bar.high,
        "low": bar.low,
        "close": bar.close,
        "volume": bar.volume,
    }


def build_platform_markers(trades: list[dict[str, Any]]) -> list[dict[str, Any]]:
    markers: list[dict[str, Any]] = []
    for trade in trades:
        trade_no = trade["trade_no"]
        pnl = float(trade.get("net_pnl_amount") or 0.0)
        exit_color = "#0f8b6d" if pnl >= 0 else "#d1495b"
        markers.append(
            {
                "id": f"{trade_no}-entry",
                "time": trade["entry_timestamp"],
                "position": "belowBar",
                "shape": "arrowUp",
                "color": "#0f8b6d",
                "text": f"Entry {trade_no}",
            }
        )
        markers.append(
            {
                "id": f"{trade_no}-exit",
                "time": trade["exit_timestamp"],
                "position": "aboveBar",
                "shape": "circle",
                "color": exit_color,
                "text": f"Exit {trade_no}",
            }
        )
    return sorted(markers, key=lambda item: str(item["time"]))


def build_platform_spans(trades: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "trade_no": trade["trade_no"],
            "side": "long",
            "start": trade["entry_timestamp"],
            "end": trade["exit_timestamp"],
        }
        for trade in trades
    ]


def infer_timeframe(bars: list[Bar]) -> str:
    if len(bars) < 2:
        return "1d"
    deltas = sorted(
        int((bars[index].timestamp - bars[index - 1].timestamp).total_seconds() // 60)
        for index in range(1, len(bars))
        if bars[index].timestamp > bars[index - 1].timestamp
    )
    if not deltas:
        return "1d"
    median = deltas[len(deltas) // 2]
    if median >= 720:
        return "1d"
    if median >= 60:
        return "1h"
    if median >= 30:
        return "30m"
    if median >= 15:
        return "15m"
    if median >= 5:
        return "5m"
    return "1m"


def load_input_bars(args: argparse.Namespace, symbols: set[str] | None, from_date: date | None, to_date: date | None) -> dict[str, list[Bar]]:
    grouped: dict[str, list[Bar]] = {}
    if args.fetch_dhan:
        merge_grouped_bars(grouped, fetch_dhan_bars(args, symbols, from_date, to_date))
    for csv_path in args.csv or []:
        merge_grouped_bars(grouped, load_bars_from_csv(csv_path, symbols, from_date, to_date))
    for json_path in args.json or []:
        merge_grouped_bars(grouped, load_bars_from_json(json_path, symbols, from_date, to_date))
    for data_dir in args.data_dir or []:
        if not data_dir.exists():
            raise FileNotFoundError(f"Data directory not found: {data_dir}")
        for csv_path in sorted(data_dir.glob("*.csv")):
            try:
                loaded = load_bars_from_csv(csv_path, symbols, from_date, to_date)
            except ValueError as error:
                print(f"Skipping non-OHLCV CSV in data directory: {csv_path} ({error})", file=sys.stderr)
                continue
            merge_grouped_bars(grouped, loaded)
    return grouped


def build_config(args: argparse.Namespace) -> StrategyConfig:
    return StrategyConfig(
        initial_capital=args.initial_capital,
        capital_per_trade=args.capital_per_trade,
        commission_pct=args.commission_pct,
        whole_shares=not args.fractional_shares,
        cap_trade_to_cash=not args.no_cash_cap,
        min_impulse_pct=args.min_impulse_pct,
        require_hhhl=not args.no_hhhl,
        require_prev_swing_break=args.require_prev_swing_break,
        require_nova_wealth_green=not args.no_nova_filter,
        entry_zone_pct=args.entry_zone_pct,
        use_target=not args.no_target,
        base_low_sl_pct=args.base_low_sl_pct,
        use_atr_trail=not args.no_atr_trail,
        trail_atr_len=args.trail_atr_len,
        trail_atr_mult=args.trail_atr_mult,
        move_sl_to_cost_at_2rr=not args.no_move_sl_to_cost,
        validity_days=args.validity_days,
        require_retest_after_zone_touch=not args.immediate_zone_fill,
        fill_touch_reversal_bar=not args.strict_retest_only,
        cancel_if_sl_hit_before_fill=not args.allow_sl_sweep_fill,
        same_bar_priority=args.same_bar_priority,
        allow_setup_bar_entry=args.allow_setup_bar_entry,
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Backtest the Swing Impulse Upgrade Pine strategy on Dhan OHLCV data. "
            "CSV input may be one combined file with a symbol column or one file per symbol."
        )
    )
    parser.add_argument("--csv", type=Path, action="append", help="Dhan OHLCV CSV path. Repeatable.")
    parser.add_argument("--json", type=Path, action="append", help="AlgoPine/Dhan dataset JSON path. Repeatable.")
    parser.add_argument("--data-dir", type=Path, action="append", help="Directory of per-symbol Dhan OHLCV CSV files.")
    parser.add_argument("--symbol", action="append", help="Symbol filter. Accepts comma-separated values. Repeatable.")
    parser.add_argument("--from-date", type=date.fromisoformat)
    parser.add_argument("--to-date", type=date.fromisoformat)
    parser.add_argument("--output-dir", type=Path)

    parser.add_argument("--fetch-dhan", action="store_true", help="Fetch one symbol from the Dhan Data API before backtesting.")
    parser.add_argument("--exchange-segment", default="NSE_EQ")
    parser.add_argument("--instrument", default="EQUITY")
    parser.add_argument("--interval", default="1d")
    parser.add_argument("--access-token", help="Dhan Data API access token. If omitted, saved AlgoPine credentials are used.")
    parser.add_argument("--client-id", help="Optional Dhan client-id header.")
    parser.add_argument("--no-saved-credentials", action="store_true")

    parser.add_argument("--initial-capital", type=float, default=25_000.0)
    parser.add_argument("--capital-per-trade", type=float, default=20_000.0)
    parser.add_argument("--commission-pct", type=float, default=0.03)
    parser.add_argument("--fractional-shares", action="store_true", help="Use fractional quantities instead of whole-share Dhan-style sizing.")
    parser.add_argument("--no-cash-cap", action="store_true", help="Always size from capital-per-trade even when cash is lower.")

    parser.add_argument("--min-impulse-pct", type=float, default=10.0)
    parser.add_argument("--entry-zone-pct", type=float, default=3.0)
    parser.add_argument("--base-low-sl-pct", type=float, default=0.5)
    parser.add_argument("--validity-days", type=int, default=21)
    parser.add_argument("--trail-atr-len", type=int, default=14)
    parser.add_argument("--trail-atr-mult", type=float, default=2.0)
    parser.add_argument("--immediate-zone-fill", action="store_true", help="Legacy mode: fill immediately when the 3% zone is first touched.")
    parser.add_argument("--strict-retest-only", action="store_true", help="Do not fill on the first touch/reversal bar; require a later retest.")
    parser.add_argument("--allow-sl-sweep-fill", action="store_true", help="Legacy/loose mode: do not cancel unfilled setups when SL is hit before fill.")
    parser.add_argument("--same-bar-priority", choices=("stop", "target"), default="stop")
    parser.add_argument(
        "--allow-setup-bar-entry",
        action="store_true",
        help="Allow a pullback fill on the same OHLC bar that created or upgraded the impulse setup.",
    )
    parser.add_argument("--no-atr-trail", action="store_true")
    parser.add_argument("--no-move-sl-to-cost", action="store_true")
    parser.add_argument("--no-target", action="store_true")
    parser.add_argument("--no-nova-filter", action="store_true")
    parser.add_argument("--no-hhhl", action="store_true")
    parser.add_argument("--require-prev-swing-break", action="store_true")
    parser.add_argument("--close-open-on-end", action="store_true")
    args = parser.parse_args()
    if not args.fetch_dhan and not args.csv and not args.json and not args.data_dir:
        parser.error("Provide --csv, --json, --data-dir, or --fetch-dhan.")
    return args


def main() -> None:
    args = parse_args()
    symbols = parse_symbols(args.symbol)
    config = build_config(args)
    grouped = load_input_bars(args, symbols, args.from_date, args.to_date)
    if not grouped:
        raise SystemExit("No OHLCV bars matched the requested input and symbol/date filters.")

    run_stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_dir = args.output_dir or (ROOT / "output" / "swing_impulse_dhan_backtest" / run_stamp)
    output_dir.mkdir(parents=True, exist_ok=True)

    results: list[SymbolResult] = []
    for symbol in sorted(grouped):
        bars = grouped[symbol]
        if len(bars) < 2:
            continue
        result = SwingImpulseBacktester(symbol, bars, config).run(close_open_on_end=args.close_open_on_end)
        results.append(result)

    if not results:
        raise SystemExit("No symbols had enough bars to backtest.")

    trade_rows = [asdict(trade) for result in results for trade in result.trades]
    equity_rows = [asdict(point) for result in results for point in result.equity_curve]
    summary_rows = [summarize_result(result, config) for result in results]
    open_rows = [
        {
            **asdict(result.open_position),
            "entry_time": result.open_position.entry_time.isoformat(),
        }
        for result in results
        if result.open_position is not None
    ]

    write_csv(output_dir / "trades.csv", trade_rows, fieldnames=list(Trade.__dataclass_fields__.keys()))
    write_csv(output_dir / "equity_curve.csv", equity_rows, fieldnames=list(EquityPoint.__dataclass_fields__.keys()))
    write_csv(output_dir / "symbol_summary.csv", summary_rows)
    write_csv(output_dir / "open_positions.csv", open_rows)
    platform_import_files = write_platform_imports(output_dir, results, grouped, config)

    totals = {
        "symbols": len(results),
        "bars": sum(result.bars for result in results),
        "closed_trades": len(trade_rows),
        "open_positions": len(open_rows),
        "net_pnl": round(sum(trade.net_pnl for result in results for trade in result.trades), 6),
        "output_dir": str(output_dir),
        "platform_import_files": len(platform_import_files),
        "platform_import_dir": str(output_dir / "platform_import"),
    }
    (output_dir / "summary.json").write_text(
        json.dumps(
            {
                "strategy": "Swing Impulse Upgrade",
                "assumptions": {
                    "source": "Translated from the pasted Pine v6 strategy rules.",
                    "entry": "A buy limit is placed only after price reaches the entry zone. Fill requires a later retest unless the touch candle rejects back above the entry price.",
                    "stop": "Initial stop at first impulse candle low minus base_low_sl_pct.",
                    "target": "Impulse high when target is enabled.",
                    "sl_sweep": "If the initial SL is hit before fill, the setup is cancelled and no entry is assumed.",
                    "same_bar_priority": config.same_bar_priority,
                    "allow_setup_bar_entry": config.allow_setup_bar_entry,
                    "portfolio_model": "Each symbol is backtested independently with its own initial capital.",
                },
                "config": asdict(config),
                "totals": totals,
                "symbols": summary_rows,
                "platform_import_files": platform_import_files,
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    print(json.dumps(totals, indent=2))


if __name__ == "__main__":
    main()
