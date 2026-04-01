#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import date, datetime, time, timedelta
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from alp.backfill import backfill_spot_1m, cached_paths_for_range, load_candles_from_parquet
from alp.backtest import aggregate_candles
from alp.bar_builder import fill_missing_minute_bars, floor_timestamp
from alp.config import load_config
from alp.dhan_auth import DhanAuthenticator
from alp.dhan_market_data import DhanHistoricalClient
from alp.models import Candle
from scripts.rejection_strategy_dhan_backtest import (
    SVG_BG,
    SVG_BLUE,
    SVG_GOLD,
    SVG_GREEN,
    SVG_GRID,
    SVG_HEIGHT,
    SVG_MARGIN_BOTTOM,
    SVG_MARGIN_LEFT,
    SVG_MARGIN_RIGHT,
    SVG_MARGIN_TOP,
    SVG_MUTED,
    SVG_PANEL,
    SVG_PLOT_H,
    SVG_PLOT_W,
    SVG_RED,
    SVG_SLATE,
    SVG_TEXT,
    build_capital_curve_10l,
    build_period_summary_10l,
    write_rows,
    _currency_text,
    _grid_lines,
    _legend,
    _number_text,
    _pct_text,
    _polyline,
    _rolling_mean,
    _scale_points,
    _svg_shell,
    _write_compounded_equity_chart,
    _write_drawdown_chart,
    _write_expectancy_chart,
    _write_histogram_chart,
    _write_monthly_pnl_chart,
    _write_yearly_pnl_chart,
    _write_yearly_return_chart,
    _x_tick_positions,
    _y_ticks,
)


INITIAL_CAPITAL_10L = 1_000_000.0
WARMUP_CALENDAR_DAYS = 30


@dataclass(frozen=True)
class StrategySettings:
    data_mode: str = "Historical"
    pivot_len: int = 5
    liq_atr_len: int = 10
    margin_input: float = 5.0
    min_cluster: int = 3
    visible_liquidity_boxes: int = 2
    show_buy_liquidity: bool = True
    show_sell_liquidity: bool = True

    use_buy_liq_time_filter: bool = True
    buy_liq_session: str = "0915-1515"
    use_sell_liq_time_filter: bool = True
    sell_liq_session: str = "0915-1515"

    enable_long: bool = True
    enable_short: bool = True
    trigger_tf_min: int = 1
    entry_tf_min: int = 1
    entry_expiry_bars: int = 2

    use_liquidity_sl: bool = True
    use_atr_init_sl: bool = False
    init_atr_len: int = 14
    init_atr_mult: float = 1.5

    use_rr_exit: bool = True
    rr_ratio: float = 4.0
    use_atr_trail: bool = False
    trail_atr_len: int = 19
    trail_atr_mult: float = 1.5

    enable_morning: bool = True
    morning_session: str = "0915-1515"
    max_morning_trades: int = 1
    enable_afternoon: bool = True
    afternoon_session: str = "0915-1515"
    max_afternoon_trades: int = 1

    enable_eod_exit: bool = True
    eod_hour: int = 15
    eod_minute: int = 20

    underlying_symbol: str = "NIFTY"
    initial_capital_inr: float = INITIAL_CAPITAL_10L


@dataclass
class LiquidityZone:
    left: int
    top: float
    bottom: float
    mid: float
    broken: bool = False
    broken_top: bool = False
    broken_bottom: bool = False


@dataclass(frozen=True)
class Trade:
    entry_time: datetime
    exit_time: datetime
    direction: str
    pivot_label: str
    entry_price: float
    exit_price: float
    pnl_points: float
    reason: str
    initial_stop: float
    target: float | None
    sweep_extreme: float
    zone_top: float
    zone_bottom: float


@dataclass
class Position:
    direction: int
    entry_time: datetime
    entry_price: float
    pivot_label: str
    initial_stop: float
    active_stop: float
    target: float | None
    extreme_since_entry: float
    sweep_extreme: float
    zone_top: float
    zone_bottom: float


@dataclass(frozen=True)
class ClosedBarView:
    bars: list[Candle]
    previous_closed_indices: list[int | None]
    new_bar_flags: list[bool]


class AtrIndicator:
    def __init__(self, length: int) -> None:
        self.length = length
        self._sum = 0.0
        self._count = 0
        self._value: float | None = None
        self._previous_close: float | None = None

    def update(self, candle: Candle) -> float | None:
        if self._previous_close is None:
            tr = candle.high - candle.low
        else:
            tr = max(
                candle.high - candle.low,
                abs(candle.high - self._previous_close),
                abs(candle.low - self._previous_close),
            )
        self._previous_close = candle.close
        if self._value is None:
            self._sum += tr
            self._count += 1
            if self._count < self.length:
                return None
            self._value = self._sum / self.length
            return self._value
        self._value = ((self._value * (self.length - 1)) + tr) / self.length
        return self._value


