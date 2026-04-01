#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import date, datetime, time, timedelta
from html import escape
from pathlib import Path
from typing import Iterable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from alp.backfill import cached_paths_for_range, load_candles_from_parquet
from alp.backtest import aggregate_candles, build_daily_lookup, parse_tradingview_export_csv, parse_tradingview_pivot_lookup
from alp.bar_builder import fill_missing_minute_bars, floor_timestamp
from alp.indicators import AtrIndicator, build_fib_pivots
from alp.models import Candle, DailyOHLC, PivotLevels
from alp.security_mapper import closes_interval_bucket


INITIAL_CAPITAL = 100_000.0
INITIAL_CAPITAL_10L = 1_000_000.0
WARMUP_CALENDAR_DAYS = 90
SVG_WIDTH = 1200
SVG_HEIGHT = 720
SVG_MARGIN_LEFT = 90
SVG_MARGIN_RIGHT = 40
SVG_MARGIN_TOP = 70
SVG_MARGIN_BOTTOM = 70
SVG_PLOT_W = SVG_WIDTH - SVG_MARGIN_LEFT - SVG_MARGIN_RIGHT
SVG_PLOT_H = SVG_HEIGHT - SVG_MARGIN_TOP - SVG_MARGIN_BOTTOM
SVG_BG = "#f6f4ee"
SVG_PANEL = "#fffdf8"
SVG_GRID = "#d9d2c3"
SVG_TEXT = "#1f1a14"
SVG_MUTED = "#6b6257"
SVG_GREEN = "#0f8b6d"
SVG_RED = "#d1495b"
SVG_GOLD = "#d4a017"
SVG_BLUE = "#2e6f95"
SVG_SLATE = "#3d405b"


@dataclass(frozen=True)
class StrategySettings:
    enable_long: bool = True
    enable_short: bool = True
    enable_morning_session: bool = True
    morning_start: time = time(9, 15)
    morning_end: time = time(12, 0)
    enable_afternoon_session: bool = True
    afternoon_start: time = time(13, 0)
    afternoon_end: time = time(15, 15)

    enable_fib_s1: bool = True
    enable_fib_s2: bool = True
    enable_fib_s3: bool = True
    enable_fib_center: bool = True
    enable_fib_r1: bool = True
    enable_fib_r2: bool = True
    enable_fib_r3: bool = True

    entry_tf_minutes: int = 5
    confirmation_tf_minutes: int = 15
    enable_ema_filter: bool = True
    ema_tf_minutes: int = 15
    ema_length: int = 29

    atr_length: int = 14
    initial_atr_mult: float = 0.0
    trail_atr_mult: float = 1.0
    enable_atr_trailing: bool = True
    enable_pivot_target: bool = True

    enable_fib_gap_filter: bool = False
    min_pivot_gap_pct: float = 0.20
    max_trades_per_session: int = 0

    enable_eod_exit: bool = False
    eod_hour: int = 15
    eod_minute: int = 20

    enable_rsi_div_filter: bool = False
    rsi_div_tf_minutes: int = 5
    rsi_length: int = 14
    rsi_pivot_left: int = 5
    rsi_pivot_right: int = 5
    rsi_div_max_age_bars: int = 12
    backtest_length_days: int = 0
    entry_expiry_bars: int = 1

    underlying_symbol: str = "NIFTY"

    @classmethod
    def tradingview_exact(cls) -> "StrategySettings":
        return cls(
            enable_long=True,
            enable_short=True,
            enable_morning_session=True,
            morning_start=time(9, 30),
            morning_end=time(12, 15),
            enable_afternoon_session=True,
            afternoon_start=time(14, 30),
            afternoon_end=time(15, 15),
            enable_fib_s1=False,
            enable_fib_s2=False,
            enable_fib_s3=False,
            enable_fib_center=True,
            enable_fib_r1=True,
            enable_fib_r2=False,
            enable_fib_r3=True,
            entry_tf_minutes=5,
            confirmation_tf_minutes=15,
            enable_ema_filter=True,
            ema_tf_minutes=15,
            ema_length=19,
            atr_length=10,
            initial_atr_mult=0.0,
            trail_atr_mult=1.5,
            enable_atr_trailing=True,
            enable_pivot_target=True,
            enable_fib_gap_filter=False,
            min_pivot_gap_pct=0.40,
            max_trades_per_session=0,
            enable_eod_exit=True,
            eod_hour=15,
            eod_minute=15,
            enable_rsi_div_filter=False,
            rsi_div_tf_minutes=5,
            rsi_length=14,
            rsi_pivot_left=5,
            rsi_pivot_right=5,
            rsi_div_max_age_bars=12,
            backtest_length_days=0,
            entry_expiry_bars=1,
            underlying_symbol="NIFTY",
        )

    def in_entry_session(self, timestamp: datetime) -> bool:
        current = timestamp.time()
        in_morning = self.enable_morning_session and self.morning_start <= current <= self.morning_end
        in_afternoon = self.enable_afternoon_session and self.afternoon_start <= current <= self.afternoon_end
        return in_morning or in_afternoon

    def session_id(self, timestamp: datetime) -> int:
        current = timestamp.time()
        if self.enable_morning_session and self.morning_start <= current <= self.morning_end:
            return 1
        if self.enable_afternoon_session and self.afternoon_start <= current <= self.afternoon_end:
            return 2
        return 0

    def eod_exit_now(self, bar: Candle) -> bool:
        if not self.enable_eod_exit:
            return False
        close_time = bar.timestamp + timedelta(minutes=self.entry_tf_minutes)
        return close_time.time() >= time(self.eod_hour, self.eod_minute)


@dataclass(frozen=True)
class ExitOrder:
    stop: float | None
    limit: float | None


@dataclass
class Position:
    direction: int
    entry_time: datetime
    entry_price: float
    confirm_time: datetime
    pivot_label: str
    initial_stop: float | None
    target: float | None
    extreme_since_entry: float


@dataclass(frozen=True)
class Trade:
    entry_time: datetime
    exit_time: datetime
    direction: str
    entry_price: float
    exit_price: float
    pnl_points: float
    reason: str
    pivot_label: str
    confirm_time: datetime
    initial_stop: float | None
    target: float | None


@dataclass(frozen=True)
class SegmentResult:
    start: date
    end: date
    trades: list[Trade]
    skipped_first_day: bool


@dataclass(frozen=True)
class TimeframeView:
    bars: list[Candle]
    visible_indices: list[int | None]
    new_visible_bar: list[bool]


@dataclass(frozen=True)
class MappedDivergence:
    rsi_value: list[float | None]
    bullish: list[bool]
    bearish: list[bool]


@dataclass(frozen=True)
class TvTrade:
    trade_id: int
    direction: str
    entry_time: datetime
    exit_time: datetime
    entry_price: float
    exit_price: float
    signal: str
    pnl_inr: float


class EmaIndicator:
    def __init__(self, length: int) -> None:
        self.length = length
        self.multiplier = 2.0 / (length + 1)
        self.value: float | None = None
        self._count = 0
        self._sum = 0.0

    def update(self, value: float) -> float | None:
        self._count += 1
        if self.value is None:
            self._sum += value
            if self._count < self.length:
                return None
            self.value = self._sum / self.length
            return self.value
        self.value = ((value - self.value) * self.multiplier) + self.value
        return self.value


class RsiIndicator:
    def __init__(self, length: int) -> None:
        self.length = length
        self._previous_close: float | None = None
        self._gain_sum = 0.0
        self._loss_sum = 0.0
        self._count = 0
        self._avg_gain: float | None = None
        self._avg_loss: float | None = None

    def update(self, close: float) -> float | None:
        if self._previous_close is None:
            self._previous_close = close
            return None
        change = close - self._previous_close
        gain = max(change, 0.0)
        loss = max(-change, 0.0)
        self._previous_close = close

        if self._avg_gain is None or self._avg_loss is None:
            self._count += 1
            self._gain_sum += gain
            self._loss_sum += loss
            if self._count < self.length:
                return None
            self._avg_gain = self._gain_sum / self.length
            self._avg_loss = self._loss_sum / self.length
            return self._to_rsi(self._avg_gain, self._avg_loss)

        self._avg_gain = ((self._avg_gain * (self.length - 1)) + gain) / self.length
        self._avg_loss = ((self._avg_loss * (self.length - 1)) + loss) / self.length
        return self._to_rsi(self._avg_gain, self._avg_loss)

    @staticmethod
    def _to_rsi(avg_gain: float, avg_loss: float) -> float:
        if avg_loss == 0:
            return 100.0
        rs = avg_gain / avg_loss
        return 100.0 - (100.0 / (1.0 + rs))


