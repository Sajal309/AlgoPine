from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time
from typing import Any, Literal


Direction = Literal["long", "short"]
OptionSide = Literal["CE", "PE"]
RuntimeMode = Literal["paper", "live"]
SignalType = Literal[
    "armed_long",
    "armed_short",
    "entry_long",
    "entry_short",
    "exit_long",
    "exit_short",
    "session_reset",
    "skip",
]


@dataclass(frozen=True)
class SessionWindow:
    start: time
    end: time

    def contains(self, timestamp: datetime) -> bool:
        current = timestamp.timetz().replace(tzinfo=None)
        return self.start <= current <= self.end

    def label(self) -> str:
        return f"{self.start.strftime('%H%M')}-{self.end.strftime('%H%M')}"


@dataclass(frozen=True)
class Tick:
    timestamp: datetime
    price: float
    volume: float = 0.0
    security_id: str = ""
    exchange_segment: str = ""


@dataclass(frozen=True)
class Candle:
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0
    open_interest: float | None = None
    vwap: float | None = None
    source: str = ""

    @property
    def trade_date(self) -> date:
        return self.timestamp.date()


@dataclass(frozen=True)
class PivotLevels:
    pivot: float
    r1: float
    r2: float
    r3: float
    s1: float
    s2: float
    s3: float
    day_range: float


@dataclass(frozen=True)
class DailyOHLC:
    trade_date: date
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0


@dataclass(frozen=True)
class IndicatorSnapshot:
    atr_5m: float | None = None
    vwap_15m: float | None = None
    close_15m: float | None = None
    candidate_long_pivot: float | None = None
    candidate_short_pivot: float | None = None


@dataclass
class PositionState:
    direction: Direction
    entry_time: datetime
    entry_underlying_price: float
    entry_pivot_price: float
    selected_strike: int
    selected_option_type: OptionSide
    selected_expiry: str
    selected_security_id: str
    quantity: int
    initial_atr_stop: float
    extreme_since_entry: float
    active_stop: float
    correlation_id: str
    entry_order_id: str | None = None
    exit_order_id: str | None = None
    option_entry_price: float | None = None
    option_exit_price: float | None = None


@dataclass(frozen=True)
class PendingEntryOrder:
    direction: Direction
    signal_timestamp: datetime
    fill_timestamp: datetime
    signal_reference_price: float
    entry_pivot_price: float
    selected_strike: int
    selected_option_type: OptionSide
    selected_expiry: str
    selected_security_id: str
    quantity: int
    initial_atr_stop: float
    extreme_since_signal: float
    correlation_id: str


@dataclass
class StrategyState:
    last_trade_date: date | None = None
    armed_direction: Direction | None = None
    armed_pivot: float | None = None
    morning_trade_count: int = 0
    afternoon_trade_count: int = 0
    position: PositionState | None = None
    active_stop: float | None = None
    indicators: IndicatorSnapshot = field(default_factory=IndicatorSnapshot)
    pivots: PivotLevels | None = None


@dataclass(frozen=True)
class OptionContract:
    security_id: str
    expiry: str
    strike: int
    option_type: OptionSide
    exchange_segment: str
    instrument: str
    trading_symbol: str = ""
    lot_size: int | None = None
    last_price: float | None = None


@dataclass(frozen=True)
class SignalEvent:
    signal_type: SignalType
    timestamp: datetime
    underlying_price: float
    details: dict[str, Any]


@dataclass(frozen=True)
class OrderIntent:
    correlation_id: str
    transaction_type: Literal["BUY", "SELL"]
    contract: OptionContract
    quantity: int
    order_type: str = "MARKET"
    product_type: str = "INTRADAY"
    validity: str = "DAY"
    price: float = 0.0
    trigger_price: float = 0.0
    remarks: str = ""


@dataclass(frozen=True)
class OrderRecord:
    correlation_id: str
    order_id: str
    status: str
    transaction_type: str
    security_id: str
    exchange_segment: str
    quantity: int
    price: float
    raw: dict[str, Any] = field(default_factory=dict, repr=False)


@dataclass(frozen=True)
class FillRecord:
    correlation_id: str
    order_id: str
    timestamp: datetime
    quantity: int
    average_price: float
    raw: dict[str, Any] = field(default_factory=dict, repr=False)


@dataclass(frozen=True)
class HistoricalSeries:
    timestamps: list[datetime]
    open: list[float]
    high: list[float]
    low: list[float]
    close: list[float]
    volume: list[float]
    open_interest: list[float] | None = None
    extra: dict[str, list[float]] = field(default_factory=dict)

    def to_candles(self, source: str) -> list[Candle]:
        candles: list[Candle] = []
        for index, timestamp in enumerate(self.timestamps):
            candles.append(
                Candle(
                    timestamp=timestamp,
                    open=self.open[index],
                    high=self.high[index],
                    low=self.low[index],
                    close=self.close[index],
                    volume=self.volume[index],
                    open_interest=self.open_interest[index] if self.open_interest else None,
                    source=source,
                )
            )
        return candles


@dataclass(frozen=True)
class BacktestTrade:
    entry_time: datetime
    exit_time: datetime
    direction: Direction
    underlying_entry: float
    underlying_exit: float
    underlying_pnl_points: float
    strike: int | None
    option_type: OptionSide | None
    expiry: str | None
    option_entry_price: float | None
    option_exit_price: float | None
    option_pnl_points: float | None
    reason: str


@dataclass(frozen=True)
class BacktestResult:
    trades: list[BacktestTrade]
    signals: list[SignalEvent]
    equity_curve: list[dict[str, Any]]
    metadata: dict[str, Any]
    bars: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class RunHealth:
    ok: bool
    checks: list[dict[str, Any]]


def dataclass_to_dict(value: Any) -> dict[str, Any]:
    return asdict(value)
