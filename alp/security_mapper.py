from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from .bar_builder import CandleAggregator
from .indicators import SessionVwapIndicator
from .models import Candle


MapperMode = Literal["historical", "realtime"]


@dataclass(frozen=True)
class SecuritySnapshot:
    visible_close: float | None
    visible_vwap: float | None
    raw_close: float | None = None
    raw_vwap: float | None = None
    raw_timestamp: datetime | None = None


class HigherTimeframeMapper:
    def __init__(
        self,
        target_interval_minutes: int,
        source_interval_minutes: int,
        mode: MapperMode = "historical",
        source: str = "mapped_htf",
    ) -> None:
        self.target_interval_minutes = target_interval_minutes
        self.source_interval_minutes = source_interval_minutes
        self.mode = mode
        self.aggregator = CandleAggregator(target_interval_minutes, source)
        self.vwap_indicator = SessionVwapIndicator()
        self.visible_close: float | None = None
        self.visible_vwap: float | None = None
        self._pending_close: float | None = None
        self._pending_vwap: float | None = None

    def advance(self, candle: Candle) -> SecuritySnapshot:
        if self.mode == "historical" and self._pending_close is not None:
            self.visible_close = self._pending_close
            self.visible_vwap = self._pending_vwap
            self._pending_close = None
            self._pending_vwap = None

        snapshot = SecuritySnapshot(
            visible_close=self.visible_close,
            visible_vwap=self.visible_vwap,
        )

        completed = aggregate_on_source_close(self.aggregator, candle, self.source_interval_minutes)
        if completed is None:
            return snapshot

        raw_vwap = self.vwap_indicator.update(completed)
        raw_close = completed.close
        if self.mode == "historical":
            self._pending_close = raw_close
            self._pending_vwap = raw_vwap
        else:
            self.visible_close = raw_close
            self.visible_vwap = raw_vwap

        return SecuritySnapshot(
            visible_close=snapshot.visible_close,
            visible_vwap=snapshot.visible_vwap,
            raw_close=raw_close,
            raw_vwap=raw_vwap,
            raw_timestamp=completed.timestamp,
        )


def aggregate_on_source_close(
    aggregator: CandleAggregator,
    candle: Candle,
    source_interval_minutes: int,
) -> Candle | None:
    completed = aggregator.add_candle(candle)
    if completed is not None:
        return completed
    if closes_interval_bucket(candle.timestamp, aggregator.interval_minutes, source_interval_minutes):
        return aggregator.flush()
    return None


def closes_interval_bucket(timestamp: datetime, interval_minutes: int, source_interval_minutes: int) -> bool:
    minutes_since_midnight = timestamp.hour * 60 + timestamp.minute
    return (minutes_since_midnight + source_interval_minutes) % interval_minutes == 0