class ExactRejectionStrategyBacktester:
    def __init__(
        self,
        settings: StrategySettings,
        candles_1m: list[Candle],
        source_interval_minutes: int = 1,
        pivot_lookup: dict[date, PivotLevels] | None = None,
    ) -> None:
        self.settings = settings
        self.pivot_lookup = pivot_lookup or {}
        if source_interval_minutes == settings.entry_tf_minutes:
            self.entry_bars = list(candles_1m)
            candle_source = self.entry_bars
        else:
            filled_1m = fill_missing_minute_bars(candles_1m)
            self.entry_bars = aggregate_candles(
                filled_1m,
                settings.entry_tf_minutes,
                f"spot_{settings.entry_tf_minutes}m",
                source_interval_minutes,
            )
            candle_source = filled_1m
        self.previous_daily_by_date = build_previous_daily_by_date(candle_source)
        self.last_bar_time = self.entry_bars[-1].timestamp if self.entry_bars else None
        self.confirm_view = build_timeframe_view(
            self.entry_bars,
            settings.entry_tf_minutes,
            settings.confirmation_tf_minutes,
            f"confirm_{settings.confirmation_tf_minutes}m",
        )
        self.ema_view = build_timeframe_view(
            self.entry_bars,
            settings.entry_tf_minutes,
            settings.ema_tf_minutes,
            f"ema_{settings.ema_tf_minutes}m",
        )
        self.confirm_atr = compute_atr_series(self.confirm_view.bars, settings.atr_length)
        self.confirm_ema = compute_ema_series(self.ema_view.bars, settings.ema_length)
        self.entry_atr = compute_atr_series(self.entry_bars, settings.atr_length)
        self.rsi_divergence = build_mapped_rsi_divergence(self.entry_bars, settings)

    def run(self) -> list[Trade]:
        if not self.entry_bars:
            return []

        trades: list[Trade] = []
        pending_direction = 0
        pending_pivot: float | None = None
        pending_stop: float | None = None
        pending_target: float | None = None
        pending_pivot_label = ""
        pending_confirm_time: datetime | None = None
        pending_confirm_bar_index: int | None = None

        last_rsi_div_direction = 0
        last_rsi_div_bar: int | None = None
        trades_this_session = 0
        previous_session_id = 0

        position: Position | None = None
        active_exit_order: ExitOrder | None = None
        backtest_start_time = None
        if self.settings.backtest_length_days > 0 and self.last_bar_time is not None:
            backtest_start_time = self.last_bar_time - timedelta(days=self.settings.backtest_length_days)

        for bar_index, bar in enumerate(self.entry_bars):
            new_day = bar_index > 0 and self.entry_bars[bar_index - 1].trade_date != bar.trade_date
            session_id = self.settings.session_id(bar.timestamp)
            new_session = session_id != 0 and session_id != previous_session_id
            in_entry_session = self.settings.in_entry_session(bar.timestamp)
            in_backtest_window = backtest_start_time is None or bar.timestamp >= backtest_start_time
            eod_exit_now = self.settings.eod_exit_now(bar)
            atr_value = self.entry_atr[bar_index]

            pivots = self.pivot_lookup.get(bar.trade_date)
            if pivots is None:
                previous_daily = self.previous_daily_by_date.get(bar.trade_date)
                pivots = build_previous_day_pivots(previous_daily)

            confirm_idx = self.confirm_view.visible_indices[bar_index]
            confirm_bar = self.confirm_view.bars[confirm_idx] if confirm_idx is not None else None
            confirm_ema_idx = self.ema_view.visible_indices[bar_index]
            confirm_ema = self.confirm_ema[confirm_ema_idx] if confirm_ema_idx is not None else None
            confirm_atr = self.confirm_atr[confirm_idx] if confirm_idx is not None else None
            new_confirmed_bar = self.confirm_view.new_visible_bar[bar_index]

            bullish_rsi_div = self.rsi_divergence.bullish[bar_index]
            bearish_rsi_div = self.rsi_divergence.bearish[bar_index]
            if bullish_rsi_div:
                last_rsi_div_direction = 1
                last_rsi_div_bar = bar_index - self.settings.rsi_pivot_right
            elif bearish_rsi_div:
                last_rsi_div_direction = -1
                last_rsi_div_bar = bar_index - self.settings.rsi_pivot_right

            if new_day:
                pending_direction = 0
                pending_pivot = None
                pending_stop = None
                pending_target = None
                pending_pivot_label = ""
                pending_confirm_time = None
                pending_confirm_bar_index = None
                last_rsi_div_direction = 0
                last_rsi_div_bar = None
                trades_this_session = 0

            if new_session:
                trades_this_session = 0

            session_trade_limit_reached = (
                self.settings.max_trades_per_session > 0
                and trades_this_session >= self.settings.max_trades_per_session
            )
            position_open = position is not None

            if not position_open and not in_entry_session:
                pending_direction = 0
                pending_pivot = None
                pending_stop = None
                pending_target = None
                pending_pivot_label = ""
                pending_confirm_time = None
                pending_confirm_bar_index = None

            if not position_open and eod_exit_now:
                pending_direction = 0
                pending_pivot = None
                pending_stop = None
                pending_target = None
                pending_pivot_label = ""
                pending_confirm_time = None
                pending_confirm_bar_index = None

            if not position_open and session_trade_limit_reached:
                pending_direction = 0
                pending_pivot = None
                pending_stop = None
                pending_target = None
                pending_pivot_label = ""
                pending_confirm_time = None
                pending_confirm_bar_index = None

            if not position_open and not in_backtest_window:
                pending_direction = 0
                pending_pivot = None
                pending_stop = None
                pending_target = None
                pending_pivot_label = ""
                pending_confirm_time = None
                pending_confirm_bar_index = None

            setup_expired = (
                not position_open
                and pending_direction != 0
                and pending_confirm_bar_index is not None
                and (bar_index - pending_confirm_bar_index >= self.settings.entry_expiry_bars)
            )
            if setup_expired:
                pending_direction = 0
                pending_pivot = None
                pending_stop = None
                pending_target = None
                pending_pivot_label = ""
                pending_confirm_time = None
                pending_confirm_bar_index = None

            long_candidate_idx = None
            short_candidate_idx = None
            if pivots is not None and confirm_bar is not None:
                long_candidate_idx = self._long_candidate_idx(pivots, confirm_bar, confirm_ema)
                short_candidate_idx = self._short_candidate_idx(pivots, confirm_bar, confirm_ema)

            rsi_bull_allowed = (
                not self.settings.enable_rsi_div_filter
                or (
                    last_rsi_div_direction == 1
                    and last_rsi_div_bar is not None
                    and bar_index - last_rsi_div_bar <= self.settings.rsi_div_max_age_bars
                )
            )
            rsi_bear_allowed = (
                not self.settings.enable_rsi_div_filter
                or (
                    last_rsi_div_direction == -1
                    and last_rsi_div_bar is not None
                    and bar_index - last_rsi_div_bar <= self.settings.rsi_div_max_age_bars
                )
            )

            if (
                not position_open
                and in_backtest_window
                and in_entry_session
                and not eod_exit_now
                and not session_trade_limit_reached
                and new_confirmed_bar
                and pivots is not None
                and confirm_bar is not None
            ):
                if long_candidate_idx is not None and short_candidate_idx is not None:
                    pending_direction = 0
                    pending_pivot = None
                    pending_stop = None
                    pending_target = None
                    pending_pivot_label = ""
                    pending_confirm_time = None
                    pending_confirm_bar_index = None
                elif self.settings.enable_long and long_candidate_idx is not None and rsi_bull_allowed:
                    next_idx = next_enabled_above_index(self.settings, long_candidate_idx)
                    pending_direction = 1
                    pending_pivot = pivot_value(pivots, long_candidate_idx)
                    pending_stop = confirm_bar.low - (nz(confirm_atr) * self.settings.initial_atr_mult)
                    pending_target = None if next_idx is None else pivot_value(pivots, next_idx)
                    pending_pivot_label = pivot_name(long_candidate_idx)
                    pending_confirm_time = confirm_bar.timestamp
                    pending_confirm_bar_index = bar_index
                elif self.settings.enable_short and short_candidate_idx is not None and rsi_bear_allowed:
                    next_idx = next_enabled_below_index(self.settings, short_candidate_idx)
                    pending_direction = -1
                    pending_pivot = pivot_value(pivots, short_candidate_idx)
                    pending_stop = confirm_bar.high + (nz(confirm_atr) * self.settings.initial_atr_mult)
                    pending_target = None if next_idx is None else pivot_value(pivots, next_idx)
                    pending_pivot_label = pivot_name(short_candidate_idx)
                    pending_confirm_time = confirm_bar.timestamp
                    pending_confirm_bar_index = bar_index
                else:
                    pending_direction = 0
                    pending_pivot = None
                    pending_stop = None
                    pending_target = None
                    pending_pivot_label = ""
                    pending_confirm_time = None
                    pending_confirm_bar_index = None

            setup_active = (
                pending_direction != 0
                and pending_confirm_bar_index is not None
                and (bar_index - pending_confirm_bar_index < self.settings.entry_expiry_bars)
            )
            long_retest_touch = setup_active and pending_direction == 1 and pending_pivot is not None and bar.low <= pending_pivot
            short_retest_touch = setup_active and pending_direction == -1 and pending_pivot is not None and bar.high >= pending_pivot

            allow_long_entry = (
                not position_open
                and in_backtest_window
                and in_entry_session
                and not eod_exit_now
                and not session_trade_limit_reached
                and setup_active
                and pending_direction == 1
                and long_retest_touch
                and rsi_bull_allowed
            )
            allow_short_entry = (
                not position_open
                and in_backtest_window
                and in_entry_session
                and not eod_exit_now
                and not session_trade_limit_reached
                and setup_active
                and pending_direction == -1
                and short_retest_touch
                and rsi_bear_allowed
            )

            next_exit_order: ExitOrder | None = None
            next_extreme = None
            if position_open and position is not None:
                if position.direction == 1:
                    next_extreme = max(position.extreme_since_entry, bar.high)
                    fallback_stop = position.entry_price - nz(atr_value) * self.settings.initial_atr_mult
                    base_stop = position.initial_stop if position.initial_stop is not None else fallback_stop
                    atr_trail_long = next_extreme - nz(atr_value) * self.settings.trail_atr_mult
                    active_stop_long = (
                        max(base_stop, atr_trail_long)
                        if self.settings.enable_atr_trailing
                        else base_stop
                    )
                    active_target_long = position.target if self.settings.enable_pivot_target else None
                    next_exit_order = ExitOrder(stop=active_stop_long, limit=active_target_long)
                else:
                    next_extreme = min(position.extreme_since_entry, bar.low)
                    fallback_stop = position.entry_price + nz(atr_value) * self.settings.initial_atr_mult
                    base_stop = position.initial_stop if position.initial_stop is not None else fallback_stop
                    atr_trail_short = next_extreme + nz(atr_value) * self.settings.trail_atr_mult
                    active_stop_short = (
                        min(base_stop, atr_trail_short)
                        if self.settings.enable_atr_trailing
                        else base_stop
                    )
                    active_target_short = position.target if self.settings.enable_pivot_target else None
                    next_exit_order = ExitOrder(stop=active_stop_short, limit=active_target_short)

            fill_trade: Trade | None = None
            if position_open and position is not None:
                if active_exit_order is not None:
                    fill_trade = simulate_exit_fill(position, active_exit_order, bar)
                if fill_trade is None and eod_exit_now:
                    fill_trade = close_trade(position, bar.timestamp, bar.close, "eod")

            if fill_trade is not None:
                trades.append(fill_trade)
                position = None
                active_exit_order = None
            elif position_open and position is not None:
                position.extreme_since_entry = next_extreme if next_extreme is not None else position.extreme_since_entry
                active_exit_order = next_exit_order

            if allow_long_entry:
                position = Position(
                    direction=1,
                    entry_time=bar.timestamp,
                    entry_price=bar.close,
                    confirm_time=pending_confirm_time or bar.timestamp,
                    pivot_label=pending_pivot_label,
                    initial_stop=pending_stop,
                    target=pending_target,
                    extreme_since_entry=bar.high,
                )
                active_exit_order = None
                trades_this_session += 1
                pending_direction = 0
                pending_pivot = None
                pending_stop = None
                pending_target = None
                pending_pivot_label = ""
                pending_confirm_time = None
                pending_confirm_bar_index = None

            if allow_short_entry:
                position = Position(
                    direction=-1,
                    entry_time=bar.timestamp,
                    entry_price=bar.close,
                    confirm_time=pending_confirm_time or bar.timestamp,
                    pivot_label=pending_pivot_label,
                    initial_stop=pending_stop,
                    target=pending_target,
                    extreme_since_entry=bar.low,
                )
                active_exit_order = None
                trades_this_session += 1
                pending_direction = 0
                pending_pivot = None
                pending_stop = None
                pending_target = None
                pending_pivot_label = ""
                pending_confirm_time = None
                pending_confirm_bar_index = None

            previous_session_id = session_id

        return trades

    def _long_candidate_idx(
        self,
        pivots: PivotLevels,
        confirm_bar: Candle,
        confirm_ema: float | None,
    ) -> int | None:
        long_ema_ok = not self.settings.enable_ema_filter or (
            confirm_ema is not None and confirm_bar.close > confirm_ema
        )
        if not long_ema_ok:
            return None
        for idx in range(6, -1, -1):
            level = pivot_value(pivots, idx)
            valid = (
                pivot_enabled(self.settings, idx)
                and level is not None
                and confirm_bar.open > level
                and confirm_bar.low <= level
                and confirm_bar.close > level
                and long_gap_okay(self.settings, pivots, idx)
            )
            if valid:
                return idx
        return None

    def _short_candidate_idx(
        self,
        pivots: PivotLevels,
        confirm_bar: Candle,
        confirm_ema: float | None,
    ) -> int | None:
        short_ema_ok = not self.settings.enable_ema_filter or (
            confirm_ema is not None and confirm_bar.close < confirm_ema
        )
        if not short_ema_ok:
            return None
        for idx in range(7):
            level = pivot_value(pivots, idx)
            valid = (
                pivot_enabled(self.settings, idx)
                and level is not None
                and confirm_bar.open < level
                and confirm_bar.high >= level
                and confirm_bar.close < level
                and short_gap_okay(self.settings, pivots, idx)
            )
            if valid:
                return idx
        return None


