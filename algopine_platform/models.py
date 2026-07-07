from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


Language = Literal["python", "pine"]
Segment = Literal["INDEX", "EQUITY", "OPTION", "MULTI_FACTOR_500"]
Timeframe = Literal["1m", "3m", "5m", "15m", "30m", "45m", "1h", "1d"]
IndicatorEngine = Literal["local_pine_subset", "tradingview_remote"]
IndicatorSourceType = Literal["source_visible", "tradingview_builtin", "tradingview_protected", "tradingview_invite_only"]
ChartMode = Literal["algopine_local_chart", "tradingview_linked_chart"]
StrategyEngine = Literal["local_pine_subset", "local_pine_advanced", "local_python_native", "tradingview_remote"]
StrategySourceClass = Literal["subset", "advanced_liquidity_mtf", "remote_only"]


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
    family_id: str | None = None
    paired_strategy_id: str | None = None
    auto_generated: bool = False
    created_at: datetime
    latest_version_id: str | None = None
    latest_version_number: int | None = None
    strategy_engine: StrategyEngine | None = None
    source_class: StrategySourceClass | None = None
    pine_runnable: bool = True
    python_runnable: bool = True
    tradingview_runnable: bool = False
    preferred_engine: StrategyEngine | None = None
    compatibility_issues: list[str] = Field(default_factory=list)


class CreateStrategyPayload(BaseModel):
    name: str
    description: str = ""
    language: Language
    initial_source: str | None = None
    generate_alternate: bool = True


class CreateStrategyResponse(BaseModel):
    strategy: StrategyRecord
    alternate_strategy: StrategyRecord | None = None
    alternate_generated: bool = False
    alternate_error: str | None = None


class EnsureAlternateStrategyResponse(BaseModel):
    strategy: StrategyRecord
    generated: bool = False
    strategy_version: "StrategyVersionRecord | None" = None


class StrategyVersionRecord(BaseModel):
    id: str
    strategy_id: str
    version: int
    source: str
    source_hash: str
    input_schema: list[InputField] = Field(default_factory=list)
    default_inputs: dict[str, Any] = Field(default_factory=dict)
    strategy_engine: StrategyEngine = "local_python_native"
    source_class: StrategySourceClass = "subset"
    pine_runnable: bool = True
    python_runnable: bool = True
    tradingview_runnable: bool = False
    preferred_engine: StrategyEngine = "local_python_native"
    compatibility_issues: list[str] = Field(default_factory=list)
    created_at: datetime


class IndicatorRecord(BaseModel):
    id: str
    name: str
    description: str = ""
    language: Literal["pine"]
    engine: IndicatorEngine = "local_pine_subset"
    source_type: IndicatorSourceType = "source_visible"
    display_name: str | None = None
    tradingview_name: str | None = None
    tradingview_symbol: str | None = None
    is_local_runnable: bool = True
    is_tradingview_runnable: bool = True
    created_at: datetime
    latest_version_id: str | None = None
    latest_version_number: int | None = None


class CreateIndicatorPayload(BaseModel):
    name: str
    description: str = ""
    initial_source: str | None = None
    source_type: IndicatorSourceType = "source_visible"
    tradingview_name: str | None = None


class IndicatorInstanceRecord(BaseModel):
    id: str
    strategy_id: str
    indicator_id: str
    indicator_version_id: str | None = None
    display_name: str
    engine: IndicatorEngine
    source_type: IndicatorSourceType
    input_values: dict[str, Any] = Field(default_factory=dict)
    style_values: dict[str, Any] = Field(default_factory=dict)
    visibility_values: dict[str, Any] = Field(default_factory=dict)
    timeframe_override: str | None = None
    wait_for_timeframe_closes: bool = False
    remote_binding_id: str | None = None
    layout_order: int = 0
    last_synced_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class IndicatorInstanceCreatePayload(BaseModel):
    strategy_id: str
    indicator_id: str
    display_name: str | None = None
    indicator_version_id: str | None = None
    layout_order: int = 0