class LiquiditySweepReversalBacktester:
    def __init__(self, settings: StrategySettings, candles_1m: list[Candle]) -> None:
        self.settings = settings
        self.candles_1m = fill_missing_minute_bars(candles_1m)
        self.trigger_view = build_previous_closed_view(self.candles_1m, settings.trigger_tf_min)
        self.entry_view = build_previous_closed_view(self.candles_1m, settings.entry_tf_min)
        self.entry_bars = self.entry_view.bars
        self.entry_atr = compute_atr_series(self.entry_bars, settings.init_atr_len)
        self.trail_atr = compute_atr_series(self.entry_bars, settings.trail_atr_len)

        self.zz_dir: list[int] = []
        self.zz_bar: list[int] = []
        self.zz_price: list[float] = []
        self.buy_zones: list[LiquidityZone] = []
        self.sell_zones: list[LiquidityZone] = []

        self.entry_bar_counter = 0
        self.morning_trades = 0
        self.afternoon_trades = 0
        self.eod_done_today = False

        self.short_state = 0
        self.short_zone_top: float | None = None
        self.short_zone_bottom: float | None = None
        self.short_sweep_high: float | None = None
        self.short_confirm_entry_bar: int | None = None

        self.long_state = 0
        self.long_zone_top: float | None = None
        self.long_zone_bottom: float | None = None
        self.long_sweep_low: float | None = None
        self.long_confirm_entry_bar: int | None = None

        self.position: Position | None = None

    def run(self, start: date, end: date) -> list[Trade]:
        if not self.candles_1m:
            return []

        trades: list[Trade] = []
        previous_trade_date: date | None = None

        liq_atr_series = compute_atr_series(self.candles_1m, self.settings.liq_atr_len)

        for index, candle in enumerate(self.candles_1m):
            if previous_trade_date != candle.trade_date:
                self.morning_trades = 0
                self.afternoon_trades = 0
                self.eod_done_today = False
                previous_trade_date = candle.trade_date

            if self.entry_view.new_bar_flags[index]:
                self.entry_bar_counter += 1

            self._process_exit(candle, trades)

            liq_atr = liq_atr_series[index]
            band = 0.0 if liq_atr is None else liq_atr / (10.0 / self.settings.margin_input)
            self._update_liquidity(index, candle, band)
            self._update_zone_status(candle.close)

            latest_buy = self.buy_zones[0] if self.buy_zones else None
            latest_sell = self.sell_zones[0] if self.sell_zones else None

            if self.position is None and self.trigger_view.new_bar_flags[index]:
                trigger_idx = self.trigger_view.previous_closed_indices[index]
                if trigger_idx is not None:
                    trigger_bar = self.trigger_view.bars[trigger_idx]
                    self._process_trigger(trigger_bar, latest_buy, latest_sell)

            self._expire_setups()

            if self.position is None and self.entry_view.new_bar_flags[index]:
                self._process_entry(index, candle)

            if start <= candle.trade_date <= end and self.position is None:
                # Keep setup state rolling even before/after the requested window, but only
                # count trades whose entry falls inside the requested range.
                pass

        if self.position is not None:
            last = self.candles_1m[-1]
            trades.append(self._close_position(last.timestamp, last.close, "data_end"))
            self.position = None

        return [trade for trade in trades if start <= trade.entry_time.date() <= end]

    def _process_exit(self, candle: Candle, trades: list[Trade]) -> None:
        if self.position is None:
            return
        if self.settings.enable_eod_exit and not self.eod_done_today:
            current_minutes = candle.timestamp.hour * 60 + candle.timestamp.minute
            eod_minutes = self.settings.eod_hour * 60 + self.settings.eod_minute
            if current_minutes >= eod_minutes:
                trades.append(self._close_position(candle.timestamp, candle.close, "eod"))
                self.position = None
                self.eod_done_today = True
                return

        fill = simulate_exit_fill(self.position, candle)
        if fill is not None:
            trades.append(fill)
            self.position = None
            return

        if self.position.direction == 1:
            self.position.extreme_since_entry = max(self.position.extreme_since_entry, candle.high)
        else:
            self.position.extreme_since_entry = min(self.position.extreme_since_entry, candle.low)

        if self.settings.use_atr_trail:
            entry_idx = previous_closed_index_for_timestamp(self.entry_view, candle.timestamp)
            if entry_idx is not None:
                trail_atr = self.trail_atr[entry_idx]
                if trail_atr is not None:
                    if self.position.direction == 1:
                        trail_stop = self.position.extreme_since_entry - trail_atr * self.settings.trail_atr_mult
                        self.position.active_stop = max(self.position.active_stop, trail_stop)
                    else:
                        trail_stop = self.position.extreme_since_entry + trail_atr * self.settings.trail_atr_mult
                        self.position.active_stop = min(self.position.active_stop, trail_stop)

    def _update_liquidity(self, index: int, candle: Candle, band: float) -> None:
        if band <= 0 or index < self.settings.pivot_len + 1:
            return

        ph = pivot_high(self.candles_1m, index, self.settings.pivot_len, 1)
        if ph is not None:
            self._handle_pivot_high(index, candle, ph, band)

        pl = pivot_low(self.candles_1m, index, self.settings.pivot_len, 1)
        if pl is not None:
            self._handle_pivot_low(index, candle, pl, band)

    def _handle_pivot_high(self, index: int, candle: Candle, ph: float, band: float) -> None:
        last_dir = self.zz_dir[0] if self.zz_dir else 0
        x2 = index - 1
        y2 = self.candles_1m[index - 1].high

        if last_dir < 1:
            self._push_pivot(1, x2, y2)
        elif last_dir == 1 and self.zz_price and y2 > self.zz_price[0]:
            self.zz_bar[0] = x2
            self.zz_price[0] = y2

        if not self._scope_ok(candle) or not self._session_contains(candle.timestamp, self.settings.buy_liq_session, self.settings.use_buy_liq_time_filter):
            return

        count = 0
        st_p = 0.0
        st_b = 0
        min_p = 0.0
        max_p = 10e6

        for idx in range(min(len(self.zz_dir), 50)):
            if self.zz_dir[idx] != 1:
                continue
            price = self.zz_price[idx]
            if price > ph + band:
                break
            if ph - band < price < ph + band:
                count += 1
                st_b = self.zz_bar[idx]
                st_p = price
                if price > min_p:
                    min_p = price
                if price < max_p:
                    max_p = price

        if count < self.settings.min_cluster:
            return

        zone_mid = (min_p + max_p) / 2.0
        zone_top = zone_mid + band
        zone_bottom = zone_mid - band
        if self.buy_zones and self.buy_zones[0].left == st_b:
            zone = self.buy_zones[0]
            zone.top = zone_top
            zone.bottom = zone_bottom
            zone.mid = st_p
            return

        self.buy_zones.insert(0, LiquidityZone(left=st_b, top=zone_top, bottom=zone_bottom, mid=st_p))
        self.buy_zones = self.buy_zones[: self.settings.visible_liquidity_boxes]

    def _handle_pivot_low(self, index: int, candle: Candle, pl: float, band: float) -> None:
        last_dir = self.zz_dir[0] if self.zz_dir else 0
        x2 = index - 1
        y2 = self.candles_1m[index - 1].low

        if last_dir > -1:
            self._push_pivot(-1, x2, y2)
        elif last_dir == -1 and self.zz_price and y2 < self.zz_price[0]:
            self.zz_bar[0] = x2
            self.zz_price[0] = y2

        if not self._scope_ok(candle) or not self._session_contains(candle.timestamp, self.settings.sell_liq_session, self.settings.use_sell_liq_time_filter):
            return

        count = 0
        st_p = 0.0
        st_b = 0
        min_p = 0.0
        max_p = 10e6

        for idx in range(min(len(self.zz_dir), 50)):
            if self.zz_dir[idx] != -1:
                continue
            price = self.zz_price[idx]
            if price < pl - band:
                break
            if pl - band < price < pl + band:
                count += 1
                st_b = self.zz_bar[idx]
                st_p = price
                if price > min_p:
                    min_p = price
                if price < max_p:
                    max_p = price

        if count < self.settings.min_cluster:
            return

        zone_mid = (min_p + max_p) / 2.0
        zone_top = zone_mid + band
        zone_bottom = zone_mid - band
        if self.sell_zones and self.sell_zones[0].left == st_b:
            zone = self.sell_zones[0]
            zone.top = zone_top
            zone.bottom = zone_bottom
            zone.mid = st_p
            return

        self.sell_zones.insert(0, LiquidityZone(left=st_b, top=zone_top, bottom=zone_bottom, mid=st_p))
        self.sell_zones = self.sell_zones[: self.settings.visible_liquidity_boxes]

    def _update_zone_status(self, close_price: float) -> None:
        for zone in self.buy_zones:
            if zone.broken:
                continue
            if not zone.broken_top and close_price > zone.top:
                zone.broken_top = True
            if not zone.broken_bottom and close_price > zone.bottom:
                zone.broken_bottom = True
            if zone.broken_bottom and zone.broken_top:
                zone.broken = True

        for zone in self.sell_zones:
            if zone.broken:
                continue
            if not zone.broken_top and close_price < zone.top:
                zone.broken_top = True
            if not zone.broken_bottom and close_price < zone.bottom:
                zone.broken_bottom = True
            if zone.broken_top and zone.broken_bottom:
                zone.broken = True

    def _process_trigger(
        self,
        trigger_bar: Candle,
        latest_buy: LiquidityZone | None,
        latest_sell: LiquidityZone | None,
    ) -> None:
        if self.settings.enable_short and latest_buy is not None:
            if self.short_state == 0:
                if trigger_bar.close > latest_buy.top:
                    self.short_state = 1
                    self.short_zone_top = latest_buy.top
                    self.short_zone_bottom = latest_buy.bottom
                    self.short_sweep_high = trigger_bar.high
            elif self.short_state == 1 and self.short_sweep_high is not None:
                self.short_sweep_high = max(self.short_sweep_high, trigger_bar.high)
                if self.short_zone_bottom is not None and trigger_bar.close < self.short_zone_bottom:
                    self.short_state = 2
                    self.short_confirm_entry_bar = self.entry_bar_counter

        if self.settings.enable_long and latest_sell is not None:
            if self.long_state == 0:
                if trigger_bar.close < latest_sell.bottom:
                    self.long_state = 1
                    self.long_zone_top = latest_sell.top
                    self.long_zone_bottom = latest_sell.bottom
                    self.long_sweep_low = trigger_bar.low
            elif self.long_state == 1 and self.long_sweep_low is not None:
                self.long_sweep_low = min(self.long_sweep_low, trigger_bar.low)
                if self.long_zone_top is not None and trigger_bar.close > self.long_zone_top:
                    self.long_state = 2
                    self.long_confirm_entry_bar = self.entry_bar_counter

    def _expire_setups(self) -> None:
        if self.short_state == 2 and self.short_confirm_entry_bar is not None:
            if self.entry_bar_counter - self.short_confirm_entry_bar > self.settings.entry_expiry_bars:
                self.short_state = 0
                self.short_zone_top = None
                self.short_zone_bottom = None
                self.short_sweep_high = None
                self.short_confirm_entry_bar = None

        if self.long_state == 2 and self.long_confirm_entry_bar is not None:
            if self.entry_bar_counter - self.long_confirm_entry_bar > self.settings.entry_expiry_bars:
                self.long_state = 0
                self.long_zone_top = None
                self.long_zone_bottom = None
                self.long_sweep_low = None
                self.long_confirm_entry_bar = None

    def _process_entry(self, index: int, current_bar: Candle) -> None:
        session_type = self._session_type(current_bar.timestamp)
        session_allowed = not (self.settings.enable_morning or self.settings.enable_afternoon) or session_type != 0
        if not session_allowed:
            return

        entry_idx = self.entry_view.previous_closed_indices[index]
        if entry_idx is None:
            return
        entry_bar = self.entry_view.bars[entry_idx]
        init_atr = self.entry_atr[entry_idx]

        short_entry_signal = False
        long_entry_signal = False
        short_init_stop: float | None = None
        long_init_stop: float | None = None

        if self.settings.enable_short and self.short_state == 2:
            if self.short_zone_top is not None and self.short_zone_bottom is not None:
                short_touch = entry_bar.high >= self.short_zone_bottom and entry_bar.low <= self.short_zone_top
                if short_touch:
                    liq_stop_short = self.short_sweep_high if self.settings.use_liquidity_sl else None
                    atr_stop_short = (
                        entry_bar.close + init_atr * self.settings.init_atr_mult
                        if self.settings.use_atr_init_sl and init_atr is not None
                        else None
                    )
                    short_init_stop = resolve_initial_stop(
                        prefer_highest=True,
                        liquidity_stop=liq_stop_short,
                        atr_stop=atr_stop_short,
                        fallback=self.short_sweep_high,
                    )
                    if short_init_stop is not None and short_init_stop > entry_bar.close:
                        short_entry_signal = True

        if self.settings.enable_long and self.long_state == 2 and not short_entry_signal:
            if self.long_zone_top is not None and self.long_zone_bottom is not None:
                long_touch = entry_bar.low <= self.long_zone_top and entry_bar.high >= self.long_zone_bottom
                if long_touch:
                    liq_stop_long = self.long_sweep_low if self.settings.use_liquidity_sl else None
                    atr_stop_long = (
                        entry_bar.close - init_atr * self.settings.init_atr_mult
                        if self.settings.use_atr_init_sl and init_atr is not None
                        else None
                    )
                    long_init_stop = resolve_initial_stop(
                        prefer_highest=False,
                        liquidity_stop=liq_stop_long,
                        atr_stop=atr_stop_long,
                        fallback=self.long_sweep_low,
                    )
                    if long_init_stop is not None and long_init_stop < entry_bar.close:
                        long_entry_signal = True

        if short_entry_signal and short_init_stop is not None and self.short_sweep_high is not None:
            risk = short_init_stop - current_bar.close
            target = current_bar.close - risk * self.settings.rr_ratio if self.settings.use_rr_exit and risk > 0 else None
            self.position = Position(
                direction=-1,
                entry_time=current_bar.timestamp,
                entry_price=current_bar.close,
                pivot_label="Buyside liquidity",
                initial_stop=short_init_stop,
                active_stop=short_init_stop,
                target=target,
                extreme_since_entry=current_bar.low,
                sweep_extreme=self.short_sweep_high,
                zone_top=self.short_zone_top or math.nan,
                zone_bottom=self.short_zone_bottom or math.nan,
            )
            if session_type == 1:
                self.morning_trades += 1
            elif session_type == 2:
                self.afternoon_trades += 1
            self.short_state = 0
            self.short_zone_top = None
            self.short_zone_bottom = None
            self.short_sweep_high = None
            self.short_confirm_entry_bar = None

        elif long_entry_signal and long_init_stop is not None and self.long_sweep_low is not None:
            risk = current_bar.close - long_init_stop
            target = current_bar.close + risk * self.settings.rr_ratio if self.settings.use_rr_exit and risk > 0 else None
            self.position = Position(
                direction=1,
                entry_time=current_bar.timestamp,
                entry_price=current_bar.close,
                pivot_label="Sellside liquidity",
                initial_stop=long_init_stop,
                active_stop=long_init_stop,
                target=target,
                extreme_since_entry=current_bar.high,
                sweep_extreme=self.long_sweep_low,
                zone_top=self.long_zone_top or math.nan,
                zone_bottom=self.long_zone_bottom or math.nan,
            )
            if session_type == 1:
                self.morning_trades += 1
            elif session_type == 2:
                self.afternoon_trades += 1
            self.long_state = 0
            self.long_zone_top = None
            self.long_zone_bottom = None
            self.long_sweep_low = None
            self.long_confirm_entry_bar = None

    def _close_position(self, exit_time: datetime, exit_price: float, reason: str) -> Trade:
        if self.position is None:
            raise RuntimeError("No open position to close.")
        pnl_points = exit_price - self.position.entry_price if self.position.direction == 1 else self.position.entry_price - exit_price
        return Trade(
            entry_time=self.position.entry_time,
            exit_time=exit_time,
            direction="LONG" if self.position.direction == 1 else "SHORT",
            pivot_label=self.position.pivot_label,
            entry_price=round(self.position.entry_price, 4),
            exit_price=round(exit_price, 4),
            pnl_points=round(pnl_points, 4),
            reason=reason,
            initial_stop=round(self.position.initial_stop, 4),
            target=round(self.position.target, 4) if self.position.target is not None else None,
            sweep_extreme=round(self.position.sweep_extreme, 4),
            zone_top=round(self.position.zone_top, 4),
            zone_bottom=round(self.position.zone_bottom, 4),
        )

    def _push_pivot(self, direction: int, bar_index: int, price: float) -> None:
        self.zz_dir.insert(0, direction)
        self.zz_bar.insert(0, bar_index)
        self.zz_price.insert(0, price)
        if len(self.zz_dir) > 50:
            self.zz_dir.pop()
            self.zz_bar.pop()
            self.zz_price.pop()

    def _scope_ok(self, candle: Candle) -> bool:
        return self.settings.data_mode == "Historical"

    def _session_type(self, timestamp: datetime) -> int:
        in_morning = self.settings.enable_morning and self._session_contains(timestamp, self.settings.morning_session, True)
        in_afternoon = self.settings.enable_afternoon and self._session_contains(timestamp, self.settings.afternoon_session, True)
        if in_morning and self.morning_trades < self.settings.max_morning_trades:
            return 1
        if in_afternoon and self.afternoon_trades < self.settings.max_afternoon_trades:
            return 2
        return 0

    @staticmethod
    def _session_contains(timestamp: datetime, session_spec: str, enabled: bool) -> bool:
        if not enabled:
            return True
        start_text, end_text = session_spec.split("-")
        start = time(int(start_text[:2]), int(start_text[2:]))
        end = time(int(end_text[:2]), int(end_text[2:]))
        current = timestamp.time().replace(second=0, microsecond=0)
        return start <= current <= end