def nz(value: float | None, default: float = 0.0) -> float:
    return default if value is None else value


def build_previous_day_pivots(previous_daily: DailyOHLC | None) -> PivotLevels | None:
    if previous_daily is None:
        return None
    pivot, r1, r2, r3, s1, s2, s3, day_range = build_fib_pivots(
        previous_daily.high,
        previous_daily.low,
        previous_daily.close,
    )
    return PivotLevels(
        pivot=pivot,
        r1=r1,
        r2=r2,
        r3=r3,
        s1=s1,
        s2=s2,
        s3=s3,
        day_range=day_range,
    )


def build_timeframe_view(
    entry_bars: list[Candle],
    entry_tf_minutes: int,
    target_tf_minutes: int,
    source: str,
) -> TimeframeView:
    if target_tf_minutes == entry_tf_minutes:
        return TimeframeView(
            bars=entry_bars,
            visible_indices=list(range(len(entry_bars))),
            new_visible_bar=[index > 0 for index in range(len(entry_bars))],
        )

    target_bars = aggregate_candles(entry_bars, target_tf_minutes, source, entry_tf_minutes)
    by_start = {bar.timestamp: index for index, bar in enumerate(target_bars)}
    visible_indices: list[int | None] = []
    new_visible_bar: list[bool] = []
    previous_visible: int | None = None

    for bar in entry_bars:
        bucket_start = floor_timestamp(bar.timestamp, target_tf_minutes)
        current_index = by_start.get(bucket_start)
        closes_bucket = closes_interval_bucket(bar.timestamp, target_tf_minutes, entry_tf_minutes)
        if closes_bucket and current_index is not None:
            visible = current_index
        elif current_index is not None and current_index > 0:
            visible = current_index - 1
        else:
            visible = None
        visible_indices.append(visible)
        new_visible_bar.append(visible is not None and previous_visible is not None and visible != previous_visible)
        previous_visible = visible

    return TimeframeView(
        bars=target_bars,
        visible_indices=visible_indices,
        new_visible_bar=new_visible_bar,
    )


def compute_ema_series(bars: list[Candle], length: int) -> list[float | None]:
    indicator = EmaIndicator(length)
    return [indicator.update(bar.close) for bar in bars]


def compute_atr_series(bars: list[Candle], length: int) -> list[float | None]:
    indicator = AtrIndicator(length)
    return [indicator.update(bar) for bar in bars]


def compute_rsi_series(bars: list[Candle], length: int) -> list[float | None]:
    indicator = RsiIndicator(length)
    return [indicator.update(bar.close) for bar in bars]


def pivot_low_series(values: list[float], left: int, right: int) -> list[float | None]:
    output: list[float | None] = [None] * len(values)
    for index in range(left + right, len(values)):
        pivot_index = index - right
        pivot = values[pivot_index]
        left_slice = values[pivot_index - left : pivot_index]
        right_slice = values[pivot_index + 1 : pivot_index + right + 1]
        if all(pivot < value for value in left_slice) and all(pivot < value for value in right_slice):
            output[index] = pivot
    return output


def pivot_high_series(values: list[float], left: int, right: int) -> list[float | None]:
    output: list[float | None] = [None] * len(values)
    for index in range(left + right, len(values)):
        pivot_index = index - right
        pivot = values[pivot_index]
        left_slice = values[pivot_index - left : pivot_index]
        right_slice = values[pivot_index + 1 : pivot_index + right + 1]
        if all(pivot > value for value in left_slice) and all(pivot > value for value in right_slice):
            output[index] = pivot
    return output


def previous_non_na(values: list[float | None]) -> list[float | None]:
    output: list[float | None] = [None] * len(values)
    last_value: float | None = None
    for index, value in enumerate(values):
        output[index] = last_value
        if value is not None:
            last_value = value
    return output