class IndicatorInstanceSettingsPayload(BaseModel):
    input_values: dict[str, Any] = Field(default_factory=dict)
    style_values: dict[str, Any] = Field(default_factory=dict)
    visibility_values: dict[str, Any] = Field(default_factory=dict)
    timeframe_override: str | None = None
    wait_for_timeframe_closes: bool = False


class TradingViewSessionStatus(BaseModel):
    status: Literal["not_started", "running", "stopped", "unavailable"] = "not_started"
    browser_name: str | None = None
    profile_dir: str | None = None
    chart_url: str | None = None
    widget_url: str | None = None
    pid: int | None = None


class TradingViewIndicatorSearchResult(BaseModel):
    id: str
    name: str
    display_name: str
    engine: IndicatorEngine
    source_type: IndicatorSourceType
    is_local_runnable: bool = False
    is_tradingview_runnable: bool = True
    tradingview_name: str | None = None
    indicator_id: str | None = None


class TradingViewIndicatorApplyPayload(BaseModel):
    strategy_id: str
    name: str
    display_name: str | None = None
    source_type: IndicatorSourceType = "tradingview_protected"
    source: str | None = None
    indicator_id: str | None = None
    tradingview_name: str | None = None


class ChartinkWebhookPayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    stocks: str | list[str] = ""
    trigger_prices: str | None = None
    triggered_at: str | None = None
    scan_name: str | None = None
    scan_url: str | None = None
    alert_name: str | None = None
    webhook_url: str | None = None


class ChartinkWatchlistState(BaseModel):
    slug: str
    watchlist_name: str
    screener_url: str | None = None
    txt_path: str
    symbols: list[str] = Field(default_factory=list)
    symbol_count: int = 0
    desired_revision: int = 0
    applied_revision: int = 0
    applied_symbols: list[str] = Field(default_factory=list)
    raw_symbols: list[str] = Field(default_factory=list)
    latest_alert_symbols: list[str] = Field(default_factory=list)
    latest_alert_symbol_count: int = 0
    window_started_at: datetime | None = None
    window_expires_at: datetime | None = None
    alert_count_in_window: int = 0
    updated_at: datetime
    last_payload: dict[str, Any] = Field(default_factory=dict)
    reconcile_status: Literal["idle", "pending", "applying", "synced", "blocked", "degraded"] = "idle"
    reconcile_requested_at: datetime | None = None
    last_attempt_at: datetime | None = None
    last_success_at: datetime | None = None
    last_error: str | None = None
    consecutive_failures: int = 0
    worker_owner: str | None = None
    runner_mode: str | None = None
    regime_status: str | None = None
    regime_allowed: bool | None = None
    regime_blocked_reason: str | None = None
    last_regime_checked_at: datetime | None = None
    tradingview_sync_status: Literal["not_configured", "pending", "synced", "blocked", "failed"] = "not_configured"
    tradingview_sync_detail: str | None = None


class LocalTunnelStatus(BaseModel):
    status: Literal["not_started", "running", "stopped", "unavailable", "error"] = "not_started"
    provider: str = "ngrok"
    local_url: str = "http://127.0.0.1:8000"
    public_url: str | None = None
    pid: int | None = None
    started_at: datetime | None = None
    detail: str | None = None
    webhook_urls: dict[str, str] = Field(default_factory=dict)


class ChartinkWorkerStatus(BaseModel):
    status: Literal["running", "stopped", "stale", "unavailable"] = "stopped"
    pid: int | None = None
    owner: str | None = None
    heartbeat_at: datetime | None = None
    current_slug: str | None = None
    current_stage: str | None = None
    active_regime: str | None = None
    queued_slugs: list[str] = Field(default_factory=list)
    last_success_at: datetime | None = None
    last_error: str | None = None
    detail: str | None = None