def build_previous_closed_view(base_bars: list[Candle], target_tf_minutes: int) -> ClosedBarView:
    if target_tf_minutes <= 1:
        previous = [None] + list(range(len(base_bars) - 1))
        flags = [False] + [True] * (len(base_bars) - 1)
        return ClosedBarView(base_bars, previous, flags)

    target_bars = aggregate_candles(base_bars, target_tf_minutes, f"spot_{target_tf_minutes}m", 1)
    target_by_start = {bar.timestamp: idx for idx, bar in enumerate(target_bars)}
    previous_closed: list[int | None] = []
    new_flags: list[bool] = []

    for index, candle in enumerate(base_bars):
        if index == 0 or candle.trade_date != base_bars[index - 1].trade_date:
            new_flags.append(False)
            previous_closed.append(None)
            continue
        current_bucket = floor_timestamp(candle.timestamp, target_tf_minutes)
        prev_bucket = floor_timestamp(base_bars[index - 1].timestamp, target_tf_minutes)
        is_new = current_bucket != prev_bucket
        new_flags.append(is_new)
        previous_closed.append(target_by_start.get(prev_bucket) if is_new else previous_closed[-1])

    return ClosedBarView(target_bars, previous_closed, new_flags)


def previous_closed_index_for_timestamp(view: ClosedBarView, timestamp: datetime) -> int | None:
    for idx, candle in enumerate(view.bars):
        next_time = view.bars[idx + 1].timestamp if idx + 1 < len(view.bars) else None
        if candle.timestamp <= timestamp and (next_time is None or timestamp < next_time):
            return idx
    return None


