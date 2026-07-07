export type Language = "python" | "pine";
export type Segment = "INDEX" | "EQUITY" | "OPTION" | "MULTI_FACTOR_500";
export type Timeframe = "1m" | "3m" | "5m" | "15m" | "30m" | "45m" | "1h" | "1d";
export type IndicatorEngine = "local_pine_subset" | "tradingview_remote";
export type StrategyEngine =
  | "local_pine_subset"
  | "local_pine_advanced"
  | "local_python_native"
  | "tradingview_remote";
export type StrategySourceClass = "subset" | "advanced_liquidity_mtf" | "remote_only";
export type IndicatorSourceType =
  | "source_visible"
  | "tradingview_builtin"
  | "tradingview_protected"
  | "tradingview_invite_only";
export type ChartMode = "algopine_local_chart" | "tradingview_linked_chart";

export interface StrategyRecord {
  id: string;
  name: string;
  description: string;
  language: Language;
  created_at: string;
  family_id?: string | null;
  paired_strategy_id?: string | null;
  auto_generated?: boolean;
  latest_version_id?: string | null;
  latest_version_number?: number | null;
  strategy_engine?: StrategyEngine;
  source_class?: StrategySourceClass;
  pine_runnable?: boolean;
  python_runnable?: boolean;
  tradingview_runnable?: boolean;
  preferred_engine?: StrategyEngine;
  compatibility_issues?: string[];
}

export interface InputField {
  name: string;
  label: string;
  type: "int" | "float" | "bool" | "string";
  default: number | boolean | string;
  description?: string | null;
  options?: string[];
}

export interface StrategyVersion {
  id: string;
  strategy_id: string;
  version: number;
  source: string;
  input_schema: InputField[];
  default_inputs: Record<string, unknown>;
  strategy_engine?: StrategyEngine;
  source_class?: StrategySourceClass;
  pine_runnable?: boolean;
  python_runnable?: boolean;
  tradingview_runnable?: boolean;
  preferred_engine?: StrategyEngine;
  compatibility_issues?: string[];
}

export interface CreateStrategyResponse {
  strategy: StrategyRecord;
  alternate_strategy?: StrategyRecord | null;
  alternate_generated: boolean;
  alternate_error?: string | null;
}

export interface EnsureAlternateStrategyResponse {
  strategy: StrategyRecord;
  strategy_version?: StrategyVersion | null;
  generated: boolean;
}

export interface IndicatorRecord {
  id: string;
  name: string;
  description: string;
  language: "pine";
  engine: IndicatorEngine;
  source_type: IndicatorSourceType;
  display_name?: string | null;
  tradingview_name?: string | null;
  tradingview_symbol?: string | null;
  is_local_runnable: boolean;
  is_tradingview_runnable: boolean;
  latest_version_id?: string | null;
  latest_version_number?: number | null;
}

export interface IndicatorVersion {
  id: string;
  indicator_id: string;
  version: number;
  source: string;
  input_schema: InputField[];
  default_inputs: Record<string, unknown>;
}

export interface IndicatorInstance {
  id: string;
  strategy_id: string;
  indicator_id: string;
  indicator_version_id?: string | null;
  display_name: string;
  engine: IndicatorEngine;
  source_type: IndicatorSourceType;
  input_values: Record<string, unknown>;
  style_values: Record<string, unknown>;
  visibility_values: Record<string, unknown>;
  timeframe_override?: string | null;
  wait_for_timeframe_closes: boolean;
  remote_binding_id?: string | null;
  layout_order: number;
  last_synced_at?: string | null;
  created_at: string;
  updated_at: string;
}

export interface IndicatorInstanceSettingsPayload {
  input_values: Record<string, unknown>;
  style_values: Record<string, unknown>;
  visibility_values: Record<string, unknown>;
  timeframe_override?: string | null;
  wait_for_timeframe_closes: boolean;
}

export interface TradingViewSessionStatus {
  status: "not_started" | "running" | "stopped" | "unavailable";
  browser_name?: string | null;
  profile_dir?: string | null;
  chart_url?: string | null;
  widget_url?: string | null;
  pid?: number | null;
}

export interface TradingViewIndicatorSearchResult {
  id: string;
  name: string;
  display_name: string;
  engine: IndicatorEngine;
  source_type: IndicatorSourceType;
  is_local_runnable: boolean;
  is_tradingview_runnable: boolean;
  tradingview_name?: string | null;
  indicator_id?: string | null;
}

export interface InstrumentSummary {
  symbol: string;
  segment: Segment;
  label: string;
  exchange: string;
}

