from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time
from typing import Any, Literal


MarketRegimeLabel = Literal["strong", "neutral", "weak"]
SetupType = Literal["inside_day", "ema_compression", "potent_day"]
SignalType = Literal["candidate", "entry", "partial_exit", "exit", "skip", "regime"]
RunMode = Literal["scan", "backtest", "paper"]


@dataclass(frozen=True)
class SessionWindow:
    start: time
    end: time

    def contains(self, timestamp: datetime) -> bool:
        current = timestamp.timetz().replace(tzinfo=None)
        return self.start <= current <= self.end

    def contains_time(self, value: time) -> bool:
        return self.start <= value <= self.end

    def label(self) -> str:
        return f"{self.start.strftime('%H%M')}-{self.end.strftime('%H%M')}"


@dataclass(frozen=True)
class Tick:
    timestamp: datetime
    price: float
    security_id: str
    exchange_segment: str
    volume: float = 0.0


@dataclass(frozen=True)
class Candle:
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float
    symbol: str
    source: str = ""

    @property
    def trade_date(self) -> date:
        return self.timestamp.date()


@dataclass(frozen=True)
class Instrument:
    trading_symbol: str
    security_id: str
    exchange_segment: str
    instrument: str
    series: str
    company_name: str


@dataclass(frozen=True)
class UniverseMember:
    company_name: str
    industry: str
    symbol: str
    series: str
    isin_code: str
    security_id: str
    exchange_segment: str
    instrument: str


@dataclass(frozen=True)
class MarketRegime:
    label: MarketRegimeLabel
    risk_multiplier: float
    benchmark_close: float
    dma20: float
    dma50: float


@dataclass(frozen=True)
class ScanCandidate:
    scan_date: date
    execution_date: date
    symbol: str
    company_name: str
    industry: str
    security_id: str
    exchange_segment: str
    instrument: str
    setup_type: SetupType
    score: float
    rs20: float
    rs60: float
    relative_volume: float
    trigger_price: float
    structural_stop: float
    previous_high: float
    previous_low: float
    setup_close: float
    regime: MarketRegimeLabel
    risk_multiplier: float
    notes: dict[str, Any] = field(default_factory=dict)


@dataclass
class PositionState:
    symbol: str
    company_name: str
    industry: str
    security_id: str
    exchange_segment: str
    instrument: str
    setup_type: SetupType
    correlation_id: str
    entry_scan_date: date
    entry_time: datetime
    entry_price: float
    quantity: int
    remaining_quantity: int
    initial_stop: float
    active_stop: float
    target_price: float
    entry_reason: str
    planned_risk_amount: float
    actual_risk_amount: float
    risk_utilization: float
    partial_exit_price: float | None = None
    partial_exit_quantity: int = 0
    partial_exit_time: datetime | None = None
    exit_price: float | None = None
    exit_time: datetime | None = None
    exit_reason: str | None = None
    gross_realized_pnl: float = 0.0
    transaction_costs: float = 0.0
    realized_pnl: float = 0.0


@dataclass(frozen=True)
class SignalEvent:
    signal_type: SignalType
    timestamp: datetime
    symbol: str
    price: float
    details: dict[str, Any]


@dataclass(frozen=True)
class PaperOrder:
    order_id: str
    correlation_id: str
    symbol: str
    side: str
    quantity: int
    status: str
    price: float
    created_at: datetime
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PaperFill:
    order_id: str
    correlation_id: str
    symbol: str
    quantity: int
    price: float
    filled_at: datetime
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class BacktestTrade:
    symbol: str
    company_name: str
    industry: str
    setup_type: SetupType
    entry_time: datetime
    exit_time: datetime
    entry_price: float
    exit_price: float
    quantity: int
    partial_exit_price: float | None
    partial_exit_quantity: int
    gross_pnl: float
    transaction_costs: float
    realized_pnl: float
    realized_r: float
    actual_risk_amount: float
    risk_utilization: float
    reason: str


@dataclass(frozen=True)
class BacktestResult:
    trades: list[BacktestTrade]
    signals: list[SignalEvent]
    equity_curve: list[dict[str, Any]]
    daily_pnl: list[dict[str, Any]]
    candidates: list[dict[str, Any]]
    metadata: dict[str, Any]


def dataclass_to_dict(value: Any) -> dict[str, Any]:
    return asdict(value)
