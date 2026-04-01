export type Language = "python" | "pine";
export type Segment = "INDEX" | "EQUITY" | "OPTION";
export type Timeframe = "1m" | "3m" | "5m" | "15m" | "30m" | "45m" | "1h" | "1d";

export interface StrategyRecord {
  id: string;
  name: string;
  description: string;
  language: Language;
  latest_version_id?: string | null;
  latest_version_number?: number | null;
}

export interface InputField {
  name: string;
  label: string;
  type: "int" | "float" | "bool" | "string";
  default: number | boolean | string;
}

export interface StrategyVersion {
  id: string;
  strategy_id: string;
  version: number;
  source: string;
  input_schema: InputField[];
  default_inputs: Record<string, unknown>;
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

const API_BASE = import.meta.env.VITE_API_BASE ?? "http://127.0.0.1:8000";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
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
  createStrategy: (payload: { name: string; description: string; language: Language; initial_source?: string }) =>
    request<StrategyRecord>("/api/strategies", {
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
  listBacktests: (strategyId?: string, limit = 40) =>
    request<BacktestRunSummary[]>(`/api/backtests?limit=${limit}${strategyId ? `&strategy_id=${encodeURIComponent(strategyId)}` : ""}`),
  getBacktestBundle: (runId: string) => request<BacktestBundle>(`/api/backtests/${runId}/bundle`),
  listInstruments: (segment: Segment, query = "") =>
    request<InstrumentSummary[]>(`/api/instruments?segment=${segment}&query=${encodeURIComponent(query)}`),
  runBacktest: (payload: Record<string, unknown>) =>
    request<BacktestBundle>("/api/backtests", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getLayout: (strategyId: string) => request<Record<string, unknown>>(`/api/layouts/${strategyId}`),
  putLayout: (strategyId: string, payload: Record<string, unknown>) =>
    request<Record<string, unknown>>(`/api/layouts/${strategyId}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
};
