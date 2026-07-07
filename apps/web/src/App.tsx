import { useEffect, useMemo, useRef, useState } from "react";

import { ChartView } from "./components/ChartView";
import { DatasetUploader } from "./components/DatasetUploader";
import { DhanTradesDashboard } from "./components/DhanTradesDashboard";
import { MetricTable } from "./components/MetricTable";
import { RobustnessPanel } from "./components/RobustnessPanel";
import { WatchlistPanel } from "./components/WatchlistPanel";
import {
  api,
  BacktestBundle,
  BacktestRunSummary,
  ChartDataset,
  ChartMode,
  CompareBacktestResponse,
  DhanDataApiCredentialsStatus,
  IndicatorEngine,
  IndicatorInstance,
  IndicatorRecord,
  IndicatorVersion,
  IndicatorSourceType,
  InputField,
  Language,
  Segment,
  StrategyRecord,
  StrategyVersion,
  Timeframe,
  TradingViewIndicatorSearchResult,
  TradingViewSessionStatus,
} from "./lib/api";

const TIMEFRAMES: Timeframe[] = ["1m", "3m", "5m", "15m", "30m", "45m", "1h", "1d"];
const YAHOO_TIMEFRAMES: Timeframe[] = ["1m", "5m", "15m", "30m", "1h", "1d"];
const DHAN_TIMEFRAMES: Timeframe[] = ["1m", "5m", "15m", "1h", "1d"];
const YAHOO_PERIODS = [
  { value: "selected_dates", label: "Selected dates" },
  { value: "max", label: "Max available" },
  { value: "1d", label: "1 day" },
  { value: "5d", label: "5 days" },
  { value: "1mo", label: "1 month" },
  { value: "3mo", label: "3 months" },
  { value: "6mo", label: "6 months" },
  { value: "1y", label: "1 year" },
  { value: "2y", label: "2 years" },
  { value: "5y", label: "5 years" },
  { value: "10y", label: "10 years" },
  { value: "ytd", label: "Year to date" },
];

type BacktestDataSource = "yahoo_finance" | "dhan_data_api" | "manual_dataset";

const DEFAULT_EXECUTION_SETTINGS = {
  initial_capital: 100000,
  order_size_value: 95,
  order_size_type: "percent_of_equity" as "percent_of_equity" | "contracts" | "cash",
  commission_value: 41,
  commission_type: "cash_per_order" as "percent_of_value" | "cash_per_contract" | "cash_per_order",
  slippage: 2,
  pyramiding: 0,
  margin_long: 100,
  margin_short: 100,
  recalculate_after_order_filled: false,
  recalculate_on_every_tick: false,
  use_bar_magnifier: true,
  verify_price_for_limit_orders: 0,
  currency: "INR",
};

const DEFAULT_DATES = {
  INDEX: { start: "2026-05-05", end: "2026-06-05" },
  EQUITY: { start: "2026-05-05", end: "2026-06-05" },
  OPTION: { start: "2026-05-05", end: "2026-06-05" },
  MULTI_FACTOR_500: { start: "2026-05-05", end: "2026-06-05" },
};

const DEFAULT_YAHOO_SYMBOLS: Record<Segment, string> = {
  INDEX: "^NSEI",
  EQUITY: "RELIANCE.NS",
  OPTION: "^NSEI",
  MULTI_FACTOR_500: "NSE:ARIHANTCAP",
};

function normalizeYahooSymbol(value: string | undefined, segment: Segment): string {
  const raw = (value ?? "").trim();
  if (!raw) {
    return DEFAULT_YAHOO_SYMBOLS[segment];
  }
  const upper = raw.toUpperCase();
  if (upper === "NIFTY" || upper === "NIFTY50") {
    return "^NSEI";
  }
  if (upper === "BANKNIFTY" || upper === "NIFTYBANK") {
    return "^NSEBANK";
  }
  return raw;
}

function normalizeYahooDateRange(
  start: string | undefined,
  end: string | undefined,
  defaults: { start: string; end: string },
): { start: string; end: string } {
  if (!start || !end || start > end) {
    return defaults;
  }
  return { start, end };
}

function yahooCoverageNote(timeframe: Timeframe, symbol: string, period: string): string {
  const cleanedSymbol = symbol.trim() || "this symbol";
  const periodText = period === "selected_dates" ? "the selected dates" : `Yahoo period=${period}`;
  if (timeframe === "1d") {
    return `Daily Yahoo history uses ${periodText}; coverage still depends on ${cleanedSymbol}'s Yahoo listing history. Some NSE symbols start later than others.`;
  }
  if (timeframe === "1m") {
    return `Yahoo 1m uses ${periodText}, but it is short-retention intraday data. Use daily data or upload a manual dataset for older backtests.`;
  }
  return `Yahoo intraday uses ${periodText}, but intraday history is limited to recent data, documented by yfinance as the last 60 days. Use daily data or upload a manual dataset for older windows.`;
}

const DEFAULT_OPTION_LEGS = [
  { id: "long-ce", side: "buy", option_type: "CE", quantity: 1 },
  { id: "short-pe", side: "sell", option_type: "PE", quantity: 1 },
];

const PINE_CREATION_TEMPLATE = `//@version=5
strategy("My Strategy", overlay=true)

fast = input.int(9, "Fast EMA")
slow = input.int(21, "Slow EMA")

fast_ma = ta.ema(close, fast)
slow_ma = ta.ema(close, slow)

longCondition = ta.crossover(fast_ma, slow_ma)
shortCondition = ta.crossunder(fast_ma, slow_ma)

if longCondition
    strategy.entry("Long", strategy.long)

if shortCondition
    strategy.entry("Short", strategy.short)
`;

const PYTHON_CREATION_TEMPLATE = `from algopine_platform.models import InputField
from algopine_platform.runtime_api import StrategyDefinition, ema, crossover, crossunder


def build_strategy():
    schema = [
        InputField(name="fast", label="Fast EMA", type="int", default=9),
        InputField(name="slow", label="Slow EMA", type="int", default=21),
    ]

    def run(bars, params):
        closes = [bar.close for bar in bars]
        fast = ema(closes, int(params["fast"]))
        slow = ema(closes, int(params["slow"]))
        return {
            "indicator_series": [
                {"id": "fast", "label": "Fast EMA", "color": "#22ab94", "values": fast},
                {"id": "slow", "label": "Slow EMA", "color": "#2962ff", "values": slow},
            ],
            "long_entries": crossover(fast, slow),
            "long_exits": crossunder(fast, slow),
            "short_entries": crossunder(fast, slow),
            "short_exits": crossover(fast, slow),
            "annotations": [],
        }

    return StrategyDefinition(
        name="My Strategy",
        description="Custom user strategy.",
        input_schema=schema,
        run=run,
    )
`;

const DEFAULT_ROBUSTNESS_SETTINGS = {
  parameter_sensitivity: true,
  walk_forward: true,
  monte_carlo: true,
  return_distribution: true,
  monte_carlo_iterations: 250,
  walk_forward_folds: 3,
  walk_forward_train_months: 12,
  walk_forward_test_months: 3,
};

type TesterTab = "Overview" | "Metrics" | "List of trades" | "Robustness" | "Comparison";
type SidebarSectionKey = "addStrategy" | "savedStrategies" | "runSetup" | "indicators" | "advancedSettings" | "datasets" | "recentRuns";
type WorkspaceMode = "strategy" | "dhan";

const numberFormatter = new Intl.NumberFormat("en-IN", {
  maximumFractionDigits: 2,
});

const shortDateFormatter = new Intl.DateTimeFormat("en-IN", {
  day: "2-digit",
  month: "short",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
});

function formatMetricValue(value: unknown): string {
  if (typeof value === "number") {
    return numberFormatter.format(value);
  }
  return String(value);
}

function formatSignedMetric(value: number): string {
  return `${value > 0 ? "+" : ""}${numberFormatter.format(value)}`;
}

function formatLabel(value: string): string {
  return value.replaceAll("_", " ");
}

function compactHeadlineLabel(key: string): string {
  const labels: Record<string, string> = {
    total_pnl_amount: "P&L",
    total_pnl_percent: "P&L %",
    max_equity_drawdown_amount: "Max DD",
    max_equity_drawdown_percent: "Max DD %",
    total_trades: "Trades",
    profitable_trades_count: "Wins",
    profitable_trades_percent: "Win %",
    profit_factor: "PF",
  };
  return labels[key] ?? formatLabel(key);
}

function formatCellValue(value: unknown): string {
  if (typeof value === "number") {
    return numberFormatter.format(value);
  }
  if (typeof value === "boolean") {
    return value ? "On" : "Off";
  }
  if (value === null || value === undefined || value === "") {
    return "n/a";
  }
  return String(value);
}

function asNumeric(value: unknown): number | null {
  if (typeof value === "number" && Number.isFinite(value)) {
    return value;
  }
  if (typeof value === "string" && value.trim()) {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
}

function asRecords(value: unknown): Array<Record<string, unknown>> {
  return Array.isArray(value)
    ? value.filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === "object" && !Array.isArray(item))
    : [];
}

function formatTradeTimestamp(value: unknown): string {
  const raw = String(value ?? "");
  const parsed = new Date(raw);
  if (Number.isNaN(parsed.getTime())) {
    return raw.replace("T", " ");
  }
  return shortDateFormatter.format(parsed);
}

function defaultCreationSource(language: Language): string {
  return language === "pine" ? PINE_CREATION_TEMPLATE : PYTHON_CREATION_TEMPLATE;
}

function languageBadgeLabel(language: Language): string {
  return language === "pine" ? "Pine" : "Python";
}

function languageBadgeIcon(language: Language): string {
  return language === "pine" ? "P" : "Py";
}

type StrategyAvailabilityState = "runnable" | "generate" | "remote" | "unavailable";

function getExistingStrategyAvailability(strategy: StrategyRecord | null | undefined): StrategyAvailabilityState {
  if (!strategy) {
    return "unavailable";
  }
  if (strategy.language === "pine") {
    if (strategy.preferred_engine === "tradingview_remote" || (!strategy.pine_runnable && strategy.tradingview_runnable)) {
      return "remote";
    }
    return strategy.pine_runnable ? "runnable" : "unavailable";
  }
  return strategy.python_runnable ? "runnable" : "unavailable";
}

function getFamilyLanguageAvailability(
  family: { strategies: StrategyRecord[]; primary: StrategyRecord } | null | undefined,
  language: Language,
): { state: StrategyAvailabilityState; strategy: StrategyRecord | null } {
  if (!family) {
    return { state: "unavailable", strategy: null };
  }
  const existing = family.strategies.find((item) => item.language === language) ?? null;
  if (existing) {
    return { state: getExistingStrategyAvailability(existing), strategy: existing };
  }
  const source = family.strategies.find((item) => item.language !== language) ?? family.primary ?? null;
  if (!source) {
    return { state: "unavailable", strategy: null };
  }
  if (language === "python") {
    return { state: source.python_runnable ? "generate" : "unavailable", strategy: null };
  }
  if (source.preferred_engine === "tradingview_remote" && source.tradingview_runnable) {
    return { state: "remote", strategy: null };
  }
  return { state: source.pine_runnable ? "generate" : "unavailable", strategy: null };
}

function availabilityTone(state: StrategyAvailabilityState): string {
  switch (state) {
    case "runnable":
      return "available";
    case "remote":
      return "remote";
    case "generate":
      return "generate";
    default:
      return "missing";
  }
}

function availabilityShortLabel(state: StrategyAvailabilityState): string {
  switch (state) {
    case "runnable":
      return "Run";
    case "remote":
      return "Remote";
    case "generate":
      return "Gen";
    default:
      return "N/A";
  }
}

function availabilityTitle(language: Language, state: StrategyAvailabilityState, exists: boolean): string {
  if (exists) {
    if (state === "runnable") {
      return `Open ${language} version`;
    }
    if (state === "remote") {
      return `${languageBadgeLabel(language)} is TradingView-backed`;
    }
    return `${languageBadgeLabel(language)} is unavailable`;
  }
  if (state === "generate") {
    return `Generate ${language} version`;
  }
  if (state === "remote") {
    return `${languageBadgeLabel(language)} requires TradingView remote execution`;
  }
  return `${languageBadgeLabel(language)} is unavailable for this strategy class`;
}

function indicatorEngineLabel(engine: IndicatorEngine): string {
  return engine === "tradingview_remote" ? "TV" : "Local";
}

function indicatorSourceLabel(sourceType: IndicatorSourceType): string {
  switch (sourceType) {
    case "tradingview_builtin":
      return "Built-in";
    case "tradingview_protected":
      return "Protected";
    case "tradingview_invite_only":
      return "Invite";
    default:
      return "Source";
  }
}

type IconName =
  | "plus"
  | "stack"
  | "sliders"
  | "spark"
  | "history"
  | "play"
  | "compare"
  | "chart"
  | "layers"
  | "focus"
  | "code"
  | "trash"
  | "upload"
  | "download"
  | "table"
  | "chevron";

function Icon({ name, className = "" }: { name: IconName; className?: string }) {
  const paths: Record<IconName, string[]> = {
    plus: ["M12 5v14", "M5 12h14"],
    stack: ["M12 4l8 4-8 4-8-4 8-4z", "M4 12l8 4 8-4", "M4 16l8 4 8-4"],
    sliders: ["M4 7h6", "M14 7h6", "M10 7v0", "M4 17h10", "M18 17h2", "M14 17v0"],
    spark: ["M12 3l2.5 6.5L21 12l-6.5 2.5L12 21l-2.5-6.5L3 12l6.5-2.5L12 3z"],
    history: ["M4 12a8 8 0 1 0 2.3-5.7", "M4 4v5h5"],
    play: ["M8 6l10 6-10 6z"],
    compare: ["M7 7h10", "M7 12h6", "M7 17h10", "M17 9l2-2 2 2", "M7 15l-2 2-2-2"],
    chart: ["M5 16l4-5 3 3 7-8", "M5 19h14"],
    layers: ["M12 5l8 4-8 4-8-4 8-4z", "M4 13l8 4 8-4"],
    focus: ["M9 4H4v5", "M15 4h5v5", "M20 15v5h-5", "M4 15v5h5"],
    code: ["M9 8l-4 4 4 4", "M15 8l4 4-4 4"],
    trash: ["M5 7h14", "M9 7V4h6v3", "M8 7l1 11h6l1-11"],
    upload: ["M12 16V4", "M7 9l5-5 5 5", "M5 20h14"],
    download: ["M12 4v12", "M7 11l5 5 5-5", "M5 20h14"],
    table: ["M4 5h16v14H4z", "M4 10h16", "M9 5v14", "M15 5v14"],
    chevron: ["M6 9l6 6 6-6"],
  };

  return (
    <svg className={`ui-icon ${className}`.trim()} viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round">
      {paths[name].map((path) => (
        <path key={path} d={path} />
      ))}
    </svg>
  );
}

function SectionLead({ icon, title, detail }: { icon: IconName; title: string; detail: string }) {
  return (
    <div className="section-lead">
      <span className="section-icon-shell">
        <Icon name={icon} />
      </span>
      <div>
        <h3>{title}</h3>
        <span>{detail}</span>
      </div>
    </div>
  );
}

function InfoList({
  title,
  icon,
  entries,
}: {
  title: string;
  icon: IconName;
  entries: Array<{ label: string; value: string }>;
}) {
  return (
    <div className="metric-panel">
      <div className="overview-panel-head">
        <span className="overview-panel-icon">
          <Icon name={icon} />
        </span>
        <h3>{title}</h3>
      </div>
      <div className="info-grid">
        {entries.length > 0 ? entries.map((entry) => (
          <div key={`${title}-${entry.label}`} className="info-row">
            <span>{entry.label}</span>
            <strong>{entry.value}</strong>
          </div>
        )) : (
          <div className="empty-copy">No data</div>
        )}
      </div>
    </div>
  );
}

function StatsSummaryStrip({ bundle }: { bundle: BacktestBundle | null }) {
  const headline = (bundle?.headline_metrics as Record<string, unknown> | undefined) ?? {};
  const totalTrades = formatMetricValue(headline.total_trades);
  const items = [
    {
      key: "total_pnl_amount",
      label: "Total P&L",
      value: formatSignedMetric(asNumeric(headline.total_pnl_amount) ?? 0),
      meta: `${formatMetricValue(headline.total_pnl_percent)}%`,
      tone: (asNumeric(headline.total_pnl_amount) ?? 0) >= 0 ? "profit" : "loss",
    },
    {
      key: "max_equity_drawdown_amount",
      label: "Max equity drawdown",
      value: formatMetricValue(headline.max_equity_drawdown_amount),
      meta: `${formatMetricValue(headline.max_equity_drawdown_percent)}%`,
      tone: "neutral",
    },
    {
      key: "total_trades",
      label: "Total trades",
      value: totalTrades,
      meta: "",
      tone: "neutral",
    },
    {
      key: "profitable_trades_percent",
      label: "Profitable trades",
      value: `${formatMetricValue(headline.profitable_trades_percent)}%`,
      meta: `${formatMetricValue(headline.profitable_trades_count)}/${totalTrades}`,
      tone: "neutral",
    },
    {
      key: "profit_factor",
      label: "Profit factor",
      value: formatMetricValue(headline.profit_factor),
      meta: "",
      tone: "neutral",
    },
  ];
  return (
    <div className="tv-summary-strip">
      {items.map((item) => (
        <div key={item.key} className={`tv-summary-card ${item.tone}`}>
          <span>{item.label}</span>
          <strong>{item.value}</strong>
          {item.meta ? <em>{item.meta}</em> : null}
        </div>
      ))}
    </div>
  );
}

