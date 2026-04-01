from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class UnderlyingSpec:
    symbol: str
    strike_step: int
    exchange: str
    lot_size: int
    weekly_expiry_weekday: int | None = None


@dataclass(frozen=True)
class TradingViewRow:
    trade_no: int
    type: str
    timestamp: datetime
    signal: str
    price_inr: float
    position_size_qty: int
    position_size_value: float
    net_pnl_inr: float
    net_pnl_pct: float
    favorable_excursion_inr: float
    favorable_excursion_pct: float
    adverse_excursion_inr: float
    adverse_excursion_pct: float
    cumulative_pnl_inr: float
    cumulative_pnl_pct: float
    raw: dict[str, str]


@dataclass(frozen=True)
class NormalizedTrade:
    trade_no: int
    underlying: str
    direction: str
    option_side: str
    entry_time: datetime
    exit_time: datetime
    entry_spot_price: float
    exit_spot_price: float
    quantity: int
    entry_row: TradingViewRow
    exit_row: TradingViewRow


@dataclass(frozen=True)
class ResolvedInstrument:
    exchange: str
    segment: str
    symbol: str
    name: str
    expiry: str
    strike_price: int
    option_type: str
    underlying_symbol: str
    contract_size: int
    tick_size: float
    resolution_method: str
    source_query: str
    raw: dict[str, Any] = field(repr=False)


@dataclass(frozen=True)
class Candle:
    date_str: str
    open: float
    high: float
    low: float
    close: float
    volume: float | None = None
    open_interest: float | None = None


@dataclass(frozen=True)
class ExtractedOptionTrade:
    trade: NormalizedTrade
    contract: ResolvedInstrument
    chart_interval: str
    entry_candle: Candle
    exit_candle: Candle
    option_entry_price: float
    option_exit_price: float
    option_points_captured: float
    option_points_mfe: float
    option_points_mae: float
    option_pnl_per_unit: float
    option_gross_pnl: float
    option_profitable: bool
    notes: str = ""


@dataclass(frozen=True)
class TradeException:
    trade_no: int
    underlying: str
    entry_time: datetime
    direction: str
    option_side: str
    requested_strike: int
    stage: str
    reason: str
    details: str = ""


@dataclass(frozen=True)
class RunResult:
    output_path: Path
    exceptions_path: Path
    total_trades: int
    successful_trades: int
    exception_count: int
