from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from .models import Candle, Tick


def floor_timestamp(timestamp: datetime, minutes: int) -> datetime:
    minute_bucket = (timestamp.minute // minutes) * minutes
    return timestamp.replace(minute=minute_bucket, second=0, microsecond=0)


@dataclass
class MutableBar:
    start: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0

    def update(self, price: float, volume: float) -> None:
        self.high = max(self.high, price)
        self.low = min(self.low, price)
        self.close = price
        self.volume += volume

    def to_candle(self, source: str) -> Candle:
        return Candle(
            timestamp=self.start,
            open=self.open,
            high=self.high,
            low=self.low,
            close=self.close,
            volume=self.volume,
            source=source,
        )


class TickBarBuilder:
    def __init__(self, interval_minutes: int, source: str) -> None:
        self.interval_minutes = interval_minutes
        self.source = source
        self._current: MutableBar | None = None

    @property
    def current(self) -> MutableBar | None:
        return self._current

    def add_tick(self, tick: Tick) -> Candle | None:
        bucket = floor_timestamp(tick.timestamp, self.interval_minutes)
        if self._current is None:
            self._current = MutableBar(
                start=bucket,
                open=tick.price,
                high=tick.price,
                low=tick.price,
                close=tick.price,
                volume=tick.volume,
            )
            return None

        if bucket != self._current.start:
            completed = self._current.to_candle(self.source)
            self._current = MutableBar(
                start=bucket,
                open=tick.price,
                high=tick.price,
                low=tick.price,
                close=tick.price,
                volume=tick.volume,
            )
            return completed

        self._current.update(tick.price, tick.volume)
        return None

    def flush(self) -> Candle | None:
        if self._current is None:
            return None
        completed = self._current.to_candle(self.source)
        self._current = None
        return completed


class CandleAggregator:
    def __init__(self, interval_minutes: int, source: str) -> None:
        self.interval_minutes = interval_minutes
        self.source = source
        self._current: MutableBar | None = None

    def add_candle(self, candle: Candle) -> Candle | None:
        bucket = floor_timestamp(candle.timestamp, self.interval_minutes)
        if self._current is None:
            self._current = MutableBar(
                start=bucket,
                open=candle.open,
                high=candle.high,
                low=candle.low,
                close=candle.close,
                volume=candle.volume,
            )
            return None

        if bucket != self._current.start:
            completed = self._current.to_candle(self.source)
            self._current = MutableBar(
                start=bucket,
                open=candle.open,
                high=candle.high,
                low=candle.low,
                close=candle.close,
                volume=candle.volume,
            )
            return completed

        self._current.high = max(self._current.high, candle.high)
        self._current.low = min(self._current.low, candle.low)
        self._current.close = candle.close
        self._current.volume += candle.volume
        return None

    def flush(self) -> Candle | None:
        if self._current is None:
            return None
        completed = self._current.to_candle(self.source)
        self._current = None
        return completed


def fill_missing_minute_bars(candles: list[Candle]) -> list[Candle]:
    if not candles:
        return []
    output = [candles[0]]
    for candle in candles[1:]:
        previous = output[-1]
        if candle.trade_date != previous.trade_date:
            output.append(candle)
            continue
        gap = int((candle.timestamp - previous.timestamp) / timedelta(minutes=1))
        for step in range(1, gap):
            synthetic_ts = previous.timestamp + timedelta(minutes=step)
            output.append(
                Candle(
                    timestamp=synthetic_ts,
                    open=previous.close,
                    high=previous.close,
                    low=previous.close,
                    close=previous.close,
                    volume=0.0,
                    source=f"{previous.source}:filled",
                )
            )
        output.append(candle)
    return output