function ExecutedTradesStrip({
  bundle,
  selectedTradeNo,
  onSelectTrade,
}: {
  bundle: BacktestBundle | null;
  selectedTradeNo: number | null;
  onSelectTrade: (tradeNo: number | null) => void;
}) {
  const trades = asRecords(bundle?.trade_ledger);
  if (trades.length === 0) {
    return (
      <div className="executed-trades-panel">
        <div className="executed-trades-head">
          <h3>Executed trades</h3>
          <span>No trades</span>
        </div>
        <div className="empty-panel">No executed trades for this run.</div>
      </div>
    );
  }

  return (
    <div className="executed-trades-panel">
      <div className="executed-trades-head">
        <h3>Executed trades</h3>
        <span>{trades.length} shown on chart</span>
        {selectedTradeNo !== null ? (
          <button type="button" onClick={() => onSelectTrade(null)}>
            Show all
          </button>
        ) : null}
      </div>
      <div className="executed-trade-strip" aria-label="Executed trades on chart">
        {trades.map((trade) => {
          const tradeNo = Number(trade.trade_no);
          const pnl = asNumeric(trade.net_pnl_amount) ?? 0;
          return (
            <button
              key={String(trade.trade_no)}
              type="button"
              className={`executed-trade-pill ${selectedTradeNo === tradeNo ? "selected" : ""} ${pnl >= 0 ? "profit" : "loss"}`}
              onClick={() => onSelectTrade(tradeNo)}
              title={`Trade ${tradeNo}: ${formatTradeTimestamp(trade.entry_timestamp)} to ${formatTradeTimestamp(trade.exit_timestamp)}`}
            >
              <span>T{tradeNo}</span>
              <strong>{formatSignedMetric(pnl)}</strong>
              <em>{formatTradeTimestamp(trade.entry_timestamp)}</em>
            </button>
          );
        })}
      </div>
    </div>
  );
}

function EquityAnalyticsPanel({ bundle }: { bundle: BacktestBundle | null }) {
  const analytics = (bundle?.analytics_series as Record<string, unknown> | undefined) ?? {};
  const detailedMetrics = (bundle?.detailed_metrics as Record<string, unknown> | undefined) ?? {};
  const allMetrics = (detailedMetrics["all"] as Record<string, unknown> | undefined) ?? {};
  const performanceMetrics = (allMetrics["performance"] as Record<string, unknown> | undefined) ?? {};
  const initialCapital = asNumeric(performanceMetrics["initial_capital"]) ?? 100000;
  const equityCurve = asRecords(analytics.equity_curve).map((point) => ({
    timestamp: String(point.timestamp ?? ""),
    cumulative: asNumeric(point.cumulative_pnl_amount) ?? 0,
  }));
  const benchmarkCurve = asRecords(analytics.benchmark_buy_hold_curve).map((point) => ({
    timestamp: String(point.timestamp ?? ""),
    pnl: ((asNumeric(point.equity_percent) ?? 0) / 100) * initialCapital,
  }));
  const tradeBars = asRecords(bundle?.trade_ledger).map((trade) => ({
    timestamp: String(trade.exit_timestamp ?? ""),
    pnl: asNumeric(trade.net_pnl_amount) ?? 0,
  }));

  if (equityCurve.length === 0) {
    return (
      <div className="tv-equity-panel">
        <div className="tv-equity-head">
          <h3>Equity chart</h3>
        </div>
        <div className="empty-panel">Run a strategy to see equity, buy &amp; hold, and trade excursion visuals.</div>
      </div>
    );
  }

  const width = 980;
  const height = 320;
  const leftPad = 12;
  const topPad = 18;
  const rightPad = 68;
  const bottomPad = 36;
  const seriesMin = Math.min(
    0,
    ...equityCurve.map((point) => point.cumulative),
    ...tradeBars.map((point) => point.pnl),
  );
  const seriesMax = Math.max(
    0,
    ...equityCurve.map((point) => point.cumulative),
    ...tradeBars.map((point) => point.pnl),
  );
  const span = Math.max(seriesMax - seriesMin, 1);
  const plotWidth = width - leftPad - rightPad;
  const plotHeight = height - topPad - bottomPad;
  const zeroY = topPad + (seriesMax / span) * plotHeight;
  const xFor = (index: number, total: number) => leftPad + (index / Math.max(total - 1, 1)) * plotWidth;
  const yFor = (value: number) => topPad + ((seriesMax - value) / span) * plotHeight;
  const equityPath = equityCurve.map((point, index) => `${index === 0 ? "M" : "L"} ${xFor(index, equityCurve.length)} ${yFor(point.cumulative)}`).join(" ");
  const equityAreaPath = `${equityPath} L ${xFor(equityCurve.length - 1, equityCurve.length)} ${zeroY} L ${xFor(0, equityCurve.length)} ${zeroY} Z`;
  const benchmarkPoints = benchmarkCurve.map((point, index) => ({
    x: xFor(index, benchmarkCurve.length),
    y: yFor(point.pnl),
  }));
  const benchmarkPath = benchmarkPoints.map((point, index) => `${index === 0 ? "M" : "L"} ${point.x} ${point.y}`).join(" ");
  const maxBarMagnitude = Math.max(...tradeBars.map((item) => Math.abs(item.pnl)), 1);
  const barWidth = Math.max(plotWidth / Math.max(tradeBars.length * 1.4, 16), 8);
  const yTicks = Array.from({ length: 5 }, (_, index) => seriesMin + ((seriesMax - seriesMin) / 4) * index).reverse();
  const xTickEvery = Math.max(Math.floor(equityCurve.length / 6), 1);
  const lastValue = equityCurve[equityCurve.length - 1]?.cumulative ?? 0;

  return (
    <div className="tv-equity-panel">
      <div className="tv-equity-head">
        <h3>Equity chart</h3>
      </div>
      <div className="tv-equity-layout">
        <div className="tv-equity-legend">
          <span className="active"><i className="legend-dot equity" />Equity</span>
          <span><i className="legend-dot benchmark" />Buy &amp; hold</span>
          <span><i className="legend-dot excursions" />Trades excursions</span>
          <span><i className="legend-dot drawdown" />Run-up / Drawdowns</span>
        </div>
        <div className="tv-equity-chart">
          <svg viewBox={`0 0 ${width} ${height}`} className="tv-equity-svg" role="img" aria-label="Equity chart">
            {yTicks.map((tick) => (
              <g key={tick}>
                <line x1={leftPad} y1={yFor(tick)} x2={width - rightPad + 4} y2={yFor(tick)} className="tv-grid-line" />
                <text x={width - rightPad + 10} y={yFor(tick) + 4} className="tv-axis-text">
                  {numberFormatter.format(tick)}
                </text>
              </g>
            ))}
            <path d={equityAreaPath} className="tv-equity-area" />
            {tradeBars.map((bar, index) => {
              const x = xFor(index, tradeBars.length) - barWidth / 2;
              const barHeight = (Math.abs(bar.pnl) / maxBarMagnitude) * Math.min(72, plotHeight * 0.34);
              const y = bar.pnl >= 0 ? zeroY - barHeight : zeroY;
              return (
                <rect
                  key={`${bar.timestamp}-${index}`}
                  x={x}
                  y={y}
                  width={barWidth}
                  height={barHeight}
                  rx={2}
                  className={bar.pnl >= 0 ? "tv-bar-profit" : "tv-bar-loss"}
                />
              );
            })}
            {benchmarkPath ? <path d={benchmarkPath} className="tv-benchmark-line" /> : null}
            <path d={equityPath} className="tv-equity-line" />
            {equityCurve.map((point, index) => (
              <circle key={`${point.timestamp}-${index}`} cx={xFor(index, equityCurve.length)} cy={yFor(point.cumulative)} r={index === equityCurve.length - 1 ? 4.5 : 2.5} className="tv-equity-point" />
            ))}
            <line x1={leftPad} y1={zeroY} x2={width - rightPad + 4} y2={zeroY} className="tv-zero-line" />
            {equityCurve.map((point, index) => (
              index % xTickEvery === 0 || index === equityCurve.length - 1 ? (
                <text key={`tick-${point.timestamp}-${index}`} x={xFor(index, equityCurve.length)} y={height - 8} textAnchor="middle" className="tv-axis-text">
                  {formatTradeTimestamp(point.timestamp).split(",")[0]}
                </text>
              ) : null
            ))}
            <g transform={`translate(${width - rightPad + 10} ${yFor(lastValue) - 12})`}>
              <rect width="62" height="24" rx="7" className={lastValue >= 0 ? "tv-last-badge profit" : "tv-last-badge loss"} />
              <text x="31" y="16" textAnchor="middle" className="tv-last-badge-text">
                {formatSignedMetric(lastValue)}
              </text>
            </g>
          </svg>
        </div>
      </div>
    </div>
  );
}