class ChartinkRuntimeControl(BaseModel):
    mode: Literal["auto", "manual_on", "manual_off"] = "auto"
    enabled: bool = False
    market_open: bool = False
    autostart_allowed: bool = False
    updated_at: datetime | None = None
    detail: str | None = None


class ManagedAlertSummary(BaseModel):
    configured: bool = True
    status: Literal["ok", "degraded", "disabled"] = "ok"
    degraded: bool = False
    total: int = 0
    active: int = 0
    pending_create: int = 0
    hold_open_trade: int = 0
    pending_delete: int = 0
    deleted: int = 0
    failed: int = 0
    last_error: str | None = None
    vwap_regime: dict[str, Any] | None = None
    regime_blocked_long: int = 0
    regime_blocked_short: int = 0
    regime_blocked_neutral: int = 0
    regime_blocked_unavailable: int = 0


class ManagedAlertRecord(BaseModel):
    slug: str
    symbol: str
    direction: Literal["long", "short"]
    strategy_name: str
    strategy_hash: str
    capital_per_trade: float
    alert_id: str | None = None
    alert_name: str
    status: Literal["pending_create", "active", "hold_open_trade", "pending_delete", "deleted", "failed"] = "pending_create"
    desired_present: bool = True
    last_created_at: datetime | None = None
    last_checked_at: datetime | None = None
    last_error: str | None = None


class ManagedAlertConfigPayload(BaseModel):
    enabled: bool
    config_path: str
    dhan_webhook_url_configured: bool
    variants: dict[str, dict[str, Any]]


class DailyReportSummary(BaseModel):
    date: date
    status: Literal["complete", "partial", "failed"]
    root_path: str
    files: dict[str, str] = Field(default_factory=dict)
    metrics: dict[str, Any] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)


class ChartDataset(BaseModel):
    id: str
    name: str
    symbol_hint: str = ""
    timeframe: Timeframe
    bar_count: int
    created_at: datetime
    file_path: str


class YahooDatasetRequest(BaseModel):
    symbol: str
    period: str = "max"
    interval: Literal["1m", "5m", "15m", "30m", "1h", "1d"] = "1d"
    name: str | None = None


class DhanDataApiCredentialsPayload(BaseModel):
    client_id: str | None = None
    access_token: str


class DhanDataApiCredentialsStatus(BaseModel):
    configured: bool = False
    client_id: str | None = None
    updated_at: datetime | None = None


class DhanDatasetRequest(BaseModel):
    security_id: str
    exchange_segment: str = "NSE_EQ"
    instrument: str = "EQUITY"
    interval: Literal["1", "5", "15", "25", "60", "1d"] = "1d"
    from_date: date
    to_date: date
    oi: bool = False
    name: str | None = None
    access_token: str | None = None
    client_id: str | None = None
    use_saved_credentials: bool = True


class TradingViewRuntimeStatus(BaseModel):
    status: Literal["running", "stopped", "unavailable", "degraded"] = "stopped"
    pid: int | None = None
    window_title: str | None = None
    accessibility_ready: bool = False
    detail: str | None = None


class ChartinkRuntimeStatus(BaseModel):
    backend_status: Literal["running"] = "running"
    control: ChartinkRuntimeControl = Field(default_factory=ChartinkRuntimeControl)
    worker: ChartinkWorkerStatus
    tradingview: TradingViewRuntimeStatus
    tunnel: LocalTunnelStatus
    pending_watchlists: int = 0
    degraded_watchlists: int = 0
    synced_watchlists: int = 0
    managed_alerts: ManagedAlertSummary = Field(default_factory=ManagedAlertSummary)