def compute_atr_series(bars: list[Candle], length: int) -> list[float | None]:
    indicator = AtrIndicator(length)
    return [indicator.update(bar) for bar in bars]


def pivot_high(candles: list[Candle], current_index: int, left_bars: int, right_bars: int) -> float | None:
    pivot_index = current_index - right_bars
    if pivot_index - left_bars < 0:
        return None
    start = pivot_index - left_bars
    end = pivot_index + right_bars
    window = [candles[idx].high for idx in range(start, end + 1)]
    candidate = candles[pivot_index].high
    if candidate != max(window):
        return None
    if sum(1 for value in window if math.isclose(value, candidate, rel_tol=0.0, abs_tol=1e-9)) > 1:
        return None
    return candidate


def pivot_low(candles: list[Candle], current_index: int, left_bars: int, right_bars: int) -> float | None:
    pivot_index = current_index - right_bars
    if pivot_index - left_bars < 0:
        return None
    start = pivot_index - left_bars
    end = pivot_index + right_bars
    window = [candles[idx].low for idx in range(start, end + 1)]
    candidate = candles[pivot_index].low
    if candidate != min(window):
        return None
    if sum(1 for value in window if math.isclose(value, candidate, rel_tol=0.0, abs_tol=1e-9)) > 1:
        return None
    return candidate


def resolve_initial_stop(
    *,
    prefer_highest: bool,
    liquidity_stop: float | None,
    atr_stop: float | None,
    fallback: float | None,
) -> float | None:
    if liquidity_stop is not None and atr_stop is not None:
        return max(liquidity_stop, atr_stop) if prefer_highest else min(liquidity_stop, atr_stop)
    if liquidity_stop is not None:
        return liquidity_stop
    if atr_stop is not None:
        return atr_stop
    return fallback


def intrabar_path(bar: Candle) -> list[float]:
    if abs(bar.open - bar.high) < abs(bar.open - bar.low):
        return [bar.open, bar.high, bar.low, bar.close]
    return [bar.open, bar.low, bar.high, bar.close]


def segment_fill(
    direction: int,
    start: float,
    end: float,
    stop: float | None,
    limit: float | None,
) -> tuple[float, str] | None:
    if start == end:
        return None
    ascending = end > start
    if direction == 1:
        if ascending and limit is not None and start <= limit <= end:
            return limit, "target"
        if not ascending and stop is not None and end <= stop <= start:
            return stop, "stop"
    else:
        if ascending and stop is not None and start <= stop <= end:
            return stop, "stop"
        if not ascending and limit is not None and end <= limit <= start:
            return limit, "target"
    return None


def simulate_exit_fill(position: Position, bar: Candle) -> Trade | None:
    if position.direction == 1:
        if bar.open <= position.active_stop:
            return close_trade(position, bar.timestamp, bar.open, "stop")
        if position.target is not None and bar.open >= position.target:
            return close_trade(position, bar.timestamp, bar.open, "target")
    else:
        if bar.open >= position.active_stop:
            return close_trade(position, bar.timestamp, bar.open, "stop")
        if position.target is not None and bar.open <= position.target:
            return close_trade(position, bar.timestamp, bar.open, "target")

    path = intrabar_path(bar)
    for start, end in zip(path, path[1:]):
        fill = segment_fill(position.direction, start, end, position.active_stop, position.target)
        if fill is not None:
            price, reason = fill
            return close_trade(position, bar.timestamp, price, reason)
    return None


