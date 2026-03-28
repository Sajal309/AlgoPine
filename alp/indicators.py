from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

from .models import Candle


def build_fib_pivots(prev_high: float, prev_low: float, prev_close: float) -> tuple[float, float, float, float, float, float, float, float]:
    pivot = (prev_high + prev_low + prev_close) / 3.0
    day_range = prev_high - prev_low
    return (
        pivot,
        pivot + 0.382 * day_range,
        pivot + 0.618 * day_range,
        pivot + 1.0 * day_range,
        pivot - 0.382 * day_range,
        pivot - 0.618 * day_range,
        pivot - 1.0 * day_range,
        day_range,
    )


def true_range(current: Candle, previous_close: float | None) -> float:
    if previous_close is None:
        return current.high - current.low
    return max(
        current.high - current.low,
        abs(current.high - previous_close),
        abs(current.low - previous_close),
    )


@dataclass
class AtrIndicator:
    length: int
    value: float | None = None
    _history: deque[float] = field(default_factory=deque)
    _previous_close: float | None = None

    def update(self, candle: Candle) -> float | None:
        tr = true_range(candle, self._previous_close)
        self._previous_close = candle.close

        if len(self._history) < self.length:
            self._history.append(tr)
            if len(self._history) == self.length:
                self.value = sum(self._history) / self.length
            return self.value

        assert self.value is not None
        self.value = ((self.value * (self.length - 1)) + tr) / self.length
        return self.value


@dataclass
class SessionVwapIndicator:
    cumulative_price_volume: float = 0.0
    cumulative_volume: float = 0.0
    current_trade_date: object | None = None
    value: float | None = None

    def update(self, candle: Candle) -> float | None:
        if self.current_trade_date != candle.trade_date:
            self.current_trade_date = candle.trade_date
            self.cumulative_price_volume = 0.0
            self.cumulative_volume = 0.0
            self.value = None

        typical_price = (candle.high + candle.low + candle.close) / 3.0
        weight = candle.volume if candle.volume > 0 else 1.0
        self.cumulative_price_volume += typical_price * weight
        self.cumulative_volume += weight
        if self.cumulative_volume <= 0:
            self.value = candle.close
        else:
            self.value = self.cumulative_price_volume / self.cumulative_volume
        return self.value