def build_mapped_rsi_divergence(entry_bars: list[Candle], settings: StrategySettings) -> MappedDivergence:
    view = build_timeframe_view(
        entry_bars,
        settings.entry_tf_minutes,
        settings.rsi_div_tf_minutes,
        f"rsi_{settings.rsi_div_tf_minutes}m",
    )
    rsi_series = compute_rsi_series(view.bars, settings.rsi_length)
    lows = [bar.low for bar in view.bars]
    highs = [bar.high for bar in view.bars]

    price_pivot_low = pivot_low_series(lows, settings.rsi_pivot_left, settings.rsi_pivot_right)
    price_pivot_high = pivot_high_series(highs, settings.rsi_pivot_left, settings.rsi_pivot_right)
    prev_price_pivot_low = previous_non_na(price_pivot_low)
    prev_price_pivot_high = previous_non_na(price_pivot_high)

    curr_rsi_at_pivot_low: list[float | None] = [None] * len(view.bars)
    curr_rsi_at_pivot_high: list[float | None] = [None] * len(view.bars)
    for index in range(len(view.bars)):
        if price_pivot_low[index] is not None:
            pivot_index = index - settings.rsi_pivot_right
            if pivot_index >= 0:
                curr_rsi_at_pivot_low[index] = rsi_series[pivot_index]
        if price_pivot_high[index] is not None:
            pivot_index = index - settings.rsi_pivot_right
            if pivot_index >= 0:
                curr_rsi_at_pivot_high[index] = rsi_series[pivot_index]

    prev_rsi_at_pivot_low = previous_non_na(curr_rsi_at_pivot_low)
    prev_rsi_at_pivot_high = previous_non_na(curr_rsi_at_pivot_high)

    bullish_target: list[bool] = []
    bearish_target: list[bool] = []
    for index in range(len(view.bars)):
        bull = (
            price_pivot_low[index] is not None
            and prev_price_pivot_low[index] is not None
            and curr_rsi_at_pivot_low[index] is not None
            and prev_rsi_at_pivot_low[index] is not None
            and price_pivot_low[index] < prev_price_pivot_low[index]
            and curr_rsi_at_pivot_low[index] > prev_rsi_at_pivot_low[index]
        )
        bear = (
            price_pivot_high[index] is not None
            and prev_price_pivot_high[index] is not None
            and curr_rsi_at_pivot_high[index] is not None
            and prev_rsi_at_pivot_high[index] is not None
            and price_pivot_high[index] > prev_price_pivot_high[index]
            and curr_rsi_at_pivot_high[index] < prev_rsi_at_pivot_high[index]
        )
        bullish_target.append(bull)
        bearish_target.append(bear)

    mapped_rsi: list[float | None] = []
    mapped_bull: list[bool] = []
    mapped_bear: list[bool] = []
    for visible_index in view.visible_indices:
        if visible_index is None:
            mapped_rsi.append(None)
            mapped_bull.append(False)
            mapped_bear.append(False)
            continue
        mapped_rsi.append(rsi_series[visible_index])
        mapped_bull.append(bullish_target[visible_index])
        mapped_bear.append(bearish_target[visible_index])
    return MappedDivergence(
        rsi_value=mapped_rsi,
        bullish=mapped_bull,
        bearish=mapped_bear,
    )


def pivot_enabled(settings: StrategySettings, idx: int) -> bool:
    return {
        0: settings.enable_fib_s3,
        1: settings.enable_fib_s2,
        2: settings.enable_fib_s1,
        3: settings.enable_fib_center,
        4: settings.enable_fib_r1,
        5: settings.enable_fib_r2,
        6: settings.enable_fib_r3,
    }.get(idx, False)


def pivot_value(pivots: PivotLevels, idx: int) -> float | None:
    return {
        0: pivots.s3,
        1: pivots.s2,
        2: pivots.s1,
        3: pivots.pivot,
        4: pivots.r1,
        5: pivots.r2,
        6: pivots.r3,
    }.get(idx)


def pivot_name(idx: int) -> str:
    return {
        0: "S3",
        1: "S2",
        2: "S1",
        3: "PP",
        4: "R1",
        5: "R2",
        6: "R3",
    }.get(idx, "")


def next_enabled_above_index(settings: StrategySettings, idx: int) -> int | None:
    for candidate in range(idx + 1, 7):
        if pivot_enabled(settings, candidate):
            return candidate
    return None


def next_enabled_below_index(settings: StrategySettings, idx: int) -> int | None:
    for candidate in range(idx - 1, -1, -1):
        if pivot_enabled(settings, candidate):
            return candidate
    return None


def long_gap_okay(settings: StrategySettings, pivots: PivotLevels, idx: int) -> bool:
    next_idx = next_enabled_above_index(settings, idx)
    level = pivot_value(pivots, idx)
    next_level = None if next_idx is None else pivot_value(pivots, next_idx)
    gap_pct = None
    if next_level is not None and level not in {None, 0}:
        gap_pct = ((next_level - level) / level) * 100.0
    return not settings.enable_fib_gap_filter or (gap_pct is not None and gap_pct >= settings.min_pivot_gap_pct)


def short_gap_okay(settings: StrategySettings, pivots: PivotLevels, idx: int) -> bool:
    next_idx = next_enabled_below_index(settings, idx)
    level = pivot_value(pivots, idx)
    next_level = None if next_idx is None else pivot_value(pivots, next_idx)
    gap_pct = None
    if next_level is not None and level not in {None, 0}:
        gap_pct = ((level - next_level) / level) * 100.0
    return not settings.enable_fib_gap_filter or (gap_pct is not None and gap_pct >= settings.min_pivot_gap_pct)


def simulate_exit_fill(position: Position, order: ExitOrder, bar: Candle) -> Trade | None:
    open_price = bar.open
    if position.direction == 1:
        if order.stop is not None and open_price <= order.stop:
            return close_trade(position, bar.timestamp, open_price, "stop")
        if order.limit is not None and open_price >= order.limit:
            return close_trade(position, bar.timestamp, open_price, "target")
    else:
        if order.stop is not None and open_price >= order.stop:
            return close_trade(position, bar.timestamp, open_price, "stop")
        if order.limit is not None and open_price <= order.limit:
            return close_trade(position, bar.timestamp, open_price, "target")

    path = intrabar_path(bar)
    for start, end in zip(path, path[1:]):
        fill = segment_fill(position.direction, start, end, order.stop, order.limit)
        if fill is not None:
            price, reason = fill
            return close_trade(position, bar.timestamp, price, reason)
    return None


def intrabar_path(bar: Candle) -> list[float]:
    distance_high = abs(bar.open - bar.high)
    distance_low = abs(bar.open - bar.low)
    if distance_high < distance_low:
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
        if ascending:
            if limit is not None and start <= limit <= end:
                return limit, "target"
        else:
            if stop is not None and end <= stop <= start:
                return stop, "stop"
    else:
        if ascending:
            if stop is not None and start <= stop <= end:
                return stop, "stop"
        else:
            if limit is not None and end <= limit <= start:
                return limit, "target"
    return None


def close_trade(position: Position, exit_time: datetime, exit_price: float, reason: str) -> Trade:
    pnl_points = (
        exit_price - position.entry_price
        if position.direction == 1
        else position.entry_price - exit_price
    )
    return Trade(
        entry_time=position.entry_time,
        exit_time=exit_time,
        direction="LONG" if position.direction == 1 else "SHORT",
        entry_price=position.entry_price,
        exit_price=round(exit_price, 4),
        pnl_points=round(pnl_points, 4),
        reason=reason,
        pivot_label=position.pivot_label,
        confirm_time=position.confirm_time,
        initial_stop=position.initial_stop,
        target=position.target,
    )


def load_cached_spot_data(root: Path, symbol: str, start: date, end: date) -> list[Candle]:
    paths = cached_paths_for_range(root, symbol, start, end)
    candles = load_candles_from_parquet(paths, "spot_1m")
    return [candle for candle in candles if start <= candle.trade_date <= end]


def build_previous_daily_by_date(candles_1m: list[Candle]) -> dict[date, DailyOHLC]:
    daily_lookup = build_daily_lookup(candles_1m)
    trade_dates = sorted(daily_lookup)
    previous_daily_by_date: dict[date, DailyOHLC] = {}
    for index, trade_date in enumerate(trade_dates):
        if index == 0:
            continue
        previous_daily_by_date[trade_date] = daily_lookup[trade_dates[index - 1]]
    return previous_daily_by_date


def run_backtest(
    settings: StrategySettings,
    candles_1m: list[Candle],
    source_interval_minutes: int = 1,
    pivot_lookup: dict[date, PivotLevels] | None = None,
) -> list[SegmentResult]:
    if not candles_1m:
        return []
    trades = ExactRejectionStrategyBacktester(
        settings,
        candles_1m,
        source_interval_minutes=source_interval_minutes,
        pivot_lookup=pivot_lookup,
    ).run()
    return [
        SegmentResult(
            start=candles_1m[0].trade_date,
            end=candles_1m[-1].trade_date,
            trades=trades,
            skipped_first_day=False,
        )
    ]


def summarize(trades: list[Trade]) -> dict[str, float | int | None]:
    if not trades:
        return {
            "total_trades": 0,
            "net_pnl_points": 0.0,
            "net_pnl_pct_of_initial": 0.0,
            "gross_profit_points": 0.0,
            "gross_loss_points": 0.0,
            "profit_factor": None,
            "win_rate_pct": 0.0,
            "avg_trade_points": 0.0,
            "max_drawdown_points": 0.0,
            "max_drawdown_pct_of_initial": 0.0,
            "long_trades": 0,
            "short_trades": 0,
        }
    pnls = [trade.pnl_points for trade in trades]
    gross_profit = sum(pnl for pnl in pnls if pnl > 0)
    gross_loss = -sum(pnl for pnl in pnls if pnl < 0)
    winners = sum(1 for pnl in pnls if pnl > 0)
    cumulative = 0.0
    peak = 0.0
    max_drawdown = 0.0
    for pnl in pnls:
        cumulative += pnl
        peak = max(peak, cumulative)
        max_drawdown = max(max_drawdown, peak - cumulative)
    net_pnl = sum(pnls)
    return {
        "total_trades": len(trades),
        "net_pnl_points": round(net_pnl, 2),
        "net_pnl_pct_of_initial": round((net_pnl / INITIAL_CAPITAL) * 100.0, 2),
        "gross_profit_points": round(gross_profit, 2),
        "gross_loss_points": round(gross_loss, 2),
        "profit_factor": None if gross_loss == 0 else round(gross_profit / gross_loss, 3),
        "win_rate_pct": round((winners / len(trades)) * 100.0, 2),
        "avg_trade_points": round(net_pnl / len(trades), 2),
        "max_drawdown_points": round(max_drawdown, 2),
        "max_drawdown_pct_of_initial": round((max_drawdown / INITIAL_CAPITAL) * 100.0, 2),
        "long_trades": sum(1 for trade in trades if trade.direction == "LONG"),
        "short_trades": sum(1 for trade in trades if trade.direction == "SHORT"),
    }