def close_trade(position: Position, exit_time: datetime, exit_price: float, reason: str) -> Trade:
    pnl_points = exit_price - position.entry_price if position.direction == 1 else position.entry_price - exit_price
    return Trade(
        entry_time=position.entry_time,
        exit_time=exit_time,
        direction="LONG" if position.direction == 1 else "SHORT",
        pivot_label=position.pivot_label,
        entry_price=round(position.entry_price, 4),
        exit_price=round(exit_price, 4),
        pnl_points=round(pnl_points, 4),
        reason=reason,
        initial_stop=round(position.initial_stop, 4),
        target=round(position.target, 4) if position.target is not None else None,
        sweep_extreme=round(position.sweep_extreme, 4),
        zone_top=round(position.zone_top, 4),
        zone_bottom=round(position.zone_bottom, 4),
    )


def summarize_points(trades: list[Trade]) -> dict[str, float | int | None]:
    if not trades:
        return {
            "total_trades": 0,
            "net_pnl_points": 0.0,
            "gross_profit_points": 0.0,
            "gross_loss_points": 0.0,
            "profit_factor": None,
            "win_rate_pct": 0.0,
            "avg_trade_points": 0.0,
            "max_drawdown_points": 0.0,
            "long_trades": 0,
            "short_trades": 0,
        }

    pnls = [trade.pnl_points for trade in trades]
    gross_profit = sum(value for value in pnls if value > 0)
    gross_loss = -sum(value for value in pnls if value < 0)
    winners = sum(1 for value in pnls if value > 0)
    cumulative = 0.0
    peak = 0.0
    max_drawdown = 0.0
    for pnl in pnls:
        cumulative += pnl
        peak = max(peak, cumulative)
        max_drawdown = max(max_drawdown, peak - cumulative)

    return {
        "total_trades": len(trades),
        "net_pnl_points": round(sum(pnls), 2),
        "gross_profit_points": round(gross_profit, 2),
        "gross_loss_points": round(gross_loss, 2),
        "profit_factor": None if gross_loss == 0 else round(gross_profit / gross_loss, 3),
        "win_rate_pct": round((winners / len(trades)) * 100.0, 2),
        "avg_trade_points": round(sum(pnls) / len(trades), 2),
        "max_drawdown_points": round(max_drawdown, 2),
        "long_trades": sum(1 for trade in trades if trade.direction == "LONG"),
        "short_trades": sum(1 for trade in trades if trade.direction == "SHORT"),
    }


def build_equity_curve(trades: list[Trade]) -> list[dict[str, str | float]]:
    rows: list[dict[str, str | float]] = []
    cumulative = 0.0
    for trade in trades:
        cumulative += trade.pnl_points
        rows.append(
            {
                "exit_time": trade.exit_time.isoformat(sep=" "),
                "trade_pnl_points": trade.pnl_points,
                "cumulative_pnl_points": round(cumulative, 4),
            }
        )
    return rows


def _safe_mean(values: list[float]) -> float | None:
    return (sum(values) / len(values)) if values else None


def _sample_stddev(values: list[float]) -> float | None:
    if len(values) < 2:
        return None
    avg = sum(values) / len(values)
    variance = sum((value - avg) ** 2 for value in values) / (len(values) - 1)
    return math.sqrt(variance)


def _downside_stddev(values: list[float]) -> float | None:
    downside = [min(value, 0.0) for value in values]
    if len(downside) < 2:
        return None
    avg = sum(downside) / len(downside)
    variance = sum((value - avg) ** 2 for value in downside) / (len(downside) - 1)
    return math.sqrt(variance)


def _max_streak(values: list[float], positive: bool) -> int:
    best = 0
    current = 0
    for value in values:
        matches = value > 0 if positive else value < 0
        if matches:
            current += 1
            best = max(best, current)
        else:
            current = 0
    return best