export default function App() {
  const [workspaceMode, setWorkspaceMode] = useState<WorkspaceMode>("strategy");
  const [strategies, setStrategies] = useState<StrategyRecord[]>([]);
  const [selectedStrategyId, setSelectedStrategyId] = useState<string>("");
  const [selectedStrategy, setSelectedStrategy] = useState<StrategyRecord | null>(null);
  const [version, setVersion] = useState<StrategyVersion | null>(null);
  const [indicators, setIndicators] = useState<IndicatorRecord[]>([]);
  const [indicatorInstances, setIndicatorInstances] = useState<IndicatorInstance[]>([]);
  const [indicatorVersions, setIndicatorVersions] = useState<Record<string, IndicatorVersion>>({});
  const [attachedIndicatorInstanceIds, setAttachedIndicatorInstanceIds] = useState<string[]>([]);
  const [indicatorSearchQuery, setIndicatorSearchQuery] = useState("");
  const [indicatorSearchResults, setIndicatorSearchResults] = useState<TradingViewIndicatorSearchResult[]>([]);
  const [searchingIndicators, setSearchingIndicators] = useState(false);
  const [indicatorDialogInstanceId, setIndicatorDialogInstanceId] = useState<string>("");
  const [indicatorDialogTab, setIndicatorDialogTab] = useState<"Inputs" | "Style" | "Visibility">("Inputs");
  const [strategySettingsOpen, setStrategySettingsOpen] = useState(false);
  const [strategySettingsTab, setStrategySettingsTab] = useState<"Inputs" | "Properties">("Inputs");
  const [showChartIndicatorsDropdown, setShowChartIndicatorsDropdown] = useState(false);
  const [indicatorDropdownTab, setIndicatorDropdownTab] = useState<"library" | "tradingview" | "import">("library");
  const [localLibrarySearch, setLocalLibrarySearch] = useState("");
  const chartIndicatorMenuRef = useRef<HTMLDivElement>(null);
  const lastCalculatedRef = useRef<{ bundleId: string; indicatorsKey: string }>({ bundleId: "", indicatorsKey: "" });
  const [tradingViewSession, setTradingViewSession] = useState<TradingViewSessionStatus | null>(null);
  const [segment, setSegment] = useState<Segment>("INDEX");
  const [symbol, setSymbol] = useState(DEFAULT_YAHOO_SYMBOLS.INDEX);
  const [timeframe, setTimeframe] = useState<Timeframe>("5m");
  const [startDate, setStartDate] = useState(DEFAULT_DATES.INDEX.start);
  const [endDate, setEndDate] = useState(DEFAULT_DATES.INDEX.end);
  const [yahooPeriod, setYahooPeriod] = useState("selected_dates");
  const [dataSource, setDataSource] = useState<BacktestDataSource>("yahoo_finance");
  const [dhanSecurityId, setDhanSecurityId] = useState("RELIANCE");
  const [dhanExchangeSegment, setDhanExchangeSegment] = useState("NSE_EQ");
  const [dhanInstrument, setDhanInstrument] = useState("EQUITY");
  const [dhanClientId, setDhanClientId] = useState("");
  const [dhanAccessToken, setDhanAccessToken] = useState("");
  const [dhanCredentials, setDhanCredentials] = useState<DhanDataApiCredentialsStatus | null>(null);
  const [savingDhanCredentials, setSavingDhanCredentials] = useState(false);
  const [datasetId, setDatasetId] = useState<string | null>(null);
  const [datasets, setDatasets] = useState<ChartDataset[]>([]);
  const [executionSettings, setExecutionSettings] = useState(DEFAULT_EXECUTION_SETTINGS);
  const [inputValues, setInputValues] = useState<Record<string, unknown>>({});
  const [optionLegsJson, setOptionLegsJson] = useState(JSON.stringify(DEFAULT_OPTION_LEGS, null, 2));
  const [instruments, setInstruments] = useState<Array<{ symbol: string; label: string }>>([]);
  const [rankings, setRankings] = useState<Record<string, number>>({});
  const [runBundle, setRunBundle] = useState<BacktestBundle | null>(null);
  const [comparisonBundle, setComparisonBundle] = useState<BacktestBundle | null>(null);
  const [comparisonSummary, setComparisonSummary] = useState<Record<string, unknown> | null>(null);
  const [activeRunView, setActiveRunView] = useState<"primary" | "alternate">("primary");
  const [runHistory, setRunHistory] = useState<BacktestRunSummary[]>([]);
  const [selectedTab, setSelectedTab] = useState<TesterTab>("Overview");
  const [selectedTradeNo, setSelectedTradeNo] = useState<number | null>(null);
  const [metricsScope, setMetricsScope] = useState<string>("all");
  const [running, setRunning] = useState(false);
  const [generatingAlternateLanguage, setGeneratingAlternateLanguage] = useState<Language | null>(null);
  const [creatingStrategy, setCreatingStrategy] = useState(false);
  const [creatingIndicator, setCreatingIndicator] = useState(false);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [importingBacktest, setImportingBacktest] = useState(false);
  const [error, setError] = useState<string>("");
  const [newStrategyName, setNewStrategyName] = useState("");
  const [newStrategyDescription, setNewStrategyDescription] = useState("");
  const [newStrategyLanguage, setNewStrategyLanguage] = useState<Language>("pine");
  const [newStrategySource, setNewStrategySource] = useState(defaultCreationSource("pine"));
  const [newStrategyGenerateAlternate, setNewStrategyGenerateAlternate] = useState(true);
  const [newIndicatorName, setNewIndicatorName] = useState("");
  const [newIndicatorDescription, setNewIndicatorDescription] = useState("");
  const [newIndicatorSource, setNewIndicatorSource] = useState("");
  const [newIndicatorTradingViewName, setNewIndicatorTradingViewName] = useState("");
  const [robustnessSettings, setRobustnessSettings] = useState(DEFAULT_ROBUSTNESS_SETTINGS);
  const [runBothVersions, setRunBothVersions] = useState(false);
  const [strategyCodeOpen, setStrategyCodeOpen] = useState(false);
  const [watchlistOpen, setWatchlistOpen] = useState(() => {
    try { return localStorage.getItem("algopine_watchlist_open") !== "false"; } catch { return true; }
  });
  const [sidebarSections, setSidebarSections] = useState<Record<SidebarSectionKey, boolean>>({
    addStrategy: false,
    savedStrategies: true,
    runSetup: true,
    indicators: false,
    advancedSettings: true,
    datasets: false,
    recentRuns: true,
  });

  useEffect(() => {
    const handleClickOutside = (event: MouseEvent) => {
      if (chartIndicatorMenuRef.current && !chartIndicatorMenuRef.current.contains(event.target as Node)) {
        setShowChartIndicatorsDropdown(false);
      }
    };
    document.addEventListener("mousedown", handleClickOutside);
    return () => {
      document.removeEventListener("mousedown", handleClickOutside);
    };
  }, []);

  useEffect(() => {
    void Promise.all([api.listStrategies(), api.listIndicators()]).then(([strategyItems, indicatorItems]) => {
      setStrategies(strategyItems);
      setIndicators(indicatorItems);
      if (strategyItems.length > 0) {
        setSelectedStrategyId(strategyItems[0].id);
      }
    }).catch((loadError: Error) => setError(loadError.message));
  }, []);

  useEffect(() => {
    setSelectedStrategy(strategies.find((item) => item.id === selectedStrategyId) ?? null);
  }, [selectedStrategyId, strategies]);

  const refreshDatasets = async () => {
    try {
      const list = await api.listDatasets();
      setDatasets(list);
    } catch {
      // silent
    }
  };

  useEffect(() => {
    void refreshDatasets();
  }, []);

  const refreshDhanCredentials = async () => {
    try {
      const status = await api.getDhanDataCredentials();
      setDhanCredentials(status);
      if (status.client_id) {
        setDhanClientId(status.client_id);
      }
    } catch {
      // silent
    }
  };

  useEffect(() => {
    void refreshDhanCredentials();
  }, []);

  const strategyFamilies = useMemo(() => {
    const groups = new Map<string, StrategyRecord[]>();
    for (const strategy of strategies) {
      const key = strategy.family_id ?? strategy.id;
      const current = groups.get(key) ?? [];
      current.push(strategy);
      groups.set(key, current);
    }
    return Array.from(groups.entries())
      .map(([familyId, items]) => {
        const sorted = [...items].sort((left, right) => Number(left.auto_generated ?? false) - Number(right.auto_generated ?? false));
        const latestCreatedAt = Math.max(...items.map((item) => new Date(item.created_at).getTime()));
        return {
          familyId,
          strategies: sorted,
          primary: sorted.find((item) => !item.auto_generated) ?? sorted[0],
          latestCreatedAt,
        };
      })
      .sort((left, right) => right.latestCreatedAt - left.latestCreatedAt);
  }, [strategies]);

  const selectedFamily = useMemo(() => {
    const familyId = selectedStrategy?.family_id ?? selectedStrategy?.id;
    return strategyFamilies.find((family) => family.familyId === familyId) ?? null;
  }, [selectedStrategy, strategyFamilies]);

  const strategyLibraryItems = useMemo(() => {
    const groups = new Map<string, typeof strategyFamilies>();
    for (const family of strategyFamilies) {
      const key = family.primary.name.trim().toLowerCase();
      const current = groups.get(key) ?? [];
      current.push(family);
      groups.set(key, current);
    }
    return Array.from(groups.values()).map((families) => {
      const availability = {
        pine: families.flatMap((family) => family.strategies).find((strategy) => strategy.language === "pine") ?? null,
        python: families.flatMap((family) => family.strategies).find((strategy) => strategy.language === "python") ?? null,
      };
      return {
        key: families[0].primary.name.trim().toLowerCase(),
        representative: families[0],
        copies: families.length,
        families,
        availability,
        latestCreatedAt: Math.max(...families.map((family) => family.latestCreatedAt)),
      };
    }).sort((left, right) => right.latestCreatedAt - left.latestCreatedAt);
  }, [strategyFamilies]);

  const selectedLibraryItem = useMemo(() => {
    const selectedKey = selectedFamily?.primary.name.trim().toLowerCase();
    return strategyLibraryItems.find((item) => item.key === selectedKey) ?? null;
  }, [selectedFamily, strategyLibraryItems]);

  const selectedDataset = useMemo(
    () => datasets.find((dataset) => dataset.id === datasetId) ?? null,
    [datasetId, datasets],
  );

  const selectedPineAvailability = useMemo(
    () => getFamilyLanguageAvailability(selectedFamily, "pine"),
    [selectedFamily],
  );

  const selectedPythonAvailability = useMemo(
    () => getFamilyLanguageAvailability(selectedFamily, "python"),
    [selectedFamily],
  );

  useEffect(() => {
    if (!selectedStrategyId) {
      return;
    }
    const strategy = strategies.find((item) => item.id === selectedStrategyId) ?? null;
    void Promise.all([
      api.getLatestVersion(selectedStrategyId),
      api.getLayout(selectedStrategyId),
      api.listIndicatorInstances(selectedStrategyId),
      api.getTradingViewSession(symbol, timeframe),
    ]).then(([loadedVersion, layout, loadedInstances, loadedSession]) => {
      const nextSegment = (layout.segment as Segment | undefined) ?? "INDEX";
      const defaults = DEFAULT_DATES[nextSegment];
      const nextTimeframe = (layout.timeframe as Timeframe | undefined) ?? "5m";
      const nextDates = normalizeYahooDateRange(layout.start_date as string | undefined, layout.end_date as string | undefined, defaults);
      setVersion(loadedVersion);
      setInputValues({ ...loadedVersion.default_inputs, ...(layout.input_values as Record<string, unknown> | undefined) });
      setSegment(nextSegment);
      setSymbol(normalizeYahooSymbol(layout.symbol as string | undefined, nextSegment));
      setTimeframe(nextTimeframe);
      setYahooPeriod(String(layout.yahoo_period ?? "selected_dates"));
      setStartDate(nextDates.start);
      setEndDate(nextDates.end);
      setSelectedTab((layout.active_tester_tab as TesterTab | undefined) ?? "Overview");
      setIndicatorInstances(loadedInstances ?? []);
      setAttachedIndicatorInstanceIds((layout.indicator_instance_ids as string[] | undefined) ?? (loadedInstances ?? []).map((instance) => instance.id));
      setTradingViewSession(loadedSession ?? null);
      if (layout.execution_settings) {
        setExecutionSettings((prev) => ({
          ...prev,
          ...(layout.execution_settings as Record<string, unknown>),
        }));
      }
      setRunBundle(null);
      setComparisonBundle(null);
      setComparisonSummary(null);
      setActiveRunView("primary");
      setSelectedTradeNo(null);
    }).catch((loadError: Error) => setError(loadError.message));
  }, [selectedStrategyId, strategies]);

  useEffect(() => {
    if (!selectedStrategyId) {
      setRunHistory([]);
      return;
    }
    setHistoryLoading(true);
    void api.listBacktests(selectedStrategyId).then((items) => {
      setRunHistory(items);
    }).catch((loadError: Error) => setError(loadError.message)).finally(() => setHistoryLoading(false));
  }, [selectedStrategyId]);

  useEffect(() => {
    const missingIds = indicatorInstances
      .filter((instance) => instance.engine === "local_pine_subset" && instance.indicator_version_id)
      .map((instance) => instance.indicator_version_id as string)
      .filter((versionId) => !indicatorVersions[versionId]);
    if (missingIds.length === 0) {
      return;
    }
    void Promise.allSettled(Array.from(new Set(missingIds)).map((versionId) => api.getIndicatorVersion(versionId)))
      .then((results) => {
        const versions = results
          .filter((result): result is PromiseFulfilledResult<IndicatorVersion> => result.status === "fulfilled")
          .map((result) => result.value);
        setIndicatorVersions((current) => ({
          ...current,
          ...Object.fromEntries(versions.map((item) => [item.id, item])),
        }));
      })
      .catch((loadError: Error) => setError(loadError.message));
  }, [indicatorInstances, indicatorVersions]);

  useEffect(() => {
    void api.listInstruments(segment).then((items) => {
      setInstruments(items.map((item) => ({ symbol: item.symbol, label: item.label })));
      if (dataSource !== "yahoo_finance" && !items.find((item) => item.symbol === symbol) && items[0]) {
        setSymbol(items[0].symbol);
      }
    }).catch((loadError: Error) => setError(loadError.message));
  }, [dataSource, segment, symbol]);

  useEffect(() => {
    const loadRankings = async () => {
      try {
        const lists = await api.listWatchlists();
        const target = lists.find((w) => w.name.includes("Top 500") || w.name.includes("top500"));
        if (target && target.symbols) {
          const newRankings: Record<string, number> = {};
          target.symbols.forEach((sym, index) => {
            const clean = sym.replace(/^(NSE|BSE):/i, "").replace(/\.(NS|BO)$/i, "").trim().toUpperCase();
            newRankings[clean] = index + 1;
          });
          setRankings(newRankings);
        }
      } catch (err) {
        console.error("Failed to load rankings:", err);
      }
    };
    void loadRankings();
  }, []);

  const getSymbolDisplayName = (sym: string): string => {
    if (!sym) return sym;
    const clean = sym.replace(/^(NSE|BSE):/i, "").replace(/\.(NS|BO)$/i, "").trim().toUpperCase();
    const rank = rankings[clean];
    if (rank) {
      return `${sym} (#${rank})`;
    }
    return sym;
  };

  useEffect(() => {
    if (!selectedStrategyId) {
      return;
    }
    void api.putLayout(selectedStrategyId, {
      strategy_id: selectedStrategyId,
      active_tester_tab: selectedTab,
      symbol,
      segment,
      timeframe,
      yahoo_period: yahooPeriod,
      start_date: startDate,
      end_date: endDate,
      input_values: inputValues,
      indicator_instance_ids: attachedIndicatorInstanceIds,
      chart_mode: (
        indicatorInstances.some((instance) => attachedIndicatorInstanceIds.includes(instance.id) && instance.engine === "tradingview_remote")
          ? "tradingview_linked_chart"
          : "algopine_local_chart"
      ) satisfies ChartMode,
      execution_settings: executionSettings,
    }).catch(() => undefined);
  }, [attachedIndicatorInstanceIds, endDate, indicatorInstances, inputValues, selectedStrategyId, selectedTab, segment, startDate, symbol, timeframe, yahooPeriod, executionSettings]);

  // Dynamically calculate and update indicator series on the chart when indicators are added/removed/edited
  useEffect(() => {
    if (!runBundle || !runBundle.chart_payload?.candles) {
      return;
    }

    const localAttachedIds = attachedIndicatorInstanceIds.filter(id => {
      const instance = indicatorInstances.find(inst => inst.id === id);
      return instance && instance.engine === "local_pine_subset";
    });

    const indicatorsKey = localAttachedIds.join(",") + "|" + JSON.stringify(
      localAttachedIds.map(id => indicatorInstances.find(inst => inst.id === id)?.input_values)
    );

    if (runBundle.id === lastCalculatedRef.current.bundleId && indicatorsKey === lastCalculatedRef.current.indicatorsKey) {
      return;
    }

    // Update ref immediately to prevent duplicate runs
    lastCalculatedRef.current = { bundleId: runBundle.id, indicatorsKey };

    const calculateAndApply = async () => {
      try {
        const primaryResult = await api.calculateIndicators({
          candles: runBundle.chart_payload.candles as Array<Record<string, unknown>>,
          indicator_instance_ids: localAttachedIds
        });
        const strategySeries = (runBundle.chart_payload.overlay_indicator_series as Array<Record<string, unknown>> ?? []).filter(
          series => !indicatorInstances.some(inst => inst.id === series.id)
        );
        setRunBundle(prev => {
          if (!prev || prev.id !== runBundle.id) return prev;
          return {
            ...prev,
            chart_payload: {
              ...prev.chart_payload,
              overlay_indicator_series: [
                ...strategySeries,
                ...primaryResult.overlay_indicator_series
              ]
            }
          };
        });

        if (comparisonBundle && comparisonBundle.chart_payload?.candles) {
          const alternateResult = await api.calculateIndicators({
            candles: comparisonBundle.chart_payload.candles as Array<Record<string, unknown>>,
            indicator_instance_ids: localAttachedIds
          });
          const alternateStrategySeries = (comparisonBundle.chart_payload.overlay_indicator_series as Array<Record<string, unknown>> ?? []).filter(
            series => !indicatorInstances.some(inst => inst.id === series.id)
          );
          setComparisonBundle(prev => {
            if (!prev || prev.id !== comparisonBundle.id) return prev;
            return {
              ...prev,
              chart_payload: {
                ...prev.chart_payload,
                overlay_indicator_series: [
                  ...alternateStrategySeries,
                  ...alternateResult.overlay_indicator_series
                ]
              }
            };
          });
        }
      } catch (err) {
        console.error("Failed to calculate indicators:", err);
      }
    };

    void calculateAndApply();
  }, [attachedIndicatorInstanceIds, indicatorInstances, runBundle, comparisonBundle]);

  const displayedBundle = useMemo(() => (
    activeRunView === "alternate" && comparisonBundle ? comparisonBundle : runBundle
  ), [activeRunView, comparisonBundle, runBundle]);

  const detailedMetrics = useMemo(() => {
    return (displayedBundle?.detailed_metrics as Record<string, Record<string, Record<string, number | string | null>>> | undefined) ?? {};
  }, [displayedBundle]);

  const currentMetricGroup = useMemo(() => detailedMetrics.all ?? {}, [detailedMetrics]);

  useEffect(() => {
    const scopes = Object.keys(detailedMetrics);
    if (scopes.length === 0) {
      return;
    }
    if (!detailedMetrics[metricsScope]) {
      setMetricsScope(scopes.includes("all") ? "all" : scopes[0]);
    }
  }, [detailedMetrics, metricsScope]);

  const metricsScopeKeys = useMemo(() => {
    const scopes = Object.keys(detailedMetrics);
    return scopes.includes("all") ? ["all", ...scopes.filter((scope) => scope !== "all")] : scopes;
  }, [detailedMetrics]);

  const activeMetricsGroup = useMemo(() => {
    if (detailedMetrics[metricsScope]) {
      return detailedMetrics[metricsScope];
    }
    return currentMetricGroup;
  }, [currentMetricGroup, detailedMetrics, metricsScope]);

  const selectedTrade = useMemo(() => {
    return ((displayedBundle?.trade_ledger as Array<Record<string, unknown>> | undefined) ?? []).find(
      (trade) => Number(trade.trade_no) === selectedTradeNo,
    ) ?? null;
  }, [displayedBundle, selectedTradeNo]);

  const overlayLegend = useMemo(() => {
    const series = ((displayedBundle?.chart_payload?.overlay_indicator_series as Array<Record<string, unknown>> | undefined) ?? []);
    return series.map((item) => {
      const points = (item.points as Array<Record<string, unknown>> | undefined) ?? [];
      const lastPoint = points.at(-1);
      return {
        id: String(item.id ?? item.label ?? "series"),
        label: String(item.label ?? item.id ?? "Series"),
        color: String(item.color ?? "#2962ff"),
        value: lastPoint ? Number(lastPoint.value) : null,
      };
    });
  }, [displayedBundle]);

  const horizontalLevels = useMemo(() => {
    return ((displayedBundle?.chart_payload?.horizontal_levels as Array<Record<string, unknown>> | undefined) ?? []).slice(0, 4);
  }, [displayedBundle]);

  const activeRunCreatedAt = useMemo(() => {
    if (!displayedBundle?.created_at) {
      return null;
    }
    return shortDateFormatter.format(new Date(displayedBundle.created_at));
  }, [displayedBundle]);

  const robustnessReport = useMemo(() => {
    return (displayedBundle?.robustness_report as Record<string, Record<string, unknown>> | undefined) ?? {};
  }, [displayedBundle]);

  const comparisonRows = useMemo(() => {
    const metrics = (comparisonSummary?.headline_metrics as Record<string, Record<string, unknown>> | undefined) ?? {};
    const primaryKey = selectedStrategy?.language ?? "python";
    const alternateKey = selectedStrategy?.language === "pine" ? "python" : "pine";
    return Object.entries(metrics).map(([key, value]) => ({
      key,
      label: compactHeadlineLabel(key),
      primary: value[primaryKey],
      alternate: value[alternateKey],
      delta: value.delta,
      changed: typeof value.delta === "number" ? Math.abs(value.delta) > 0.0001 : value.delta !== 0 && value.delta !== "0",
    }));
  }, [comparisonSummary, selectedStrategy?.language]);

  const changedComparisonRows = useMemo(() => comparisonRows.filter((row) => row.changed), [comparisonRows]);

  const metricsSummaryCards = useMemo(() => {
    const sections = activeMetricsGroup;
    const preferred: Array<{ section: string; key: string; label: string; tone?: "profit" | "loss" }> = [
      { section: "performance", key: "net_pnl", label: "Net P&L", tone: "profit" },
      { section: "performance", key: "gross_profit", label: "Gross Profit", tone: "profit" },
      { section: "performance", key: "gross_loss", label: "Gross Loss", tone: "loss" },
      { section: "performance", key: "expected_payoff", label: "Expected", tone: "profit" },
      { section: "risk_adjusted", key: "sharpe", label: "Sharpe" },
      { section: "risk_adjusted", key: "sortino", label: "Sortino" },
      { section: "run_up_and_drawdown", key: "return_over_max_drawdown", label: "Return / DD" },
      { section: "capital_efficiency", key: "return_on_initial_capital", label: "Return on Capital" },
    ];
    return preferred
      .map((item) => {
        const value = sections[item.section]?.[item.key];
        if (value === undefined || value === null) {
          return null;
        }
        return {
          label: item.label,
          value: formatCellValue(value),
          tone: item.tone ?? "neutral",
        };
      })
      .filter((item): item is { label: string; value: string; tone: "neutral" | "profit" | "loss" } => item !== null)
      .slice(0, 6);
  }, [activeMetricsGroup]);

  const overviewRunEntries = useMemo(() => {
    const context = (displayedBundle?.run_context as Record<string, unknown> | undefined) ?? {};
    const entries: Array<{ label: string; value: string }> = [];
    const preferredKeys = ["language", "segment", "timeframe", "chart_timezone", "execution_model", "benchmark_symbol"];
    preferredKeys.forEach((key) => {
      if (context[key] !== undefined && context[key] !== null) {
        entries.push({ label: formatLabel(key), value: formatCellValue(context[key]) });
      }
    });
    const instrument = context.instrument_selection as Record<string, unknown> | undefined;
    if (instrument?.symbol) {
      entries.unshift({ label: "symbol", value: formatCellValue(instrument.symbol) });
    }
    if (context.start_date || context.end_date) {
      entries.push({ label: "window", value: `${formatCellValue(context.start_date)} → ${formatCellValue(context.end_date)}` });
    }
    return entries.slice(0, 8);
  }, [displayedBundle]);

  const overviewInputEntries = useMemo(() => {
    const inputValues = (displayedBundle?.strategy_snapshot?.input_values as Record<string, unknown> | undefined) ?? {};
    return Object.entries(inputValues)
      .slice(0, 10)
      .map(([label, value]) => ({ label: formatLabel(label), value: formatCellValue(value) }));
  }, [displayedBundle]);

  const testerTabs: Array<{ key: TesterTab; label: string; icon: IconName }> = [
    { key: "Overview", label: "Run", icon: "layers" },
    { key: "Metrics", label: "Stats", icon: "chart" },
    { key: "List of trades", label: "Trades", icon: "stack" },
    { key: "Robustness", label: "Stress", icon: "spark" },
    { key: "Comparison", label: "Diff", icon: "compare" },
  ];

  const refreshRunHistory = async (strategyId: string) => {
    setHistoryLoading(true);
    try {
      const items = await api.listBacktests(strategyId);
      setRunHistory(items);
    } catch (loadError) {
      setError((loadError as Error).message);
    } finally {
      setHistoryLoading(false);
    }
  };

  const createStrategy = async () => {
    if (!newStrategyName.trim()) {
      setError("Strategy name is required");
      return;
    }
    setCreatingStrategy(true);
    setError("");
    try {
      const created = await api.createStrategy({
        name: newStrategyName.trim(),
        description: newStrategyDescription.trim(),
        language: newStrategyLanguage,
        initial_source: newStrategySource.trim() || undefined,
        generate_alternate: newStrategyGenerateAlternate,
      });
      const nextStrategies = [created.strategy, ...(created.alternate_strategy ? [created.alternate_strategy] : []), ...strategies]
        .filter((item, index, items) => items.findIndex((candidate) => candidate.id === item.id) === index);
      setStrategies(nextStrategies);
      setSelectedStrategyId(created.strategy.id);
      setNewStrategyName("");
      setNewStrategyDescription("");
      setNewStrategyLanguage("pine");
      setNewStrategySource(defaultCreationSource("pine"));
      setNewStrategyGenerateAlternate(true);
      if (created.alternate_error) {
        setError(`Primary strategy created. Alternate conversion failed: ${created.alternate_error}`);
      }
    } catch (createError) {
      setError((createError as Error).message);
    } finally {
      setCreatingStrategy(false);
    }
  };

  const createIndicator = async () => {
    if (!newIndicatorName.trim()) {
      setError("Indicator name is required");
      return;
    }
    setCreatingIndicator(true);
    setError("");
    try {
      const created = await api.createIndicator({
        name: newIndicatorName.trim(),
        description: newIndicatorDescription.trim(),
        initial_source: newIndicatorSource.trim() || undefined,
        source_type: "source_visible",
        tradingview_name: newIndicatorTradingViewName.trim() || undefined,
      });
      const nextIndicators = await api.listIndicators();
      setIndicators(nextIndicators);
      if (selectedStrategyId) {
        const instance = await api.createIndicatorInstance({
          strategy_id: selectedStrategyId,
          indicator_id: created.id,
          display_name: created.display_name ?? created.name,
          indicator_version_id: created.latest_version_id ?? undefined,
          layout_order: indicatorInstances.length,
        });
        setIndicatorInstances((current) => [...current, instance]);
        setAttachedIndicatorInstanceIds((current) => Array.from(new Set([...current, instance.id])));
      }
      setNewIndicatorName("");
      setNewIndicatorDescription("");
      setNewIndicatorSource("");
      setNewIndicatorTradingViewName("");
    } catch (createError) {
      setError((createError as Error).message);
    } finally {
      setCreatingIndicator(false);
    }
  };

  const runBacktest = async () => {
    if (!version || !selectedStrategy) {
      return;
    }
    if (runDisabledReason) {
      setError(runDisabledReason);
      return;
    }
    setRunning(true);
    setError("");
    try {
      const payload: Record<string, unknown> = {
        strategy_version_id: version.id,
        language: selectedStrategy.language,
        engine: "auto",
        instrument: {
          symbol,
          segment,
          exchange: "NSE",
        },
        timeframe,
        start_date: startDate,
        end_date: endDate,
        input_values: inputValues,
        indicator_instance_ids: attachedIndicatorInstanceIds,
        execution_settings: executionSettings,
        option_legs: segment === "OPTION" ? JSON.parse(optionLegsJson) : [],
        robustness_settings: robustnessSettings,
        run_both_versions: runBothVersions,
        generate_alternate_if_missing: true,
        data_source: dataSource,
      };
      if (dataSource === "manual_dataset" && datasetId) {
        payload.dataset_id = datasetId;
      }
      if (dataSource === "yahoo_finance") {
        payload.yahoo_symbol = symbol.trim();
        payload.yahoo_period = yahooPeriod;
      }
      if (dataSource === "dhan_data_api") {
        payload.dhan_security_id = dhanSecurityId.trim();
        payload.dhan_exchange_segment = dhanExchangeSegment.trim().toUpperCase();
        payload.dhan_instrument = dhanInstrument.trim().toUpperCase();
        payload.dhan_use_saved_credentials = true;
      }
      if (runBothVersions) {
        const compareResponse = await api.runCompareBacktest(payload);
        setRunBundle(compareResponse.primary_bundle);
        setComparisonBundle(compareResponse.alternate_bundle);
        setComparisonSummary(compareResponse.comparison);
        setActiveRunView("primary");
        setSelectedTab("Comparison");
      } else {
        const bundle = await api.runBacktest(payload);
        setRunBundle(bundle);
        setComparisonBundle(null);
        setComparisonSummary(null);
        setActiveRunView("primary");
        setSelectedTab("Overview");
      }
      setSelectedTradeNo(null);
      await refreshRunHistory(selectedStrategy.id);
    } catch (runError) {
      setError((runError as Error).message);
    } finally {
      setRunning(false);
    }
  };

  const saveDhanCredentials = async () => {
    if (!dhanAccessToken.trim()) {
      setError("Enter the Dhan Data API access token/key before saving.");
      return;
    }
    setSavingDhanCredentials(true);
    setError("");
    try {
      const status = await api.saveDhanDataCredentials({
        client_id: dhanClientId.trim() || undefined,
        access_token: dhanAccessToken.trim(),
      });
      setDhanCredentials(status);
      setDhanAccessToken("");
    } catch (saveError) {
      setError((saveError as Error).message);
    } finally {
      setSavingDhanCredentials(false);
    }
  };

  const clearDhanCredentials = async () => {
    setSavingDhanCredentials(true);
    setError("");
    try {
      const status = await api.clearDhanDataCredentials();
      setDhanCredentials(status);
      setDhanAccessToken("");
    } catch (clearError) {
      setError((clearError as Error).message);
    } finally {
      setSavingDhanCredentials(false);
    }
  };

  const loadHistoricalRun = async (summary: BacktestRunSummary) => {
    setError("");
    try {
      const [bundle, historicalVersion] = await Promise.all([
        api.getBacktestBundle(summary.id),
        api.getStrategyVersion(summary.strategy_version_id),
      ]);
      setVersion(historicalVersion);
      setRunBundle(bundle);
      setComparisonBundle(null);
      setComparisonSummary(null);
      setActiveRunView("primary");
      setInputValues((bundle.strategy_snapshot?.input_values as Record<string, unknown> | undefined) ?? historicalVersion.default_inputs);
      const historicalSource = bundle.run_context?.data_source as BacktestDataSource | undefined;
      setDataSource(historicalSource === "manual_dataset" || historicalSource === "dhan_data_api" ? historicalSource : "yahoo_finance");
      setDatasetId((bundle.run_context?.dataset_id as string | undefined) ?? null);
      setSymbol((bundle.run_context?.source_symbol as string | undefined) || summary.symbol);
      setDhanSecurityId((bundle.run_context?.dhan_security_id as string | undefined) || dhanSecurityId);
      setDhanExchangeSegment((bundle.run_context?.dhan_exchange_segment as string | undefined) || dhanExchangeSegment);
      setDhanInstrument((bundle.run_context?.dhan_instrument as string | undefined) || dhanInstrument);
      setSegment(summary.segment);
      setTimeframe(summary.timeframe);
      setStartDate(summary.start_date);
      setEndDate(summary.end_date);
      setAttachedIndicatorInstanceIds((bundle.run_context?.attached_indicator_instance_ids as string[] | undefined) ?? []);
      setRobustnessSettings({
        ...DEFAULT_ROBUSTNESS_SETTINGS,
        ...((bundle.run_context?.robustness_settings as Record<string, boolean | number> | undefined) ?? {}),
      });
      if (bundle.run_context?.execution_settings) {
        setExecutionSettings((prev) => ({
          ...prev,
          ...(bundle.run_context.execution_settings as Record<string, unknown>),
        }));
      }
      setSelectedTab("Overview");
      setSelectedTradeNo(null);
    } catch (loadError) {
      setError((loadError as Error).message);
    }
  };

  const setInput = (field: InputField, raw: string | boolean) => {
    let value: unknown = raw;
    if (field.type === "int") {
      value = Number.parseInt(String(raw), 10);
    } else if (field.type === "float") {
      value = Number.parseFloat(String(raw));
    }
    setInputValues((current) => ({ ...current, [field.name]: value }));
  };

  const changeSegment = (nextSegment: Segment) => {
    const defaults = DEFAULT_DATES[nextSegment];
    setSegment(nextSegment);
    if (dataSource === "yahoo_finance") {
      setSymbol(DEFAULT_YAHOO_SYMBOLS[nextSegment]);
    }
    setStartDate(defaults.start);
    setEndDate(defaults.end);
  };

  const setRobustnessToggle = (key: keyof typeof DEFAULT_ROBUSTNESS_SETTINGS, value: boolean | number) => {
    setRobustnessSettings((current) => ({ ...current, [key]: value }));
  };

  const selectStrategyFamily = (familyId: string) => {
    const family = strategyFamilies.find((item) => item.familyId === familyId);
    if (!family) {
      return;
    }
    setSelectedStrategyId(family.primary.id);
  };

  const selectStrategyLanguage = (language: Language) => {
    const family = selectedFamily;
    if (!family) {
      return;
    }
    const match = family.strategies.find((item) => item.language === language) ?? family.primary;
    setSelectedStrategyId(match.id);
  };

  const ensureStrategyLanguageForFamily = async (
    family: { familyId: string; strategies: StrategyRecord[]; primary: StrategyRecord },
    language: Language,
  ) => {
    if (!family) {
      return;
    }
    const existing = family.strategies.find((item) => item.language === language);
    if (existing) {
      setSelectedStrategyId(existing.id);
      return;
    }
    const sourceStrategy = family.strategies.find((item) => item.language !== language) ?? family.primary;
    if (!sourceStrategy) {
      return;
    }
    setGeneratingAlternateLanguage(language);
    setError("");
    try {
      const ensured = await api.ensureAlternateStrategy(sourceStrategy.id);
      setStrategies((current) => [ensured.strategy, ...current.filter((item) => item.id !== ensured.strategy.id)]);
      setSelectedStrategyId(ensured.strategy.id);
    } catch (ensureError) {
      setError((ensureError as Error).message);
    } finally {
      setGeneratingAlternateLanguage(null);
    }
  };

  const ensureStrategyLanguage = async (language: Language) => {
    if (!selectedFamily) {
      return;
    }
    await ensureStrategyLanguageForFamily(selectedFamily, language);
  };

  const changeNewStrategyLanguage = (language: Language) => {
    setNewStrategyLanguage(language);
    setNewStrategySource(defaultCreationSource(language));
  };

  const searchTradingViewIndicators = async (query: string) => {
    setIndicatorSearchQuery(query);
    if (!query.trim()) {
      setIndicatorSearchResults([]);
      return;
    }
    setSearchingIndicators(true);
    try {
      const results = await api.searchTradingViewIndicators(query.trim());
      setIndicatorSearchResults(results);
    } catch (searchError) {
      setError((searchError as Error).message);
    } finally {
      setSearchingIndicators(false);
    }
  };

  const createLocalIndicatorInstance = async (indicator: IndicatorRecord) => {
    if (!selectedStrategyId) {
      return;
    }
    const instance = await api.createIndicatorInstance({
      strategy_id: selectedStrategyId,
      indicator_id: indicator.id,
      display_name: indicator.display_name ?? indicator.name,
      indicator_version_id: indicator.latest_version_id ?? undefined,
      layout_order: indicatorInstances.length,
    });
    setIndicatorInstances((current) => [...current, instance]);
    setAttachedIndicatorInstanceIds((current) => Array.from(new Set([...current, instance.id])));
    if (instance.indicator_version_id && !indicatorVersions[instance.indicator_version_id]) {
      const versionRecord = await api.getIndicatorVersion(instance.indicator_version_id);
      setIndicatorVersions((current) => ({ ...current, [versionRecord.id]: versionRecord }));
    }
  };

  const attachSearchIndicator = async (result: TradingViewIndicatorSearchResult) => {
    if (!selectedStrategyId) {
      return;
    }
    setError("");
    try {
      const applied = await api.applyTradingViewIndicator({
        strategy_id: selectedStrategyId,
        name: result.name,
        display_name: result.display_name,
        source_type: result.source_type,
        indicator_id: result.indicator_id ?? undefined,
        tradingview_name: result.tradingview_name ?? undefined,
      });
      setIndicators((current) => {
        const next = [applied.indicator, ...current.filter((item) => item.id !== applied.indicator.id)];
        return next;
      });
      setIndicatorInstances((current) => [...current, applied.instance]);
      setAttachedIndicatorInstanceIds((current) => Array.from(new Set([...current, applied.instance.id])));
      if (applied.instance.engine === "tradingview_remote") {
        const session = await api.getTradingViewSession(symbol, timeframe);
        setTradingViewSession(session);
      }
    } catch (attachError) {
      setError((attachError as Error).message);
    }
  };

  const toggleLibraryIndicator = async (indicator: IndicatorRecord, checked: boolean) => {
    if (!selectedStrategyId) {
      return;
    }
    const existing = indicatorInstances.find((instance) => instance.indicator_id === indicator.id);
    try {
      if (checked) {
        if (existing) {
          setAttachedIndicatorInstanceIds((current) => Array.from(new Set([...current, existing.id])));
          return;
        }
        await createLocalIndicatorInstance(indicator);
        return;
      }
      if (existing) {
        await api.deleteIndicatorInstance(existing.id);
        setIndicatorInstances((current) => current.filter((instance) => instance.id !== existing.id));
        setAttachedIndicatorInstanceIds((current) => current.filter((item) => item !== existing.id));
      }
    } catch (indicatorError) {
      setError((indicatorError as Error).message);
    }
  };

  const removeIndicatorInstance = async (instanceId: string) => {
    try {
      await api.deleteIndicatorInstance(instanceId);
      setIndicatorInstances((current) => current.filter((instance) => instance.id !== instanceId));
      setAttachedIndicatorInstanceIds((current) => current.filter((item) => item !== instanceId));
      if (indicatorDialogInstanceId === instanceId) {
        setIndicatorDialogInstanceId("");
      }
    } catch (removeError) {
      setError((removeError as Error).message);
    }
  };

  const saveIndicatorInstanceSettings = async (
    instanceId: string,
    changes: Partial<Pick<IndicatorInstance, "input_values" | "style_values" | "visibility_values" | "timeframe_override" | "wait_for_timeframe_closes">>,
  ) => {
    const current = indicatorInstances.find((instance) => instance.id === instanceId);
    if (!current) {
      return;
    }
    try {
      const updated = await api.updateTradingViewIndicatorSettings(instanceId, {
        input_values: changes.input_values ?? current.input_values,
        style_values: changes.style_values ?? current.style_values,
        visibility_values: changes.visibility_values ?? current.visibility_values,
        timeframe_override: changes.timeframe_override ?? current.timeframe_override ?? null,
        wait_for_timeframe_closes: changes.wait_for_timeframe_closes ?? current.wait_for_timeframe_closes,
      });
      setIndicatorInstances((instances) => instances.map((instance) => (instance.id === updated.id ? updated : instance)));
    } catch (saveError) {
      setError((saveError as Error).message);
    }
  };

  const syncRemoteIndicator = async (instanceId: string) => {
    try {
      const synced = await api.syncTradingViewIndicator(instanceId);
      setIndicatorInstances((instances) => instances.map((instance) => (instance.id === synced.instance.id ? synced.instance : instance)));
    } catch (syncError) {
      setError((syncError as Error).message);
    }
  };

  const launchTradingView = async () => {
    try {
      const session = await api.launchTradingViewSession(symbol, timeframe);
      setTradingViewSession(session);
    } catch (launchError) {
      setError((launchError as Error).message);
    }
  };

  const attachedIndicators = useMemo(() => (
    attachedIndicatorInstanceIds
      .map((instanceId) => indicatorInstances.find((instance) => instance.id === instanceId))
      .filter((item): item is IndicatorInstance => Boolean(item))
  ), [attachedIndicatorInstanceIds, indicatorInstances]);

  const indicatorDialogInstance = useMemo(() => (
    indicatorInstances.find((instance) => instance.id === indicatorDialogInstanceId) ?? null
  ), [indicatorDialogInstanceId, indicatorInstances]);

  const indicatorDialogVersion = useMemo(() => {
    if (!indicatorDialogInstance?.indicator_version_id) {
      return null;
    }
    return indicatorVersions[indicatorDialogInstance.indicator_version_id] ?? null;
  }, [indicatorDialogInstance, indicatorVersions]);

  const activeRunLabel = useMemo(() => {
    if (runBothVersions) {
      return "Compare Pine / Python";
    }
    if (!selectedStrategy?.language) {
      return "Run Backtest";
    }
    return selectedStrategy.language === "python" ? "Run Python" : "Run Pine";
  }, [runBothVersions, selectedStrategy?.language]);

  const currentStrategyAvailability = useMemo(
    () => getExistingStrategyAvailability(selectedStrategy),
    [selectedStrategy],
  );

  const canCompareVersions = useMemo(
    () => (
      ["runnable", "generate"].includes(selectedPineAvailability.state)
      && ["runnable", "generate"].includes(selectedPythonAvailability.state)
    ),
    [selectedPineAvailability.state, selectedPythonAvailability.state],
  );

  const runDisabledReason = useMemo(() => {
    if (!version || !selectedStrategy) {
      return "Select a strategy version first.";
    }
    if (runBothVersions && !canCompareVersions) {
      return "Compare mode needs locally runnable Pine and Python versions for this strategy family.";
    }
    if (!runBothVersions && currentStrategyAvailability === "remote") {
      return "This Pine strategy is classified as TradingView-remote. Remote strategy execution is not wired into the UI yet.";
    }
    if (!runBothVersions && currentStrategyAvailability === "unavailable") {
      return `${languageBadgeLabel(selectedStrategy.language)} backtesting is unavailable for this strategy class.`;
    }
    if (dataSource === "yahoo_finance" && !symbol.trim()) {
      return "Enter a Yahoo Finance symbol first.";
    }
    if (dataSource === "yahoo_finance" && !YAHOO_TIMEFRAMES.includes(timeframe)) {
      return "Yahoo Finance backtests support 1m, 5m, 15m, 30m, 1h, and 1d.";
    }
    if (dataSource === "dhan_data_api" && !dhanSecurityId.trim()) {
      return "Enter an NSE symbol or Dhan security ID first.";
    }
    if (dataSource === "dhan_data_api" && !dhanCredentials?.configured) {
      return "Save Dhan Data API credentials before running from Dhan.";
    }
    if (dataSource === "dhan_data_api" && !DHAN_TIMEFRAMES.includes(timeframe)) {
      return "Dhan Data API backtests support 1m, 5m, 15m, 1h, and 1d.";
    }
    if (dataSource === "manual_dataset" && !datasetId) {
      return "Select a manual dataset first.";
    }
    return "";
  }, [canCompareVersions, currentStrategyAvailability, runBothVersions, selectedStrategy, version, dataSource, symbol, timeframe, datasetId, dhanSecurityId, dhanCredentials?.configured]);

  const runDisabled = Boolean(running || !version || runDisabledReason);

  const setIndicatorInstanceInput = async (instance: IndicatorInstance, field: InputField, raw: string | boolean) => {
    let value: unknown = raw;
    if (field.type === "int") {
      value = Number.parseInt(String(raw), 10);
    } else if (field.type === "float") {
      value = Number.parseFloat(String(raw));
    }
    await saveIndicatorInstanceSettings(instance.id, {
      input_values: {
        ...instance.input_values,
        [field.name]: value,
      },
    });
  };

  const setIndicatorInstanceJson = async (
    instance: IndicatorInstance,
    key: "style_values" | "visibility_values",
    raw: string,
  ) => {
    try {
      const parsed = raw.trim() ? JSON.parse(raw) as Record<string, unknown> : {};
      await saveIndicatorInstanceSettings(instance.id, { [key]: parsed });
      setError("");
    } catch {
      setError("Indicator settings JSON must be valid.");
    }
  };

  const deleteRun = async (runId: string) => {
    setError("");
    try {
      await api.deleteBacktest(runId);
      setRunHistory((current) => current.filter((item) => item.id !== runId));
      if (runBundle?.id === runId) {
        setRunBundle(null);
        setComparisonBundle(null);
        setComparisonSummary(null);
        setSelectedTradeNo(null);
      }
    } catch (deleteError) {
      setError((deleteError as Error).message);
    }
  };

  const importBacktestFile = async (file: File | null) => {
    if (!file || !version || !selectedStrategy) {
      return;
    }
    setImportingBacktest(true);
    setError("");
    try {
      const bundle = await api.importBacktest(file, {
        strategy_version_id: version.id,
        label: file.name,
        symbol: symbol.trim() || undefined,
        timeframe,
        initial_capital: 1000000,
      });
      setRunBundle(bundle);
      setComparisonBundle(null);
      setComparisonSummary(null);
      setActiveRunView("primary");
      setSelectedTab("Metrics");
      setSelectedTradeNo(null);
      await refreshRunHistory(selectedStrategy.id);
    } catch (importError) {
      setError((importError as Error).message);
    } finally {
      setImportingBacktest(false);
    }
  };

  const exportRun = (runId: string, format: "json" | "csv") => {
    window.open(api.backtestExportUrl(runId, format), "_blank", "noopener,noreferrer");
  };

  const deleteStrategyLibraryItem = async (itemKey: string) => {
    const target = strategyLibraryItems.find((item) => item.key === itemKey);
    if (!target) {
      return;
    }
    setError("");
    try {
      for (const family of target.families) {
        for (const strategy of family.strategies) {
          await api.deleteStrategy(strategy.id);
        }
      }
      const nextStrategies = strategies.filter((item) => item.name.trim().toLowerCase() !== itemKey);
      setStrategies(nextStrategies);
      if (selectedLibraryItem?.key === itemKey) {
        setSelectedStrategyId(nextStrategies[0]?.id ?? "");
        setRunBundle(null);
        setComparisonBundle(null);
        setComparisonSummary(null);
      }
    } catch (deleteError) {
      setError((deleteError as Error).message);
    }
  };

  const toggleSidebarSection = (key: SidebarSectionKey) => {
    setSidebarSections((current) => ({
      ...current,
      [key]: !current[key],
    }));
  };

  const toggleWatchlist = () => {
    setWatchlistOpen((prev) => {
      const next = !prev;
      try { localStorage.setItem("algopine_watchlist_open", String(next)); } catch {}
      return next;
    });
  };

  const handleWatchlistSymbolClick = (symbol: string) => {
    setSymbol(symbol);
  };

  return (
    <main className="app-shell">
      <section className="topbar">
        <div className="topbar-copy">
          <div className="topbar-kicker">
            <span className="status-dot" />
            <span>MODEL 002</span>
          </div>
          <div className="topbar-brand">
            <h1>ALGOPINE</h1>
            <p>Strategy lab. Chart console. Historical playback.</p>
          </div>
        </div>
        <div className="workspace-mode-switch">
          <button
            type="button"
            className={workspaceMode === "strategy" ? "active" : ""}
            onClick={() => setWorkspaceMode("strategy")}
          >
            Strategy Lab
          </button>
          <button
            type="button"
            className={workspaceMode === "dhan" ? "active" : ""}
            onClick={() => setWorkspaceMode("dhan")}
          >
            Dhan Trades
          </button>
        </div>
        {error ? <div className="error-box">{error}</div> : null}
      </section>

      {workspaceMode === "dhan" ? (
        <DhanTradesDashboard />
      ) : (
      <section className={`workspace-grid ${watchlistOpen ? "watchlist-visible" : ""}`}>
        <aside className="control-panel">
          <div className="panel-block creation-panel-card">
            <div className="panel-section-head">
              <SectionLead icon="plus" title="Add" detail="Paste Pine or Python" />
              <div className="panel-section-actions">
                <button
                  type="button"
                  className="section-toggle-button"
                  aria-label={sidebarSections.addStrategy ? "Collapse add strategy" : "Expand add strategy"}
                  title={sidebarSections.addStrategy ? "Collapse add strategy" : "Expand add strategy"}
                  onClick={() => toggleSidebarSection("addStrategy")}
                >
                  <Icon name="chevron" className={sidebarSections.addStrategy ? "is-open" : ""} />
                </button>
              </div>
            </div>
            {sidebarSections.addStrategy ? (
              <>
                <input
                  type="text"
                  value={newStrategyName}
                  placeholder="My custom strategy"
                  onChange={(event) => setNewStrategyName(event.target.value)}
                />
                <textarea
                  rows={3}
                  value={newStrategyDescription}
                  placeholder="Short description"
                  onChange={(event) => setNewStrategyDescription(event.target.value)}
                />
                <div className="split-inputs">
                  <select value={newStrategyLanguage} onChange={(event) => changeNewStrategyLanguage(event.target.value as Language)}>
                    <option value="pine">Pine</option>
                    <option value="python">Python</option>
                  </select>
                  <button onClick={() => void createStrategy()} disabled={creatingStrategy}>
                    <Icon name="plus" />
                    {creatingStrategy ? "Creating..." : "Create"}
                  </button>
                </div>
                <label className="input-row">
                  <span>Generate paired version</span>
                  <input
                    type="checkbox"
                    checked={newStrategyGenerateAlternate}
                    onChange={(event) => setNewStrategyGenerateAlternate(event.target.checked)}
                  />
                </label>
                <label>Code Editor</label>
                <textarea
                  rows={12}
                  value={newStrategySource}
                  onChange={(event) => setNewStrategySource(event.target.value)}
                />
                <div className="muted-text">Saved as v1.</div>
              </>
            ) : (
              <div className="muted-text">Code goes here when you need it.</div>
            )}
          </div>

          <div className="panel-block strategy-library-panel">
            <div className="panel-section-head">
              <SectionLead icon="stack" title="Saved" detail={`${strategyLibraryItems.length} strategies`} />
              <div className="panel-section-actions">
                <button
                  type="button"
                  className="section-toggle-button"
                  aria-label={sidebarSections.savedStrategies ? "Collapse saved strategies" : "Expand saved strategies"}
                  title={sidebarSections.savedStrategies ? "Collapse saved strategies" : "Expand saved strategies"}
                  onClick={() => toggleSidebarSection("savedStrategies")}
                >
                  <Icon name="chevron" className={sidebarSections.savedStrategies ? "is-open" : ""} />
                </button>
              </div>
            </div>
            {sidebarSections.savedStrategies ? (
              <>
                <div className="strategy-browser">
                  {strategyLibraryItems.length > 0 ? (
                    strategyLibraryItems.map((item) => {
                      const family = item.representative;
                      const isActive = selectedFamily?.primary.name.trim().toLowerCase() === family.primary.name.trim().toLowerCase();
                      const pineAvailability = getFamilyLanguageAvailability(family, "pine");
                      const pythonAvailability = getFamilyLanguageAvailability(family, "python");
                      return (
                        <div
                          key={item.key}
                          className={`strategy-card ${isActive ? "active" : ""}`}
                          onClick={() => selectStrategyFamily(family.familyId)}
                        >
                          <div className="strategy-card-top">
                            <strong>{family.primary.name}</strong>
                            <div className="strategy-card-actions">
                              <button
                                type="button"
                                className="icon-button"
                                aria-label={`View code for ${family.primary.name}`}
                                title={`View code for ${family.primary.name}`}
                                onClick={(event) => {
                                  event.stopPropagation();
                                  selectStrategyFamily(family.familyId);
                                  setStrategyCodeOpen(true);
                                }}
                              >
                                <Icon name="code" />
                              </button>
                              <button
                                type="button"
                                className="icon-button"
                                aria-label={`Open setup for ${family.primary.name}`}
                                title={`Open setup for ${family.primary.name}`}
                                onClick={(event) => {
                                  event.stopPropagation();
                                  selectStrategyFamily(family.familyId);
                                  setSidebarSections((current) => ({ ...current, runSetup: true }));
                                }}
                              >
                                <Icon name="sliders" />
                              </button>
                              <button
                                type="button"
                                className="icon-button danger"
                                aria-label={`Delete ${family.primary.name}`}
                                onClick={(event) => {
                                  event.stopPropagation();
                                  void deleteStrategyLibraryItem(item.key);
                                }}
                              >
                                <Icon name="trash" />
                              </button>
                            </div>
                          </div>
                          <div className="strategy-badge-row">
                            <button
                              type="button"
                              className={`availability-badge strategy-badge-button ${availabilityTone(pineAvailability.state)} pine ${generatingAlternateLanguage === "pine" ? "loading" : ""}`}
                              title={availabilityTitle("pine", pineAvailability.state, Boolean(pineAvailability.strategy))}
                              disabled={
                                generatingAlternateLanguage === "pine"
                                || (!pineAvailability.strategy && (pineAvailability.state === "unavailable" || pineAvailability.state === "remote"))
                              }
                              onClick={(event) => {
                                event.stopPropagation();
                                void ensureStrategyLanguageForFamily(family, "pine");
                              }}
                            >
                              <span className="availability-icon">{languageBadgeIcon("pine")}</span>
                              {generatingAlternateLanguage === "pine"
                                ? "..."
                                : pineAvailability.strategy?.latest_version_number
                                  ? `v${pineAvailability.strategy.latest_version_number}`
                                  : availabilityShortLabel(pineAvailability.state)}
                            </button>
                            <button
                              type="button"
                              className={`availability-badge strategy-badge-button ${availabilityTone(pythonAvailability.state)} python ${generatingAlternateLanguage === "python" ? "loading" : ""}`}
                              title={availabilityTitle("python", pythonAvailability.state, Boolean(pythonAvailability.strategy))}
                              disabled={
                                generatingAlternateLanguage === "python"
                                || (!pythonAvailability.strategy && (pythonAvailability.state === "unavailable" || pythonAvailability.state === "remote"))
                              }
                              onClick={(event) => {
                                event.stopPropagation();
                                void ensureStrategyLanguageForFamily(family, "python");
                              }}
                            >
                              <span className="availability-icon">{languageBadgeIcon("python")}</span>
                              {generatingAlternateLanguage === "python"
                                ? "..."
                                : pythonAvailability.strategy?.latest_version_number
                                  ? `v${pythonAvailability.strategy.latest_version_number}`
                                  : availabilityShortLabel(pythonAvailability.state)}
                            </button>
                          </div>
                        </div>
                      );
                    })
                  ) : (
                    <div className="empty-panel">
                      No strategies saved yet. Open Add Strategy to create the first one.
                    </div>
                  )}
                </div>
                {selectedFamily ? (
                  <div className="language-pill-row">
                    {(["pine", "python"] as const).map((language) => {
                      const availability = getFamilyLanguageAvailability(selectedFamily, language);
                      const isActive = selectedStrategyId === availability.strategy?.id;
                      const isGenerating = generatingAlternateLanguage === language;
                      return (
                      <button
                        key={`${selectedFamily.familyId}-${language}`}
                        type="button"
                        className={`language-pill ${isActive ? "active" : ""} ${availability.state === "unavailable" ? "missing" : ""} ${availability.state === "remote" ? "remote" : ""} ${availability.state === "generate" ? "generate" : ""} ${isGenerating ? "loading" : ""}`}
                        onClick={() => void ensureStrategyLanguage(language)}
                        disabled={isGenerating || (!availability.strategy && (availability.state === "unavailable" || availability.state === "remote"))}
                        title={availabilityTitle(language, availability.state, Boolean(availability.strategy))}
                      >
                        {isGenerating ? `Generating ${language}` : `${language} · ${availabilityShortLabel(availability.state)}`}
                      </button>
                      );
                    })}
                  </div>
                ) : null}
              </>
            ) : (
              <div className="muted-text">Saved strategies are hidden until you expand this section.</div>
            )}
          </div>

          <div className="panel-block run-setup-panel">
            <div className="panel-section-head">
              <SectionLead
                icon="sliders"
                title="Run Setup"
                detail={`${dataSource === "yahoo_finance" ? "Yahoo" : dataSource === "dhan_data_api" ? "Dhan" : "Manual"} • ${dataSource === "dhan_data_api" ? dhanSecurityId : symbol} • ${timeframe}`}
              />
              <button
                type="button"
                className="section-toggle-button"
                aria-label={sidebarSections.runSetup ? "Collapse run setup" : "Expand run setup"}
                title={sidebarSections.runSetup ? "Collapse run setup" : "Expand run setup"}
                onClick={() => toggleSidebarSection("runSetup")}
              >
                <Icon name="chevron" className={sidebarSections.runSetup ? "is-open" : ""} />
              </button>
            </div>
            {sidebarSections.runSetup ? (
              <div className="setup-card-body">
                <div className="compact-grid">
                  <div>
                    <label>Data source</label>
                    <select value={dataSource} onChange={(event) => setDataSource(event.target.value as BacktestDataSource)}>
                      <option value="yahoo_finance">Yahoo Finance</option>
                      <option value="dhan_data_api">Dhan Data API</option>
                      <option value="manual_dataset">Manual dataset</option>
                    </select>
                  </div>
                  <div>
                    <label>Timeframe</label>
                    <select value={timeframe} onChange={(event) => setTimeframe(event.target.value as Timeframe)}>
                      {TIMEFRAMES.map((item) => (
                        <option key={item} value={item}>
                          {item}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>

                {dataSource === "yahoo_finance" ? (
                  <div>
                    <label>Yahoo period</label>
                    <select value={yahooPeriod} onChange={(event) => setYahooPeriod(event.target.value)}>
                      {YAHOO_PERIODS.map((item) => (
                        <option key={item.value} value={item.value}>
                          {item.label}
                        </option>
                      ))}
                    </select>
                  </div>
                ) : null}

                {dataSource === "dhan_data_api" ? (
                  <div className="provider-limit-note">
                    <strong>{dhanCredentials?.configured ? "Dhan credentials saved" : "Dhan credentials required"}</strong>
                    <span>
                      {dhanCredentials?.configured
                        ? `Using saved Data API token${dhanCredentials.client_id ? ` for ${dhanCredentials.client_id}` : ""}.`
                        : "Save your Dhan Data API token once here; backtests will reuse it locally."}
                    </span>
                  </div>
                ) : null}

                <div className="compact-grid">
                  <div>
                    <label>Segment</label>
                    <select value={segment} onChange={(event) => changeSegment(event.target.value as Segment)}>
                      <option value="INDEX">Index</option>
                      <option value="EQUITY">Equity</option>
                      <option value="OPTION">Options</option>
                      <option value="MULTI_FACTOR_500">Multifactor 500</option>
                    </select>
                  </div>
                  {dataSource === "yahoo_finance" ? (
                    <div>
                      <label>Yahoo symbol</label>
                      <input
                        value={symbol}
                        placeholder="^NSEI, RELIANCE.NS, AAPL"
                        onChange={(event) => setSymbol(event.target.value)}
                      />
                    </div>
                  ) : dataSource === "dhan_data_api" ? (
                    <div>
                      <label>NSE symbol / Dhan ID</label>
                      <input
                        value={dhanSecurityId}
                        placeholder="RELIANCE, ABB, NIFTY, or 2885"
                        onChange={(event) => setDhanSecurityId(event.target.value)}
                      />
                    </div>
                  ) : (
                    <div>
                      <label>Manual dataset</label>
                      <select
                        value={datasetId || ""}
                        onChange={(event) => setDatasetId(event.target.value || null)}
                      >
                        <option value="">Select dataset</option>
                        {datasets.map((d) => (
                          <option key={d.id} value={d.id}>
                            {d.name} ({d.bar_count} bars, {d.timeframe})
                          </option>
                        ))}
                      </select>
                    </div>
                  )}
                </div>

                {dataSource === "dhan_data_api" ? (
                  <div className="compact-grid">
                    <div>
                      <label>Exchange segment</label>
                      <select value={dhanExchangeSegment} onChange={(event) => setDhanExchangeSegment(event.target.value)}>
                        <option value="NSE_EQ">NSE equity</option>
                        <option value="NSE_FNO">NSE F&O</option>
                        <option value="IDX_I">Index</option>
                        <option value="BSE_EQ">BSE equity</option>
                        <option value="MCX_COMM">MCX commodity</option>
                      </select>
                    </div>
                    <div>
                      <label>Instrument</label>
                      <select value={dhanInstrument} onChange={(event) => setDhanInstrument(event.target.value)}>
                        <option value="EQUITY">Equity</option>
                        <option value="INDEX">Index</option>
                        <option value="FUTSTK">Stock future</option>
                        <option value="FUTIDX">Index future</option>
                        <option value="OPTSTK">Stock option</option>
                        <option value="OPTIDX">Index option</option>
                      </select>
                    </div>
                  </div>
                ) : null}

                {dataSource === "manual_dataset" ? (
                  <div>
                    {selectedDataset ? (
                      <div className="dataset-selected-card setup-selected-dataset">
                        <strong>{selectedDataset.name}</strong>
                        <span>{selectedDataset.symbol_hint || "Manual"} · {selectedDataset.timeframe} · {selectedDataset.bar_count} bars</span>
                      </div>
                    ) : null}
                    {datasets.length === 0 && (
                      <div className="muted-text dataset-inline-note">
                        No datasets yet. Expand <strong>Datasets</strong> to import one.
                      </div>
                    )}
                  </div>
                ) : null}

                <div className="date-grid">
                  <div>
                    <label>Start</label>
                    <input type="date" value={startDate} onChange={(event) => setStartDate(event.target.value)} />
                  </div>
                  <div>
                    <label>End</label>
                    <input type="date" value={endDate} onChange={(event) => setEndDate(event.target.value)} />
                  </div>
                </div>
                {dataSource === "yahoo_finance" ? (
                  <div className="provider-limit-note">
                    <strong>Yahoo coverage</strong>
                    <span>{yahooCoverageNote(timeframe, symbol, yahooPeriod)}</span>
                  </div>
                ) : null}
                {dataSource === "dhan_data_api" ? (
                  <div className="provider-limit-note">
                    <strong>Dhan coverage</strong>
                    <span>Type the official NSE symbol. AlgoPine resolves Dhan security IDs from Dhan's instrument master; raw security IDs still work.</span>
                  </div>
                ) : null}

                {dataSource === "dhan_data_api" ? (
                  <div className="panel-block compact-subpanel">
                    <label>Dhan Data API credentials</label>
                    <div className="input-grid">
                      <label className="input-row">
                        <span>Client ID</span>
                        <input value={dhanClientId} placeholder="Optional client ID" onChange={(event) => setDhanClientId(event.target.value)} />
                      </label>
                      <label className="input-row">
                        <span>Access token / key</span>
                        <input
                          value={dhanAccessToken}
                          type="password"
                          placeholder={dhanCredentials?.configured ? "Saved locally" : "Paste Data API token"}
                          onChange={(event) => setDhanAccessToken(event.target.value)}
                        />
                      </label>
                    </div>
                    <div className="inline-actions">
                      <button type="button" className="secondary-button" onClick={() => void saveDhanCredentials()} disabled={savingDhanCredentials}>
                        {dhanCredentials?.configured ? "Update token" : "Save token"}
                      </button>
                      <button type="button" className="ghost-button" onClick={() => void clearDhanCredentials()} disabled={savingDhanCredentials || !dhanCredentials?.configured}>
                        Clear
                      </button>
                    </div>
                  </div>
                ) : null}

                <div className="panel-block compact-subpanel">
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '8px' }}>
                    <label style={{ margin: 0 }}>Strategy Inputs</label>
                    {selectedStrategy && (
                      <button
                        type="button"
                        className="icon-action-btn"
                        title="Configure Strategy Properties"
                        onClick={() => {
                          setStrategySettingsTab("Properties");
                          setStrategySettingsOpen(true);
                        }}
                        style={{
                          background: 'none',
                          border: 'none',
                          color: 'rgba(255,255,255,0.6)',
                          cursor: 'pointer',
                          display: 'inline-flex',
                          alignItems: 'center',
                          padding: '4px',
                          borderRadius: '4px',
                          transition: 'color 0.2s, background 0.2s',
                        }}
                        onMouseEnter={(e) => {
                          e.currentTarget.style.color = '#fff';
                          e.currentTarget.style.background = 'rgba(255,255,255,0.1)';
                        }}
                        onMouseLeave={(e) => {
                          e.currentTarget.style.color = 'rgba(255,255,255,0.6)';
                          e.currentTarget.style.background = 'none';
                        }}
                      >
                        <Icon name="sliders" />
                      </button>
                    )}
                  </div>
                  <div className="input-grid">
                    {(version?.input_schema ?? []).map((field) => {
                      const value = inputValues[field.name] ?? field.default;
                      return (
                        <label key={field.name} className="input-row">
                          <span>{field.label}</span>
                          {field.type === "bool" ? (
                            <input
                              type="checkbox"
                              checked={Boolean(value)}
                              onChange={(event) => setInput(field, event.target.checked)}
                            />
                          ) : (
                            <input
                              type={field.type === "string" ? "text" : "number"}
                              value={String(value)}
                              onChange={(event) => setInput(field, event.target.value)}
                            />
                          )}
                        </label>
                      );
                    })}
                  </div>
                </div>
              </div>
            ) : (
              <div className="muted-text">Primary run controls are collapsed.</div>
            )}
          </div>

          <button
            className="run-button primary-run-button"
            onClick={() => void runBacktest()}
            disabled={runDisabled}
            title={runDisabledReason || activeRunLabel}
          >
            <Icon name={runBothVersions ? "compare" : "play"} />
            {running ? "Running..." : activeRunLabel}
          </button>

          <div className="panel-block advanced-panel">
            <div className="panel-section-head">
              <SectionLead icon="spark" title="Advanced" detail="Compare • stress • options" />
              <button
                type="button"
                className="section-toggle-button"
                aria-label={sidebarSections.advancedSettings ? "Collapse advanced settings" : "Expand advanced settings"}
                title={sidebarSections.advancedSettings ? "Collapse advanced settings" : "Expand advanced settings"}
                onClick={() => toggleSidebarSection("advancedSettings")}
              >
                <Icon name="chevron" className={sidebarSections.advancedSettings ? "is-open" : ""} />
              </button>
            </div>
            {sidebarSections.advancedSettings ? (
              <>
                {segment === "OPTION" ? (
                  <div className="panel-block compact-subpanel">
                    <label>Option Legs JSON</label>
                    <textarea value={optionLegsJson} onChange={(event) => setOptionLegsJson(event.target.value)} rows={10} />
                  </div>
                ) : null}

                <div className="panel-block compact-subpanel">
                  <label>Execution</label>
                  <div className="input-grid">
                    <label className="input-row">
                      <span>Run both Pine/Python versions</span>
                      <input
                        type="checkbox"
                        checked={runBothVersions}
                        onChange={(event) => setRunBothVersions(event.target.checked)}
                      />
                    </label>
                  </div>
                </div>

                <div className="panel-block compact-subpanel">
                  <label>Strategy Properties</label>
                  <div className="input-grid">
                    <label className="input-row">
                      <span>Initial Capital</span>
                      <input
                        type="number"
                        value={executionSettings.initial_capital}
                        onChange={(event) => setExecutionSettings(prev => ({
                          ...prev,
                          initial_capital: Number.parseFloat(event.target.value) || 0,
                        }))}
                      />
                    </label>
                    <label className="input-row">
                      <span>Base Currency</span>
                      <select
                        value={executionSettings.currency}
                        onChange={(event) => setExecutionSettings(prev => ({
                          ...prev,
                          currency: event.target.value,
                        }))}
                      >
                        <option value="INR">INR</option>
                        <option value="USD">USD</option>
                        <option value="EUR">EUR</option>
                        <option value="GBP">GBP</option>
                      </select>
                    </label>
                    <div className="input-row-multi">
                      <span>Default order size</span>
                      <div className="multi-field-group">
                        <input
                          type="number"
                          value={executionSettings.order_size_value}
                          onChange={(event) => setExecutionSettings(prev => ({
                            ...prev,
                            order_size_value: Number.parseFloat(event.target.value) || 0,
                          }))}
                        />
                        <select
                          value={executionSettings.order_size_type}
                          onChange={(event) => setExecutionSettings(prev => ({
                            ...prev,
                            order_size_type: event.target.value as any,
                          }))}
                        >
                          <option value="percent_of_equity">% of equity</option>
                          <option value="contracts">Contracts</option>
                          <option value="cash">Cash</option>
                        </select>
                      </div>
                    </div>
                    <label className="input-row">
                      <span>Pyramiding (max orders)</span>
                      <input
                        type="number"
                        min={0}
                        value={executionSettings.pyramiding}
                        onChange={(event) => setExecutionSettings(prev => ({
                          ...prev,
                          pyramiding: Number.parseInt(event.target.value, 10) || 0,
                        }))}
                      />
                    </label>
                    <div className="input-row-multi">
                      <span>Commission</span>
                      <div className="multi-field-group">
                        <input
                          type="number"
                          value={executionSettings.commission_value}
                          onChange={(event) => setExecutionSettings(prev => ({
                            ...prev,
                            commission_value: Number.parseFloat(event.target.value) || 0,
                          }))}
                        />
                        <select
                          value={executionSettings.commission_type}
                          onChange={(event) => setExecutionSettings(prev => ({
                            ...prev,
                            commission_type: event.target.value as any,
                          }))}
                        >
                          <option value="percent_of_value">% of value</option>
                          <option value="cash_per_contract">per contract</option>
                          <option value="cash_per_order">per order</option>
                        </select>
                      </div>
                    </div>
                    <label className="input-row">
                      <span>Verify price for limit orders (ticks)</span>
                      <input
                        type="number"
                        min={0}
                        value={executionSettings.verify_price_for_limit_orders}
                        onChange={(event) => setExecutionSettings(prev => ({
                          ...prev,
                          verify_price_for_limit_orders: Number.parseInt(event.target.value, 10) || 0,
                        }))}
                      />
                    </label>
                    <label className="input-row">
                      <span>Slippage (ticks)</span>
                      <input
                        type="number"
                        min={0}
                        value={executionSettings.slippage}
                        onChange={(event) => setExecutionSettings(prev => ({
                          ...prev,
                          slippage: Number.parseInt(event.target.value, 10) || 0,
                        }))}
                      />
                    </label>
                    <label className="input-row">
                      <span>Margin for long positions (%)</span>
                      <input
                        type="number"
                        min={0}
                        max={100}
                        value={executionSettings.margin_long}
                        onChange={(event) => setExecutionSettings(prev => ({
                          ...prev,
                          margin_long: Number.parseFloat(event.target.value) || 100,
                        }))}
                      />
                    </label>
                    <label className="input-row">
                      <span>Margin for short positions (%)</span>
                      <input
                        type="number"
                        min={0}
                        max={100}
                        value={executionSettings.margin_short}
                        onChange={(event) => setExecutionSettings(prev => ({
                          ...prev,
                          margin_short: Number.parseFloat(event.target.value) || 100,
                        }))}
                      />
                    </label>
                    <label className="input-row">
                      <span>Recalculate: After order is filled</span>
                      <input
                        type="checkbox"
                        checked={executionSettings.recalculate_after_order_filled}
                        onChange={(event) => setExecutionSettings(prev => ({
                          ...prev,
                          recalculate_after_order_filled: event.target.checked,
                        }))}
                      />
                    </label>
                    <label className="input-row">
                      <span>Recalculate: On every tick</span>
                      <input
                        type="checkbox"
                        checked={executionSettings.recalculate_on_every_tick}
                        onChange={(event) => setExecutionSettings(prev => ({
                          ...prev,
                          recalculate_on_every_tick: event.target.checked,
                        }))}
                      />
                    </label>
                    <label className="input-row">
                      <span>Fill orders: Using bar magnifier</span>
                      <input
                        type="checkbox"
                        checked={executionSettings.use_bar_magnifier}
                        onChange={(event) => setExecutionSettings(prev => ({
                          ...prev,
                          use_bar_magnifier: event.target.checked,
                        }))}
                      />
                    </label>
                  </div>
                </div>

                <div className="muted-text">If the alternate version is missing, AlgoPine will try to generate it before running the comparison.</div>

                <div className="panel-block compact-subpanel">
                  <label>Robustness Checks</label>
                  <div className="input-grid">
                    <label className="input-row">
                      <span>Parameter Sensitivity</span>
                      <input
                        type="checkbox"
                        checked={robustnessSettings.parameter_sensitivity}
                        onChange={(event) => setRobustnessToggle("parameter_sensitivity", event.target.checked)}
                      />
                    </label>
                    <label className="input-row">
                      <span>Walk-Forward</span>
                      <input
                        type="checkbox"
                        checked={robustnessSettings.walk_forward}
                        onChange={(event) => setRobustnessToggle("walk_forward", event.target.checked)}
                      />
                    </label>
                    <label className="input-row">
                      <span>Walk-Forward Train Months</span>
                      <input
                        type="number"
                        min={3}
                        max={36}
                        value={String(robustnessSettings.walk_forward_train_months)}
                        onChange={(event) => setRobustnessToggle("walk_forward_train_months", Number.parseInt(event.target.value, 10) || 12)}
                      />
                    </label>
                    <label className="input-row">
                      <span>Walk-Forward Test Months</span>
                      <input
                        type="number"
                        min={1}
                        max={12}
                        value={String(robustnessSettings.walk_forward_test_months)}
                        onChange={(event) => setRobustnessToggle("walk_forward_test_months", Number.parseInt(event.target.value, 10) || 3)}
                      />
                    </label>
                    <label className="input-row">
                      <span>Walk-Forward Folds</span>
                      <input
                        type="number"
                        min={2}
                        max={12}
                        value={String(robustnessSettings.walk_forward_folds)}
                        onChange={(event) => setRobustnessToggle("walk_forward_folds", Number.parseInt(event.target.value, 10) || 3)}
                      />
                    </label>
                    <label className="input-row">
                      <span>Monte Carlo</span>
                      <input
                        type="checkbox"
                        checked={robustnessSettings.monte_carlo}
                        onChange={(event) => setRobustnessToggle("monte_carlo", event.target.checked)}
                      />
                    </label>
                    <label className="input-row">
                      <span>Monte Carlo Iterations</span>
                      <input
                        type="number"
                        min={50}
                        max={1000}
                        step={50}
                        value={String(robustnessSettings.monte_carlo_iterations)}
                        onChange={(event) => setRobustnessToggle("monte_carlo_iterations", Number.parseInt(event.target.value, 10) || 250)}
                      />
                    </label>
                    <label className="input-row">
                      <span>Return Distribution</span>
                      <input
                        type="checkbox"
                        checked={robustnessSettings.return_distribution}
                        onChange={(event) => setRobustnessToggle("return_distribution", event.target.checked)}
                      />
                    </label>
                  </div>
                  <div className="muted-text">Walk-forward runs use rolling train/test windows and a default 0.1% transaction-cost model so degradation shows up before you trust the curve.</div>
                </div>
              </>
            ) : (
              <div className="muted-text">Open this section to adjust indicators, execution mode, or robustness settings.</div>
            )}
          </div>

          <section className="history-panel run-history-panel">
            <div className="panel-section-head">
              <SectionLead icon="history" title="History" detail={historyLoading ? "Refreshing" : `${runHistory.length} saved`} />
              <button
                type="button"
                className="section-toggle-button"
                aria-label={sidebarSections.recentRuns ? "Collapse history" : "Expand history"}
                title={sidebarSections.recentRuns ? "Collapse history" : "Expand history"}
                onClick={() => toggleSidebarSection("recentRuns")}
              >
                <Icon name="chevron" className={sidebarSections.recentRuns ? "is-open" : ""} />
              </button>
            </div>
            {sidebarSections.recentRuns ? (
              <div className="history-list">
                <div className="backtest-transfer-panel">
                  <div>
                    <strong>Backtest files</strong>
                    <span>Import TradingView CSV or AlgoPine JSON. Export opened runs for external analysis.</span>
                  </div>
                  <label className="backtest-import-drop">
                    <Icon name="upload" />
                    <span>{importingBacktest ? "Importing..." : "Import backtest"}</span>
                    <input
                      type="file"
                      accept=".csv,.json,text/csv,application/json"
                      disabled={importingBacktest || !version}
                      onChange={(event) => {
                        const selectedFile = event.target.files?.[0] ?? null;
                        void importBacktestFile(selectedFile);
                        event.currentTarget.value = "";
                      }}
                    />
                  </label>
                  {displayedBundle ? (
                    <div className="backtest-export-actions">
                      <button type="button" onClick={() => exportRun(displayedBundle.id, "json")}>
                        <Icon name="download" />
                        Export JSON
                      </button>
                      <button type="button" onClick={() => exportRun(displayedBundle.id, "csv")}>
                        <Icon name="table" />
                        Export CSV
                      </button>
                    </div>
                  ) : (
                    <div className="muted-text">Open a saved run before exporting.</div>
                  )}
                </div>
                {runHistory.map((item) => (
                  <div
                    key={item.id}
                    className={`history-item ${runBundle?.id === item.id ? "active" : ""}`}
                  >
                    <div className="history-item-top">
                      <strong>{item.symbol}</strong>
                      <div className="history-top-badges">
                        <span className={`availability-badge available compact ${item.language}`}>
                          <span className="availability-icon">{languageBadgeIcon(item.language)}</span>
                          <span>{languageBadgeLabel(item.language)}</span>
                        </span>
                        <span>{item.timeframe}</span>
                      </div>
                    </div>
                    <div className="history-item-meta">
                      {item.start_date} to {item.end_date}
                    </div>
                    <div className="history-item-stats">
                      <span className={item.total_pnl_amount >= 0 ? "profit" : "loss"}>
                        {formatSignedMetric(item.total_pnl_amount)}
                      </span>
                      <span>{item.total_trades} trades</span>
                      <span>PF {numberFormatter.format(item.profit_factor)}</span>
                    </div>
                    <div className="history-item-meta">{shortDateFormatter.format(new Date(item.created_at))}</div>
                    <div className="history-actions">
                      <button type="button" onClick={() => void loadHistoricalRun(item)}>
                        <Icon name="chart" />
                        Open
                      </button>
                      <button type="button" className="icon-button danger" aria-label={`Delete run ${item.id}`} onClick={() => void deleteRun(item.id)}>
                        <Icon name="trash" />
                      </button>
                    </div>
                  </div>
                ))}
                {!historyLoading && runHistory.length === 0 ? (
                  <div className="empty-panel">No saved runs for this strategy yet.</div>
                ) : null}
              </div>
            ) : (
              <div className="muted-text">Saved runs are hidden until you expand this section.</div>
            )}
          </section>

          <div className="panel-block advanced-panel datasets-panel">
            <div className="panel-section-head">
              <SectionLead icon="chart" title="Datasets" detail={selectedDataset ? `Manual: ${selectedDataset.symbol_hint || selectedDataset.name}` : `${datasets.length} saved`} />
              <button
                type="button"
                className="section-toggle-button"
                aria-label={sidebarSections.datasets ? "Collapse datasets" : "Expand datasets"}
                title={sidebarSections.datasets ? "Collapse datasets" : "Expand datasets"}
                onClick={() => toggleSidebarSection("datasets")}
              >
                <Icon name="chevron" className={sidebarSections.datasets ? "is-open" : ""} />
              </button>
            </div>
            {sidebarSections.datasets ? (
              <div className="panel-block compact-subpanel">
                <DatasetUploader selectedId={datasetId} onSelect={(id) => { setDatasetId(id); if (id) setDataSource("manual_dataset"); }} onListChange={setDatasets} />
              </div>
            ) : (
              <div className="muted-text">Yahoo Finance runs directly by default. Upload or save chart data here only when you want a manual override.</div>
            )}
          </div>
        </aside>

        <section className="workspace-stage">
        <section className="chart-area">
          <div className="chart-header">
            <div className="chart-title-indicators-row">
              <div>
                <h2>
                  {getSymbolDisplayName(symbol)} {timeframe}
                </h2>
                <p>{displayedBundle ? (activeRunCreatedAt ? `Updated ${activeRunCreatedAt}` : "Run loaded") : "Idle. Load a run to arm the console."}</p>
              </div>

              {/* Chart Indicators Dropdown Button and Dropdown Menu */}
              <div className="chart-indicators-menu-container" ref={chartIndicatorMenuRef}>
                <button
                  type="button"
                  className={`chart-indicators-trigger-btn ${showChartIndicatorsDropdown ? "active" : ""}`}
                  onClick={() => setShowChartIndicatorsDropdown(!showChartIndicatorsDropdown)}
                >
                  <Icon name="layers" />
                  <span>Indicators</span>
                  {attachedIndicators.length > 0 ? (
                    <span className="indicator-badge-count">{attachedIndicators.length}</span>
                  ) : null}
                  <Icon name="chevron" className={`dropdown-chevron ${showChartIndicatorsDropdown ? "is-open" : ""}`} />
                </button>

                {showChartIndicatorsDropdown && (
                  <div className="chart-indicator-dropdown" onClick={(e) => e.stopPropagation()}>
                    {!selectedStrategyId ? (
                      <div className="dropdown-no-strategy">
                        Please select or create a strategy from the left sidebar to manage and apply indicators to the chart.
                      </div>
                    ) : (
                      <>
                        <div className="dropdown-tabs">
                          <button
                            type="button"
                            className={indicatorDropdownTab === "library" ? "active" : ""}
                            onClick={() => setIndicatorDropdownTab("library")}
                          >
                            Library & Active
                          </button>
                          <button
                            type="button"
                            className={indicatorDropdownTab === "tradingview" ? "active" : ""}
                            onClick={() => setIndicatorDropdownTab("tradingview")}
                          >
                            Search TV
                          </button>
                          <button
                            type="button"
                            className={indicatorDropdownTab === "import" ? "active" : ""}
                            onClick={() => setIndicatorDropdownTab("import")}
                          >
                            Import Pine
                          </button>
                        </div>

                        <div className="dropdown-tab-content">
                          {indicatorDropdownTab === "library" && (
                            <div className="dropdown-tab-library">
                              {/* Attached Section */}
                              <div className="dropdown-section">
                                <label className="section-label">Active on Chart ({attachedIndicators.length})</label>
                                {attachedIndicators.length > 0 ? (
                                  <div className="active-indicators-list">
                                    {attachedIndicators.map((instance) => (
                                      <div key={instance.id} className="active-indicator-row-item">
                                        <div className="active-indicator-info">
                                          <strong>{instance.display_name}</strong>
                                          <div className="active-indicator-badges">
                                            <span className={`availability-badge available compact ${instance.engine === "tradingview_remote" ? "pine" : "python"}`}>
                                              {indicatorEngineLabel(instance.engine)}
                                            </span>
                                            <span className="availability-badge compact">{indicatorSourceLabel(instance.source_type)}</span>
                                          </div>
                                        </div>
                                        <div className="active-indicator-actions">
                                          {instance.engine === "tradingview_remote" && (
                                            <button
                                              type="button"
                                              className="icon-action-btn"
                                              title="Sync Remote Indicator"
                                              onClick={() => void syncRemoteIndicator(instance.id)}
                                            >
                                              <Icon name="focus" />
                                            </button>
                                          )}
                                          <button
                                            type="button"
                                            className="icon-action-btn"
                                            title="Settings"
                                            onClick={() => setIndicatorDialogInstanceId(instance.id)}
                                          >
                                            <Icon name="sliders" />
                                          </button>
                                          <button
                                            type="button"
                                            className="icon-action-btn danger"
                                            title="Remove"
                                            onClick={() => void removeIndicatorInstance(instance.id)}
                                          >
                                            <Icon name="trash" />
                                          </button>
                                        </div>
                                      </div>
                                    ))}
                                  </div>
                                ) : (
                                  <div className="empty-section-text">No active indicators on chart.</div>
                                )}
                              </div>

                              {/* Available Library Section */}
                              <div className="dropdown-section">
                                <label className="section-label">Available Library</label>
                                <input
                                  type="text"
                                  className="library-search-input"
                                  placeholder="Search library..."
                                  value={localLibrarySearch}
                                  onChange={(e) => setLocalLibrarySearch(e.target.value)}
                                />
                                <div className="library-indicators-list">
                                  {indicators
                                    .filter((indicator) => {
                                      const query = localLibrarySearch.toLowerCase();
                                      return (
                                        indicator.name.toLowerCase().includes(query) ||
                                        (indicator.display_name && indicator.display_name.toLowerCase().includes(query))
                                      );
                                    })
                                    .map((indicator) => {
                                      const checked = attachedIndicatorInstanceIds.some((instanceId) =>
                                        indicatorInstances.find((instance) => instance.id === instanceId && instance.indicator_id === indicator.id)
                                      );
                                      return (
                                        <label key={indicator.id} className="library-indicator-checkbox-row">
                                          <div className="library-indicator-checkbox-label">
                                            <span>{indicator.display_name ?? indicator.name}</span>
                                            <small className="label-support">{`${indicatorEngineLabel(indicator.engine)} • ${indicatorSourceLabel(indicator.source_type)}`}</small>
                                          </div>
                                          <input
                                            type="checkbox"
                                            checked={checked}
                                            onChange={(event) => void toggleLibraryIndicator(indicator, event.target.checked)}
                                          />
                                        </label>
                                      );
                                    })}
                                </div>
                              </div>
                            </div>
                          )}

                          {indicatorDropdownTab === "tradingview" && (
                            <div className="dropdown-tab-tradingview">
                              <div className="split-inputs dropdown-search-row">
                                <input
                                  type="text"
                                  value={indicatorSearchQuery}
                                  placeholder="EMA, Supertrend, LuxAlgo..."
                                  onChange={(event) => void searchTradingViewIndicators(event.target.value)}
                                />
                                <button type="button" className="link-tv-btn" onClick={() => void launchTradingView()}>
                                  <Icon name="focus" />
                                  Link
                                </button>
                              </div>
                              <div className="muted-text compact-note">
                                {tradingViewSession?.status === "running"
                                  ? `Linked to ${tradingViewSession.browser_name ?? "TradingView"}`
                                  : "Search and attach built-in, protected, or source-visible TradingView indicators."}
                              </div>
                              <div className="tradingview-search-results">
                                {searchingIndicators ? <div className="muted-text">Searching...</div> : null}
                                {!searchingIndicators && indicatorSearchResults.length > 0 ? (
                                  indicatorSearchResults.slice(0, 8).map((result) => (
                                    <div key={result.id} className="tv-search-result-card">
                                      <div className="tv-search-result-info">
                                        <strong>{result.display_name}</strong>
                                        <div className="tv-result-badges">
                                          <span className={`availability-badge available compact ${result.engine === "tradingview_remote" ? "pine" : "python"}`}>
                                            {indicatorEngineLabel(result.engine)}
                                          </span>
                                          <span className="availability-badge compact">{indicatorSourceLabel(result.source_type)}</span>
                                        </div>
                                      </div>
                                      <button type="button" className="add-tv-indicator-btn" onClick={() => void attachSearchIndicator(result)}>
                                        <Icon name="plus" />
                                        Add
                                      </button>
                                    </div>
                                  ))
                                ) : !searchingIndicators && indicatorSearchQuery ? (
                                  <div className="empty-section-text">No results found.</div>
                                ) : null}
                              </div>
                            </div>
                          )}

                          {indicatorDropdownTab === "import" && (
                            <div className="dropdown-tab-import">
                              <div className="import-field-group">
                                <label>Indicator Name</label>
                                <input
                                  type="text"
                                  value={newIndicatorName}
                                  placeholder="Indicator name"
                                  onChange={(event) => setNewIndicatorName(event.target.value)}
                                />
                              </div>
                              <div className="import-field-group">
                                <label>Description</label>
                                <textarea
                                  rows={2}
                                  value={newIndicatorDescription}
                                  placeholder="Short description"
                                  onChange={(event) => setNewIndicatorDescription(event.target.value)}
                                />
                              </div>
                              <div className="import-field-group">
                                <label>TradingView Name (optional)</label>
                                <input
                                  type="text"
                                  value={newIndicatorTradingViewName}
                                  placeholder="TradingView name (optional)"
                                  onChange={(event) => setNewIndicatorTradingViewName(event.target.value)}
                                />
                              </div>
                              <div className="import-field-group">
                                <label>Pine Script Source Code</label>
                                <textarea
                                  rows={6}
                                  className="monospace-code-textarea"
                                  value={newIndicatorSource}
                                  placeholder="//@version=6..."
                                  onChange={(event) => setNewIndicatorSource(event.target.value)}
                                />
                              </div>
                              <div className="import-actions-row">
                                <span className="muted-text compact-note">Create Pine indicators.</span>
                                <button type="button" className="create-indicator-btn" onClick={() => void createIndicator()} disabled={creatingIndicator}>
                                  {creatingIndicator ? "Creating..." : "Create Indicator"}
                                </button>
                              </div>
                            </div>
                          )}
                        </div>
                      </>
                    )}
                  </div>
                )}
              </div>
            </div>
            {comparisonBundle ? (
              <div className="compare-switch">
                <button type="button" className={activeRunView === "primary" ? "active" : ""} onClick={() => setActiveRunView("primary")}>
                  {selectedStrategy?.language === "pine" ? "Pine" : "Python"}
                </button>
                <button type="button" className={activeRunView === "alternate" ? "active" : ""} onClick={() => setActiveRunView("alternate")}>
                  {selectedStrategy?.language === "pine" ? "Python" : "Pine"}
                </button>
              </div>
            ) : null}
            <div className="headline-strip">
              {displayedBundle
                ? Object.entries(displayedBundle.headline_metrics).map(([key, value]) => (
                    <div key={key} className="metric-pill">
                      <span>{compactHeadlineLabel(key)}</span>
                      <strong>{formatMetricValue(value)}</strong>
                    </div>
                  ))
                : null}
            </div>
          </div>

          <section className="chart-context-strip">
            <div className="context-strip-group">
              <span className="group-label">
                <Icon name="layers" />
                <span>Run</span>
              </span>
              <div className="group-content" style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                <span className="strip-text font-semibold">{selectedStrategy?.name ?? "Strategy"}</span>
                <span className="strip-badge">{selectedStrategy?.language ?? "language"}</span>
                {version && <span className="strip-badge">v{version.version}</span>}
                <span className="strip-text text-muted">{startDate} to {endDate}</span>
                {activeRunCreatedAt && <span className="strip-text text-muted">({activeRunCreatedAt})</span>}
                {selectedStrategy && (
                  <button
                    type="button"
                    className="icon-action-btn"
                    title="Strategy Settings"
                    onClick={() => {
                      setStrategySettingsTab("Inputs");
                      setStrategySettingsOpen(true);
                    }}
                    style={{
                      background: 'none',
                      border: 'none',
                      color: 'rgba(255,255,255,0.6)',
                      cursor: 'pointer',
                      display: 'inline-flex',
                      alignItems: 'center',
                      padding: '4px',
                      borderRadius: '4px',
                      transition: 'color 0.2s, background 0.2s',
                    }}
                    onMouseEnter={(e) => {
                      e.currentTarget.style.color = '#fff';
                      e.currentTarget.style.background = 'rgba(255,255,255,0.1)';
                    }}
                    onMouseLeave={(e) => {
                      e.currentTarget.style.color = 'rgba(255,255,255,0.6)';
                      e.currentTarget.style.background = 'none';
                    }}
                  >
                    <Icon name="sliders" />
                  </button>
                )}
              </div>
            </div>

            <div className="context-strip-group flex-1">
              <span className="group-label">
                <Icon name="stack" />
                <span>Layers</span>
              </span>
              <div className="group-content layers-content">
                {overlayLegend.length > 0 ? (
                  overlayLegend.map((item) => (
                    <span key={item.id} className="strip-layer-pill">
                      <span className="indicator-swatch" style={{ backgroundColor: item.color }} />
                      <span className="layer-label">{item.label}</span>
                      {item.value !== null && (
                        <span className="layer-value">{numberFormatter.format(item.value)}</span>
                      )}
                    </span>
                  ))
                ) : (
                  <span className="strip-text text-muted">No active overlays</span>
                )}
              </div>
            </div>

            <div className="context-strip-group">
              <span className="group-label">
                <Icon name="focus" />
                <span>Focus</span>
              </span>
              <div className="group-content">
                {selectedTrade ? (
                  <span className="strip-trade-pill">
                    <span className="trade-no">#{String(selectedTrade.trade_no)}</span>
                    <span className={`trade-side ${String(selectedTrade.side).toLowerCase()}`}>{String(selectedTrade.side)}</span>
                    <span className={`trade-pnl ${Number(selectedTrade.net_pnl_amount) >= 0 ? "profit" : "loss"}`}>
                      {formatSignedMetric(Number(selectedTrade.net_pnl_amount))}
                    </span>
                    <span className="trade-time text-muted">
                      {String(selectedTrade.entry_timestamp)} → {String(selectedTrade.exit_timestamp)}
                    </span>
                  </span>
                ) : (
                  <span className="strip-text text-muted">No trade focused</span>
                )}
              </div>
            </div>
          </section>

          {horizontalLevels.length > 0 ? (
            <div className="level-strip">
              {horizontalLevels.map((level, index) => (
                <span key={`${String(level.label ?? "level")}-${index}`} className="level-chip">
                  {String(level.label ?? `Level ${index + 1}`)} {level.value !== undefined ? numberFormatter.format(Number(level.value)) : ""}
                </span>
              ))}
            </div>
          ) : null}

          <ChartView
            payload={displayedBundle?.chart_payload ?? null}
            analyticsSeries={displayedBundle?.analytics_series ?? null}
            selectedTrade={selectedTrade}
            selectedTradeNo={selectedTradeNo}
          />

          <section className="tester-dock">
            <div className="tester-tabs">
              {testerTabs.map((tab) => (
                <button
                  key={tab.key}
                  className={selectedTab === tab.key ? "active" : ""}
                  onClick={() => setSelectedTab(tab.key)}
                >
                  <span className="tab-label">
                    <Icon name={tab.icon} />
                    {tab.label}
                  </span>
                </button>
              ))}
            </div>

            {selectedTab === "Overview" ? (
              <div className="overview-grid">
                <div className="overview-setup-column">
                  <InfoList title="Context" icon="layers" entries={overviewRunEntries} />
                  <InfoList title="Inputs" icon="sliders" entries={overviewInputEntries} />
                </div>
                <div className="metric-panel">
                  <div className="overview-panel-head">
                    <span className="overview-panel-icon">
                      <Icon name="chart" />
                    </span>
                    <h3>Performance</h3>
                  </div>
                  <MetricTable metrics={currentMetricGroup} />
                </div>
              </div>
            ) : null}

            {selectedTab === "Metrics" ? (
              <div className="metrics-tab">
                <StatsSummaryStrip bundle={displayedBundle} />
                <ExecutedTradesStrip
                  bundle={displayedBundle}
                  selectedTradeNo={selectedTradeNo}
                  onSelectTrade={setSelectedTradeNo}
                />
                <EquityAnalyticsPanel bundle={displayedBundle} />
                <div className="metric-panel tv-metrics-detail-panel">
                  <div className="metrics-toolbar">
                    <div className="metrics-scope-row">
                      {metricsScopeKeys.map((scope) => (
                        <button
                          key={scope}
                          type="button"
                          className={`metrics-scope-pill ${metricsScope === scope ? "active" : ""}`}
                          onClick={() => setMetricsScope(scope)}
                        >
                          {scope.toUpperCase()}
                        </button>
                      ))}
                    </div>
                  </div>
                  {metricsSummaryCards.length > 0 ? (
                    <div className="metrics-summary-grid">
                      {metricsSummaryCards.map((card) => (
                        <div key={`${metricsScope}-${card.label}`} className={`summary-card ${card.tone}`}>
                          <span>{card.label}</span>
                          <strong>{card.value}</strong>
                        </div>
                      ))}
                    </div>
                  ) : null}
                  <div className="metrics-group">
                    <h3>{metricsScope.toUpperCase()}</h3>
                    <MetricTable metrics={activeMetricsGroup} />
                  </div>
                </div>
              </div>
            ) : null}

            {selectedTab === "Robustness" ? (
              <RobustnessPanel report={robustnessReport} tradeLedger={(displayedBundle?.trade_ledger as Array<Record<string, unknown>> | undefined) ?? []} />
            ) : null}

            {selectedTab === "Comparison" ? (
              <div className="metrics-tab">
                {comparisonSummary && comparisonBundle ? (
                  <div className="metric-panel">
                    <div className="overview-panel-head">
                      <span className="overview-panel-icon">
                        <Icon name="compare" />
                      </span>
                      <h3>Headline Comparison</h3>
                    </div>
                    {changedComparisonRows.length === 0 ? (
                      <div className="empty-panel comparison-empty">
                        No headline differences detected for this run. Both versions produced the same top-line metrics.
                      </div>
                    ) : (
                      <div className="dock-table-wrap">
                        <table className="trade-table comparison-table">
                        <thead>
                          <tr>
                            <th>Metric</th>
                            <th>{selectedStrategy?.language ?? "Primary"}</th>
                            <th>{selectedStrategy?.language === "pine" ? "python" : "pine"}</th>
                            <th>Delta</th>
                          </tr>
                        </thead>
                        <tbody>
                          {changedComparisonRows.map((row) => (
                            <tr key={row.key}>
                              <td>{row.label}</td>
                              <td>{formatMetricValue(row.primary)}</td>
                              <td>{formatMetricValue(row.alternate)}</td>
                              <td>{formatMetricValue(row.delta)}</td>
                            </tr>
                          ))}
                        </tbody>
                        </table>
                      </div>
                    )}
                  </div>
                ) : (
                  <div className="empty-panel">Run both versions to compare Pine and Python outputs here.</div>
                )}
              </div>
            ) : null}

            {selectedTab === "List of trades" ? (
              <div className="trades-tab">
                <StatsSummaryStrip bundle={displayedBundle} />
                <div className="dock-table-wrap tv-trades-wrap">
                <table className="trade-table tv-trade-table">
                  <thead>
                    <tr>
                      <th>Trade #</th>
                      <th>Type</th>
                      <th>Entry</th>
                      <th>Exit</th>
                      <th>Signal</th>
                      <th>Price</th>
                      <th>Net P&amp;L</th>
                      <th>Fav. Excursion</th>
                      <th>Adv. Excursion</th>
                      <th>Cumulative P&amp;L</th>
                      <th>Bars</th>
                    </tr>
                  </thead>
                  <tbody>
                    {((displayedBundle?.trade_ledger as Array<Record<string, unknown>>) ?? []).map((trade) => (
                      <tr
                        key={String(trade.trade_no)}
                        className={selectedTradeNo === Number(trade.trade_no) ? "selected" : ""}
                        onClick={() => setSelectedTradeNo(Number(trade.trade_no))}
                      >
                        <td>{String(trade.trade_no)}</td>
                        <td>
                          <span className={`trade-side-pill ${String(trade.side).toLowerCase()}`}>
                            {String(trade.side)}
                          </span>
                        </td>
                        <td>{formatTradeTimestamp(trade.entry_timestamp)}</td>
                        <td>{formatTradeTimestamp(trade.exit_timestamp)}</td>
                        <td>{String(trade.entry_signal ?? trade.exit_reason ?? "Signal")}</td>
                        <td className="trade-price-cell">
                          <span>{formatMetricValue(trade.entry_price)}</span>
                          <span>{formatMetricValue(trade.exit_price)}</span>
                        </td>
                        <td className={Number(trade.net_pnl_amount) >= 0 ? "profit" : "loss"}>
                          {formatSignedMetric(Number(trade.net_pnl_amount))}
                        </td>
                        <td>{formatMetricValue(trade.favorable_excursion_amount)}</td>
                        <td>{formatMetricValue(trade.adverse_excursion_amount)}</td>
                        <td>{formatMetricValue(trade.cumulative_pnl_amount)}</td>
                        <td>{String(trade.bars_held)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                </div>
              </div>
            ) : null}
          </section>
          </section>
        </section>
        <WatchlistPanel
          open={watchlistOpen}
          onToggle={toggleWatchlist}
          onSymbolClick={handleWatchlistSymbolClick}
          rankings={rankings}
        />
      </section>
      )}
      {strategyCodeOpen && selectedFamily ? (
        <div className="dialog-backdrop" onClick={() => setStrategyCodeOpen(false)}>
          <div className="settings-dialog strategy-code-dialog" onClick={(event) => event.stopPropagation()}>
            <div className="panel-section-head">
              <SectionLead
                icon="code"
                title="Strategy Code"
                detail={`${selectedFamily.primary.name}${selectedStrategy ? ` • ${languageBadgeLabel(selectedStrategy.language)}` : ""}${version ? ` • v${version.version}` : ""}`}
              />
              <button type="button" className="icon-button" onClick={() => setStrategyCodeOpen(false)} aria-label="Close code viewer">
                <Icon name="chevron" className="is-open" />
              </button>
            </div>
            <div className="language-pill-row dialog-language-row">
              {(["pine", "python"] as const).map((language) => {
                const availability = getFamilyLanguageAvailability(selectedFamily, language);
                const isActive = selectedStrategyId === availability.strategy?.id;
                const isGenerating = generatingAlternateLanguage === language;
                return (
                  <button
                    key={`code-${selectedFamily.familyId}-${language}`}
                    type="button"
                    className={`language-pill ${isActive ? "active" : ""} ${availability.state === "unavailable" ? "missing" : ""} ${availability.state === "remote" ? "remote" : ""} ${availability.state === "generate" ? "generate" : ""} ${isGenerating ? "loading" : ""}`}
                    onClick={() => void ensureStrategyLanguage(language)}
                    disabled={isGenerating || (!availability.strategy && (availability.state === "unavailable" || availability.state === "remote"))}
                    title={availabilityTitle(language, availability.state, Boolean(availability.strategy))}
                  >
                    {isGenerating
                      ? `Generating ${language}`
                      : availability.strategy?.latest_version_number
                        ? `${language} v${availability.strategy.latest_version_number} · ${availabilityShortLabel(availability.state)}`
                        : `${language} · ${availabilityShortLabel(availability.state)}`}
                  </button>
                );
              })}
            </div>
            <textarea
              className="strategy-code-viewer"
              rows={18}
              value={version?.source ?? ""}
              readOnly
            />
            {selectedStrategy && currentStrategyAvailability !== "runnable" ? (
              <div className="muted-text">
                {currentStrategyAvailability === "remote"
                  ? "This source is available as a TradingView-backed Pine strategy. Local remote execution is not wired into the current UI yet."
                  : `${languageBadgeLabel(selectedStrategy.language)} backtesting is unavailable for this strategy class.`}
              </div>
            ) : null}
            <div className="code-viewer-actions">
              <button
                type="button"
                onClick={() => {
                  setSidebarSections((current) => ({ ...current, runSetup: true }));
                  setStrategyCodeOpen(false);
                }}
              >
                <Icon name="sliders" />
                Use In Setup
              </button>
              <button
                type="button"
                className="run-button inline-run"
                onClick={() => void runBacktest()}
                disabled={runDisabled}
                title={runDisabledReason || activeRunLabel}
              >
                <Icon name={runBothVersions ? "compare" : "play"} />
                {running ? "Running..." : activeRunLabel}
              </button>
            </div>
          </div>
        </div>
      ) : null}
      {indicatorDialogInstance ? (
        <div className="dialog-backdrop" onClick={() => setIndicatorDialogInstanceId("")}>
          <div className="settings-dialog" onClick={(event) => event.stopPropagation()}>
            <div className="panel-section-head">
              <SectionLead icon="sliders" title={indicatorDialogInstance.display_name} detail={indicatorEngineLabel(indicatorDialogInstance.engine)} />
              <button type="button" className="icon-button" onClick={() => setIndicatorDialogInstanceId("")}>
                <Icon name="chevron" className="is-open" />
              </button>
            </div>
            <div className="tester-tabs compact">
              {(["Inputs", "Style", "Visibility"] as const).map((tab) => (
                <button
                  key={tab}
                  type="button"
                  className={indicatorDialogTab === tab ? "active" : ""}
                  onClick={() => setIndicatorDialogTab(tab)}
                >
                  {tab}
                </button>
              ))}
            </div>
            {indicatorDialogTab === "Inputs" ? (
              <div className="input-grid dialog-grid">
                {(indicatorDialogVersion?.input_schema ?? Object.entries(indicatorDialogInstance.input_values).map(([name, value]) => ({
                  name,
                  label: formatLabel(name),
                  type: typeof value === "boolean" ? "bool" : typeof value === "number" ? "float" : "string",
                  default: value as string | number | boolean,
                } as InputField))).map((field) => {
                  const value = indicatorDialogInstance.input_values[field.name] ?? field.default;
                  return (
                    <label key={`${indicatorDialogInstance.id}-${field.name}`} className="input-row">
                      <span>{field.label}</span>
                      {field.type === "bool" ? (
                        <input
                          type="checkbox"
                          checked={Boolean(value)}
                          onChange={(event) => void setIndicatorInstanceInput(indicatorDialogInstance, field, event.target.checked)}
                        />
                      ) : (
                        <input
                          type={field.type === "string" ? "text" : "number"}
                          value={String(value)}
                          onChange={(event) => void setIndicatorInstanceInput(indicatorDialogInstance, field, event.target.value)}
                        />
                      )}
                    </label>
                  );
                })}
                <label className="input-row">
                  <span>Timeframe Override</span>
                  <input
                    type="text"
                    value={indicatorDialogInstance.timeframe_override ?? ""}
                    placeholder="Chart"
                    onChange={(event) => void saveIndicatorInstanceSettings(indicatorDialogInstance.id, { timeframe_override: event.target.value || null })}
                  />
                </label>
                <label className="input-row">
                  <span>Wait for timeframe closes</span>
                  <input
                    type="checkbox"
                    checked={indicatorDialogInstance.wait_for_timeframe_closes}
                    onChange={(event) => void saveIndicatorInstanceSettings(indicatorDialogInstance.id, { wait_for_timeframe_closes: event.target.checked })}
                  />
                </label>
              </div>
            ) : null}
            {indicatorDialogTab === "Style" ? (
              <div className="dialog-grid">
                <textarea
                  key={`${indicatorDialogInstance.id}-style`}
                  rows={10}
                  defaultValue={JSON.stringify(indicatorDialogInstance.style_values, null, 2)}
                  onBlur={(event) => void setIndicatorInstanceJson(indicatorDialogInstance, "style_values", event.target.value)}
                />
                <div className="muted-text">Persisted per indicator instance. Remote TradingView indicators sync these values on demand.</div>
              </div>
            ) : null}
            {indicatorDialogTab === "Visibility" ? (
              <div className="dialog-grid">
                <textarea
                  key={`${indicatorDialogInstance.id}-visibility`}
                  rows={10}
                  defaultValue={JSON.stringify(indicatorDialogInstance.visibility_values, null, 2)}
                  onBlur={(event) => void setIndicatorInstanceJson(indicatorDialogInstance, "visibility_values", event.target.value)}
                />
                <div className="muted-text">Use this for pane visibility, price scale preferences, and linked chart display flags.</div>
              </div>
            ) : null}
          </div>
        </div>
      ) : null}

      {strategySettingsOpen && selectedStrategy ? (
        <div className="dialog-backdrop" onClick={() => setStrategySettingsOpen(false)}>
          <div className="settings-dialog" onClick={(event) => event.stopPropagation()}>
            <div className="panel-section-head">
              <SectionLead icon="sliders" title={selectedStrategy.name} detail={`${selectedStrategy.language} Strategy`} />
              <button type="button" className="icon-button" onClick={() => setStrategySettingsOpen(false)}>
                <Icon name="chevron" className="is-open" />
              </button>
            </div>
            <div className="tester-tabs compact">
              {(["Inputs", "Properties"] as const).map((tab) => (
                <button
                  key={tab}
                  type="button"
                  className={strategySettingsTab === tab ? "active" : ""}
                  onClick={() => setStrategySettingsTab(tab)}
                >
                  {tab}
                </button>
              ))}
            </div>
            {strategySettingsTab === "Inputs" ? (
              <div className="input-grid dialog-grid" style={{ maxHeight: '60vh', overflowY: 'auto', paddingRight: '4px' }}>
                {(version?.input_schema ?? []).map((field) => {
                  const value = inputValues[field.name] ?? field.default;
                  return (
                    <label key={field.name} className="input-row">
                      <span>{field.label}</span>
                      {field.type === "bool" ? (
                        <input
                          type="checkbox"
                          checked={Boolean(value)}
                          onChange={(event) => setInput(field, event.target.checked)}
                        />
                      ) : (
                        <input
                          type={field.type === "string" ? "text" : "number"}
                          value={String(value)}
                          onChange={(event) => setInput(field, event.target.value)}
                        />
                      )}
                    </label>
                  );
                })}
                {(!version || !version.input_schema || version.input_schema.length === 0) && (
                  <div className="muted-text">No inputs defined for this strategy.</div>
                )}
              </div>
            ) : null}
            {strategySettingsTab === "Properties" ? (
              <div className="input-grid dialog-grid" style={{ maxHeight: '60vh', overflowY: 'auto', paddingRight: '4px' }}>
                <label className="input-row">
                  <span>Initial Capital</span>
                  <input
                    type="number"
                    value={executionSettings.initial_capital}
                    onChange={(event) => setExecutionSettings(prev => ({
                      ...prev,
                      initial_capital: Number.parseFloat(event.target.value) || 0,
                    }))}
                  />
                </label>
                <label className="input-row">
                  <span>Base Currency</span>
                  <select
                    value={executionSettings.currency}
                    onChange={(event) => setExecutionSettings(prev => ({
                      ...prev,
                      currency: event.target.value,
                    }))}
                  >
                    <option value="INR">INR</option>
                    <option value="USD">USD</option>
                    <option value="EUR">EUR</option>
                    <option value="GBP">GBP</option>
                  </select>
                </label>
                <div className="input-row-multi">
                  <span>Default order size</span>
                  <div className="multi-field-group">
                    <input
                      type="number"
                      value={executionSettings.order_size_value}
                      onChange={(event) => setExecutionSettings(prev => ({
                        ...prev,
                        order_size_value: Number.parseFloat(event.target.value) || 0,
                      }))}
                    />
                    <select
                      value={executionSettings.order_size_type}
                      onChange={(event) => setExecutionSettings(prev => ({
                        ...prev,
                        order_size_type: event.target.value as any,
                      }))}
                    >
                      <option value="percent_of_equity">% of equity</option>
                      <option value="contracts">Contracts</option>
                      <option value="cash">Cash</option>
                    </select>
                  </div>
                </div>
                <label className="input-row">
                  <span>Pyramiding (max orders)</span>
                  <input
                    type="number"
                    min={0}
                    value={executionSettings.pyramiding}
                    onChange={(event) => setExecutionSettings(prev => ({
                      ...prev,
                      pyramiding: Number.parseInt(event.target.value, 10) || 0,
                    }))}
                  />
                </label>
                <div className="input-row-multi">
                  <span>Commission</span>
                  <div className="multi-field-group">
                    <input
                      type="number"
                      value={executionSettings.commission_value}
                      onChange={(event) => setExecutionSettings(prev => ({
                        ...prev,
                        commission_value: Number.parseFloat(event.target.value) || 0,
                      }))}
                    />
                    <select
                      value={executionSettings.commission_type}
                      onChange={(event) => setExecutionSettings(prev => ({
                        ...prev,
                        commission_type: event.target.value as any,
                      }))}
                    >
                      <option value="percent_of_value">% of value</option>
                      <option value="cash_per_contract">per contract</option>
                      <option value="cash_per_order">per order</option>
                    </select>
                  </div>
                </div>
                <label className="input-row">
                  <span>Verify price for limit orders (ticks)</span>
                  <input
                    type="number"
                    min={0}
                    value={executionSettings.verify_price_for_limit_orders}
                    onChange={(event) => setExecutionSettings(prev => ({
                      ...prev,
                      verify_price_for_limit_orders: Number.parseInt(event.target.value, 10) || 0,
                    }))}
                  />
                </label>
                <label className="input-row">
                  <span>Slippage (ticks)</span>
                  <input
                    type="number"
                    min={0}
                    value={executionSettings.slippage}
                    onChange={(event) => setExecutionSettings(prev => ({
                      ...prev,
                      slippage: Number.parseInt(event.target.value, 10) || 0,
                    }))}
                  />
                </label>
                <label className="input-row">
                  <span>Margin for long positions (%)</span>
                  <input
                    type="number"
                    min={0}
                    max={100}
                    value={executionSettings.margin_long}
                    onChange={(event) => setExecutionSettings(prev => ({
                      ...prev,
                      margin_long: Number.parseFloat(event.target.value) || 100,
                    }))}
                  />
                </label>
                <label className="input-row">
                  <span>Margin for short positions (%)</span>
                  <input
                    type="number"
                    min={0}
                    max={100}
                    value={executionSettings.margin_short}
                    onChange={(event) => setExecutionSettings(prev => ({
                      ...prev,
                      margin_short: Number.parseFloat(event.target.value) || 100,
                    }))}
                  />
                </label>
                <label className="input-row">
                  <span>Recalculate: After order is filled</span>
                  <input
                    type="checkbox"
                    checked={executionSettings.recalculate_after_order_filled}
                    onChange={(event) => setExecutionSettings(prev => ({
                      ...prev,
                      recalculate_after_order_filled: event.target.checked,
                    }))}
                  />
                </label>
                <label className="input-row">
                  <span>Recalculate: On every tick</span>
                  <input
                    type="checkbox"
                    checked={executionSettings.recalculate_on_every_tick}
                    onChange={(event) => setExecutionSettings(prev => ({
                      ...prev,
                      recalculate_on_every_tick: event.target.checked,
                    }))}
                  />
                </label>
                <label className="input-row">
                  <span>Fill orders: Using bar magnifier</span>
                  <input
                    type="checkbox"
                    checked={executionSettings.use_bar_magnifier}
                    onChange={(event) => setExecutionSettings(prev => ({
                      ...prev,
                      use_bar_magnifier: event.target.checked,
                    }))}
                  />
                </label>
              </div>
            ) : null}
          </div>
        </div>
      ) : null}
    </main>
  );
}