def write_rows(path: Path, rows: Iterable[dict]) -> None:
    rows = list(rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def build_equity_curve(trades: list[Trade]) -> list[dict[str, str | float]]:
    rows: list[dict[str, str | float]] = []
    cumulative = 0.0
    for trade in trades:
        cumulative += trade.pnl_points
        rows.append(
            {
                "exit_time": trade.exit_time.isoformat(),
                "trade_pnl_points": trade.pnl_points,
                "cumulative_pnl_points": round(cumulative, 4),
            }
        )
    return rows


def build_capital_curve_10l(
    trades: list[Trade],
    initial_capital_inr: float = INITIAL_CAPITAL_10L,
) -> tuple[list[dict[str, str | float]], dict[str, float | int | None]]:
    capital = initial_capital_inr
    peak_capital = initial_capital_inr
    max_drawdown = 0.0
    gross_profit = 0.0
    gross_loss = 0.0
    winners = 0
    rows: list[dict[str, str | float]] = []

    for trade in trades:
        qty = 0.0 if trade.entry_price <= 0 else capital / trade.entry_price
        trade_pnl_inr = qty * trade.pnl_points
        capital_before = capital
        capital += trade_pnl_inr
        peak_capital = max(peak_capital, capital)
        drawdown_inr = peak_capital - capital
        max_drawdown = max(max_drawdown, drawdown_inr)
        if trade_pnl_inr > 0:
            winners += 1
            gross_profit += trade_pnl_inr
        elif trade_pnl_inr < 0:
            gross_loss += -trade_pnl_inr
        rows.append(
            {
                "exit_time": trade.exit_time.isoformat(sep=" "),
                "entry_time": trade.entry_time.isoformat(sep=" "),
                "direction": trade.direction,
                "entry_price": round(trade.entry_price, 4),
                "exit_price": round(trade.exit_price, 4),
                "capital_before": round(capital_before, 2),
                "qty": round(qty, 6),
                "pnl_points": round(trade.pnl_points, 4),
                "trade_pnl_inr": round(trade_pnl_inr, 2),
                "equity": round(capital, 2),
                "drawdown_inr": round(drawdown_inr, 2),
                "drawdown_pct": round((drawdown_inr / peak_capital) * 100.0, 4) if peak_capital else 0.0,
                "pivot_label": trade.pivot_label,
                "reason": trade.reason,
            }
        )

    total_trades = len(trades)
    summary = {
        "initial_capital_inr": round(initial_capital_inr, 2),
        "final_capital_inr": round(capital, 2),
        "net_pnl_inr": round(capital - initial_capital_inr, 2),
        "return_pct": round(((capital / initial_capital_inr) - 1.0) * 100.0, 2) if initial_capital_inr else 0.0,
        "trades": total_trades,
        "profit_factor": None if gross_loss == 0 else round(gross_profit / gross_loss, 3),
        "win_rate_pct": round((winners / total_trades) * 100.0, 2) if total_trades else 0.0,
        "avg_trade_inr": round((capital - initial_capital_inr) / total_trades, 2) if total_trades else 0.0,
        "max_drawdown_inr": round(max_drawdown, 2),
        "max_drawdown_pct": round((max_drawdown / initial_capital_inr) * 100.0, 2) if initial_capital_inr else 0.0,
    }
    return rows, summary


def build_period_summary_10l(
    capital_rows: list[dict[str, str | float]],
    period_mode: str,
) -> list[dict[str, float | int | None | str]]:
    grouped: dict[str, list[dict[str, str | float]]] = defaultdict(list)
    for row in capital_rows:
        exit_time = datetime.fromisoformat(str(row["exit_time"]))
        period = _month_key(exit_time) if period_mode == "month" else _year_key(exit_time)
        grouped[period].append(row)

    output: list[dict[str, float | int | None | str]] = []
    for period in sorted(grouped):
        rows = grouped[period]
        pnls = [float(row["trade_pnl_inr"]) for row in rows]
        start_capital = float(rows[0]["capital_before"])
        end_capital = float(rows[-1]["equity"])
        gross_profit = sum(value for value in pnls if value > 0)
        gross_loss = -sum(value for value in pnls if value < 0)
        wins = sum(1 for value in pnls if value > 0)
        peak = start_capital
        max_drawdown = 0.0
        for row in rows:
            equity = float(row["equity"])
            peak = max(peak, equity)
            max_drawdown = max(max_drawdown, peak - equity)
        output.append(
            {
                "period": period,
                "start_capital_inr": round(start_capital, 2),
                "end_capital_inr": round(end_capital, 2),
                "net_pnl_inr": round(end_capital - start_capital, 2),
                "return_pct": round(((end_capital / start_capital) - 1.0) * 100.0, 2) if start_capital else 0.0,
                "trades": len(rows),
                "win_rate_pct": round((wins / len(rows)) * 100.0, 2) if rows else 0.0,
                "profit_factor": None if gross_loss == 0 else round(gross_profit / gross_loss, 3),
                "avg_trade_inr": round((end_capital - start_capital) / len(rows), 2) if rows else 0.0,
                "max_drawdown_inr": round(max_drawdown, 2),
            }
        )
    return output


def _point_text(value: float) -> str:
    return f"{value:,.2f} pts"


def _number_text(value: float) -> str:
    return f"{value:,.2f}"


def _pct_text(value: float | None) -> str:
    if value is None:
        return "NA"
    return f"{value:.2f}%"


def _currency_text(value: float) -> str:
    sign = "-" if value < 0 else ""
    return f"{sign}Rs {abs(value):,.0f}"


def _month_key(ts: datetime) -> str:
    return ts.strftime("%Y-%m")


def _year_key(ts: datetime) -> str:
    return ts.strftime("%Y")


def _rolling_mean(values: list[float], window: int) -> list[float | None]:
    result: list[float | None] = []
    running = 0.0
    for idx, value in enumerate(values):
        running += value
        if idx >= window:
            running -= values[idx - window]
        if idx + 1 < window:
            result.append(None)
        else:
            result.append(running / window)
    return result


def _drawdown_series(values: list[float]) -> list[float]:
    peak = values[0] if values else 0.0
    drawdowns: list[float] = []
    for value in values:
        peak = max(peak, value)
        drawdowns.append(value - peak)
    return drawdowns


def _histogram(values: list[float], bins: int) -> tuple[list[float], list[int]]:
    if not values:
        return [], []
    lo = min(values)
    hi = max(values)
    if math.isclose(lo, hi):
        return [lo, hi], [len(values)]
    step = (hi - lo) / bins
    edges = [lo + step * idx for idx in range(bins + 1)]
    counts = [0 for _ in range(bins)]
    for value in values:
        idx = min(int((value - lo) / step), bins - 1)
        counts[idx] += 1
    return edges, counts


def _svg_shell(title: str, subtitle: str, body: str) -> str:
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{SVG_WIDTH}" height="{SVG_HEIGHT}" viewBox="0 0 {SVG_WIDTH} {SVG_HEIGHT}">
<rect width="100%" height="100%" fill="{SVG_BG}" />
<rect x="18" y="18" width="{SVG_WIDTH-36}" height="{SVG_HEIGHT-36}" rx="24" fill="{SVG_PANEL}" stroke="{SVG_GRID}" />
<text x="{SVG_MARGIN_LEFT}" y="42" font-size="28" font-weight="700" fill="{SVG_TEXT}" font-family="Helvetica, Arial, sans-serif">{escape(title)}</text>
<text x="{SVG_MARGIN_LEFT}" y="66" font-size="14" fill="{SVG_MUTED}" font-family="Helvetica, Arial, sans-serif">{escape(subtitle)}</text>
{body}
</svg>"""


def _grid_lines(y_ticks: list[tuple[float, str]], x_ticks: list[tuple[float, str]]) -> str:
    parts: list[str] = []
    for y, label in y_ticks:
        parts.append(
            f'<line x1="{SVG_MARGIN_LEFT}" y1="{y:.2f}" x2="{SVG_WIDTH-SVG_MARGIN_RIGHT}" y2="{y:.2f}" stroke="{SVG_GRID}" stroke-dasharray="4 6" />'
        )
        parts.append(
            f'<text x="{SVG_MARGIN_LEFT-12}" y="{y+5:.2f}" text-anchor="end" font-size="12" fill="{SVG_MUTED}" font-family="Helvetica, Arial, sans-serif">{escape(label)}</text>'
        )
    for x, label in x_ticks:
        parts.append(
            f'<line x1="{x:.2f}" y1="{SVG_MARGIN_TOP}" x2="{x:.2f}" y2="{SVG_HEIGHT-SVG_MARGIN_BOTTOM}" stroke="{SVG_GRID}" stroke-dasharray="4 6" />'
        )
        parts.append(
            f'<text x="{x:.2f}" y="{SVG_HEIGHT-SVG_MARGIN_BOTTOM+24}" text-anchor="middle" font-size="12" fill="{SVG_MUTED}" font-family="Helvetica, Arial, sans-serif">{escape(label)}</text>'
        )
    parts.append(
        f'<rect x="{SVG_MARGIN_LEFT}" y="{SVG_MARGIN_TOP}" width="{SVG_PLOT_W}" height="{SVG_PLOT_H}" fill="none" stroke="{SVG_TEXT}" stroke-width="1.2" />'
    )
    return "".join(parts)


def _scale_points(
    values: list[float],
    min_value: float | None = None,
    max_value: float | None = None,
) -> list[tuple[float, float]]:
    if not values:
        return []
    lo = min_value if min_value is not None else min(values)
    hi = max_value if max_value is not None else max(values)
    if math.isclose(lo, hi):
        lo -= 1.0
        hi += 1.0
    points: list[tuple[float, float]] = []
    for idx, value in enumerate(values):
        x = SVG_MARGIN_LEFT + (idx / max(len(values) - 1, 1)) * SVG_PLOT_W
        y_ratio = (value - lo) / (hi - lo)
        y = SVG_MARGIN_TOP + (1.0 - y_ratio) * SVG_PLOT_H
        points.append((x, y))
    return points


def _x_tick_positions(labels: list[str]) -> list[tuple[float, str]]:
    if not labels:
        return []
    result: list[tuple[float, str]] = []
    for idx, label in enumerate(labels):
        x = SVG_MARGIN_LEFT + (idx / max(len(labels) - 1, 1)) * SVG_PLOT_W
        result.append((x, label))
    return result


def _y_ticks(min_value: float, max_value: float, formatter) -> list[tuple[float, str]]:
    if math.isclose(min_value, max_value):
        min_value -= 1.0
        max_value += 1.0
    ticks: list[tuple[float, str]] = []
    for idx in range(5):
        ratio = idx / 4
        value = max_value - ratio * (max_value - min_value)
        y = SVG_MARGIN_TOP + ratio * SVG_PLOT_H
        ticks.append((y, formatter(value)))
    return ticks


def _polyline(points: list[tuple[float, float]], color: str, width: float = 3.0, dashed: bool = False) -> str:
    if not points:
        return ""
    data = " ".join(f"{x:.2f},{y:.2f}" for x, y in points)
    dash = ' stroke-dasharray="8 8"' if dashed else ""
    return (
        f'<polyline fill="none" stroke="{color}" stroke-width="{width}" stroke-linejoin="round" '
        f'stroke-linecap="round"{dash} points="{data}" />'
    )


def _area_under(points: list[tuple[float, float]], baseline_y: float, fill: str, opacity: float = 0.18) -> str:
    if not points:
        return ""
    data = " ".join(f"{x:.2f},{y:.2f}" for x, y in points)
    first_x = points[0][0]
    last_x = points[-1][0]
    return (
        f'<polygon fill="{fill}" opacity="{opacity}" points="{first_x:.2f},{baseline_y:.2f} '
        f'{data} {last_x:.2f},{baseline_y:.2f}" />'
    )


def _legend(items: list[tuple[str, str]], x: float = SVG_WIDTH - 320, y: float = 48) -> str:
    parts: list[str] = []
    for idx, (label, color) in enumerate(items):
        yy = y + idx * 22
        parts.append(
            f'<line x1="{x}" y1="{yy}" x2="{x+24}" y2="{yy}" stroke="{color}" stroke-width="4" stroke-linecap="round" />'
        )
        parts.append(
            f'<text x="{x+34}" y="{yy+4}" font-size="13" fill="{SVG_TEXT}" font-family="Helvetica, Arial, sans-serif">{escape(label)}</text>'
        )
    return "".join(parts)


def _timeline_labels_from_datetimes(datetimes: list[datetime]) -> list[str]:
    if not datetimes:
        return []
    points = [
        datetimes[0].strftime("%b %Y"),
        datetimes[len(datetimes) // 4].strftime("%b %Y"),
        datetimes[len(datetimes) // 2].strftime("%b %Y"),
        datetimes[(3 * len(datetimes)) // 4].strftime("%b %Y"),
        datetimes[-1].strftime("%b %Y"),
    ]
    return points


def _write_compounded_equity_chart(capital_rows: list[dict[str, str | float]], output: Path) -> None:
    equity = [float(row["equity"]) for row in capital_rows]
    exit_times = [datetime.fromisoformat(str(row["exit_time"])) for row in capital_rows]
    points = _scale_points(equity)
    body = [
        _grid_lines(
            _y_ticks(min(equity), max(equity), _currency_text),
            _x_tick_positions(_timeline_labels_from_datetimes(exit_times)),
        ),
        _area_under(points, SVG_HEIGHT - SVG_MARGIN_BOTTOM, SVG_GREEN),
        _polyline(points, SVG_GREEN, 3.5),
    ]
    output.write_text(
        _svg_shell("Compounded Equity Curve", "Initial capital Rs 10,00,000, order size 100% of equity per trade.", "".join(body)),
        encoding="utf-8",
    )


def _write_drawdown_chart(capital_rows: list[dict[str, str | float]], output: Path) -> None:
    equity = [float(row["equity"]) for row in capital_rows]
    exit_times = [datetime.fromisoformat(str(row["exit_time"])) for row in capital_rows]
    drawdown = _drawdown_series(equity)
    points = _scale_points(drawdown, min_value=min(drawdown), max_value=0.0)
    zero_y = _scale_points([0.0], min_value=min(drawdown), max_value=0.0)[0][1]
    body = [
        _grid_lines(
            _y_ticks(min(drawdown), 0.0, _currency_text),
            _x_tick_positions(_timeline_labels_from_datetimes(exit_times)),
        ),
        _area_under(points, zero_y, SVG_RED, 0.22),
        _polyline(points, SVG_RED, 3.2),
    ]
    output.write_text(
        _svg_shell("Drawdown Curve", "Under-water equity in rupees relative to running peak.", "".join(body)),
        encoding="utf-8",
    )


def _write_monthly_pnl_chart(capital_rows: list[dict[str, str | float]], output: Path) -> None:
    monthly: dict[str, float] = defaultdict(float)
    for row in capital_rows:
        monthly[_month_key(datetime.fromisoformat(str(row["exit_time"])))] += float(row["trade_pnl_inr"])
    labels = sorted(monthly)
    values = [monthly[label] for label in labels]
    lo = min(0.0, min(values))
    hi = max(0.0, max(values))
    if math.isclose(lo, hi):
        lo -= 1.0
        hi += 1.0
    body = [
        _grid_lines(
            _y_ticks(lo, hi, _currency_text),
            _x_tick_positions(
                [
                    labels[0],
                    labels[len(labels) // 4],
                    labels[len(labels) // 2],
                    labels[(3 * len(labels)) // 4],
                    labels[-1],
                ]
            ),
        )
    ]
    zero_y = _scale_points([0.0], min_value=lo, max_value=hi)[0][1]
    bar_w = max(SVG_PLOT_W / max(len(values), 1) - 2, 1)
    for idx, value in enumerate(values):
        x = SVG_MARGIN_LEFT + idx * (SVG_PLOT_W / max(len(values), 1))
        y = _scale_points([value], min_value=lo, max_value=hi)[0][1]
        top = min(y, zero_y)
        height = abs(zero_y - y)
        color = SVG_GREEN if value >= 0 else SVG_RED
        body.append(
            f'<rect x="{x:.2f}" y="{top:.2f}" width="{bar_w:.2f}" height="{max(height,1):.2f}" fill="{color}" opacity="0.9" />'
        )
    output.write_text(
        _svg_shell("Monthly PnL", "Monthly realized PnL from the compounded 10L curve.", "".join(body)),
        encoding="utf-8",
    )


def _write_yearly_return_chart(yearly_rows: list[dict[str, float | int | None | str]], output: Path) -> None:
    labels = [str(row["period"]) for row in yearly_rows]
    values = [float(row["return_pct"]) for row in yearly_rows]
    lo = min(0.0, min(values))
    hi = max(0.0, max(values))
    if math.isclose(lo, hi):
        lo -= 1.0
        hi += 1.0
    body = [
        _grid_lines(
            _y_ticks(lo, hi, lambda v: f"{v:.1f}%"),
            _x_tick_positions(labels),
        )
    ]
    zero_y = _scale_points([0.0], min_value=lo, max_value=hi)[0][1]
    slot = SVG_PLOT_W / max(len(values), 1)
    bar_w = max(slot - 20, 18)
    for idx, value in enumerate(values):
        x = SVG_MARGIN_LEFT + idx * slot + (slot - bar_w) / 2
        y = _scale_points([value], min_value=lo, max_value=hi)[0][1]
        top = min(y, zero_y)
        height = max(abs(zero_y - y), 1)
        color = SVG_GREEN if value >= 0 else SVG_RED
        body.append(f'<rect x="{x:.2f}" y="{top:.2f}" width="{bar_w:.2f}" height="{height:.2f}" rx="8" fill="{color}" opacity="0.9" />')
    output.write_text(
        _svg_shell("Yearly Returns", "Calendar-year compounded returns from the 10L equity curve.", "".join(body)),
        encoding="utf-8",
    )


def _write_yearly_pnl_chart(yearly_rows: list[dict[str, float | int | None | str]], output: Path) -> None:
    labels = [str(row["period"]) for row in yearly_rows]
    values = [float(row["net_pnl_inr"]) for row in yearly_rows]
    lo = min(0.0, min(values))
    hi = max(0.0, max(values))
    if math.isclose(lo, hi):
        lo -= 1.0
        hi += 1.0
    body = [
        _grid_lines(
            _y_ticks(lo, hi, _currency_text),
            _x_tick_positions(labels),
        )
    ]
    zero_y = _scale_points([0.0], min_value=lo, max_value=hi)[0][1]
    slot = SVG_PLOT_W / max(len(values), 1)
    bar_w = max(slot - 20, 18)
    for idx, value in enumerate(values):
        x = SVG_MARGIN_LEFT + idx * slot + (slot - bar_w) / 2
        y = _scale_points([value], min_value=lo, max_value=hi)[0][1]
        top = min(y, zero_y)
        height = max(abs(zero_y - y), 1)
        color = SVG_GREEN if value >= 0 else SVG_RED
        body.append(f'<rect x="{x:.2f}" y="{top:.2f}" width="{bar_w:.2f}" height="{height:.2f}" rx="8" fill="{color}" opacity="0.9" />')
    output.write_text(
        _svg_shell("Yearly Net PnL", "Calendar-year net profit in rupees under 100% equity sizing.", "".join(body)),
        encoding="utf-8",
    )


def _write_histogram_chart(capital_rows: list[dict[str, str | float]], output: Path) -> None:
    values = [float(row["trade_pnl_inr"]) for row in capital_rows]
    edges, counts = _histogram(values, 30)
    body = [
        _grid_lines(
            _y_ticks(0.0, float(max(counts) if counts else 1), lambda v: f"{int(round(v))}"),
            _x_tick_positions(
                [
                    _currency_text(edges[0]),
                    _currency_text(edges[len(edges) // 4]),
                    _currency_text(edges[len(edges) // 2]),
                    _currency_text(edges[(3 * len(edges)) // 4]),
                    _currency_text(edges[-1]),
                ]
            ),
        )
    ]
    bar_w = SVG_PLOT_W / max(len(counts), 1) - 2
    max_count = max(counts) if counts else 1
    for idx, count in enumerate(counts):
        x = SVG_MARGIN_LEFT + idx * (SVG_PLOT_W / max(len(counts), 1))
        y = SVG_MARGIN_TOP + (1.0 - (count / max_count if max_count else 0.0)) * SVG_PLOT_H
        color = SVG_GREEN if edges[idx] >= 0 else SVG_RED
        body.append(
            f'<rect x="{x:.2f}" y="{y:.2f}" width="{max(bar_w,1):.2f}" height="{SVG_HEIGHT-SVG_MARGIN_BOTTOM-y:.2f}" fill="{color}" opacity="0.85" />'
        )
    output.write_text(
        _svg_shell("Trade PnL Distribution", "Histogram of per-trade PnL in rupees under 100% equity sizing.", "".join(body)),
        encoding="utf-8",
    )


def _write_expectancy_chart(capital_rows: list[dict[str, str | float]], output: Path) -> None:
    per_trade = [float(row["trade_pnl_inr"]) for row in capital_rows]
    cumulative_avg: list[float] = []
    running = 0.0
    for idx, value in enumerate(per_trade, start=1):
        running += value
        cumulative_avg.append(running / idx)
    rolling = _rolling_mean(per_trade, 20)
    rolling_values = [value if value is not None else cumulative_avg[idx] for idx, value in enumerate(rolling)]
    lo = min(min(cumulative_avg), min(rolling_values), 0.0)
    hi = max(max(cumulative_avg), max(rolling_values), 0.0)
    zero_y = _scale_points([0.0], min_value=lo, max_value=hi)[0][1]
    body = [
        _grid_lines(
            _y_ticks(lo, hi, _currency_text),
            _x_tick_positions(
                ["Trade 1", f"Trade {len(capital_rows)//4}", f"Trade {len(capital_rows)//2}", f"Trade {(3*len(capital_rows))//4}", f"Trade {len(capital_rows)}"]
            ),
        ),
        f'<line x1="{SVG_MARGIN_LEFT}" y1="{zero_y:.2f}" x2="{SVG_WIDTH-SVG_MARGIN_RIGHT}" y2="{zero_y:.2f}" stroke="{SVG_SLATE}" stroke-width="1.5" stroke-dasharray="10 8" />',
        _polyline(_scale_points(cumulative_avg, min_value=lo, max_value=hi), SVG_BLUE, 3.4),
        _polyline(_scale_points(rolling_values, min_value=lo, max_value=hi), SVG_GOLD, 2.4, dashed=True),
        _legend([("Cumulative expectancy", SVG_BLUE), ("Rolling 20-trade expectancy", SVG_GOLD)]),
    ]
    output.write_text(
        _svg_shell("Expectancy Curve", "Average rupee PnL per trade over time.", "".join(body)),
        encoding="utf-8",
    )


def _build_current_state(
    capital_rows: list[dict[str, str | float]],
    capital_summary: dict[str, float | int | None],
) -> dict[str, object]:
    win_streak = 0
    loss_streak = 0
    max_win_streak = 0
    max_loss_streak = 0
    monthly: dict[str, float] = defaultdict(float)
    for row in capital_rows:
        monthly[_month_key(datetime.fromisoformat(str(row["exit_time"])))] += float(row["trade_pnl_inr"])
        trade_pnl_inr = float(row["trade_pnl_inr"])
        if trade_pnl_inr > 0:
            win_streak += 1
            loss_streak = 0
        elif trade_pnl_inr < 0:
            loss_streak += 1
            win_streak = 0
        else:
            win_streak = 0
            loss_streak = 0
        max_win_streak = max(max_win_streak, win_streak)
        max_loss_streak = max(max_loss_streak, loss_streak)
    rolling_20 = _rolling_mean([float(row["trade_pnl_inr"]) for row in capital_rows], 20)
    last_trade = capital_rows[-1] if capital_rows else None
    latest_month = max(monthly) if monthly else None
    return {
        "current_equity_inr": float(capital_rows[-1]["equity"]) if capital_rows else float(capital_summary["initial_capital_inr"]),
        "current_drawdown_inr": float(capital_rows[-1]["drawdown_inr"]) if capital_rows else 0.0,
        "rolling_20_expectancy_inr": rolling_20[-1] if rolling_20 else None,
        "latest_month": latest_month,
        "latest_month_pnl_inr": monthly.get(latest_month, 0.0) if latest_month else 0.0,
        "max_win_streak": max_win_streak,
        "max_loss_streak": max_loss_streak,
        "last_trade": {
            "entry_time": str(last_trade["entry_time"]),
            "exit_time": str(last_trade["exit_time"]),
            "direction": str(last_trade["direction"]),
            "pivot_label": str(last_trade["pivot_label"]),
            "reason": str(last_trade["reason"]),
            "trade_pnl_inr": float(last_trade["trade_pnl_inr"]),
            "qty": float(last_trade["qty"]),
        }
        if last_trade
        else None,
        "summary": capital_summary,
    }


def _write_visual_dashboard(
    output_dir: Path,
    capital_rows: list[dict[str, str | float]],
    capital_summary: dict[str, float | int | None],
    yearly_rows: list[dict[str, float | int | None | str]],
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

    state = _build_current_state(capital_rows, capital_summary)
    last_trade = state["last_trade"]
    cards = [
        ("Net Profit", _currency_text(float(capital_summary["net_pnl_inr"]))),
        ("Return", _pct_text(float(capital_summary["return_pct"]))),
        ("Profit Factor", _number_text(float(capital_summary["profit_factor"])) if capital_summary["profit_factor"] is not None else "NA"),
        ("Win Rate", _pct_text(float(capital_summary["win_rate_pct"]))),
        ("Max Drawdown", _currency_text(float(capital_summary["max_drawdown_inr"]))),
        ("Current Equity", _currency_text(float(state["current_equity_inr"]))),
        ("Current DD", _currency_text(float(state["current_drawdown_inr"]))),
        ("Trades", str(capital_summary["trades"])),
        ("Rolling 20 Exp.", _currency_text(float(state["rolling_20_expectancy_inr"])) if state["rolling_20_expectancy_inr"] is not None else "NA"),
        ("Latest Month", f"{state['latest_month']} ({_currency_text(float(state['latest_month_pnl_inr']))})" if state["latest_month"] else "NA"),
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
    ]
    charts_html = "".join(
        f'<section class="chart"><h2>{escape(path.replace("_", " ").replace(".svg", "").title())}</h2><img src="{escape(path)}" alt="{escape(path)}" /></section>'
        for path in chart_files
    )
    recent_rows = "".join(
        "<tr>"
        f"<td>{escape(str(row['entry_time'])[:16])}</td>"
        f"<td>{escape(str(row['exit_time'])[:16])}</td>"
        f"<td>{escape(str(row['direction']))}</td>"
        f"<td>{escape(str(row['pivot_label']))}</td>"
        f"<td>{escape(str(row['reason']))}</td>"
        f"<td>{escape(_number_text(float(row['qty'])))}</td>"
        f"<td>{escape(_currency_text(float(row['trade_pnl_inr'])))}</td>"
        "</tr>"
        for row in capital_rows[-12:]
    )
    last_trade_html = ""
    if isinstance(last_trade, dict):
        last_trade_html = (
            f"<div class=\"sub\">Last trade: {escape(str(last_trade['direction']))} "
            f"{escape(str(last_trade['pivot_label']))}, exit {escape(str(last_trade['exit_time']))}, "
            f"reason {escape(str(last_trade['reason']))}, qty {escape(_number_text(float(last_trade['qty'])))}"
            f", pnl {escape(_currency_text(float(last_trade['trade_pnl_inr'])))}.</div>"
        )
    html = f"""<!doctype html>
<html>
<head>
  <meta charset="utf-8" />
  <title>Rejection Strategy Visual Dashboard</title>
  <style>
    body {{ font-family: Helvetica, Arial, sans-serif; margin: 0; background: {SVG_BG}; color: {SVG_TEXT}; }}
    .wrap {{ max-width: 1320px; margin: 0 auto; padding: 28px; }}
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
    <h1>Rejection Strategy Visual Dashboard</h1>
    <div class="sub">NIFTY exact-port backtest on fresh Dhan spot data. Base equity Rs 10,00,000, 100% of equity deployed per trade, no lot rounding.</div>
    {last_trade_html}
    <div class="grid">{card_html}</div>
    <section class="chart">
      <h2>Recent Trades</h2>
      <table>
        <thead>
          <tr>
            <th>Entry</th>
            <th>Exit</th>
            <th>Direction</th>
            <th>Pivot</th>
            <th>Reason</th>
            <th>Qty</th>
            <th>PnL</th>
          </tr>
        </thead>
        <tbody>{recent_rows}</tbody>
      </table>
    </section>
    {charts_html}
  </div>
</body>
</html>"""
    (output_dir / "chart_pack.html").write_text(html, encoding="utf-8")


def load_tv_trades(path: Path) -> list[TvTrade]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    grouped: dict[str, dict[str, dict[str, str]]] = {}
    for row in rows:
        grouped.setdefault(row["Trade #"], {})[row["Type"]] = row

    output: list[TvTrade] = []
    for trade_id, pair in sorted(grouped.items(), key=lambda item: int(item[0])):
        entry = next(row for type_name, row in pair.items() if type_name.startswith("Entry"))
        exit_row = next(row for type_name, row in pair.items() if type_name.startswith("Exit"))
        output.append(
            TvTrade(
                trade_id=int(trade_id),
                direction="LONG" if "long" in entry["Type"].lower() else "SHORT",
                entry_time=datetime.fromisoformat(entry["Date and time"]),
                exit_time=datetime.fromisoformat(exit_row["Date and time"]),
                entry_price=float(entry["Price INR"]),
                exit_price=float(exit_row["Price INR"]),
                signal=entry["Signal"],
                pnl_inr=float(exit_row["Net P&L INR"]),
            )
        )
    return output


def compare_trades(tv_trades: list[TvTrade], local_trades: list[Trade]) -> dict[str, object]:
    mismatches: list[dict[str, object]] = []
    count = min(len(tv_trades), len(local_trades))
    for index in range(count):
        tv = tv_trades[index]
        local = local_trades[index]
        issues: list[str] = []
        if tv.direction != local.direction:
            issues.append("direction")
        if tv.entry_time != local.entry_time:
            issues.append("entry_time")
        if tv.exit_time != local.exit_time:
            issues.append("exit_time")
        if abs(tv.entry_price - local.entry_price) > 0.05:
            issues.append("entry_price")
        if abs(tv.exit_price - local.exit_price) > 0.05:
            issues.append("exit_price")
        if tv.signal != f"Retest {local.pivot_label}":
            issues.append("signal")
        if issues:
            mismatches.append(
                {
                    "sequence": index + 1,
                    "issues": issues,
                    "tv": asdict(tv),
                    "local": {
                        "entry_time": local.entry_time.isoformat(sep=" "),
                        "exit_time": local.exit_time.isoformat(sep=" "),
                        "direction": local.direction,
                        "entry_price": local.entry_price,
                        "exit_price": local.exit_price,
                        "signal": f"Retest {local.pivot_label}",
                    },
                }
            )
    return {
        "tv_trades": len(tv_trades),
        "local_trades": len(local_trades),
        "compared": count,
        "mismatch_count": len(mismatches),
        "mismatches": mismatches[:50],
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Exact Python port of the NIFTY rejection strategy.")
    parser.add_argument("--from", dest="from_date", default="2025-09-08")
    parser.add_argument("--to", dest="to_date", default="2026-03-25")
    parser.add_argument(
        "--parquet-root",
        type=Path,
        default=Path("/Users/sajal/Documents/AlgoPine/data/parquet/spot_1m"),
    )
    parser.add_argument(
        "--output-root",
        type=Path,
        default=Path("/Users/sajal/Documents/AlgoPine/output/analysis"),
    )
    parser.add_argument("--symbol", default="NIFTY")
    parser.add_argument("--tv-trades-csv", type=Path)
    parser.add_argument("--tv-ohlc-csv", type=Path)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    settings = StrategySettings.tradingview_exact()
    start = date.fromisoformat(args.from_date)
    end = date.fromisoformat(args.to_date)
    if args.tv_ohlc_csv:
        candles_5m = parse_tradingview_export_csv(args.tv_ohlc_csv)
        candles_5m = [candle for candle in candles_5m if start <= candle.trade_date <= end]
        if not candles_5m:
            raise SystemExit(f"No TradingView candles found in {args.tv_ohlc_csv} for {start} to {end}.")
        pivot_lookup = parse_tradingview_pivot_lookup(args.tv_ohlc_csv)
        segment_results = run_backtest(
            settings,
            candles_5m,
            source_interval_minutes=settings.entry_tf_minutes,
            pivot_lookup=pivot_lookup,
        )
    else:
        warmup_start = start - timedelta(days=WARMUP_CALENDAR_DAYS)
        candles_1m = load_cached_spot_data(args.parquet_root, args.symbol, warmup_start, end)
        if not candles_1m:
            raise SystemExit(f"No cached {args.symbol} spot data found for {warmup_start} to {end}.")
        segment_results = run_backtest(settings, candles_1m)
    trades = [
        trade
        for segment in segment_results
        for trade in segment.trades
        if start <= trade.entry_time.date() <= end
    ]
    summary = summarize(trades)
    capital_rows_10l, capital_summary_10l = build_capital_curve_10l(trades)
    monthly_rows_10l = build_period_summary_10l(capital_rows_10l, "month")
    yearly_rows_10l = build_period_summary_10l(capital_rows_10l, "year")
    output_dir = args.output_root / f"rejection_strategy_{args.symbol.lower()}_exact_port_{start}_{end}"
    output_dir.mkdir(parents=True, exist_ok=True)

    write_rows(output_dir / "trades.csv", [asdict(trade) for trade in trades])
    write_rows(output_dir / "equity_curve.csv", build_equity_curve(trades))
    write_rows(output_dir / "capital_10L_compounded_equity_curve.csv", capital_rows_10l)
    write_rows(output_dir / "monthly_summary_10L_compounded.csv", monthly_rows_10l)
    write_rows(output_dir / "yearly_summary_10L_compounded.csv", yearly_rows_10l)

    payload: dict[str, object] = {
        "strategy": "Rejection Strategy Nifty50 Exact Port",
        "underlying": args.symbol,
        "data_range": {"from": start.isoformat(), "to": end.isoformat()},
        "settings": {
            "morning_session": "09:30-12:15",
            "afternoon_session": "14:30-15:15",
            "enabled_pivots": ["PP", "R1", "R3"],
            "entry_tf_minutes": settings.entry_tf_minutes,
            "confirmation_tf_minutes": settings.confirmation_tf_minutes,
            "ema_tf_minutes": settings.ema_tf_minutes,
            "ema_length": settings.ema_length,
            "atr_length": settings.atr_length,
            "initial_atr_mult": settings.initial_atr_mult,
            "trail_atr_mult": settings.trail_atr_mult,
            "fib_gap_filter": settings.enable_fib_gap_filter,
            "min_pivot_gap_pct": settings.min_pivot_gap_pct,
            "max_trades_per_session": settings.max_trades_per_session,
            "eod_exit": settings.enable_eod_exit,
            "eod_time": f"{settings.eod_hour:02d}:{settings.eod_minute:02d}",
            "rsi_divergence_filter": settings.enable_rsi_div_filter,
            "rsi_length": settings.rsi_length,
            "rsi_pivot_left": settings.rsi_pivot_left,
            "rsi_pivot_right": settings.rsi_pivot_right,
            "entry_expiry_bars": settings.entry_expiry_bars,
        },
        "summary": summary,
        "segments": [
            {
                "from": segment.start.isoformat(),
                "to": segment.end.isoformat(),
                "trades": len(segment.trades),
                "summary": summarize(segment.trades),
            }
            for segment in segment_results
        ],
        "output_dir": str(output_dir),
        "capital_10L_compounded_summary": capital_summary_10l,
    }

    if args.tv_trades_csv:
        tv_trades = load_tv_trades(args.tv_trades_csv)
        payload["tv_comparison"] = compare_trades(tv_trades, trades)

    (output_dir / "summary.json").write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    (output_dir / "capital_10L_compounded_summary.json").write_text(
        json.dumps(capital_summary_10l, indent=2, default=str),
        encoding="utf-8",
    )
    (output_dir / "monthly_summary_10L_compounded.json").write_text(
        json.dumps(monthly_rows_10l, indent=2, default=str),
        encoding="utf-8",
    )
    (output_dir / "yearly_summary_10L_compounded.json").write_text(
        json.dumps(yearly_rows_10l, indent=2, default=str),
        encoding="utf-8",
    )
    stale_point_chart = output_dir / "equity_curve.svg"
    if stale_point_chart.exists():
        stale_point_chart.unlink()
    _write_visual_dashboard(output_dir, capital_rows_10l, capital_summary_10l, yearly_rows_10l)
    print(json.dumps(payload, indent=2, default=str))


if __name__ == "__main__":
    main()
