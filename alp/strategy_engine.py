from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from typing import Iterable
from uuid import uuid4

from .config import StrategyConfig
from .indicators import AtrIndicator, SessionVwapIndicator, build_fib_pivots
from .models import (
    Candle,
    DailyOHLC,
    Direction,
    IndicatorSnapshot,
    PendingEntryOrder,
    PivotLevels,
    PositionState,
    SignalEvent,
    StrategyState,
)


class StrategyError(RuntimeError):
    pass


class BankNiftyFibStrategy:
    def __init__(self, config: StrategyConfig) -> None:
        self.config = config
        self.state = StrategyState()
        self.atr = AtrIndicator(config.atr_length)
        self.vwap_15m = SessionVwapIndicator()
        self.latest_15m_close: float | None = None

    def set_previous_day(self, daily_ohlc: DailyOHLC) -> None:
        pivot, r1, r2, r3, s1, s2, s3, day_range = build_fib_pivots(
            daily_ohlc.high,
            daily_ohlc.low,
            daily_ohlc.close,
        )
        self.set_pivots(
            PivotLevels(
                pivot=pivot,
                r1=r1,
                r2=r2,
                r3=r3,
                s1=s1,
                s2=s2,
                s3=s3,
                day_range=day_range,
            )
        )

    def set_pivots(self, pivots: PivotLevels) -> None:
        self.state.pivots = PivotLevels(
            pivot=pivots.pivot,
            r1=pivots.r1,
            r2=pivots.r2,
            r3=pivots.r3,
            s1=pivots.s1,
            s2=pivots.s2,
            s3=pivots.s3,
            day_range=pivots.day_range,
        )

    def on_new_trade_day(self, timestamp: datetime) -> list[SignalEvent]:
        if self.state.last_trade_date == timestamp.date():
            return []
        self.state.last_trade_date = timestamp.date()
        self.state.armed_direction = None
        self.state.armed_pivot = None
        self.state.morning_trade_count = 0
        self.state.afternoon_trade_count = 0
        self.vwap_15m.current_trade_date = None
        return [
            SignalEvent(
                signal_type="session_reset",
                timestamp=timestamp,
                underlying_price=0.0,
                details={"trade_date": timestamp.date().isoformat()},
            )
        ]

    def update_5m_bar(self, candle: Candle) -> None:
        atr_value = self.atr.update(candle)
        self.state.indicators = replace(self.state.indicators, atr_5m=atr_value)

    def update_15m_bar(self, candle: Candle) -> None:
        vwap = self.vwap_15m.update(candle)
        self.latest_15m_close = candle.close
        self.state.indicators = replace(
            self.state.indicators,
            vwap_15m=vwap,
            close_15m=candle.close,
        )

    def set_15m_context(self, close_15m: float | None, vwap_15m: float | None) -> None:
        self.latest_15m_close = close_15m
        self.state.indicators = replace(
            self.state.indicators,
            vwap_15m=vwap_15m,
            close_15m=close_15m,
        )

    def refresh_armed_pivot(self, timestamp: datetime) -> list[SignalEvent]:
        if self.state.position or not self.state.pivots:
            return []
        if not self._in_entry_session(timestamp):
            self.state.armed_direction = None
            self.state.armed_pivot = None
            return []
        if not self._can_trade_current_session(timestamp):
            self.state.armed_direction = None
            self.state.armed_pivot = None
            return []
        candidate_long = self._candidate_long_pivot()
        candidate_short = self._candidate_short_pivot()
        self.state.indicators = replace(
            self.state.indicators,
            candidate_long_pivot=candidate_long,
            candidate_short_pivot=candidate_short,
        )
        if self.config.enable_long and candidate_long is not None:
            self.state.armed_direction = "long"
            self.state.armed_pivot = candidate_long
            return [self._signal("armed_long", timestamp, candidate_long, {"pivot": candidate_long})]
        if self.config.enable_short and candidate_short is not None:
            self.state.armed_direction = "short"
            self.state.armed_pivot = candidate_short
            return [self._signal("armed_short", timestamp, candidate_short, {"pivot": candidate_short})]
        self.state.armed_direction = None
        self.state.armed_pivot = None
        return []

    def evaluate_touch_entry(
        self,
        timestamp: datetime,
        low: float,
        high: float,
        reference_price: float,
        contract_expiry: str,
        contract_security_id: str,
    ) -> SignalEvent | None:
        pending = self.plan_touch_entry(
            timestamp,
            low,
            high,
            reference_price,
            contract_expiry,
            contract_security_id,
        )
        if pending is None:
            return None
        return self.activate_pending_entry(
            pending,
            fill_timestamp=timestamp,
            fill_price=reference_price,
            bar_high=high,
            bar_low=low,
        )

    def plan_touch_entry(
        self,
        timestamp: datetime,
        low: float,
        high: float,
        reference_price: float,
        contract_expiry: str,
        contract_security_id: str,
    ) -> PendingEntryOrder | None:
        if not self.state.armed_direction or self.state.armed_pivot is None:
            return None
        if not self._in_entry_session(timestamp) or not self._can_trade_current_session(timestamp):
            return None
        if not (low <= self.state.armed_pivot <= high):
            return None
        atr = self.state.indicators.atr_5m
        if atr is None:
            return None
        direction = self.state.armed_direction
        selected_option_type = "CE" if direction == "long" else "PE"
        initial_stop = (
            self.state.armed_pivot - atr * self.config.initial_atr_mult
            if direction == "long"
            else self.state.armed_pivot + atr * self.config.initial_atr_mult
        )
        pending = PendingEntryOrder(
            direction=direction,
            signal_timestamp=timestamp,
            fill_timestamp=timestamp,
            signal_reference_price=reference_price,
            entry_pivot_price=self.state.armed_pivot,
            selected_strike=self._calc_atm_strike(reference_price),
            selected_option_type=selected_option_type,
            selected_expiry=contract_expiry,
            selected_security_id=contract_security_id,
            quantity=self.config.order_quantity,
            initial_atr_stop=initial_stop,
            extreme_since_signal=high if direction == "long" else low,
            correlation_id=self._build_correlation_id(direction, timestamp),
        )
        self.state.armed_direction = None
        self.state.armed_pivot = None
        if self._in_morning_session(timestamp):
            self.state.morning_trade_count += 1
        if self._in_afternoon_session(timestamp):
            self.state.afternoon_trade_count += 1
        return pending

    def activate_pending_entry(
        self,
        pending: PendingEntryOrder,
        fill_timestamp: datetime,
        fill_price: float,
        bar_high: float,
        bar_low: float,
    ) -> SignalEvent:
        position = PositionState(
            direction=pending.direction,
            entry_time=fill_timestamp,
            entry_underlying_price=fill_price,
            entry_pivot_price=pending.entry_pivot_price,
            selected_strike=pending.selected_strike,
            selected_option_type=pending.selected_option_type,
            selected_expiry=pending.selected_expiry,
            selected_security_id=pending.selected_security_id,
            quantity=pending.quantity,
            initial_atr_stop=pending.initial_atr_stop,
            extreme_since_entry=(
                max(pending.extreme_since_signal, bar_high)
                if pending.direction == "long"
                else min(pending.extreme_since_signal, bar_low)
            ),
            active_stop=pending.initial_atr_stop,
            correlation_id=pending.correlation_id,
        )
        self.state.position = position
        self.state.active_stop = pending.initial_atr_stop
        signal_type = "entry_long" if pending.direction == "long" else "entry_short"
        return self._signal(
            signal_type,
            fill_timestamp,
            fill_price,
            {
                "pivot": position.entry_pivot_price,
                "strike": position.selected_strike,
                "option_type": position.selected_option_type,
                "expiry": position.selected_expiry,
                "correlation_id": position.correlation_id,
                "signal_timestamp": pending.signal_timestamp.isoformat(),
            },
        )

    def evaluate_exit(self, timestamp: datetime, low: float, high: float, close: float) -> SignalEvent | None:
        position = self.state.position
        if position is None:
            return None
        self.update_active_stop(high=high, low=low)
        assert position.active_stop is not None
        if position.direction == "long":
            stop_hit = low <= position.active_stop
            reason = "stop"
            exit_price = position.active_stop if stop_hit else close
            should_exit = stop_hit
        else:
            stop_hit = high >= position.active_stop
            reason = "stop"
            exit_price = position.active_stop if stop_hit else close
            should_exit = stop_hit
        if self._is_eod(timestamp):
            should_exit = True
            reason = "eod"
            exit_price = close
        if not should_exit:
            return None
        return self.build_exit_signal(timestamp, exit_price, reason)

    def update_active_stop(self, high: float, low: float) -> float | None:
        position = self.state.position
        if position is None:
            return None
        if position.direction == "long":
            position.extreme_since_entry = max(position.extreme_since_entry, high)
            atr = self.state.indicators.atr_5m or 0.0
            atr_trail = position.extreme_since_entry - atr * self.config.trail_atr_mult
            position.active_stop = max(position.initial_atr_stop, atr_trail)
        else:
            position.extreme_since_entry = min(position.extreme_since_entry, low)
            atr = self.state.indicators.atr_5m or 0.0
            atr_trail = position.extreme_since_entry + atr * self.config.trail_atr_mult
            position.active_stop = min(position.initial_atr_stop, atr_trail)
        self.state.active_stop = position.active_stop
        return position.active_stop

    def build_exit_signal(self, timestamp: datetime, exit_price: float, reason: str) -> SignalEvent:
        position = self.state.position
        if position is None:
            raise StrategyError("Cannot build exit signal without an active position")
        signal_type = "exit_long" if position.direction == "long" else "exit_short"
        signal = self._signal(
            signal_type,
            timestamp,
            exit_price,
            {
                "reason": reason,
                "correlation_id": position.correlation_id,
                "strike": position.selected_strike,
                "option_type": position.selected_option_type,
                "expiry": position.selected_expiry,
                "security_id": position.selected_security_id,
                "quantity": position.quantity,
            },
        )
        self.state.position = None
        self.state.active_stop = None
        return signal

    def _candidate_long_pivot(self) -> float | None:
        if not self.state.pivots:
            return None
        vwap = self.state.indicators.vwap_15m
        close_15m = self.state.indicators.close_15m
        if vwap is None or close_15m is None or vwap == 0:
            return None
        current_best: float | None = None
        for enabled, level in self._fib_levels():
            if not enabled:
                continue
            valid = (
                close_15m > vwap
                and close_15m > level
                and level > vwap
                and ((level - vwap) / vwap) <= self.config.max_pivot_vwap_gap_pct / 100.0
                and self._is_long_fib_gap_valid(level)
            )
            if valid and (current_best is None or level > current_best):
                current_best = level
        return current_best

    def _candidate_short_pivot(self) -> float | None:
        if not self.state.pivots:
            return None
        vwap = self.state.indicators.vwap_15m
        close_15m = self.state.indicators.close_15m
        if vwap is None or close_15m is None or vwap == 0:
            return None
        current_best: float | None = None
        for enabled, level in self._fib_levels():
            if not enabled:
                continue
            valid = (
                close_15m < vwap
                and close_15m < level
                and level < vwap
                and ((vwap - level) / vwap) <= self.config.max_pivot_vwap_gap_pct / 100.0
                and self._is_short_fib_gap_valid(level)
            )
            if valid and (current_best is None or level < current_best):
                current_best = level
        return current_best

    def _fib_levels(self) -> Iterable[tuple[bool, float]]:
        assert self.state.pivots is not None
        pivots = self.state.pivots
        return (
            (self.config.enable_fib_s3, pivots.s3),
            (self.config.enable_fib_s2, pivots.s2),
            (self.config.enable_fib_s1, pivots.s1),
            (self.config.enable_fib_center, pivots.pivot),
            (self.config.enable_fib_r1, pivots.r1),
            (self.config.enable_fib_r2, pivots.r2),
            (self.config.enable_fib_r3, pivots.r3),
        )

    def _next_fib_above(self, level: float) -> float | None:
        assert self.state.pivots is not None
        for candidate in (self.state.pivots.r1, self.state.pivots.r2, self.state.pivots.r3):
            if candidate > level:
                return candidate
        return None

    def _next_fib_below(self, level: float) -> float | None:
        assert self.state.pivots is not None
        for candidate in (self.state.pivots.s1, self.state.pivots.s2, self.state.pivots.s3):
            if candidate < level:
                return candidate
        return None

    def _is_long_fib_gap_valid(self, level: float) -> bool:
        if not self.config.enable_fib_gap_filter:
            return True
        next_level = self._next_fib_above(level)
        if next_level is None:
            return False
        gap = next_level - level
        return self.config.min_fib_gap_points <= gap <= self.config.max_fib_gap_points

    def _is_short_fib_gap_valid(self, level: float) -> bool:
        if not self.config.enable_fib_gap_filter:
            return True
        next_level = self._next_fib_below(level)
        if next_level is None:
            return False
        gap = level - next_level
        return self.config.min_fib_gap_points <= gap <= self.config.max_fib_gap_points

    def _in_morning_session(self, timestamp: datetime) -> bool:
        return self.config.session_morning.contains(timestamp)

    def _in_afternoon_session(self, timestamp: datetime) -> bool:
        return self.config.session_afternoon.contains(timestamp)

    def _in_entry_session(self, timestamp: datetime) -> bool:
        return self._in_morning_session(timestamp) or self._in_afternoon_session(timestamp)

    def _can_trade_current_session(self, timestamp: datetime) -> bool:
        if self._in_morning_session(timestamp):
            return self.state.morning_trade_count < self.config.max_trades_per_session
        if self._in_afternoon_session(timestamp):
            return self.state.afternoon_trade_count < self.config.max_trades_per_session
        return False

    def _is_eod(self, timestamp: datetime) -> bool:
        return (timestamp.hour, timestamp.minute) >= (self.config.eod_hour, self.config.eod_minute)

    def _calc_atm_strike(self, price: float) -> int:
        remainder = price % self.config.atm_strike_step
        lower = price - remainder
        upper = lower + self.config.atm_strike_step
        return int(upper if remainder >= self.config.atm_strike_step / 2 else lower)

    @staticmethod
    def _build_correlation_id(direction: Direction, timestamp: datetime) -> str:
        return f"{direction}-{timestamp.strftime('%Y%m%d%H%M%S')}-{uuid4().hex[:8]}"

    @staticmethod
    def _signal(signal_type: str, timestamp: datetime, underlying_price: float, details: dict) -> SignalEvent:
        return SignalEvent(
            signal_type=signal_type,  # type: ignore[arg-type]
            timestamp=timestamp,
            underlying_price=underlying_price,
            details=details,
        )