export interface BacktestBundle {
  id: string;
  run_context: Record<string, unknown>;
  strategy_snapshot: Record<string, unknown>;
  headline_metrics: Record<string, unknown>;
  detailed_metrics: Record<string, unknown>;
  analytics_series: Record<string, unknown>;
  robustness_report: Record<string, unknown>;
  trade_ledger: Array<Record<string, unknown>>;
  chart_payload: Record<string, unknown>;
  created_at?: string;
}

export interface ChartDataset {
  id: string;
  name: string;
  symbol_hint: string;
  timeframe: Timeframe;
  bar_count: number;
  file_path: string;
  created_at: string;
}

export interface DhanDataApiCredentialsStatus {
  configured: boolean;
  client_id?: string | null;
  updated_at?: string | null;
}

export interface BacktestRunSummary {
  id: string;
  strategy_id: string;
  strategy_name: string;
  strategy_version_id: string;
  language: Language;
  symbol: string;
  segment: Segment;
  timeframe: Timeframe;
  start_date: string;
  end_date: string;
  total_pnl_amount: number;
  total_trades: number;
  profit_factor: number;
  created_at: string;
}

export interface CompareBacktestResponse {
  primary_bundle: BacktestBundle;
  alternate_bundle: BacktestBundle;
  alternate_strategy: StrategyRecord;
  generated_alternate: boolean;
  comparison: Record<string, unknown>;
}

export interface DhanAccountInput {
  label: string;
  client_id: string;
  access_token: string;
  use_local_token?: boolean;
}

export interface KotakAccountInput {
  label: string;
  client_id: string;
  access_token: string;
  session_id: string;
  consumer_key: string;
  api_base_url: string;
  server_id: string;
  use_local_token?: boolean;
}

export interface DhanGroupSummary {
  key: string;
  fills: number;
  matched_trades: number;
  gross_pnl: number;
  charges_on_matched: number;
  total_charges: number;
  net_pnl: number;
  turnover: number;
  win_rate: number;
  profit_factor: number;
  average_net_pnl: number;
  open_quantity: number;
}

export interface DhanSummary extends Omit<DhanGroupSummary, "key"> {}

export interface DhanTradeRecord {
  account_label: string;
  client_id: string;
  order_id: string;
  exchange_order_id: string;
  exchange_trade_id: string;
  symbol: string;
  custom_symbol: string;
  security_id: string;
  transaction_type: string;
  exchange_segment: string;
  product_type: string;
  order_type: string;
  instrument: string;
  trade_type: string;
  option_type: string;
  expiry: string;
  strike: number;
  quantity: number;
  price: number;
  turnover: number;
  charges: number;
  exchange_time: string;
  create_time: string;
  update_time: string;
  raw: Record<string, unknown>;
}

export interface DhanRealizedTradeRecord {
  account_label: string;
  symbol: string;
  trade_type: string;
  product_type: string;
  exchange_segment: string;
  quantity: number;
  entry_price: number;
  exit_price: number;
  side: "LONG" | "SHORT" | string;
  gross_pnl: number;
  charges: number;
  net_pnl: number;
  entry_time: string;
  exit_time: string;
}

export interface DhanTradePerformanceResponse {
  from_date: string;
  to_date: string;
  account_count: number;
  summary: DhanSummary;
  accounts: Array<{
    label: string;
    client_id: string;
    trade_count: number;
    summary: DhanSummary;
    groups: Record<string, DhanGroupSummary[]>;
    realized_trades: DhanRealizedTradeRecord[];
  }>;
  groups: Record<string, DhanGroupSummary[]>;
  trades: DhanTradeRecord[];
  realized_trades: DhanRealizedTradeRecord[];
  source: string;
}

export interface WatchlistRecord {
  id: string;
  name: string;
  symbols: string[];
  source: string;
  created_at: string;
  updated_at: string;
}

export interface WatchlistQuote {
  symbol: string;
  last: number | null;
  change: number | null;
  change_percent: number | null;
  error: string | null;
}

