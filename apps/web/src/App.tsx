import { useEffect, useMemo, useState } from "react";

import { ChartView } from "./components/ChartView";
import { MetricTable } from "./components/MetricTable";
import { RobustnessPanel } from "./components/RobustnessPanel";
import {
  api,
  BacktestBundle,
  BacktestRunSummary,
  InputField,
  Language,
  Segment,
  StrategyRecord,
  StrategyVersion,
  Timeframe,
} from "./lib/api";

const TIMEFRAMES: Timeframe[] = ["1m", "3m", "5m", "15m", "30m", "45m", "1h", "1d"];

const DEFAULT_DATES = {
  INDEX: { start: "2025-09-08", end: "2025-10-15" },
  EQUITY: { start: "2026-03-10", end: "2026-03-27" },
  OPTION: { start: "2025-02-01", end: "2025-02-20" },
};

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
};

type TesterTab = "Overview" | "Metrics" | "List of trades" | "Robustness";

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

function defaultCreationSource(language: Language): string {
  return language === "pine" ? PINE_CREATION_TEMPLATE : PYTHON_CREATION_TEMPLATE;
}

export default function App() {
  const [strategies, setStrategies] = useState<StrategyRecord[]>([]);
  const [selectedStrategyId, setSelectedStrategyId] = useState<string>("");
  const [selectedStrategy, setSelectedStrategy] = useState<StrategyRecord | null>(null);
  const [version, setVersion] = useState<StrategyVersion | null>(null);
  const [source, setSource] = useState("");
  const [segment, setSegment] = useState<Segment>("INDEX");
  const [symbol, setSymbol] = useState("NIFTY");
  const [timeframe, setTimeframe] = useState<Timeframe>("5m");
  const [startDate, setStartDate] = useState(DEFAULT_DATES.INDEX.start);
  const [endDate, setEndDate] = useState(DEFAULT_DATES.INDEX.end);
  const [inputValues, setInputValues] = useState<Record<string, unknown>>({});
  const [optionLegsJson, setOptionLegsJson] = useState(JSON.stringify(DEFAULT_OPTION_LEGS, null, 2));
  const [instruments, setInstruments] = useState<Array<{ symbol: string; label: string }>>([]);
  const [runBundle, setRunBundle] = useState<BacktestBundle | null>(null);
  const [runHistory, setRunHistory] = useState<BacktestRunSummary[]>([]);
  const [selectedTab, setSelectedTab] = useState<TesterTab>("Overview");
  const [selectedTradeNo, setSelectedTradeNo] = useState<number | null>(null);
  const [saving, setSaving] = useState(false);
  const [running, setRunning] = useState(false);
  const [creatingStrategy, setCreatingStrategy] = useState(false);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [error, setError] = useState<string>("");
  const [newStrategyName, setNewStrategyName] = useState("");
  const [newStrategyDescription, setNewStrategyDescription] = useState("");
  const [newStrategyLanguage, setNewStrategyLanguage] = useState<Language>("pine");
  const [newStrategySource, setNewStrategySource] = useState(defaultCreationSource("pine"));
  const [robustnessSettings, setRobustnessSettings] = useState(DEFAULT_ROBUSTNESS_SETTINGS);

  useEffect(() => {
    void api.listStrategies().then((items) => {
      setStrategies(items);
      if (items.length > 0) {
        setSelectedStrategyId(items[0].id);
      }
    }).catch((loadError: Error) => setError(loadError.message));
  }, []);

  useEffect(() => {
    setSelectedStrategy(strategies.find((item) => item.id === selectedStrategyId) ?? null);
  }, [selectedStrategyId, strategies]);

  useEffect(() => {
    if (!selectedStrategyId) {
      return;
    }
    const strategy = strategies.find((item) => item.id === selectedStrategyId) ?? null;
    void Promise.all([
      api.getLatestVersion(selectedStrategyId),
      api.getLayout(selectedStrategyId),
    ]).then(([loadedVersion, layout]) => {
      const nextSegment = (layout.segment as Segment | undefined) ?? "INDEX";
      const defaults = DEFAULT_DATES[nextSegment];
      setVersion(loadedVersion);
      setSource(loadedVersion.source);
      setInputValues({ ...loadedVersion.default_inputs, ...(layout.input_values as Record<string, unknown> | undefined) });
      setSegment(nextSegment);
      setSymbol((layout.symbol as string | undefined) ?? (strategy?.language === "pine" ? "ABB" : "NIFTY"));
      setTimeframe((layout.timeframe as Timeframe | undefined) ?? "5m");
      setStartDate((layout.start_date as string | undefined) ?? defaults.start);
      setEndDate((layout.end_date as string | undefined) ?? defaults.end);
      setSelectedTab((layout.active_tester_tab as TesterTab | undefined) ?? "Overview");
      setRunBundle(null);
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
    void api.listInstruments(segment).then((items) => {
      setInstruments(items.map((item) => ({ symbol: item.symbol, label: item.label })));
      if (!items.find((item) => item.symbol === symbol) && items[0]) {
        setSymbol(items[0].symbol);
      }
    }).catch((loadError: Error) => setError(loadError.message));
  }, [segment, symbol]);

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
      start_date: startDate,
      end_date: endDate,
      input_values: inputValues,
    }).catch(() => undefined);
  }, [endDate, inputValues, selectedStrategyId, selectedTab, segment, startDate, symbol, timeframe]);

  const detailedMetrics = useMemo(() => {
    return (runBundle?.detailed_metrics as Record<string, Record<string, Record<string, number | string | null>>> | undefined) ?? {};
  }, [runBundle]);

  const currentMetricGroup = useMemo(() => detailedMetrics.all ?? {}, [detailedMetrics]);

  const selectedTrade = useMemo(() => {
    return ((runBundle?.trade_ledger as Array<Record<string, unknown>> | undefined) ?? []).find(
      (trade) => Number(trade.trade_no) === selectedTradeNo,
    ) ?? null;
  }, [runBundle, selectedTradeNo]);

  const overlayLegend = useMemo(() => {
    const series = ((runBundle?.chart_payload?.overlay_indicator_series as Array<Record<string, unknown>> | undefined) ?? []);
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
  }, [runBundle]);

  const horizontalLevels = useMemo(() => {
    return ((runBundle?.chart_payload?.horizontal_levels as Array<Record<string, unknown>> | undefined) ?? []).slice(0, 4);
  }, [runBundle]);

  const activeRunCreatedAt = useMemo(() => {
    if (!runBundle?.created_at) {
      return null;
    }
    return shortDateFormatter.format(new Date(runBundle.created_at));
  }, [runBundle]);

  const robustnessReport = useMemo(() => {
    return (runBundle?.robustness_report as Record<string, Record<string, unknown>> | undefined) ?? {};
  }, [runBundle]);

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
      });
      setStrategies((current) => [created, ...current.filter((item) => item.id !== created.id)]);
      setSelectedStrategyId(created.id);
      setNewStrategyName("");
      setNewStrategyDescription("");
      setNewStrategyLanguage("pine");
      setNewStrategySource(defaultCreationSource("pine"));
    } catch (createError) {
      setError((createError as Error).message);
    } finally {
      setCreatingStrategy(false);
    }
  };

  const saveVersion = async () => {
    if (!selectedStrategyId) {
      return;
    }
    setSaving(true);
    setError("");
    try {
      const created = await api.createVersion(selectedStrategyId, source);
      setVersion(created);
      setInputValues(created.default_inputs);
      setStrategies((current) => current.map((item) => (
        item.id === selectedStrategyId
          ? { ...item, latest_version_id: created.id, latest_version_number: created.version }
          : item
      )));
    } catch (saveError) {
      setError((saveError as Error).message);
    } finally {
      setSaving(false);
    }
  };

  const runBacktest = async () => {
    if (!version || !selectedStrategy) {
      return;
    }
    setRunning(true);
    setError("");
    try {
      const payload = {
        strategy_version_id: version.id,
        language: selectedStrategy.language,
        instrument: {
          symbol,
          segment,
          exchange: "NSE",
        },
        timeframe,
        start_date: startDate,
        end_date: endDate,
        input_values: inputValues,
        execution_settings: {
          initial_capital: 1000000,
          order_size_pct: 100,
        },
        option_legs: segment === "OPTION" ? JSON.parse(optionLegsJson) : [],
        robustness_settings: robustnessSettings,
      };
      const bundle = await api.runBacktest(payload);
      setRunBundle(bundle);
      setSelectedTab("Overview");
      setSelectedTradeNo(null);
      await refreshRunHistory(selectedStrategy.id);
    } catch (runError) {
      setError((runError as Error).message);
    } finally {
      setRunning(false);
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
      setSource(historicalVersion.source);
      setRunBundle(bundle);
      setInputValues((bundle.strategy_snapshot?.input_values as Record<string, unknown> | undefined) ?? historicalVersion.default_inputs);
      setSymbol(summary.symbol);
      setSegment(summary.segment);
      setTimeframe(summary.timeframe);
      setStartDate(summary.start_date);
      setEndDate(summary.end_date);
      setRobustnessSettings({
        ...DEFAULT_ROBUSTNESS_SETTINGS,
        ...((bundle.run_context?.robustness_settings as Record<string, boolean | number> | undefined) ?? {}),
      });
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
    setStartDate(defaults.start);
    setEndDate(defaults.end);
  };

  const setRobustnessToggle = (key: keyof typeof DEFAULT_ROBUSTNESS_SETTINGS, value: boolean | number) => {
    setRobustnessSettings((current) => ({ ...current, [key]: value }));
  };

  const changeNewStrategyLanguage = (language: Language) => {
    setNewStrategyLanguage(language);
    setNewStrategySource(defaultCreationSource(language));
  };

  return (
    <main className="app-shell">
      <section className="topbar">
        <div>
          <h1>AlgoPine V1</h1>
          <p>Chart-first local backtesting with strategy authoring, historical run recall, and TradingView-style tester flow.</p>
        </div>
        {error ? <div className="error-box">{error}</div> : null}
      </section>

      <section className="workspace-grid">
        <aside className="control-panel">
          <div className="panel-block creation-panel">
            <label>New Strategy</label>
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
                {creatingStrategy ? "Creating..." : "Create Strategy"}
              </button>
            </div>
            <label>Initial Code</label>
            <textarea
              rows={12}
              value={newStrategySource}
              onChange={(event) => setNewStrategySource(event.target.value)}
            />
            <div className="muted-text">Paste your full Pine or Python strategy here. The new strategy will be created with this exact source as version 1.</div>
          </div>

          <div className="panel-block">
            <label>Strategy</label>
            <select value={selectedStrategyId} onChange={(event) => setSelectedStrategyId(event.target.value)}>
              {strategies.map((strategy) => (
                <option key={strategy.id} value={strategy.id}>
                  {strategy.name}
                </option>
              ))}
            </select>
            <div className="muted-text">
              {selectedStrategy?.language} {version ? `v${version.version}` : ""}
            </div>
          </div>

          <div className="panel-block">
            <label>Source Editor</label>
            <textarea value={source} onChange={(event) => setSource(event.target.value)} rows={18} />
            <div className="split-inputs">
              <button onClick={() => void saveVersion()} disabled={saving || !selectedStrategyId}>
                {saving ? "Saving..." : "Save as New Version"}
              </button>
            </div>
          </div>

          <div className="panel-block">
            <label>Segment</label>
            <select value={segment} onChange={(event) => changeSegment(event.target.value as Segment)}>
              <option value="INDEX">Index</option>
              <option value="EQUITY">Equity</option>
              <option value="OPTION">Options</option>
            </select>

            <label>Instrument</label>
            <select value={symbol} onChange={(event) => setSymbol(event.target.value)}>
              {instruments.map((instrument) => (
                <option key={instrument.symbol} value={instrument.symbol}>
                  {instrument.label}
                </option>
              ))}
            </select>

            <label>Timeframe</label>
            <select value={timeframe} onChange={(event) => setTimeframe(event.target.value as Timeframe)}>
              {TIMEFRAMES.map((item) => (
                <option key={item} value={item}>
                  {item}
                </option>
              ))}
            </select>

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
          </div>

          <div className="panel-block">
            <label>Strategy Inputs</label>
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

          {segment === "OPTION" ? (
            <div className="panel-block">
              <label>Option Legs JSON</label>
              <textarea value={optionLegsJson} onChange={(event) => setOptionLegsJson(event.target.value)} rows={10} />
            </div>
          ) : null}

          <div className="panel-block">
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
                <span>Walk-Forward Folds</span>
                <input
                  type="number"
                  min={2}
                  max={6}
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
            <div className="muted-text">Video-derived robustness checks for user-edited strategies: sensitivity, walk-forward, Monte Carlo, and return distribution.</div>
          </div>

          <button className="run-button" onClick={() => void runBacktest()} disabled={running || !version}>
            {running ? "Running..." : "Run Backtest"}
          </button>

          <section className="history-panel">
            <div className="panel-section-head">
              <h3>Recent Runs</h3>
              <span>{historyLoading ? "Refreshing..." : `${runHistory.length} saved`}</span>
            </div>
            <div className="history-list">
              {runHistory.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  className={`history-item ${runBundle?.id === item.id ? "active" : ""}`}
                  onClick={() => void loadHistoricalRun(item)}
                >
                  <div className="history-item-top">
                    <strong>{item.symbol}</strong>
                    <span>{item.timeframe}</span>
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
                </button>
              ))}
              {!historyLoading && runHistory.length === 0 ? (
                <div className="empty-panel">No saved runs for this strategy yet.</div>
              ) : null}
            </div>
          </section>
        </aside>

        <section className="chart-area">
          <div className="chart-header">
            <div>
              <h2>
                {symbol} {timeframe}
              </h2>
              <p>{runBundle ? `Run ${runBundle.id}` : "Run a strategy or load a saved run to populate the chart and tester dock."}</p>
            </div>
            <div className="headline-strip">
              {runBundle
                ? Object.entries(runBundle.headline_metrics).map(([key, value]) => (
                    <div key={key} className="metric-pill">
                      <span>{key.replaceAll("_", " ")}</span>
                      <strong>{formatMetricValue(value)}</strong>
                    </div>
                  ))
                : null}
            </div>
          </div>

          <section className="chart-context-grid">
            <div className="chart-context-panel">
              <div className="panel-section-head">
                <h3>Run Snapshot</h3>
                <span>{activeRunCreatedAt ?? "No run loaded"}</span>
              </div>
              <div className="chart-chip-row">
                <span className="chart-chip">{selectedStrategy?.name ?? "Strategy"}</span>
                <span className="chart-chip">{selectedStrategy?.language ?? "language"}</span>
                <span className="chart-chip">{version ? `v${version.version}` : "v?"}</span>
                <span className="chart-chip">{startDate} to {endDate}</span>
              </div>
            </div>

            <div className="chart-context-panel">
              <div className="panel-section-head">
                <h3>Indicators</h3>
                <span>{overlayLegend.length} active</span>
              </div>
              <div className="chart-chip-row">
                {overlayLegend.length > 0 ? overlayLegend.map((item) => (
                  <span key={item.id} className="chart-chip indicator-chip">
                    <span className="indicator-swatch" style={{ backgroundColor: item.color }} />
                    {item.label} {item.value === null ? "" : numberFormatter.format(item.value)}
                  </span>
                )) : <span className="empty-copy">Run a strategy to inspect overlays.</span>}
              </div>
            </div>

            <div className="chart-context-panel">
              <div className="panel-section-head">
                <h3>Selected Trade</h3>
                <span>{selectedTrade ? `#${selectedTrade.trade_no}` : "No trade selected"}</span>
              </div>
              {selectedTrade ? (
                <div className="selected-trade-grid">
                  <span>{String(selectedTrade.side)}</span>
                  <span>{String(selectedTrade.entry_timestamp)}</span>
                  <span>{String(selectedTrade.exit_timestamp)}</span>
                  <span className={Number(selectedTrade.net_pnl_amount) >= 0 ? "profit" : "loss"}>
                    {formatSignedMetric(Number(selectedTrade.net_pnl_amount))}
                  </span>
                </div>
              ) : (
                <div className="empty-copy">Select a row in the trade ledger to focus the chart on that position window.</div>
              )}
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
            payload={runBundle?.chart_payload ?? null}
            analyticsSeries={runBundle?.analytics_series ?? null}
            selectedTrade={selectedTrade}
            selectedTradeNo={selectedTradeNo}
          />

          <section className="tester-dock">
            <div className="tester-tabs">
              {(["Overview", "Metrics", "List of trades", "Robustness"] as const).map((tab) => (
                <button
                  key={tab}
                  className={selectedTab === tab ? "active" : ""}
                  onClick={() => setSelectedTab(tab)}
                >
                  {tab}
                </button>
              ))}
            </div>

            {selectedTab === "Overview" ? (
              <div className="overview-grid">
                <div className="metric-panel">
                  <h3>Run Context</h3>
                  <pre>{JSON.stringify(runBundle?.run_context ?? {}, null, 2)}</pre>
                </div>
                <div className="metric-panel">
                  <h3>Strategy Snapshot</h3>
                  <pre>{JSON.stringify(runBundle?.strategy_snapshot?.input_values ?? {}, null, 2)}</pre>
                </div>
                <div className="metric-panel">
                  <h3>Performance</h3>
                  <MetricTable metrics={currentMetricGroup} />
                </div>
              </div>
            ) : null}

            {selectedTab === "Metrics" ? (
              <div className="metrics-tab">
                {Object.entries(detailedMetrics).map(([group, metrics]) => (
                  <div key={group} className="metrics-group">
                    <h3>{group.toUpperCase()}</h3>
                    <MetricTable metrics={metrics} />
                  </div>
                ))}
              </div>
            ) : null}

            {selectedTab === "Robustness" ? (
              <RobustnessPanel report={robustnessReport} tradeLedger={(runBundle?.trade_ledger as Array<Record<string, unknown>> | undefined) ?? []} />
            ) : null}

            {selectedTab === "List of trades" ? (
              <div className="trades-tab">
                <table className="trade-table">
                  <thead>
                    <tr>
                      <th>Trade #</th>
                      <th>Side</th>
                      <th>Entry</th>
                      <th>Exit</th>
                      <th>Net P&amp;L</th>
                      <th>Fav. Excursion</th>
                      <th>Adv. Excursion</th>
                      <th>Cumulative P&amp;L</th>
                      <th>Bars</th>
                    </tr>
                  </thead>
                  <tbody>
                    {((runBundle?.trade_ledger as Array<Record<string, unknown>>) ?? []).map((trade) => (
                      <tr
                        key={String(trade.trade_no)}
                        className={selectedTradeNo === Number(trade.trade_no) ? "selected" : ""}
                        onClick={() => setSelectedTradeNo(Number(trade.trade_no))}
                      >
                        <td>{String(trade.trade_no)}</td>
                        <td>{String(trade.side)}</td>
                        <td>{String(trade.entry_timestamp)}</td>
                        <td>{String(trade.exit_timestamp)}</td>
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
            ) : null}
          </section>
        </section>
      </section>
    </main>
  );
}
