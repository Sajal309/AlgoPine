from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


Language = Literal["python", "pine"]
Segment = Literal["INDEX", "EQUITY", "OPTION"]
Timeframe = Literal["1m", "3m", "5m", "15m", "30m", "45m", "1h", "1d"]


class InputField(BaseModel):
    name: str
    label: str
    type: Literal["int", "float", "bool", "string"]
    default: int | float | bool | str
    description: str | None = None
    options: list[str] = Field(default_factory=list)


class StrategyRecord(BaseModel):
    id: str
    name: str
    description: str = ""
    language: Language
    created_at: datetime
    latest_version_id: str | None = None
    latest_version_number: int | None = None


class CreateStrategyPayload(BaseModel):
    name: str
    description: str = ""
    language: Language
    initial_source: str | None = None


class StrategyVersionRecord(BaseModel):
    id: str
    strategy_id: str
    version: int
    source: str
    source_hash: str
    input_schema: list[InputField] = Field(default_factory=list)
    default_inputs: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class InstrumentSummary(BaseModel):
    symbol: str
    segment: Segment
    label: str
    exchange: str = "NSE"
    metadata: dict[str, Any] = Field(default_factory=dict)


class InstrumentSelection(BaseModel):
    symbol: str
    segment: Segment
    exchange: str = "NSE"
    benchmark_symbol: str | None = None


class OptionLegRequest(BaseModel):
    id: str
    side: Literal["buy", "sell"]
    option_type: Literal["CE", "PE"]
    quantity: int = 1
    strike_selector: Literal["atm", "manual"] = "atm"
    strike_offset_steps: int = 0
    manual_strike: float | None = None
    expiry_selector: Literal["current_week", "next_week", "current_month"] = "current_week"


class ExecutionSettings(BaseModel):
    initial_capital: float = 1_000_000.0
    order_size_pct: float = 100.0
    commission_per_trade: float = 0.0
    currency: str = "INR"


class RobustnessSettings(BaseModel):
    parameter_sensitivity: bool = True
    walk_forward: bool = True
    monte_carlo: bool = True
    return_distribution: bool = True
    monte_carlo_iterations: int = 250
    walk_forward_folds: int = 3


class BacktestRequest(BaseModel):
    strategy_version_id: str
    language: Language
    instrument: InstrumentSelection
    timeframe: Timeframe
    start_date: date
    end_date: date
    input_values: dict[str, Any] = Field(default_factory=dict)
    execution_settings: ExecutionSettings = Field(default_factory=ExecutionSettings)
    option_legs: list[OptionLegRequest] = Field(default_factory=list)
    robustness_settings: RobustnessSettings = Field(default_factory=RobustnessSettings)


class LayoutPayload(BaseModel):
    strategy_id: str
    active_tester_tab: Literal["Overview", "Metrics", "List of trades", "Robustness"] = "Overview"
    symbol: str | None = None
    segment: Segment | None = None
    timeframe: Timeframe | None = None
    start_date: date | None = None
    end_date: date | None = None
    input_values: dict[str, Any] = Field(default_factory=dict)


class BacktestBundle(BaseModel):
    id: str
    run_context: dict[str, Any]
    strategy_snapshot: dict[str, Any]
    headline_metrics: dict[str, Any]
    detailed_metrics: dict[str, Any]
    analytics_series: dict[str, Any]
    robustness_report: dict[str, Any] = Field(default_factory=dict)
    trade_ledger: list[dict[str, Any]]
    chart_payload: dict[str, Any]
    created_at: datetime


class BacktestRunSummary(BaseModel):
    id: str
    strategy_id: str
    strategy_name: str
    strategy_version_id: str
    language: Language
    symbol: str
    segment: Segment
    timeframe: Timeframe
    start_date: date
    end_date: date
    total_pnl_amount: float = 0.0
    total_trades: int = 0
    profit_factor: float = 0.0
    created_at: datetime