const API_BASE = import.meta.env.VITE_API_BASE ?? "http://127.0.0.1:8000";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const headers: Record<string, string> = {};
  if (!(init?.body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
  }
  const response = await fetch(`${API_BASE}${path}`, {
    headers: { ...headers, ...(init?.headers as Record<string, string> ?? {}) },
    ...init,
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    throw new Error(payload.detail ?? `Request failed: ${response.status}`);
  }
  return response.json() as Promise<T>;
}

export const api = {
  listStrategies: () => request<StrategyRecord[]>("/api/strategies"),
  createStrategy: (payload: { name: string; description: string; language: Language; initial_source?: string; generate_alternate?: boolean }) =>
    request<CreateStrategyResponse>("/api/strategies", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getStrategyVersion: (versionId: string) => request<StrategyVersion>(`/api/strategy-versions/${versionId}`),
  getLatestVersion: (strategyId: string) => request<StrategyVersion>(`/api/strategies/${strategyId}/versions/latest`),
  createVersion: (strategyId: string, source: string) =>
    request<StrategyVersion>(`/api/strategies/${strategyId}/versions`, {
      method: "POST",
      body: JSON.stringify({ source }),
    }),
  ensureAlternateStrategy: (strategyId: string) =>
    request<EnsureAlternateStrategyResponse>(`/api/strategies/${strategyId}/ensure-alternate`, {
      method: "POST",
    }),
  listIndicators: () => request<IndicatorRecord[]>("/api/indicators"),
  createIndicator: (payload: {
    name: string;
    description: string;
    initial_source?: string;
    source_type?: IndicatorSourceType;
    tradingview_name?: string;
  }) =>
    request<IndicatorRecord>("/api/indicators", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getIndicatorVersion: (versionId: string) => request<IndicatorVersion>(`/api/indicator-versions/${versionId}`),
  getLatestIndicatorVersion: (indicatorId: string) => request<IndicatorVersion>(`/api/indicators/${indicatorId}/versions/latest`),
  createIndicatorVersion: (indicatorId: string, source: string) =>
    request<IndicatorVersion>(`/api/indicators/${indicatorId}/versions`, {
      method: "POST",
      body: JSON.stringify({ source }),
    }),
  listIndicatorInstances: (strategyId: string) =>
    request<IndicatorInstance[]>(`/api/indicator-instances?strategy_id=${encodeURIComponent(strategyId)}`),
  createIndicatorInstance: (payload: {
    strategy_id: string;
    indicator_id: string;
    display_name?: string;
    indicator_version_id?: string;
    layout_order?: number;
  }) =>
    request<IndicatorInstance>("/api/indicator-instances", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getIndicatorInstance: (instanceId: string) => request<IndicatorInstance>(`/api/indicator-instances/${instanceId}`),
  deleteIndicatorInstance: (instanceId: string) =>
    request<{ deleted: boolean; indicator_instance_id: string }>(`/api/indicator-instances/${instanceId}`, {
      method: "DELETE",
    }),
  getTradingViewSession: (symbol = "NIFTY", timeframe = "5m") =>
    request<TradingViewSessionStatus>(`/api/tradingview/session?symbol=${encodeURIComponent(symbol)}&timeframe=${encodeURIComponent(timeframe)}`),
  launchTradingViewSession: (symbol = "NIFTY", timeframe = "5m") =>
    request<TradingViewSessionStatus>(`/api/tradingview/session/launch?symbol=${encodeURIComponent(symbol)}&timeframe=${encodeURIComponent(timeframe)}`, {
      method: "POST",
    }),
  searchTradingViewIndicators: (query: string) =>
    request<TradingViewIndicatorSearchResult[]>(`/api/tradingview/indicators/search?q=${encodeURIComponent(query)}`),
  applyTradingViewIndicator: (payload: {
    strategy_id: string;
    name: string;
    display_name?: string;
    source_type?: IndicatorSourceType;
    source?: string;
    indicator_id?: string;
    tradingview_name?: string;
  }) =>
    request<{ indicator: IndicatorRecord; instance: IndicatorInstance }>("/api/tradingview/indicators/apply", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateTradingViewIndicatorSettings: (instanceId: string, payload: IndicatorInstanceSettingsPayload) =>
    request<IndicatorInstance>(`/api/tradingview/indicators/${instanceId}/settings`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  syncTradingViewIndicator: (instanceId: string) =>
    request<{ instance: IndicatorInstance; tradingview_link_status: string }>(`/api/tradingview/indicators/${instanceId}/sync`, {
      method: "POST",
    }),
  listBacktests: (strategyId?: string, limit = 40) =>
    request<BacktestRunSummary[]>(`/api/backtests?limit=${limit}${strategyId ? `&strategy_id=${encodeURIComponent(strategyId)}` : ""}`),
  getBacktestBundle: (runId: string) => request<BacktestBundle>(`/api/backtests/${runId}/bundle`),
  deleteBacktest: (runId: string) =>
    request<{ deleted: boolean; run_id: string }>(`/api/backtests/${runId}`, {
      method: "DELETE",
    }),
  importBacktest: (file: File, payload: { strategy_version_id: string; label?: string; symbol?: string; timeframe?: string; initial_capital?: number }) => {
    const formData = new FormData();
    formData.append("file", file);
    formData.append("strategy_version_id", payload.strategy_version_id);
    if (payload.label) formData.append("label", payload.label);
    if (payload.symbol) formData.append("symbol", payload.symbol);
    if (payload.timeframe) formData.append("timeframe", payload.timeframe);
    if (payload.initial_capital) formData.append("initial_capital", String(payload.initial_capital));
    return request<BacktestBundle>("/api/backtests/import", {
      method: "POST",
      headers: {},
      body: formData,
    });
  },
  backtestExportUrl: (runId: string, format: "json" | "csv") => `${API_BASE}/api/backtests/${runId}/export?format=${format}`,
  listInstruments: (segment: Segment, query = "") =>
    request<InstrumentSummary[]>(`/api/instruments?segment=${segment}&query=${encodeURIComponent(query)}`),
  runBacktest: (payload: Record<string, unknown>) =>
    request<BacktestBundle>("/api/backtests", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  runCompareBacktest: (payload: Record<string, unknown>) =>
    request<CompareBacktestResponse>("/api/backtests/compare", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  calculateIndicators: (payload: { candles: Array<Record<string, unknown>>; indicator_instance_ids: string[] }) =>
    request<{ overlay_indicator_series: Array<Record<string, unknown>> }>("/api/indicators/calculate", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  deleteStrategy: (strategyId: string) =>
    request<{ deleted: boolean; strategy_id: string }>(`/api/strategies/${strategyId}`, {
      method: "DELETE",
    }),
  getLayout: (strategyId: string) => request<Record<string, unknown>>(`/api/layouts/${strategyId}`),
  putLayout: (strategyId: string, payload: Record<string, unknown>) =>
    request<Record<string, unknown>>(`/api/layouts/${strategyId}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  uploadDataset: (file: File) => {
    const formData = new FormData();
    formData.append("file", file);
    return request<ChartDataset>("/api/datasets", {
      method: "POST",
      headers: {},
      body: formData,
    });
  },
  importYahooDataset: (payload: { symbol: string; period: string; interval: "1m" | "5m" | "15m" | "30m" | "1h" | "1d"; name?: string }) =>
    request<ChartDataset>("/api/datasets/yahoo", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  downloadYahooDatasetCsv: async (payload: { symbol: string; period: string; interval: "1m" | "5m" | "15m" | "30m" | "1h" | "1d" }) => {
    const params = new URLSearchParams({
      symbol: payload.symbol,
      period: payload.period,
      interval: payload.interval,
    });
    const response = await fetch(`${API_BASE}/api/datasets/yahoo/download?${params.toString()}`);
    if (!response.ok) {
      const errorPayload = await response.json().catch(() => ({}));
      throw new Error(errorPayload.detail ?? `Request failed: ${response.status}`);
    }
    return response.blob();
  },
  downloadDhanDatasetCsv: async (payload: {
    security_id: string;
    exchange_segment: string;
    instrument: string;
    interval: "1" | "5" | "15" | "25" | "60" | "1d";
    from_date: string;
    to_date: string;
    oi?: boolean;
    expiry_date?: string;
    strike_prices?: string;
    option_type?: string;
  }) => {
    const params = new URLSearchParams({
      security_id: payload.security_id,
      exchange_segment: payload.exchange_segment,
      instrument: payload.instrument,
      interval: payload.interval,
      from_date: payload.from_date,
      to_date: payload.to_date,
      oi: String(Boolean(payload.oi)),
    });
    if (payload.expiry_date) {
      params.append("expiry_date", payload.expiry_date);
    }
    if (payload.strike_prices) {
      params.append("strike_prices", payload.strike_prices);
    }
    if (payload.option_type) {
      params.append("option_type", payload.option_type);
    }
    const response = await fetch(`${API_BASE}/api/datasets/dhan/download?${params.toString()}`);
    if (!response.ok) {
      const errorPayload = await response.json().catch(() => ({}));
      throw new Error(errorPayload.detail ?? `Request failed: ${response.status}`);
    }
    return response.blob();
  },
  downloadDhanWatchlistZip: async (watchlistId: string, payload: {
    exchange_segment: string;
    instrument: string;
    interval: "1" | "5" | "15" | "25" | "60" | "1d";
    from_date: string;
    to_date: string;
    oi?: boolean;
  }) => {
    const params = new URLSearchParams({
      exchange_segment: payload.exchange_segment,
      instrument: payload.instrument,
      interval: payload.interval,
      from_date: payload.from_date,
      to_date: payload.to_date,
      oi: String(Boolean(payload.oi)),
    });
    const response = await fetch(`${API_BASE}/api/watchlists/${watchlistId}/dhan/download?${params.toString()}`);
    if (!response.ok) {
      const errorPayload = await response.json().catch(() => ({}));
      throw new Error(errorPayload.detail ?? `Request failed: ${response.status}`);
    }
    return response.blob();
  },
  getDhanDataCredentials: () => request<DhanDataApiCredentialsStatus>("/api/dhan/data/credentials"),
  saveDhanDataCredentials: (payload: { client_id?: string; access_token: string }) =>
    request<DhanDataApiCredentialsStatus>("/api/dhan/data/credentials", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  clearDhanDataCredentials: () =>
    request<DhanDataApiCredentialsStatus>("/api/dhan/data/credentials", {
      method: "DELETE",
    }),
  importDhanDataset: (payload: {
    security_id: string;
    exchange_segment: string;
    instrument: string;
    interval: "1" | "5" | "15" | "25" | "60" | "1d";
    from_date: string;
    to_date: string;
    oi?: boolean;
    name?: string;
    access_token?: string;
    client_id?: string;
    use_saved_credentials?: boolean;
  }) =>
    request<ChartDataset>("/api/datasets/dhan", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  listDatasets: () => request<ChartDataset[]>("/api/datasets"),
  deleteDataset: (datasetId: string) =>
    request<{ deleted: boolean; dataset_id: string }>(`/api/datasets/${datasetId}`, {
      method: "DELETE",
    }),
  fetchDhanTradePerformance: (payload: {
    accounts: DhanAccountInput[];
    from_date: string;
    to_date: string;
    max_pages?: number;
  }) =>
    request<DhanTradePerformanceResponse>("/api/dhan/trades/performance", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  fetchKotakTradePerformance: (payload: {
    accounts: KotakAccountInput[];
    from_date: string;
    to_date: string;
    max_pages?: number;
  }) =>
    request<DhanTradePerformanceResponse>("/api/kotak/trades/performance", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  importKotakTrades: (clientId: string, files: File[]) => {
    const formData = new FormData();
    formData.append("client_id", clientId);
    for (let i = 0; i < files.length; i++) {
      formData.append("files", files[i]);
    }
    return request<{ status: string; added_trades: number; min_date?: string; max_date?: string; warnings: string[] }>("/api/kotak/trades/import", {
      method: "POST",
      headers: {},
      body: formData,
    });
  },
  compareDhanTrades: (dhanTrades: any[], files: File[], startDate: string, endDate: string, dateTolerance: number, capitalLimit: number) => {
    const formData = new FormData();
    formData.append("dhan_trades_json", JSON.stringify(dhanTrades));
    formData.append("start_date", startDate);
    formData.append("end_date", endDate);
    formData.append("date_tolerance", String(dateTolerance));
    formData.append("capital_limit", String(capitalLimit));
    for (let i = 0; i < files.length; i++) {
      formData.append("files", files[i]);
    }
    return request<any>("/api/dhan/trades/compare", {
      method: "POST",
      headers: {},
      body: formData,
    });
  },
  compareDhanTradesInternal: (dhanTrades: any[], startDate: string, endDate: string, dateTolerance: number, capitalLimit: number) => {
    const formData = new FormData();
    formData.append("dhan_trades_json", JSON.stringify(dhanTrades));
    formData.append("start_date", startDate);
    formData.append("end_date", endDate);
    formData.append("date_tolerance", String(dateTolerance));
    formData.append("capital_limit", String(capitalLimit));
    return request<any>("/api/dhan/trades/compare_internal", {
      method: "POST",
      headers: {},
      body: formData,
    });
  },
  listWatchlists: () => request<WatchlistRecord[]>("/api/watchlists"),
  createWatchlist: (payload: { name: string; symbols?: string[] }) =>
    request<WatchlistRecord>("/api/watchlists", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getWatchlist: (watchlistId: string) => request<WatchlistRecord>(`/api/watchlists/${watchlistId}`),
  updateWatchlist: (watchlistId: string, payload: { name?: string; symbols?: string[] }) =>
    request<WatchlistRecord>(`/api/watchlists/${watchlistId}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  deleteWatchlist: (watchlistId: string) =>
    request<{ deleted: boolean; watchlist_id: string }>(`/api/watchlists/${watchlistId}`, {
      method: "DELETE",
    }),
  importWatchlist: (file: File, name?: string) => {
    const formData = new FormData();
    formData.append("file", file);
    if (name) formData.append("name", name);
    return request<WatchlistRecord>("/api/watchlists/import", {
      method: "POST",
      headers: {},
      body: formData,
    });
  },
  getWatchlistQuotes: (watchlistId: string) =>
    request<WatchlistQuote[]>(`/api/watchlists/${watchlistId}/quotes`),
};