class IndicatorVersionRecord(BaseModel):
    id: str
    indicator_id: str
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
    order_size_value: float = 100.0
    order_size_type: Literal["percent_of_equity", "contracts", "cash"] = "percent_of_equity"
    commission_value: float = 0.0
    commission_type: Literal["percent_of_value", "cash_per_contract", "cash_per_order"] = "percent_of_value"
    slippage: int = 0
    pyramiding: int = 0
    margin_long: float = 100.0
    margin_short: float = 100.0
    recalculate_after_order_filled: bool = False
    recalculate_on_every_tick: bool = False
    use_bar_magnifier: bool = False
    verify_price_for_limit_orders: int = 0
    currency: str = "INR"

    # Backward compatibility fallbacks
    order_size_pct: float | None = None
    commission_per_trade: float | None = None
    transaction_cost_percent: float | None = None


class RobustnessSettings(BaseModel):
    parameter_sensitivity: bool = True
    walk_forward: bool = True
    monte_carlo: bool = True
    return_distribution: bool = True
    monte_carlo_iterations: int = 250
    walk_forward_folds: int = 3
    walk_forward_train_months: int = 12
    walk_forward_test_months: int = 3


class BacktestRequest(BaseModel):
    strategy_version_id: str
    language: Language
    engine: Literal["auto", "local", "tradingview_remote"] = "auto"
    instrument: InstrumentSelection
    timeframe: Timeframe
    start_date: date
    end_date: date
    input_values: dict[str, Any] = Field(default_factory=dict)
    indicator_version_ids: list[str] = Field(default_factory=list)
    indicator_input_values: dict[str, dict[str, Any]] = Field(default_factory=dict)
    indicator_instance_ids: list[str] = Field(default_factory=list)
    execution_settings: ExecutionSettings = Field(default_factory=ExecutionSettings)
    option_legs: list[OptionLegRequest] = Field(default_factory=list)
    robustness_settings: RobustnessSettings = Field(default_factory=RobustnessSettings)
    run_both_versions: bool = False
    generate_alternate_if_missing: bool = True
    data_source: Literal["yahoo_finance", "dhan_data_api", "manual_dataset", "built_in"] = "yahoo_finance"
    dataset_id: str | None = None
    yahoo_symbol: str | None = None
    yahoo_period: str = "max"
    dhan_security_id: str | None = None
    dhan_exchange_segment: str = "NSE_EQ"
    dhan_instrument: str = "EQUITY"
    dhan_oi: bool = False
    dhan_use_saved_credentials: bool = True


class CompareBacktestResult(BaseModel):
    primary_bundle: BacktestBundle
    alternate_bundle: BacktestBundle
    alternate_strategy: StrategyRecord
    generated_alternate: bool = False
    comparison: dict[str, Any] = Field(default_factory=dict)


class LayoutPayload(BaseModel):
    strategy_id: str
    active_tester_tab: Literal["Overview", "Metrics", "List of trades", "Robustness", "Comparison"] = "Overview"
    symbol: str | None = None
    segment: Segment | None = None
    timeframe: Timeframe | None = None
    start_date: date | None = None
    end_date: date | None = None
    input_values: dict[str, Any] = Field(default_factory=dict)
    indicator_version_ids: list[str] = Field(default_factory=list)
    indicator_input_values: dict[str, dict[str, Any]] = Field(default_factory=dict)
    indicator_instance_ids: list[str] = Field(default_factory=list)
    chart_mode: ChartMode = "algopine_local_chart"
    execution_settings: ExecutionSettings = Field(default_factory=ExecutionSettings)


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


class WatchlistRecord(BaseModel):
    id: str
    name: str
    symbols: list[str] = Field(default_factory=list)
    source: str = "manual"  # 'manual' | 'tradingview_import'
    created_at: datetime
    updated_at: datetime


class CreateWatchlistPayload(BaseModel):
    name: str
    symbols: list[str] = Field(default_factory=list)


class UpdateWatchlistPayload(BaseModel):
    name: str | None = None
    symbols: list[str] | None = None


class WatchlistQuoteItem(BaseModel):
    symbol: str
    last: float | None = None
    change: float | None = None
    change_percent: float | None = None
    error: str | None = None


class CalculateIndicatorsRequest(BaseModel):
    candles: list[dict[str, Any]]
    indicator_instance_ids: list[str]