def compute_advanced_metrics(
    trades: list[Trade],
    capital_rows: list[dict[str, str | float]],
    monthly_rows: list[dict[str, float | int | None | str]],
    yearly_rows: list[dict[str, float | int | None | str]],
    capital_summary: dict[str, float | int | None],
    start: date,
    end: date,
) -> dict[str, object]:
    per_trade_inr = [float(row["trade_pnl_inr"]) for row in capital_rows]
    winners = [value for value in per_trade_inr if value > 0]
    losers = [value for value in per_trade_inr if value < 0]
    holding_minutes = [
        round((trade.exit_time - trade.entry_time).total_seconds() / 60.0, 2)
        for trade in trades
    ]
    monthly_returns = [float(row["return_pct"]) / 100.0 for row in monthly_rows]
    yearly_returns = [float(row["return_pct"]) / 100.0 for row in yearly_rows]

    avg_win = _safe_mean(winners)
    avg_loss_abs = abs(_safe_mean(losers) or 0.0) if losers else None
    payoff_ratio = None
    if avg_win is not None and avg_loss_abs not in {None, 0.0}:
        payoff_ratio = avg_win / avg_loss_abs

    expectancy_inr = _safe_mean(per_trade_inr)
    expectancy_points = _safe_mean([trade.pnl_points for trade in trades])
    recovery_factor = None
    max_drawdown_inr = float(capital_summary["max_drawdown_inr"]) if capital_summary.get("max_drawdown_inr") is not None else 0.0
    net_pnl_inr = float(capital_summary["net_pnl_inr"]) if capital_summary.get("net_pnl_inr") is not None else 0.0
    if max_drawdown_inr:
        recovery_factor = net_pnl_inr / max_drawdown_inr

    span_days = max((end - start).days + 1, 1)
    years = span_days / 365.25
    initial_capital = float(capital_summary["initial_capital_inr"])
    final_capital = float(capital_summary["final_capital_inr"])
    cagr_pct = None
    if initial_capital > 0 and final_capital > 0 and years > 0:
        cagr_pct = ((final_capital / initial_capital) ** (1.0 / years) - 1.0) * 100.0

    monthly_mean = _safe_mean(monthly_returns)
    monthly_std = _sample_stddev(monthly_returns)
    sharpe_ratio = None
    if monthly_mean is not None and monthly_std not in {None, 0.0}:
        sharpe_ratio = (monthly_mean / monthly_std) * math.sqrt(12.0)

    downside_std = _downside_stddev(monthly_returns)
    sortino_ratio = None
    if monthly_mean is not None and downside_std not in {None, 0.0}:
        sortino_ratio = (monthly_mean / downside_std) * math.sqrt(12.0)

    calmar_ratio = None
    max_drawdown_pct = float(capital_summary["max_drawdown_pct"]) / 100.0 if capital_summary.get("max_drawdown_pct") is not None else None
    if cagr_pct is not None and max_drawdown_pct not in {None, 0.0}:
        calmar_ratio = (cagr_pct / 100.0) / max_drawdown_pct

    profitable_months = sum(1 for row in monthly_rows if float(row["net_pnl_inr"]) > 0)
    profitable_years = sum(1 for row in yearly_rows if float(row["net_pnl_inr"]) > 0)
    reasons = Counter(str(row["reason"]) for row in capital_rows)
    directions = Counter(str(row["direction"]) for row in capital_rows)
    direction_pnl: dict[str, float] = defaultdict(float)
    for row in capital_rows:
        direction_pnl[str(row["direction"])] += float(row["trade_pnl_inr"])

    best_trade = max(capital_rows, key=lambda row: float(row["trade_pnl_inr"]), default=None)
    worst_trade = min(capital_rows, key=lambda row: float(row["trade_pnl_inr"]), default=None)

    return {
        "cagr_pct": round(cagr_pct, 2) if cagr_pct is not None else None,
        "sharpe_ratio_monthly": round(sharpe_ratio, 3) if sharpe_ratio is not None else None,
        "sortino_ratio_monthly": round(sortino_ratio, 3) if sortino_ratio is not None else None,
        "calmar_ratio": round(calmar_ratio, 3) if calmar_ratio is not None else None,
        "recovery_factor": round(recovery_factor, 3) if recovery_factor is not None else None,
        "payoff_ratio": round(payoff_ratio, 3) if payoff_ratio is not None else None,
        "expectancy_inr_per_trade": round(expectancy_inr, 2) if expectancy_inr is not None else None,
        "expectancy_points_per_trade": round(expectancy_points, 2) if expectancy_points is not None else None,
        "avg_win_inr": round(avg_win, 2) if avg_win is not None else None,
        "avg_loss_inr_abs": round(avg_loss_abs, 2) if avg_loss_abs is not None else None,
        "best_trade_inr": round(float(best_trade["trade_pnl_inr"]), 2) if best_trade else None,
        "worst_trade_inr": round(float(worst_trade["trade_pnl_inr"]), 2) if worst_trade else None,
        "max_consecutive_wins": _max_streak(per_trade_inr, True),
        "max_consecutive_losses": _max_streak(per_trade_inr, False),
        "avg_holding_minutes": round(_safe_mean(holding_minutes), 2) if holding_minutes else None,
        "median_holding_minutes": round(sorted(holding_minutes)[len(holding_minutes) // 2], 2) if holding_minutes else None,
        "profitable_months": profitable_months,
        "profitable_months_pct": round((profitable_months / len(monthly_rows)) * 100.0, 2) if monthly_rows else None,
        "profitable_years": profitable_years,
        "profitable_years_pct": round((profitable_years / len(yearly_rows)) * 100.0, 2) if yearly_rows else None,
        "exit_reason_counts": dict(reasons),
        "direction_counts": dict(directions),
        "direction_pnl_inr": {key: round(value, 2) for key, value in direction_pnl.items()},
        "recommended_ratios": [
            "CAGR",
            "Sharpe ratio",
            "Sortino ratio",
            "Calmar ratio",
            "Recovery factor",
            "Payoff ratio",
            "Expectancy",
            "Max consecutive wins/losses",
        ],
        "recommended_charts": [
            "Compounded equity curve",
            "Drawdown curve",
            "Monthly PnL bars",
            "Yearly return bars",
            "Expectancy curve",
            "Trade PnL histogram",
            "Rolling win-rate curve",
            "Exit-reason breakdown",
            "Long vs short contribution",
        ],
    }


def _write_rolling_win_rate_chart(capital_rows: list[dict[str, str | float]], output: Path) -> None:
    wins = [1.0 if float(row["trade_pnl_inr"]) > 0 else 0.0 for row in capital_rows]
    cumulative: list[float] = []
    running = 0.0
    for idx, value in enumerate(wins, start=1):
        running += value
        cumulative.append((running / idx) * 100.0)
    rolling = _rolling_mean(wins, 20)
    rolling_values = [((value if value is not None else cumulative[idx] / 100.0) * 100.0) for idx, value in enumerate(rolling)]
    lo = min(min(cumulative), min(rolling_values), 0.0)
    hi = max(max(cumulative), max(rolling_values), 100.0)
    body = [
        _grid_lines(
            _y_ticks(lo, hi, lambda v: f"{v:.0f}%"),
            _x_tick_positions(
                ["Trade 1", f"Trade {len(capital_rows)//4}", f"Trade {len(capital_rows)//2}", f"Trade {(3*len(capital_rows))//4}", f"Trade {len(capital_rows)}"]
            ),
        ),
        _polyline(_scale_points(cumulative, min_value=lo, max_value=hi), SVG_BLUE, 3.4),
        _polyline(_scale_points(rolling_values, min_value=lo, max_value=hi), SVG_GOLD, 2.6, dashed=True),
        _legend([("Cumulative win rate", SVG_BLUE), ("Rolling 20-trade win rate", SVG_GOLD)]),
    ]
    output.write_text(
        _svg_shell("Rolling Win Rate", "Win-rate stability across the trade sequence.", "".join(body)),
        encoding="utf-8",
    )


def _write_exit_reason_chart(capital_rows: list[dict[str, str | float]], output: Path) -> None:
    reasons = Counter(str(row["reason"]) for row in capital_rows)
    labels = list(reasons.keys())
    values = [reasons[label] for label in labels]
    lo = 0.0
    hi = max(values) if values else 1.0
    body = [
        _grid_lines(
            _y_ticks(lo, hi, lambda v: f"{int(round(v))}"),
            _x_tick_positions(labels),
        )
    ]
    zero_y = _scale_points([0.0], min_value=lo, max_value=hi)[0][1]
    slot = SVG_PLOT_W / max(len(values), 1)
    bar_w = max(slot - 40, 20)
    colors = [SVG_RED, SVG_GREEN, SVG_BLUE, SVG_GOLD, SVG_SLATE]
    for idx, value in enumerate(values):
        x = SVG_MARGIN_LEFT + idx * slot + (slot - bar_w) / 2
        y = _scale_points([float(value)], min_value=lo, max_value=hi)[0][1]
        top = min(y, zero_y)
        height = max(abs(zero_y - y), 1)
        color = colors[idx % len(colors)]
        body.append(f'<rect x="{x:.2f}" y="{top:.2f}" width="{bar_w:.2f}" height="{height:.2f}" rx="8" fill="{color}" opacity="0.9" />')
        body.append(f'<text x="{x + bar_w/2:.2f}" y="{top - 8:.2f}" text-anchor="middle" font-size="12" fill="{SVG_TEXT}" font-family="Helvetica, Arial, sans-serif">{value}</text>')
    output.write_text(
        _svg_shell("Exit Reason Breakdown", "How trades are ending: stop, target, EOD, or data-end fallback.", "".join(body)),
        encoding="utf-8",
    )


def _write_direction_pnl_chart(capital_rows: list[dict[str, str | float]], output: Path) -> None:
    grouped: dict[str, float] = defaultdict(float)
    counts: dict[str, int] = defaultdict(int)
    for row in capital_rows:
        direction = str(row["direction"])
        grouped[direction] += float(row["trade_pnl_inr"])
        counts[direction] += 1
    labels = sorted(grouped)
    values = [grouped[label] for label in labels]
    lo = min(0.0, min(values) if values else 0.0)
    hi = max(0.0, max(values) if values else 1.0)
    body = [
        _grid_lines(
            _y_ticks(lo, hi, _currency_text),
            _x_tick_positions(labels),
        )
    ]
    zero_y = _scale_points([0.0], min_value=lo, max_value=hi)[0][1]
    slot = SVG_PLOT_W / max(len(values), 1)
    bar_w = max(slot - 80, 40)
    for idx, value in enumerate(values):
        x = SVG_MARGIN_LEFT + idx * slot + (slot - bar_w) / 2
        y = _scale_points([value], min_value=lo, max_value=hi)[0][1]
        top = min(y, zero_y)
        height = max(abs(zero_y - y), 1)
        color = SVG_GREEN if value >= 0 else SVG_RED
        body.append(f'<rect x="{x:.2f}" y="{top:.2f}" width="{bar_w:.2f}" height="{height:.2f}" rx="10" fill="{color}" opacity="0.9" />')
        body.append(f'<text x="{x + bar_w/2:.2f}" y="{top - 8:.2f}" text-anchor="middle" font-size="12" fill="{SVG_TEXT}" font-family="Helvetica, Arial, sans-serif">{counts[labels[idx]]} trades</text>')
    output.write_text(
        _svg_shell("Long vs Short Contribution", "Net rupee contribution split by trade direction.", "".join(body)),
        encoding="utf-8",
    )


def _write_liquidity_dashboard(
    output_dir: Path,
    capital_rows: list[dict[str, str | float]],
    capital_summary: dict[str, float | int | None],
    yearly_rows: list[dict[str, float | int | None | str]],
    advanced_metrics: dict[str, object],
    data_to: date,
) -> None:
    if not capital_rows:
        return
    _write_compounded_equity_chart(capital_rows, output_dir / "compounded_equity_curve.svg")
    _write_drawdown_chart(capital_rows, output_dir / "drawdown_curve.svg")
    _write_monthly_pnl_chart(capital_rows, output_dir / "monthly_pnl.svg")
    _write_expectancy_chart(capital_rows, output_dir / "expectancy_curve.svg")
    _write_histogram_chart(capital_rows, output_dir / "trade_pnl_distribution.svg")
    _write_yearly_return_chart(yearly_rows, output_dir / "yearly_returns.svg")
    _write_yearly_pnl_chart(yearly_rows, output_dir / "yearly_net_pnl.svg")
    _write_rolling_win_rate_chart(capital_rows, output_dir / "rolling_win_rate.svg")
    _write_exit_reason_chart(capital_rows, output_dir / "exit_reason_breakdown.svg")
    _write_direction_pnl_chart(capital_rows, output_dir / "direction_contribution.svg")

    cards = [
        ("Net Profit", _currency_text(float(capital_summary["net_pnl_inr"]))),
        ("Return", _pct_text(float(capital_summary["return_pct"]))),
        ("Max Drawdown", _currency_text(float(capital_summary["max_drawdown_inr"]))),
        ("Profit Factor", _number_text(float(capital_summary["profit_factor"])) if capital_summary["profit_factor"] is not None else "NA"),
        ("Sharpe", _number_text(float(advanced_metrics["sharpe_ratio_monthly"])) if advanced_metrics["sharpe_ratio_monthly"] is not None else "NA"),
        ("Sortino", _number_text(float(advanced_metrics["sortino_ratio_monthly"])) if advanced_metrics["sortino_ratio_monthly"] is not None else "NA"),
        ("Calmar", _number_text(float(advanced_metrics["calmar_ratio"])) if advanced_metrics["calmar_ratio"] is not None else "NA"),
        ("Recovery", _number_text(float(advanced_metrics["recovery_factor"])) if advanced_metrics["recovery_factor"] is not None else "NA"),
        ("Payoff", _number_text(float(advanced_metrics["payoff_ratio"])) if advanced_metrics["payoff_ratio"] is not None else "NA"),
        ("Expectancy", _currency_text(float(advanced_metrics["expectancy_inr_per_trade"])) if advanced_metrics["expectancy_inr_per_trade"] is not None else "NA"),
        ("Avg Hold", f"{float(advanced_metrics['avg_holding_minutes']):.1f} min" if advanced_metrics["avg_holding_minutes"] is not None else "NA"),
        ("Profitable Months", _pct_text(float(advanced_metrics["profitable_months_pct"])) if advanced_metrics["profitable_months_pct"] is not None else "NA"),
    ]
    card_html = "".join(
        f'<div class="card"><div class="label">{escape(label)}</div><div class="value">{escape(value)}</div></div>'
        for label, value in cards
    )
    chart_files = [
        "compounded_equity_curve.svg",
        "drawdown_curve.svg",
        "monthly_pnl.svg",
        "yearly_returns.svg",
        "yearly_net_pnl.svg",
        "expectancy_curve.svg",
        "trade_pnl_distribution.svg",
        "rolling_win_rate.svg",
        "exit_reason_breakdown.svg",
        "direction_contribution.svg",
    ]
    charts_html = "".join(
        f'<section class="chart"><h2>{escape(path.replace("_", " ").replace(".svg", "").title())}</h2><img src="{escape(path)}" alt="{escape(path)}" /></section>'
        for path in chart_files
    )
    metric_rows = [
        ("CAGR", _pct_text(float(advanced_metrics["cagr_pct"])) if advanced_metrics["cagr_pct"] is not None else "NA"),
        ("Best Trade", _currency_text(float(advanced_metrics["best_trade_inr"])) if advanced_metrics["best_trade_inr"] is not None else "NA"),
        ("Worst Trade", _currency_text(float(advanced_metrics["worst_trade_inr"])) if advanced_metrics["worst_trade_inr"] is not None else "NA"),
        ("Max Consecutive Wins", str(advanced_metrics["max_consecutive_wins"])),
        ("Max Consecutive Losses", str(advanced_metrics["max_consecutive_losses"])),
        ("Profitable Years", _pct_text(float(advanced_metrics["profitable_years_pct"])) if advanced_metrics["profitable_years_pct"] is not None else "NA"),
    ]
    metric_table = "".join(
        f"<tr><td>{escape(label)}</td><td>{escape(value)}</td></tr>"
        for label, value in metric_rows
    )
    html = f"""<!doctype html>
<html>
<head>
  <meta charset="utf-8" />
  <title>Liquidity Sweep Reversal Dashboard</title>
  <style>
    body {{ font-family: Helvetica, Arial, sans-serif; margin: 0; background: {SVG_BG}; color: {SVG_TEXT}; }}
    .wrap {{ max-width: 1380px; margin: 0 auto; padding: 28px; }}
    h1 {{ margin: 0 0 10px; }}
    .sub {{ color: {SVG_MUTED}; margin-bottom: 18px; }}
    .grid {{ display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 14px; margin-bottom: 22px; }}
    .card {{ background: {SVG_PANEL}; border: 1px solid {SVG_GRID}; border-radius: 16px; padding: 16px 18px; }}
    .label {{ color: {SVG_MUTED}; font-size: 13px; margin-bottom: 6px; }}
    .value {{ font-size: 28px; font-weight: 700; }}
    .chart {{ background: {SVG_PANEL}; border: 1px solid {SVG_GRID}; border-radius: 18px; padding: 16px; margin-bottom: 20px; }}
    .chart img {{ width: 100%; height: auto; display: block; border-radius: 12px; }}
    h2 {{ margin: 0 0 12px; font-size: 18px; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 14px; }}
    th, td {{ padding: 10px 12px; border-bottom: 1px solid {SVG_GRID}; text-align: left; }}
    th {{ color: {SVG_MUTED}; font-weight: 600; }}
  </style>
</head>
<body>
  <div class="wrap">
    <h1>Liquidity Sweep Reversal Dashboard</h1>
    <div class="sub">NIFTY backtest on Dhan spot data through {escape(data_to.isoformat())}. Base equity Rs 10,00,000, 100% equity deployed per trade.</div>
    <div class="grid">{card_html}</div>
    <section class="chart">
      <h2>Additional Ratios</h2>
      <table>
        <thead><tr><th>Metric</th><th>Value</th></tr></thead>
        <tbody>{metric_table}</tbody>
      </table>
    </section>
    {charts_html}
  </div>
</body>
</html>"""
    (output_dir / "chart_pack.html").write_text(html, encoding="utf-8")


def load_cached_spot_data(root: Path, symbol: str, start: date, end: date) -> list[Candle]:
    paths = cached_paths_for_range(root, symbol, start, end)
    candles = load_candles_from_parquet(paths, "spot_1m")
    return [candle for candle in candles if start <= candle.trade_date <= end]


def available_data_range(root: Path, symbol: str) -> tuple[date | None, date | None]:
    paths = cached_paths_for_range(root, symbol, date(2000, 1, 1), date(2100, 1, 1))
    if not paths:
        return None, None
    candles = load_candles_from_parquet(paths, "spot_1m")
    if not candles:
        return None, None
    return candles[0].trade_date, candles[-1].trade_date


def build_historical_client(config_path: Path) -> tuple[object, DhanHistoricalClient]:
    config = load_config(config_path)
    auth = DhanAuthenticator(config.dhan)
    access_token = auth.get_access_token().token
    return config, DhanHistoricalClient(config, access_token)


def refresh_spot_data(config_path: Path, start: date, end: date) -> list[str]:
    config, client = build_historical_client(config_path)
    paths = backfill_spot_1m(config, client, start, end)
    return [str(path) for path in paths]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Backtest the Liquidity Sweep Reversal NIFTY strategy on Dhan spot data.")
    parser.add_argument("--from", dest="from_date")
    parser.add_argument("--to", dest="to_date")
    parser.add_argument(
        "--parquet-root",
        type=Path,
        default=Path("/Users/sajal/Documents/AlgoPine/data/parquet_fresh_nifty_2026-04-01/spot_1m"),
    )
    parser.add_argument(
        "--output-root",
        type=Path,
        default=Path("/Users/sajal/Documents/AlgoPine/output/analysis"),
    )
    parser.add_argument("--symbol", default="NIFTY")
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("/Users/sajal/Documents/AlgoPine/alp/local.nifty.fresh.toml"),
    )
    parser.add_argument("--refresh-latest", action="store_true", help="Refresh the latest 90 days from Dhan before running.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    available_start, available_end = available_data_range(args.parquet_root, args.symbol)
    if available_start is None or available_end is None:
        raise SystemExit(f"No cached {args.symbol} spot data found under {args.parquet_root}.")

    start = date.fromisoformat(args.from_date) if args.from_date else available_start
    end = date.fromisoformat(args.to_date) if args.to_date else available_end
    refresh_paths: list[str] = []

    if args.refresh_latest:
        refresh_from = max(start - timedelta(days=WARMUP_CALENDAR_DAYS), end - timedelta(days=90))
        refresh_paths = refresh_spot_data(args.config, refresh_from, end)
        refreshed_start, refreshed_end = available_data_range(args.parquet_root, args.symbol)
        if refreshed_start is not None and refreshed_end is not None:
            available_start, available_end = refreshed_start, refreshed_end

    warmup_start = max(available_start, start - timedelta(days=WARMUP_CALENDAR_DAYS))
    candles_1m = load_cached_spot_data(args.parquet_root, args.symbol, warmup_start, end)
    if not candles_1m:
        raise SystemExit(f"No cached {args.symbol} spot data found for {warmup_start} to {end}.")

    backtester = LiquiditySweepReversalBacktester(StrategySettings(), candles_1m)
    trades = backtester.run(start, end)
    points_summary = summarize_points(trades)
    capital_rows, capital_summary = build_capital_curve_10l(trades, initial_capital_inr=INITIAL_CAPITAL_10L)
    monthly_rows = build_period_summary_10l(capital_rows, "month")
    yearly_rows = build_period_summary_10l(capital_rows, "year")
    advanced_metrics = compute_advanced_metrics(
        trades,
        capital_rows,
        monthly_rows,
        yearly_rows,
        capital_summary,
        start,
        end,
    )

    output_dir = args.output_root / f"liquidity_sweep_reversal_dhan_{start}_{end}"
    output_dir.mkdir(parents=True, exist_ok=True)

    write_rows(output_dir / "trades.csv", [asdict(trade) for trade in trades])
    write_rows(output_dir / "equity_curve.csv", build_equity_curve(trades))
    write_rows(output_dir / "capital_10L_compounded_equity_curve.csv", capital_rows)
    write_rows(output_dir / "monthly_summary_10L_compounded.csv", monthly_rows)
    write_rows(output_dir / "yearly_summary_10L_compounded.csv", yearly_rows)

    payload = {
        "strategy": "Liquidity Sweep Reversal Strategy v6 - Nifty Dhan",
        "underlying": args.symbol,
        "data_source": "Dhan spot 1m",
        "data_range": {
            "from": start.isoformat(),
            "to": end.isoformat(),
            "available_cached_from": available_start.isoformat(),
            "available_cached_to": available_end.isoformat(),
        },
        "settings": asdict(StrategySettings()),
        "refresh_paths": refresh_paths,
        "points_summary": points_summary,
        "capital_10L_compounded_summary": capital_summary,
        "advanced_metrics": advanced_metrics,
        "output_dir": str(output_dir),
    }
    (output_dir / "summary.json").write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    (output_dir / "advanced_metrics.json").write_text(json.dumps(advanced_metrics, indent=2, default=str), encoding="utf-8")
    _write_liquidity_dashboard(output_dir, capital_rows, capital_summary, yearly_rows, advanced_metrics, end)
    print(json.dumps(payload, indent=2, default=str))


if __name__ == "__main__":
    main()
