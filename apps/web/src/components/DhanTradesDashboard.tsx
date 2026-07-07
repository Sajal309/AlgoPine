import { Fragment, useEffect, useMemo, useState, type CSSProperties, type PointerEvent as ReactPointerEvent, type ReactNode } from "react";

import {
  api,
  DhanAccountInput,
  KotakAccountInput,
  DhanRealizedTradeRecord,
  DhanTradePerformanceResponse,
  DhanTradeRecord,
} from "../lib/api";

type TradeCategory = "intraday" | "equity" | "fno" | "other";
type OutcomeFilter = "all" | "winners" | "losers" | "flat";
type SideFilter = "all" | "LONG" | "SHORT";
type StrategyFilter = "all" | "bb_adx" | "bb_adx_legacy" | "bb_adx_current" | "scalping" | "nifty_liq" | "nifty_fibb" | "custom";
type PeriodMode = "day" | "week";
type LedgerMode = "realized" | "fills" | "periods";
type SortDirection = "asc" | "desc";

interface SortState {
  key: string;
  direction: SortDirection;
}

type SavedDhanAccount = Pick<DhanAccountInput, "label" | "client_id" | "access_token" | "use_local_token">;
type SavedKotakAccount = KotakAccountInput;

interface AnalyticsSummary {
  fills: number;
  matchedTrades: number;
  grossPnl: number;
  netPnl: number;
  charges: number;
  turnover: number;
  winRate: number;
  profitFactor: number;
  averageNetPnl: number;
  bestTrade: number;
  worstTrade: number;
  winningTrades: number;
  losingTrades: number;
  flatTrades: number;
}

interface PeriodRow {
  key: string;
  trades: number;
  wins: number;
  losses: number;
  grossProfit: number;
  grossLoss: number;
  grossPnl: number;
  charges: number;
  netPnl: number;
  equity: number;
  winRate: number;
  profitFactor: number;
  rewardRisk: number;
  averageWin: number;
  averageLoss: number;
}

interface StreakRow {
  type: "Winning" | "Losing";
  count: number;
  pnl: number;
  start: string;
  end: string;
}

interface GroupRow {
  key: string;
  fills: number;
  matchedTrades: number;
  grossProfit: number;
  grossLoss: number;
  netPnl: number;
  winRate: number;
  profitFactor: number;
  rewardRisk: number;
  turnover: number;
}

interface ChartTooltip {
  x: number;
  y: number;
  title: string;
  rows: Array<{ label: string; value: string; tone?: "profit" | "loss" }>;
}

const CATEGORY_OPTIONS: Array<{ key: TradeCategory; label: string }> = [
  { key: "intraday", label: "Intraday" },
  { key: "equity", label: "Equity" },
  { key: "fno", label: "F&O" },
  { key: "other", label: "Other" },
];

const SAVED_ACCOUNTS_KEY = "algopine.dhan.savedAccounts.v1";
const SAVED_KOTAK_ACCOUNTS_KEY = "algopine.kotak.savedAccounts.v1";
const DHAN_RAIL_WIDTH_KEY = "algopine.dhan.railWidth.v1";

const currencyFormatter = new Intl.NumberFormat("en-IN", {
  maximumFractionDigits: 2,
});

const numberFormatter = new Intl.NumberFormat("en-IN", {
  maximumFractionDigits: 2,
});

function isoDate(offsetDays: number): string {
  const date = new Date();
  date.setDate(date.getDate() + offsetDays);
  return date.toISOString().slice(0, 10);
}

function money(value: number): string {
  return `${value < 0 ? "-" : ""}₹${currencyFormatter.format(Math.abs(value || 0))}`;
}

function pct(value: number): string {
  return `${numberFormatter.format(value || 0)}%`;
}

function labelize(value: string): string {
  return String(value || "Unknown").replaceAll("_", " ").toUpperCase();
}

function normalizedSortValue(value: number | string): number | string {
  if (typeof value === "number") {
    if (value === Infinity) {
      return Number.MAX_SAFE_INTEGER;
    }
    if (value === -Infinity) {
      return Number.MIN_SAFE_INTEGER;
    }
    return Number.isFinite(value) ? value : 0;
  }
  return String(value || "").toLowerCase();
}

function compareSortValues(left: number | string, right: number | string, direction: SortDirection): number {
  const leftValue = normalizedSortValue(left);
  const rightValue = normalizedSortValue(right);
  let result = 0;
  if (typeof leftValue === "number" && typeof rightValue === "number") {
    result = leftValue - rightValue;
  } else {
    result = String(leftValue).localeCompare(String(rightValue), undefined, { numeric: true, sensitivity: "base" });
  }
  return direction === "asc" ? result : -result;
}

function sortRows<T>(rows: T[], sort: SortState, accessors: Record<string, (row: T) => number | string>): T[] {
  const accessor = accessors[sort.key];
  if (!accessor) {
    return rows;
  }
  return [...rows].sort((left, right) => compareSortValues(accessor(left), accessor(right), sort.direction));
}

function nextSort(current: SortState, key: string, defaultDirection: SortDirection = "desc"): SortState {
  if (current.key !== key) {
    return { key, direction: defaultDirection };
  }
  return { key, direction: current.direction === "asc" ? "desc" : "asc" };
}

function sortLabel(sort: SortState, key: string): string {
  if (sort.key !== key) {
    return "Sort";
  }
  return sort.direction === "asc" ? "Ascending" : "Descending";
}

function finiteMetric(value: number): string {
  if (value === Infinity) {
    return "∞";
  }
  return numberFormatter.format(value || 0);
}

function blankAccount(): DhanAccountInput {
  return {
    label: "",
    client_id: "",
    access_token: "",
    use_local_token: false,
  };
}

function accountToSaved(account: DhanAccountInput): SavedDhanAccount {
  return {
    label: account.label,
    client_id: account.client_id,
    access_token: account.access_token,
    use_local_token: Boolean(account.use_local_token),
  };
}

function savedToAccount(account: SavedDhanAccount): DhanAccountInput {
  return {
    label: account.label,
    client_id: account.client_id,
    access_token: account.access_token ?? "",
    use_local_token: Boolean(account.use_local_token),
  };
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

function hasUsableSavedAccount(accounts: SavedDhanAccount[]): boolean {
  return accounts.some((account) => Boolean(account.use_local_token) || Boolean(account.client_id.trim() && account.access_token.trim()));
}

function blankKotakAccount(): KotakAccountInput {
  return {
    label: "",
    client_id: "",
    access_token: "",
    session_id: "",
    consumer_key: "",
    api_base_url: "https://napi.kotaksecurities.com/",
    server_id: "1",
    use_local_token: false,
  };
}

function kotakAccountToSaved(account: KotakAccountInput): SavedKotakAccount {
  return {
    label: account.label,
    client_id: account.client_id,
    access_token: account.access_token,
    session_id: account.session_id,
    consumer_key: account.consumer_key,
    api_base_url: account.api_base_url,
    server_id: account.server_id,
    use_local_token: Boolean(account.use_local_token),
  };
}

function savedToKotakAccount(account: SavedKotakAccount): KotakAccountInput {
  return {
    label: account.label,
    client_id: account.client_id,
    access_token: account.access_token ?? "",
    session_id: account.session_id ?? "",
    consumer_key: account.consumer_key ?? "",
    api_base_url: account.api_base_url ?? "https://napi.kotaksecurities.com/",
    server_id: account.server_id ?? "1",
    use_local_token: Boolean(account.use_local_token),
  };
}

function hasUsableSavedKotakAccount(accounts: SavedKotakAccount[]): boolean {
  return accounts.some((account) => Boolean(account.use_local_token) || Boolean(account.client_id.trim() && account.access_token.trim() && account.session_id.trim()));
}

function categoryForTrade(trade: Pick<DhanTradeRecord | DhanRealizedTradeRecord, "trade_type" | "product_type" | "exchange_segment">): TradeCategory {
  const tradeType = String(trade.trade_type || "").toLowerCase();
  const productType = String(trade.product_type || "").toUpperCase();
  const segment = String(trade.exchange_segment || "").toUpperCase();
  if (tradeType.includes("option") || tradeType.includes("derivative") || segment.includes("FNO")) {
    return "fno";
  }
  if (productType === "INTRADAY" || tradeType.includes("intraday")) {
    return "intraday";
  }
  if (productType === "CNC" || tradeType.includes("equity") || segment.includes("EQ")) {
    return "equity";
  }
  return "other";
}

function parseTime(value: string): number {
  const parsed = new Date(value || "").getTime();
  return Number.isFinite(parsed) ? parsed : 0;
}

function dateKey(value: string): string {
  const parsed = new Date(value || "");
  if (Number.isNaN(parsed.getTime())) {
    return value?.slice(0, 10) || "Unknown";
  }
  return parsed.toISOString().slice(0, 10);
}

function weekKey(value: string): string {
  const parsed = new Date(value || "");
  if (Number.isNaN(parsed.getTime())) {
    return "Unknown";
  }
  const day = parsed.getDay() || 7;
  parsed.setDate(parsed.getDate() - day + 1);
  return parsed.toISOString().slice(0, 10);
}

function summarize(realized: DhanRealizedTradeRecord[], fills: DhanTradeRecord[]): AnalyticsSummary {
  const grossPnl = realized.reduce((sum, trade) => sum + trade.gross_pnl, 0);
  const charges = realized.reduce((sum, trade) => sum + trade.charges, 0);
  const netPnl = realized.reduce((sum, trade) => sum + trade.net_pnl, 0);
  const wins = realized.filter((trade) => trade.net_pnl > 0);
  const losses = realized.filter((trade) => trade.net_pnl < 0);
  const grossProfit = wins.reduce((sum, trade) => sum + trade.net_pnl, 0);
  const grossLoss = Math.abs(losses.reduce((sum, trade) => sum + trade.net_pnl, 0));
  return {
    fills: fills.length,
    matchedTrades: realized.length,
    grossPnl,
    netPnl,
    charges,
    turnover: fills.reduce((sum, trade) => sum + trade.turnover, 0),
    winRate: realized.length ? (wins.length / realized.length) * 100 : 0,
    profitFactor: grossLoss ? grossProfit / grossLoss : grossProfit,
    averageNetPnl: realized.length ? netPnl / realized.length : 0,
    bestTrade: Math.max(0, ...realized.map((trade) => trade.net_pnl)),
    worstTrade: Math.min(0, ...realized.map((trade) => trade.net_pnl)),
    winningTrades: wins.length,
    losingTrades: losses.length,
    flatTrades: realized.filter((trade) => trade.net_pnl === 0).length,
  };
}

function buildPeriods(realized: DhanRealizedTradeRecord[], mode: PeriodMode): PeriodRow[] {
  const buckets = new Map<string, DhanRealizedTradeRecord[]>();
  for (const trade of realized) {
    const key = mode === "day" ? dateKey(trade.exit_time) : weekKey(trade.exit_time);
    buckets.set(key, [...(buckets.get(key) ?? []), trade]);
  }
  let equity = 0;
  return Array.from(buckets.entries())
    .sort(([left], [right]) => left.localeCompare(right))
    .map(([key, trades]) => {
      const netPnl = trades.reduce((sum, trade) => sum + trade.net_pnl, 0);
      const winners = trades.filter((trade) => trade.net_pnl > 0);
      const losers = trades.filter((trade) => trade.net_pnl < 0);
      const grossProfit = winners.reduce((sum, trade) => sum + trade.net_pnl, 0);
      const grossLoss = Math.abs(losers.reduce((sum, trade) => sum + trade.net_pnl, 0));
      const averageWin = winners.length ? grossProfit / winners.length : 0;
      const averageLoss = losers.length ? grossLoss / losers.length : 0;
      equity += netPnl;
      return {
        key,
        trades: trades.length,
        wins: winners.length,
        losses: losers.length,
        grossProfit,
        grossLoss,
        grossPnl: trades.reduce((sum, trade) => sum + trade.gross_pnl, 0),
        charges: trades.reduce((sum, trade) => sum + trade.charges, 0),
        netPnl,
        equity,
        winRate: trades.length ? (winners.length / trades.length) * 100 : 0,
        profitFactor: grossLoss ? grossProfit / grossLoss : grossProfit > 0 ? Infinity : 0,
        rewardRisk: averageLoss ? averageWin / averageLoss : averageWin > 0 ? Infinity : 0,
        averageWin,
        averageLoss,
      };
    });
}

function buildStreaks(realized: DhanRealizedTradeRecord[]): StreakRow[] {
  const sorted = [...realized]
    .filter((trade) => trade.net_pnl !== 0)
    .sort((left, right) => parseTime(left.exit_time) - parseTime(right.exit_time));
  const streaks: StreakRow[] = [];
  let active: StreakRow | null = null;
  for (const trade of sorted) {
    const type = trade.net_pnl > 0 ? "Winning" : "Losing";
    if (!active || active.type !== type) {
      if (active) {
        streaks.push(active);
      }
      active = {
        type,
        count: 1,
        pnl: trade.net_pnl,
        start: trade.exit_time,
        end: trade.exit_time,
      };
    } else {
      active.count += 1;
      active.pnl += trade.net_pnl;
      active.end = trade.exit_time;
    }
  }
  if (active) {
    streaks.push(active);
  }
  const bestWin = streaks.filter((row) => row.type === "Winning").sort((left, right) => right.count - left.count || right.pnl - left.pnl)[0];
  const worstLoss = streaks.filter((row) => row.type === "Losing").sort((left, right) => right.count - left.count || left.pnl - right.pnl)[0];
  return [bestWin, worstLoss].filter((row): row is StreakRow => Boolean(row));
}

function groupRows(realized: DhanRealizedTradeRecord[], fills: DhanTradeRecord[], field: keyof DhanRealizedTradeRecord | keyof DhanTradeRecord): GroupRow[] {
  const keys = new Set<string>([
    ...realized.map((trade) => String(trade[field as keyof DhanRealizedTradeRecord] || "Unknown")),
    ...fills.map((trade) => String(trade[field as keyof DhanTradeRecord] || "Unknown")),
  ]);
  return Array.from(keys).map((key) => {
    const realizedRows = realized.filter((trade) => String(trade[field as keyof DhanRealizedTradeRecord] || "Unknown") === key);
    const fillRows = fills.filter((trade) => String(trade[field as keyof DhanTradeRecord] || "Unknown") === key);
    const winners = realizedRows.filter((trade) => trade.net_pnl > 0);
    const losers = realizedRows.filter((trade) => trade.net_pnl < 0);
    const grossProfit = winners.reduce((sum, trade) => sum + trade.net_pnl, 0);
    const grossLoss = Math.abs(losers.reduce((sum, trade) => sum + trade.net_pnl, 0));
    const averageWin = winners.length ? grossProfit / winners.length : 0;
    const averageLoss = losers.length ? grossLoss / losers.length : 0;
    return {
      key,
      fills: fillRows.length,
      matchedTrades: realizedRows.length,
      grossProfit,
      grossLoss,
      netPnl: realizedRows.reduce((sum, trade) => sum + trade.net_pnl, 0),
      winRate: realizedRows.length ? (winners.length / realizedRows.length) * 100 : 0,
      profitFactor: grossLoss ? grossProfit / grossLoss : grossProfit > 0 ? Infinity : 0,
      rewardRisk: averageLoss ? averageWin / averageLoss : averageWin > 0 ? Infinity : 0,
      turnover: fillRows.reduce((sum, trade) => sum + trade.turnover, 0),
    };
  }).sort((left, right) => Math.abs(right.netPnl) - Math.abs(left.netPnl));
}

function DhanRailSection({
  children,
  className = "",
  eyebrow,
  meta,
  onToggle,
  open,
  stat,
  title,
}: {
  children: ReactNode;
  className?: string;
  eyebrow?: string;
  meta?: string;
  onToggle: () => void;
  open: boolean;
  stat?: ReactNode;
  title: string;
}) {
  return (
    <section className={`dhan-panel dhan-rail-section ${open ? "open" : "collapsed"} ${className}`}>
      <button type="button" className="dhan-rail-section-toggle" onClick={onToggle} aria-expanded={open}>
        <span>
          {eyebrow ? <small>{eyebrow}</small> : null}
          <strong>{title}</strong>
          {meta ? <em>{meta}</em> : null}
        </span>
        {stat ? <span className="dhan-rail-section-stat">{stat}</span> : null}
        <span className="dhan-collapse-icon" aria-hidden="true">{open ? "-" : "+"}</span>
      </button>
      {open ? <div className="dhan-rail-section-body">{children}</div> : null}
    </section>
  );
}

function MetricCard({ label, value, tone, detail }: { label: string; value: string; tone?: "profit" | "loss"; detail?: string }) {
  return (
    <div className="dhan-metric-card">
      <span>{label}</span>
      <strong className={tone}>{value}</strong>
      {detail ? <em>{detail}</em> : null}
    </div>
  );
}

function TogglePill({ active, label, onClick }: { active: boolean; label: string; onClick: () => void }) {
  return (
    <button type="button" className={`metrics-scope-pill ${active ? "active" : ""}`} onClick={onClick}>
      {label}
    </button>
  );
}

function SortableHeader({
  align = "left",
  children,
  defaultDirection = "desc",
  field,
  onSort,
  sort,
}: {
  align?: "left" | "right";
  children: ReactNode;
  defaultDirection?: SortDirection;
  field: string;
  onSort: (field: string, defaultDirection?: SortDirection) => void;
  sort: SortState;
}) {
  const active = sort.key === field;
  return (
    <button
      type="button"
      className={`dhan-sort-button ${active ? "active" : ""} ${align === "right" ? "right" : ""}`}
      onClick={() => onSort(field, defaultDirection)}
      title={`${sortLabel(sort, field)} by ${String(children)}`}
    >
      <span>{children}</span>
      <span aria-hidden="true">{active ? (sort.direction === "asc" ? "↑" : "↓") : "↕"}</span>
    </button>
  );
}

function SummaryTable({ title, rows }: { title: string; rows: GroupRow[] }) {
  const [sort, setSort] = useState<SortState>({ key: "netPnl", direction: "desc" });
  const sortedRows = useMemo(
    () => sortRows(rows, sort, {
      key: (row) => row.key,
      fills: (row) => row.fills,
      matchedTrades: (row) => row.matchedTrades,
      grossLoss: (row) => row.grossLoss,
      netPnl: (row) => row.netPnl,
      profitFactor: (row) => row.profitFactor,
      rewardRisk: (row) => row.rewardRisk,
      turnover: (row) => row.turnover,
      winRate: (row) => row.winRate,
    }),
    [rows, sort],
  );
  const handleSort = (field: string, defaultDirection?: SortDirection) => setSort((current) => nextSort(current, field, defaultDirection));

  return (
    <section className="dhan-panel">
      <div className="dhan-panel-head">
        <h3>{title}</h3>
        <span>Sort: {sortLabel(sort, sort.key).toLowerCase()}</span>
      </div>
      <div className="dhan-table-wrap compact">
        <table className="trade-table">
          <thead>
            <tr>
              <th><SortableHeader field="key" sort={sort} onSort={handleSort} defaultDirection="asc">Name</SortableHeader></th>
              <th><SortableHeader field="matchedTrades" sort={sort} onSort={handleSort} align="right">Trades</SortableHeader></th>
              <th><SortableHeader field="fills" sort={sort} onSort={handleSort} align="right">Fills</SortableHeader></th>
              <th><SortableHeader field="netPnl" sort={sort} onSort={handleSort} align="right">Net P&amp;L</SortableHeader></th>
              <th><SortableHeader field="grossLoss" sort={sort} onSort={handleSort} align="right">Loss</SortableHeader></th>
              <th><SortableHeader field="rewardRisk" sort={sort} onSort={handleSort} align="right">R:R</SortableHeader></th>
              <th><SortableHeader field="winRate" sort={sort} onSort={handleSort} align="right">Win %</SortableHeader></th>
              <th><SortableHeader field="profitFactor" sort={sort} onSort={handleSort} align="right">PF</SortableHeader></th>
              <th><SortableHeader field="turnover" sort={sort} onSort={handleSort} align="right">Turnover</SortableHeader></th>
            </tr>
          </thead>
          <tbody>
            {sortedRows.length ? sortedRows.map((row) => (
              <tr key={row.key}>
                <td>{labelize(row.key)}</td>
                <td style={{ textAlign: "right" }}>{numberFormatter.format(row.matchedTrades)}</td>
                <td style={{ textAlign: "right" }}>{numberFormatter.format(row.fills)}</td>
                <td style={{ textAlign: "right" }} className={row.netPnl >= 0 ? "profit" : "loss"}>{money(row.netPnl)}</td>
                <td style={{ textAlign: "right" }} className="loss">{money(row.grossLoss)}</td>
                <td style={{ textAlign: "right" }}>{finiteMetric(row.rewardRisk)}</td>
                <td style={{ textAlign: "right" }}>{pct(row.winRate)}</td>
                <td style={{ textAlign: "right" }}>{finiteMetric(row.profitFactor)}</td>
                <td style={{ textAlign: "right" }}>{money(row.turnover)}</td>
              </tr>
            )) : (
              <tr>
                <td colSpan={9}>No rows for the current filter.</td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function EmptyChart({ label }: { label: string }) {
  return <div className="dhan-chart-empty">{label}</div>;
}

function ChartTooltipCard({ tooltip }: { tooltip: ChartTooltip | null }) {
  if (!tooltip) {
    return null;
  }
  return (
    <div
      className="dhan-chart-tooltip"
      style={{ left: `${tooltip.x}%`, top: `${tooltip.y}%` }}
    >
      <strong>{tooltip.title}</strong>
      {tooltip.rows.map((row) => (
        <span key={`${row.label}-${row.value}`}>
          <em>{row.label}</em>
          <b className={row.tone}>{row.value}</b>
        </span>
      ))}
    </div>
  );
}

function PeriodInsightStrip({ periods, mode }: { periods: PeriodRow[]; mode: PeriodMode }) {
  if (!periods.length) {
    return null;
  }
  const label = mode === "day" ? "day" : "week";
  const current = periods[periods.length - 1];
  const best = [...periods].sort((left, right) => right.netPnl - left.netPnl)[0];
  const worst = [...periods].sort((left, right) => left.netPnl - right.netPnl)[0];
  const profitable = periods.filter((row) => row.netPnl > 0).length;
  let peak = 0;
  let maxDrawdown = 0;
  for (const row of periods) {
    peak = Math.max(peak, row.equity);
    maxDrawdown = Math.max(maxDrawdown, peak - row.equity);
  }
  const items = [
    { label: "Current equity", value: money(current.equity), detail: current.key, tone: current.equity >= 0 ? "profit" : "loss" },
    { label: `Best ${label}`, value: money(best.netPnl), detail: `${best.key} · ${best.trades} trades`, tone: "profit" },
    { label: `Worst ${label}`, value: money(worst.netPnl), detail: `${worst.key} · ${worst.trades} trades`, tone: "loss" },
    { label: "Profitable periods", value: `${profitable}/${periods.length}`, detail: `Max DD ${money(maxDrawdown)}` },
  ];
  return (
    <section className="dhan-period-insights" aria-label={`${mode} P&L helper summary`}>
      {items.map((item) => (
        <div key={item.label} className="dhan-period-insight-card">
          <span>{item.label}</span>
          <strong className={item.tone}>{item.value}</strong>
          <em>{item.detail}</em>
        </div>
      ))}
    </section>
  );
}

function EquityCurve({ periods, strategyFilter }: { periods: PeriodRow[]; strategyFilter?: string }) {
  const [tooltip, setTooltip] = useState<ChartTooltip | null>(null);
  if (periods.length < 2) {
    return <EmptyChart label="Need at least two periods for an equity curve." />;
  }
  const width = 640;
  const height = 220;
  const paddingLeft = 75;
  const paddingRight = 20;
  const paddingTop = 20;
  const paddingBottom = 26;
  const values = periods.map((row) => row.equity);
  const min = Math.min(...values, 0);
  const max = Math.max(...values, 0);
  const span = max - min || 1;

  const toX = (index: number) => paddingLeft + (index / Math.max(periods.length - 1, 1)) * (width - paddingLeft - paddingRight);
  const toY = (val: number) => height - paddingBottom - ((val - min) / span) * (height - paddingTop - paddingBottom);

  const points = periods.map((row, index) => {
    const x = toX(index);
    const y = toY(row.equity);
    return { x, y, row };
  });

  const zeroY = toY(0);

  const ticks = useMemo(() => {
    const count = 5;
    const list = [];
    for (let i = 0; i < count; i++) {
      list.push(min + (i / (count - 1)) * span);
    }
    return list;
  }, [min, span]);

  return (
    <div className="dhan-chart-shell" onMouseLeave={() => setTooltip(null)}>
      <svg className="dhan-chart" viewBox={`0 0 ${width} ${height}`} role="img" aria-label="Equity curve">
        {ticks.map((tick, index) => (
          <g key={`grid-${index}`}>
            <line
              x1={paddingLeft}
              x2={width - paddingRight}
              y1={toY(tick)}
              y2={toY(tick)}
              className="dhan-chart-axis subtle"
              style={{ stroke: "rgba(255, 255, 255, 0.06)", strokeDasharray: "3 3" }}
            />
            <text
              x={paddingLeft - 8}
              y={toY(tick) + 4}
              textAnchor="end"
              style={{ fill: "var(--text-subtle)", fontSize: "9px", fontFamily: "monospace" }}
            >
              {money(tick)}
            </text>
          </g>
        ))}
        <line x1={paddingLeft} x2={width - paddingRight} y1={zeroY} y2={zeroY} className="dhan-chart-axis" style={{ stroke: "rgba(255, 255, 255, 0.25)" }} />
        
        {/* Draw watchlist change transition marker if applicable */}
        {(() => {
          const showMarker = strategyFilter === "all" || strategyFilter === "bb_adx";
          const isDaily = periods[0] && !periods[0].key.includes("-W") && !periods[0].key.includes("W");
          const transitionIndex = (showMarker && isDaily) ? periods.findIndex((row) => row.key >= "2026-06-18") : -1;
          if (transitionIndex !== -1) {
            const xVal = toX(transitionIndex);
            return (
              <g key="transition-marker">
                <line
                  x1={xVal}
                  x2={xVal}
                  y1={paddingTop}
                  y2={height - paddingBottom}
                  style={{ stroke: "#eb5e28", strokeWidth: "1.5px", strokeDasharray: "4 4", opacity: 0.8 }}
                />
                <rect
                  x={xVal - 65}
                  y={paddingTop - 12}
                  width={130}
                  height={15}
                  rx={3}
                  style={{ fill: "rgba(22, 22, 22, 0.9)", stroke: "#eb5e28", strokeWidth: "1px" }}
                />
                <text
                  x={xVal}
                  y={paddingTop - 2}
                  textAnchor="middle"
                  style={{ fill: "#eb5e28", fontSize: "8px", fontWeight: "bold" }}
                >
                  Watchlist Change (18/06)
                </text>
              </g>
            );
          }
          return null;
        })() /* IIFE closure */}

        <polyline points={points.map((point) => `${point.x},${point.y}`).join(" ")} className="dhan-equity-line" />
        {points.map(({ row, x, y }) => (
          <circle
            key={row.key}
            cx={x}
            cy={y}
            r="4"
            tabIndex={0}
            className={row.equity >= 0 ? "dhan-dot profit" : "dhan-dot loss"}
            aria-label={`${row.key}: equity ${money(row.equity)}, P&L ${money(row.netPnl)}, ${row.trades} trades`}
            onFocus={() => setTooltip({
              x: (x / width) * 100,
              y: (y / height) * 100,
              title: row.key,
              rows: [
                { label: "Equity", value: money(row.equity), tone: row.equity >= 0 ? "profit" : "loss" },
                { label: "Period P&L", value: money(row.netPnl), tone: row.netPnl >= 0 ? "profit" : "loss" },
                { label: "Trades", value: numberFormatter.format(row.trades) },
                { label: "Wins / Losses", value: `${row.wins}/${row.losses}` },
              ],
            })}
            onBlur={() => setTooltip(null)}
            onMouseEnter={() => setTooltip({
              x: (x / width) * 100,
              y: (y / height) * 100,
              title: row.key,
              rows: [
                { label: "Equity", value: money(row.equity), tone: row.equity >= 0 ? "profit" : "loss" },
                { label: "Period P&L", value: money(row.netPnl), tone: row.netPnl >= 0 ? "profit" : "loss" },
                { label: "Trades", value: numberFormatter.format(row.trades) },
                { label: "Wins / Losses", value: `${row.wins}/${row.losses}` },
              ],
            })}
          />
        ))}
      </svg>
      <ChartTooltipCard tooltip={tooltip} />
    </div>
  );
}

function PeriodBars({ periods }: { periods: PeriodRow[] }) {
  const [tooltip, setTooltip] = useState<ChartTooltip | null>(null);
  if (!periods.length) {
    return <EmptyChart label="No period P&L for the current filter." />;
  }
  const width = 640;
  const height = 220;
  const paddingLeft = 75;
  const paddingRight = 20;
  const paddingTop = 20;
  const paddingBottom = 26;
  const maxAbs = Math.max(1, ...periods.map((row) => Math.abs(row.netPnl)));
  const zeroY = paddingTop + (height - paddingTop - paddingBottom) / 2;
  const maxBarHeight = (height - paddingTop - paddingBottom) / 2;
  const barWidth = Math.max(4, (width - paddingLeft - paddingRight) / periods.length - 4);

  const ticks = useMemo(() => {
    return [maxAbs, maxAbs / 2, 0, -maxAbs / 2, -maxAbs];
  }, [maxAbs]);

  return (
    <div className="dhan-chart-shell" onMouseLeave={() => setTooltip(null)}>
      <svg className="dhan-chart" viewBox={`0 0 ${width} ${height}`} role="img" aria-label="Period P&L">
        {ticks.map((tick, index) => {
          const y = zeroY - (tick * maxBarHeight) / maxAbs;
          return (
            <g key={`grid-${index}`}>
              <line
                x1={paddingLeft}
                x2={width - paddingRight}
                y1={y}
                y2={y}
                className="dhan-chart-axis subtle"
                style={{ stroke: "rgba(255, 255, 255, 0.06)", strokeDasharray: "3 3" }}
              />
              <text
                x={paddingLeft - 8}
                y={y + 4}
                textAnchor="end"
                style={{ fill: "var(--text-subtle)", fontSize: "9px", fontFamily: "monospace" }}
              >
                {money(tick)}
              </text>
            </g>
          );
        })}
        <line x1={paddingLeft} x2={width - paddingRight} y1={zeroY} y2={zeroY} className="dhan-chart-axis" style={{ stroke: "rgba(255, 255, 255, 0.25)" }} />
        {periods.map((row, index) => {
          const x = paddingLeft + index * ((width - paddingLeft - paddingRight) / periods.length) + 2;
          const barHeight = Math.max(2, (Math.abs(row.netPnl) / maxAbs) * maxBarHeight);
          const y = row.netPnl >= 0 ? zeroY - barHeight : zeroY;
          const tooltipPayload = {
            x: ((x + barWidth / 2) / width) * 100,
            y: ((row.netPnl >= 0 ? y : y + barHeight) / height) * 100,
            title: row.key,
            rows: [
              { label: "Net P&L", value: money(row.netPnl), tone: row.netPnl >= 0 ? "profit" as const : "loss" as const },
              { label: "Gross P&L", value: money(row.grossPnl), tone: row.grossPnl >= 0 ? "profit" as const : "loss" as const },
              { label: "Charges", value: money(row.charges) },
              { label: "Trades", value: numberFormatter.format(row.trades) },
              { label: "Wins / Losses", value: `${row.wins}/${row.losses}` },
            ],
          };
          return (
            <rect
              key={row.key}
              x={x}
              y={y}
              width={barWidth}
              height={barHeight}
              tabIndex={0}
              className={row.netPnl >= 0 ? "dhan-bar profit" : "dhan-bar loss"}
              aria-label={`${row.key}: net P&L ${money(row.netPnl)}, ${row.trades} trades`}
              onFocus={() => setTooltip(tooltipPayload)}
              onBlur={() => setTooltip(null)}
              onMouseEnter={() => setTooltip(tooltipPayload)}
            />
          );
        })}
      </svg>
      <ChartTooltipCard tooltip={tooltip} />
    </div>
  );
}

function DhanRatioCard({ label, value, detail, tone }: { label: string; value: string; detail?: string; tone?: "profit" | "loss" }) {
  return (
    <div className="dhan-ratio-card">
      <span>{label}</span>
      <strong className={tone}>{value}</strong>
      {detail ? <em>{detail}</em> : null}
    </div>
  );
}

function LatestDayScorecard({ day }: { day: PeriodRow | null }) {
  if (!day) {
    return <div className="dhan-empty compact">Fetch trades to see latest-day quality ratios.</div>;
  }
  return (
    <div className="dhan-ratio-grid">
      <DhanRatioCard label="Latest Day" value={day.key} detail={`${numberFormatter.format(day.trades)} trades`} />
      <DhanRatioCard label="Net P&L" value={money(day.netPnl)} tone={day.netPnl >= 0 ? "profit" : "loss"} detail={`${money(day.grossPnl)} gross`} />
      <DhanRatioCard label="Win Rate" value={pct(day.winRate)} detail={`${day.wins}/${day.trades} winners`} />
      <DhanRatioCard label="Profit Factor" value={finiteMetric(day.profitFactor)} detail="Gross profit / gross loss" />
      <DhanRatioCard label="R:R" value={finiteMetric(day.rewardRisk)} detail="Avg win / avg loss" />
      <DhanRatioCard label="Avg Win" value={money(day.averageWin)} tone="profit" />
      <DhanRatioCard label="Avg Loss" value={money(day.averageLoss)} tone="loss" />
      <DhanRatioCard label="Charges" value={money(day.charges)} detail="Matched trades" />
    </div>
  );
}

function SymbolContributionChart({ rows, emptyLabel, limit = 10 }: { rows: GroupRow[]; emptyLabel: string; limit?: number }) {
  const winners = rows.filter((row) => row.netPnl > 0).sort((left, right) => right.netPnl - left.netPnl).slice(0, Math.ceil(limit / 2));
  const losers = rows.filter((row) => row.netPnl < 0).sort((left, right) => left.netPnl - right.netPnl).slice(0, Math.floor(limit / 2));
  const chartRows = [...winners, ...losers].sort((left, right) => right.netPnl - left.netPnl);
  const maxAbs = Math.max(1, ...chartRows.map((row) => Math.abs(row.netPnl)));
  if (!chartRows.length) {
    return <EmptyChart label={emptyLabel} />;
  }
  return (
    <div className="dhan-diverging-bars" role="img" aria-label="Symbol profit and loss contribution">
      {chartRows.map((row) => {
        const width = `${Math.max(4, (Math.abs(row.netPnl) / maxAbs) * 100)}%`;
        return (
          <div className="dhan-diverging-row" key={row.key} title={`${labelize(row.key)} · ${money(row.netPnl)} · PF ${finiteMetric(row.profitFactor)} · R:R ${finiteMetric(row.rewardRisk)}`}>
            <span>{labelize(row.key)}</span>
            <div className="dhan-diverging-track">
              <div className="dhan-diverging-half left">
                {row.netPnl < 0 ? <i className="loss" style={{ width }} /> : null}
              </div>
              <div className="dhan-diverging-half right">
                {row.netPnl >= 0 ? <i className="profit" style={{ width }} /> : null}
              </div>
            </div>
            <strong className={row.netPnl >= 0 ? "profit" : "loss"}>{money(row.netPnl)}</strong>
            <em>{pct(row.winRate)} · PF {finiteMetric(row.profitFactor)}</em>
          </div>
        );
      })}
    </div>
  );
}

function LossConcentrationChart({ rows }: { rows: GroupRow[] }) {
  const chartRows = rows.filter((row) => row.grossLoss > 0).sort((left, right) => right.grossLoss - left.grossLoss).slice(0, 8);
  const maxLoss = Math.max(1, ...chartRows.map((row) => row.grossLoss));
  if (!chartRows.length) {
    return <EmptyChart label="No losing symbols in the current filter." />;
  }
  return (
    <div className="dhan-ranked-bars" role="img" aria-label="Loss concentration by symbol">
      {chartRows.map((row, index) => (
        <div className="dhan-ranked-row" key={row.key} title={`${labelize(row.key)} · losses ${money(row.grossLoss)} · ${numberFormatter.format(row.matchedTrades)} trades`}>
          <span>{index + 1}</span>
          <strong>{labelize(row.key)}</strong>
          <div className="dhan-ranked-track">
            <i style={{ width: `${Math.max(4, (row.grossLoss / maxLoss) * 100)}%` }} />
          </div>
          <em className="loss">{money(row.grossLoss)}</em>
        </div>
      ))}
    </div>
  );
}

function CategoryDayHeatmap({ trades }: { trades: DhanRealizedTradeRecord[] }) {
  const days = Array.from(new Set(trades.map((trade) => dateKey(trade.exit_time)))).sort().slice(-12);
  const categories = CATEGORY_OPTIONS.map((option) => option.key);
  const cells = new Map<string, { netPnl: number; trades: number; wins: number; losses: number; symbols: Set<string> }>();
  for (const trade of trades) {
    const day = dateKey(trade.exit_time);
    if (!days.includes(day)) {
      continue;
    }
    const category = categoryForTrade(trade);
    const key = `${day}::${category}`;
    const current = cells.get(key) ?? { netPnl: 0, trades: 0, wins: 0, losses: 0, symbols: new Set<string>() };
    current.netPnl += trade.net_pnl;
    current.trades += 1;
    current.wins += trade.net_pnl > 0 ? 1 : 0;
    current.losses += trade.net_pnl < 0 ? 1 : 0;
    current.symbols.add(trade.symbol);
    cells.set(key, current);
  }
  const maxAbs = Math.max(1, ...Array.from(cells.values()).map((cell) => Math.abs(cell.netPnl)));
  if (days.length < 2) {
    return <EmptyChart label="Need at least two trading days for a category heatmap." />;
  }
  return (
    <div className="dhan-heatmap-wrap">
      <div className="dhan-heatmap category" style={{ gridTemplateColumns: `92px repeat(${categories.length}, minmax(92px, 1fr))` }} role="img" aria-label="Daily trade category net P&L heatmap">
        <div className="dhan-heatmap-corner">Day</div>
        {categories.map((category) => (
          <div key={category} className="dhan-heatmap-label symbol" title={CATEGORY_OPTIONS.find((option) => option.key === category)?.label}>{CATEGORY_OPTIONS.find((option) => option.key === category)?.label}</div>
        ))}
        {days.map((day) => (
          <Fragment key={day}>
            <div className="dhan-heatmap-label day">{day.slice(5)}</div>
            {categories.map((category) => {
              const label = CATEGORY_OPTIONS.find((option) => option.key === category)?.label ?? labelize(category);
              const cell = cells.get(`${day}::${category}`) ?? { netPnl: 0, trades: 0, wins: 0, losses: 0, symbols: new Set<string>() };
              const strength = Math.min(0.86, 0.12 + (Math.abs(cell.netPnl) / maxAbs) * 0.74);
              const background = cell.netPnl > 0
                ? `rgba(103, 208, 142, ${strength})`
                : cell.netPnl < 0
                  ? `rgba(240, 107, 102, ${strength})`
                  : "rgba(255, 255, 255, 0.035)";
              return (
                <div
                  key={`${day}-${category}`}
                  className={`dhan-heatmap-cell ${cell.netPnl > 0 ? "profit" : cell.netPnl < 0 ? "loss" : "flat"}`}
                  style={{ background }}
                  title={`${day} · ${label} · Net ${money(cell.netPnl)} · Trades ${cell.trades} · W/L ${cell.wins}/${cell.losses} · Symbols ${cell.symbols.size}`}
                >
                  {cell.trades ? money(cell.netPnl) : ""}
                </div>
              );
            })}
          </Fragment>
        ))}
      </div>
      <div className="dhan-heatmap-legend">
        <span className="loss">Loss intensity</span>
        <i />
        <span className="profit">Profit intensity</span>
      </div>
    </div>
  );
}

function DailyQualityChart({ periods }: { periods: PeriodRow[] }) {
  const [tooltip, setTooltip] = useState<ChartTooltip | null>(null);
  const rows = periods.slice(-18);
  if (rows.length < 2) {
    return <EmptyChart label="Need at least two trading days for daily quality trend." />;
  }
  const width = 640;
  const height = 220;
  const paddingLeft = 75;
  const paddingRight = 20;
  const paddingTop = 20;
  const paddingBottom = 26;

  const metrics = [
    { key: "Win %", className: "win", value: (row: PeriodRow) => row.winRate, label: (row: PeriodRow) => pct(row.winRate) },
    { key: "PF", className: "pf", value: (row: PeriodRow) => Math.min(400, (row.profitFactor === Infinity ? 4 : row.profitFactor) * 100), label: (row: PeriodRow) => finiteMetric(row.profitFactor) },
    { key: "R:R", className: "rr", value: (row: PeriodRow) => Math.min(400, (row.rewardRisk === Infinity ? 4 : row.rewardRisk) * 100), label: (row: PeriodRow) => finiteMetric(row.rewardRisk) },
  ];
  const toX = (index: number) => paddingLeft + (index / Math.max(rows.length - 1, 1)) * (width - paddingLeft - paddingRight);
  const toY = (value: number) => height - paddingBottom - (Math.min(400, Math.max(0, value)) / 400) * (height - paddingTop - paddingBottom);
  const tooltipForRow = (row: PeriodRow, index: number): ChartTooltip => ({
    x: (toX(index) / width) * 100,
    y: 18,
    title: row.key,
    rows: [
      { label: "Net P&L", value: money(row.netPnl), tone: row.netPnl >= 0 ? "profit" : "loss" },
      { label: "Win Rate", value: `${pct(row.winRate)} (${row.wins}/${row.trades})` },
      { label: "Profit Factor", value: finiteMetric(row.profitFactor) },
      { label: "R:R", value: finiteMetric(row.rewardRisk) },
      { label: "Avg Win", value: money(row.averageWin), tone: "profit" },
      { label: "Avg Loss", value: money(row.averageLoss), tone: "loss" },
      { label: "Gross Profit", value: money(row.grossProfit), tone: "profit" },
      { label: "Gross Loss", value: money(row.grossLoss), tone: "loss" },
      { label: "Charges", value: money(row.charges) },
      { label: "Equity", value: money(row.equity), tone: row.equity >= 0 ? "profit" : "loss" },
    ],
  });

  const getTickLabel = (tick: number): string => {
    if (tick === 400) return "4.0";
    if (tick === 300) return "3.0";
    if (tick === 200) return "2.0";
    if (tick === 100) return "100% / 1.0";
    if (tick === 50) return "50% / 0.5";
    if (tick === 0) return "0% / 0.0";
    return String(tick);
  };

  return (
    <div className="dhan-quality-chart dhan-chart-shell" onMouseLeave={() => setTooltip(null)}>
      <div className="dhan-quality-legend">
        {metrics.map((metric) => <span key={metric.key} className={metric.className}>{metric.key}</span>)}
      </div>
      <svg className="dhan-chart" viewBox={`0 0 ${width} ${height}`} role="img" aria-label="Daily win rate, profit factor, and reward risk trend">
        {[0, 50, 100, 200, 300, 400].map((tick) => (
          <g key={tick}>
            <line
              x1={paddingLeft}
              x2={width - paddingRight}
              y1={toY(tick)}
              y2={toY(tick)}
              className="dhan-chart-axis subtle"
              style={{ stroke: "rgba(255, 255, 255, 0.06)", strokeDasharray: "3 3" }}
            />
            <text
              x={paddingLeft - 8}
              y={toY(tick) + 4}
              textAnchor="end"
              style={{ fill: "var(--text-subtle)", fontSize: "9px", fontFamily: "monospace" }}
            >
              {getTickLabel(tick)}
            </text>
          </g>
        ))}
        {metrics.map((metric) => (
          <g key={metric.key} className={`dhan-quality-series ${metric.className}`}>
            <polyline points={rows.map((row, index) => `${toX(index)},${toY(metric.value(row))}`).join(" ")} />
            {rows.map((row, index) => (
              <circle
                key={`${metric.key}-${row.key}`}
                cx={toX(index)}
                cy={toY(metric.value(row))}
                r="3"
                onMouseEnter={() => setTooltip(tooltipForRow(row, index))}
              >
                <title>{`${row.key} · ${metric.key}: ${metric.label(row)} · Net ${money(row.netPnl)}`}</title>
              </circle>
            ))}
          </g>
        ))}
        {rows.map((row, index) => {
          const bandWidth = (width - paddingLeft - paddingRight) / Math.max(rows.length - 1, 1);
          const x = clamp(toX(index) - bandWidth / 2, paddingLeft, width - paddingRight - bandWidth / 2);
          return (
            <rect
              key={`quality-hit-${row.key}`}
              className="dhan-quality-hit"
              x={x}
              y={paddingTop}
              width={Math.max(18, bandWidth)}
              height={height - paddingTop - paddingBottom}
              tabIndex={0}
              aria-label={`${row.key}: net P&L ${money(row.netPnl)}, win rate ${pct(row.winRate)}, profit factor ${finiteMetric(row.profitFactor)}, reward risk ${finiteMetric(row.rewardRisk)}`}
              onFocus={() => setTooltip(tooltipForRow(row, index))}
              onBlur={() => setTooltip(null)}
              onMouseEnter={() => setTooltip(tooltipForRow(row, index))}
            />
          );
        })}
      </svg>
      <ChartTooltipCard tooltip={tooltip} />
    </div>
  );
}

export function DhanTradesDashboard() {
  const [broker, setBroker] = useState<"dhan" | "kotak">("dhan");
  const [accounts, setAccounts] = useState<DhanAccountInput[]>([blankAccount()]);
  const [kotakAccounts, setKotakAccounts] = useState<KotakAccountInput[]>([blankKotakAccount()]);
  const [fromDate, setFromDate] = useState(isoDate(-30));
  const [toDate, setToDate] = useState(isoDate(0));
  const [maxPages, setMaxPages] = useState(25);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<DhanTradePerformanceResponse | null>(null);
  const [enabledCategories, setEnabledCategories] = useState<Record<TradeCategory, boolean>>({
    intraday: true,
    equity: true,
    fno: true,
    other: true,
  });
  const [accountFilter, setAccountFilter] = useState("all");
  const [outcomeFilter, setOutcomeFilter] = useState<OutcomeFilter>("all");
  const [sideFilter, setSideFilter] = useState<SideFilter>("all");
  const [strategyFilter, setStrategyFilter] = useState<StrategyFilter>("all");
  const [customMinCapital, setCustomMinCapital] = useState("");
  const [customMaxCapital, setCustomMaxCapital] = useState("");
  const [customMultiplier, setCustomMultiplier] = useState("5");
  const [symbolQuery, setSymbolQuery] = useState("");
  const [minPnl, setMinPnl] = useState("");
  const [maxPnl, setMaxPnl] = useState("");
  const [periodMode, setPeriodMode] = useState<PeriodMode>("day");
  const [ledgerMode, setLedgerMode] = useState<LedgerMode>("realized");
  const [tvCompareFiles, setTvCompareFiles] = useState<File[]>([]);
  const [compareResult, setCompareResult] = useState<any>(null);
  const [isComparing, setIsComparing] = useState(false);
  const [comparisonSubTab, setComparisonSubTab] = useState<"matched" | "tv_only" | "dhan_only">("matched");
  const [compareDateTolerance, setCompareDateTolerance] = useState(0);
  const [compareCapitalLimit, setCompareCapitalLimit] = useState(25000);
  const [compareStartDate, setCompareStartDate] = useState("2026-06-18");
  const [compareEndDate, setCompareEndDate] = useState(() => {
    const today = new Date();
    return today.toISOString().split("T")[0];
  });
  const [savedAccountMessage, setSavedAccountMessage] = useState("");
  const [fetchOpen, setFetchOpen] = useState(true);
  const [accountsOpen, setAccountsOpen] = useState(true);
  const [controlsOpen, setControlsOpen] = useState(false);
  const [railWidth, setRailWidth] = useState(340);
  const [realizedSort, setRealizedSort] = useState<SortState>({ key: "exit_time", direction: "desc" });
  const [fillsSort, setFillsSort] = useState<SortState>({ key: "time", direction: "desc" });
  const [periodSort, setPeriodSort] = useState<SortState>({ key: "key", direction: "desc" });

  useEffect(() => {
    try {
      let dhanLoaded = false;
      let kotakLoaded = false;
      let dhanProfilesCount = 0;
      let kotakProfilesCount = 0;

      const rawDhan = window.localStorage.getItem(SAVED_ACCOUNTS_KEY);
      if (rawDhan) {
        const saved = JSON.parse(rawDhan) as SavedDhanAccount[];
        if (Array.isArray(saved) && saved.length) {
          setAccounts(saved.map(savedToAccount));
          dhanLoaded = hasUsableSavedAccount(saved);
          dhanProfilesCount = saved.length;
        }
      }

      const rawKotak = window.localStorage.getItem(SAVED_KOTAK_ACCOUNTS_KEY);
      if (rawKotak) {
        const saved = JSON.parse(rawKotak) as SavedKotakAccount[];
        if (Array.isArray(saved) && saved.length) {
          setKotakAccounts(saved.map(savedToKotakAccount));
          kotakLoaded = hasUsableSavedKotakAccount(saved);
          kotakProfilesCount = saved.length;
        }
      }

      if (dhanProfilesCount > 0 || kotakProfilesCount > 0) {
        const parts: string[] = [];
        if (dhanProfilesCount > 0) parts.push(`${dhanProfilesCount} Dhan profile${dhanProfilesCount === 1 ? "" : "s"}`);
        if (kotakProfilesCount > 0) parts.push(`${kotakProfilesCount} Kotak profile${kotakProfilesCount === 1 ? "" : "s"}`);
        setSavedAccountMessage(`${parts.join(" and ")} loaded`);
        setAccountsOpen(!(dhanLoaded || kotakLoaded));
      }
    } catch {
      setSavedAccountMessage("Saved account profiles could not be loaded");
    }
  }, []);

  useEffect(() => {
    const rawWidth = window.localStorage.getItem(DHAN_RAIL_WIDTH_KEY);
    if (!rawWidth) {
      return;
    }
    const savedWidth = Number(rawWidth);
    if (Number.isFinite(savedWidth)) {
      setRailWidth(clamp(savedWidth, 300, 520));
    }
  }, []);

  const categoryEnabled = (trade: Pick<DhanTradeRecord | DhanRealizedTradeRecord, "trade_type" | "product_type" | "exchange_segment">) =>
    enabledCategories[categoryForTrade(trade)];

  const accountOptions = useMemo(() => {
    const labels = new Set<string>();
    for (const trade of result?.trades ?? []) {
      labels.add(trade.account_label);
    }
    return Array.from(labels).sort();
  }, [result]);

  const orderValues = useMemo(() => {
    const map = new Map<string, number>();
    if (!result?.trades) {
      return map;
    }
    for (const trade of result.trades) {
      if (trade.order_id) {
        map.set(trade.order_id, (map.get(trade.order_id) ?? 0) + (trade.turnover || 0));
      }
    }
    return map;
  }, [result]);

  const filteredRealized = useMemo(() => {
    const query = symbolQuery.trim().toLowerCase();
    const floor = minPnl.trim() ? Number(minPnl) : null;
    const ceiling = maxPnl.trim() ? Number(maxPnl) : null;
    return (result?.realized_trades ?? []).filter((trade) => {
      if (!categoryEnabled(trade)) {
        return false;
      }
      if (accountFilter !== "all" && trade.account_label !== accountFilter) {
        return false;
      }
      if (query && !trade.symbol.toLowerCase().includes(query)) {
        return false;
      }
      
      // Strategy filtering based on capital deployed or Nifty rules
      if (strategyFilter !== "all") {
        if (strategyFilter === "nifty_liq" || strategyFilter === "nifty_fibb") {
          const symbol = trade.symbol.toLowerCase();
          if (!symbol.includes("nifty")) {
            return false;
          }
          const exitDateStr = trade.exit_time ? trade.exit_time.slice(0, 10) : "";
          const isAfterDeployment = exitDateStr >= "2026-06-11";
          
          let resolvedStrategy: "nifty_liq" | "nifty_fibb" = "nifty_liq";
          if (isAfterDeployment) {
            if (trade.net_pnl < 0) {
              if (trade.net_pnl < -1300) {
                resolvedStrategy = "nifty_fibb";
              } else {
                resolvedStrategy = "nifty_liq";
              }
            } else {
              if (exitDateStr === "2026-06-11" && trade.net_pnl >= 6000) {
                resolvedStrategy = "nifty_fibb";
              } else if (trade.quantity > 25) {
                resolvedStrategy = "nifty_fibb";
              } else if (trade.net_pnl > 3000) {
                resolvedStrategy = "nifty_fibb";
              } else {
                resolvedStrategy = "nifty_liq";
              }
            }
          }
          if (resolvedStrategy !== strategyFilter) {
            return false;
          }
        } else {
          const tradeValue = trade.quantity * trade.entry_price;
          if (strategyFilter === "bb_adx") {
            const capital = tradeValue / 5;
            if (capital >= 25000) {
              return false;
            }
          } else if (strategyFilter === "bb_adx_legacy") {
            const capital = tradeValue / 5;
            const exitDateStr = trade.exit_time ? trade.exit_time.slice(0, 10) : "";
            if (capital >= 25000 || exitDateStr >= "2026-06-18") {
              return false;
            }
          } else if (strategyFilter === "bb_adx_current") {
            const capital = tradeValue / 5;
            const exitDateStr = trade.exit_time ? trade.exit_time.slice(0, 10) : "";
            if (capital >= 25000 || exitDateStr < "2026-06-18") {
              return false;
            }
          } else if (strategyFilter === "scalping") {
            const capital = tradeValue / 5;
            if (capital < 25000) {
              return false;
            }
          } else if (strategyFilter === "custom") {
            const minCap = customMinCapital ? Number(customMinCapital) : 0;
            const maxCap = customMaxCapital ? Number(customMaxCapital) : Infinity;
            const mult = customMultiplier ? Number(customMultiplier) : 5;
            const capital = tradeValue / mult;
            if (capital < minCap || capital > maxCap) {
              return false;
            }
          }
        }
      }
      
      if (outcomeFilter !== "all") {
        if (outcomeFilter === "winners" && trade.net_pnl <= 0) {
          return false;
        }
        if (outcomeFilter === "losers" && trade.net_pnl >= 0) {
          return false;
        }
        if (outcomeFilter === "flat" && trade.net_pnl !== 0) {
          return false;
        }
      }
      
      if (sideFilter !== "all" && String(trade.side || "").toUpperCase() !== sideFilter.toUpperCase()) {
        return false;
      }
      
      const pnlVal = trade.net_pnl;
      if (floor !== null && pnlVal < floor) {
        return false;
      }
      if (ceiling !== null && pnlVal > ceiling) {
        return false;
      }
      
      return true;
    }).sort((left, right) => parseTime(left.exit_time) - parseTime(right.exit_time));
  }, [accountFilter, enabledCategories, maxPnl, minPnl, outcomeFilter, result, sideFilter, symbolQuery, strategyFilter, customMinCapital, customMaxCapital, customMultiplier]);

  const filteredFills = useMemo(() => {
    const query = symbolQuery.trim().toLowerCase();
    return (result?.trades ?? []).filter((trade) => {
      if (!categoryEnabled(trade)) {
        return false;
      }
      if (accountFilter !== "all" && trade.account_label !== accountFilter) {
        return false;
      }
      if (query && !`${trade.symbol} ${trade.custom_symbol} ${trade.security_id}`.toLowerCase().includes(query)) {
        return false;
      }
      
      // Filter fills to only include those belonging to matched realized trades when a strategy is active
      if (strategyFilter !== "all") {
        return filteredRealized.some(rt => 
          rt.symbol === trade.symbol && 
          rt.account_label === trade.account_label &&
          trade.exchange_time >= rt.entry_time && 
          trade.exchange_time <= rt.exit_time
        );
      }
      
      return true;
    });
  }, [accountFilter, enabledCategories, result, symbolQuery, strategyFilter, filteredRealized]);

  const summary = useMemo(() => summarize(filteredRealized, filteredFills), [filteredFills, filteredRealized]);
  const periods = useMemo(() => buildPeriods(filteredRealized, periodMode), [filteredRealized, periodMode]);
  const dailyPeriods = useMemo(() => buildPeriods(filteredRealized, "day"), [filteredRealized]);
  const latestDay = dailyPeriods.length ? dailyPeriods[dailyPeriods.length - 1] : null;
  const latestDayRealized = useMemo(
    () => latestDay ? filteredRealized.filter((trade) => dateKey(trade.exit_time) === latestDay.key) : [],
    [filteredRealized, latestDay],
  );
  const latestDayFills = useMemo(
    () => latestDay ? filteredFills.filter((trade) => dateKey(trade.exchange_time || trade.update_time || trade.create_time) === latestDay.key) : [],
    [filteredFills, latestDay],
  );
  const symbolRows = useMemo(() => groupRows(filteredRealized, filteredFills, "symbol"), [filteredFills, filteredRealized]);
  const latestDaySymbolRows = useMemo(() => groupRows(latestDayRealized, latestDayFills, "symbol"), [latestDayFills, latestDayRealized]);
  const streaks = useMemo(() => buildStreaks(filteredRealized), [filteredRealized]);
  const latestFills = useMemo(
    () => sortRows(filteredFills, fillsSort, {
      account_label: (trade) => trade.account_label,
      charges: (trade) => trade.charges,
      price: (trade) => trade.price,
      quantity: (trade) => trade.quantity,
      side: (trade) => trade.transaction_type,
      symbol: (trade) => trade.symbol,
      time: (trade) => parseTime(trade.exchange_time || trade.update_time || trade.create_time),
      trade_type: (trade) => trade.trade_type,
      turnover: (trade) => trade.turnover,
    }).slice(0, 250),
    [fillsSort, filteredFills],
  );
  const latestRealized = useMemo(
    () => sortRows(filteredRealized, realizedSort, {
      account_label: (trade) => trade.account_label,
      entry_price: (trade) => trade.entry_price,
      exit_price: (trade) => trade.exit_price,
      exit_time: (trade) => parseTime(trade.exit_time),
      net_pnl: (trade) => trade.net_pnl,
      quantity: (trade) => trade.quantity,
      side: (trade) => trade.side,
      symbol: (trade) => trade.symbol,
      trade_type: (trade) => trade.trade_type,
    }).slice(0, 250),
    [filteredRealized, realizedSort],
  );
  const ledgerPeriods = useMemo(
    () => sortRows(periods, periodSort, {
      charges: (row) => row.charges,
      equity: (row) => row.equity,
      grossPnl: (row) => row.grossPnl,
      key: (row) => parseTime(row.key),
      losses: (row) => row.losses,
      netPnl: (row) => row.netPnl,
      trades: (row) => row.trades,
      winRate: (row) => row.winRate,
      wins: (row) => row.wins,
    }),
    [periodSort, periods],
  );

  const updateAccount = (index: number, patch: Partial<DhanAccountInput>) => {
    setAccounts((current) => current.map((account, accountIndex) => accountIndex === index ? { ...account, ...patch } : account));
  };

  const updateKotakAccount = (index: number, patch: Partial<KotakAccountInput>) => {
    setKotakAccounts((current) => current.map((account, accountIndex) => accountIndex === index ? { ...account, ...patch } : account));
  };

  const addAccount = () => {
    if (broker === "dhan") {
      setAccounts((current) => [...current, blankAccount()]);
    } else {
      setKotakAccounts((current) => [...current, blankKotakAccount()]);
    }
    setAccountsOpen(true);
  };

  const removeAccount = (index: number) => {
    if (broker === "dhan") {
      setAccounts((current) => current.filter((_, accountIndex) => accountIndex !== index));
    } else {
      setKotakAccounts((current) => current.filter((_, accountIndex) => accountIndex !== index));
    }
  };

  const saveAccountProfiles = () => {
    if (broker === "dhan") {
      const profiles = accounts
        .map(accountToSaved)
        .filter((account) => account.use_local_token || account.label.trim() || account.client_id.trim() || account.access_token.trim());
      window.localStorage.setItem(SAVED_ACCOUNTS_KEY, JSON.stringify(profiles));
      if (hasUsableSavedAccount(profiles)) {
        setAccountsOpen(false);
      }
      setSavedAccountMessage(`${profiles.length} Dhan profile${profiles.length === 1 ? "" : "s"} saved with token for this browser.`);
    } else {
      const profiles = kotakAccounts
        .map(kotakAccountToSaved)
        .filter((account) => account.use_local_token || account.label.trim() || account.client_id.trim() || account.access_token.trim());
      window.localStorage.setItem(SAVED_KOTAK_ACCOUNTS_KEY, JSON.stringify(profiles));
      if (hasUsableSavedKotakAccount(profiles)) {
        setAccountsOpen(false);
      }
      setSavedAccountMessage(`${profiles.length} Kotak profile${profiles.length === 1 ? "" : "s"} saved with token for this browser.`);
    }
  };

  const clearSavedProfiles = () => {
    if (broker === "dhan") {
      window.localStorage.removeItem(SAVED_ACCOUNTS_KEY);
      setAccounts([blankAccount()]);
      setAccountsOpen(true);
      setSavedAccountMessage("Dhan profiles cleared from this browser");
    } else {
      window.localStorage.removeItem(SAVED_KOTAK_ACCOUNTS_KEY);
      setKotakAccounts([blankKotakAccount()]);
      setAccountsOpen(true);
      setSavedAccountMessage("Kotak Neo profiles cleared from this browser");
    }
  };

  const fetchTrades = async (customFromDate?: string, customToDate?: string) => {
    setLoading(true);
    setError("");
    try {
      let response;
      const fDate = customFromDate || fromDate;
      const tDate = customToDate || toDate;
      if (broker === "dhan") {
        response = await api.fetchDhanTradePerformance({
          accounts,
          from_date: fDate,
          to_date: tDate,
          max_pages: maxPages,
        });
      } else {
        response = await api.fetchKotakTradePerformance({
          accounts: kotakAccounts,
          from_date: fDate,
          to_date: tDate,
          max_pages: maxPages,
        });
      }
      setResult(response);
      setAccountFilter("all");
      setFetchOpen(false);
      setAccountsOpen(false);
      setControlsOpen(true);
    } catch (fetchError) {
      setError((fetchError as Error).message);
      setFetchOpen(true);
    } finally {
      setLoading(false);
    }
  };

  const handleRunComparison = async () => {
    const dhanTrades = result?.realized_trades || [];
    if (dhanTrades.length === 0) {
      alert("No Dhan trades loaded. Please fetch your Dhan trades first.");
      return;
    }
    setIsComparing(true);
    setError("");
    try {
      const compareRes = await api.compareDhanTradesInternal(
        dhanTrades,
        compareStartDate,
        compareEndDate,
        compareDateTolerance,
        compareCapitalLimit
      );
      setCompareResult(compareRes);
    } catch (err) {
      setError("Comparison failed: " + (err as Error).message);
    } finally {
      setIsComparing(false);
    }
  };

  const toggleCategory = (category: TradeCategory) => {
    setEnabledCategories((current) => ({
      ...current,
      [category]: !current[category],
    }));
  };

  const handleRailResizeStart = (event: ReactPointerEvent<HTMLButtonElement>) => {
    event.preventDefault();
    const startX = event.clientX;
    const startWidth = railWidth;
    const onPointerMove = (moveEvent: globalThis.PointerEvent) => {
      const nextWidth = clamp(startWidth + moveEvent.clientX - startX, 300, 520);
      setRailWidth(nextWidth);
      window.localStorage.setItem(DHAN_RAIL_WIDTH_KEY, String(Math.round(nextWidth)));
    };
    const onPointerUp = () => {
      window.removeEventListener("pointermove", onPointerMove);
      window.removeEventListener("pointerup", onPointerUp);
    };
    window.addEventListener("pointermove", onPointerMove);
    window.addEventListener("pointerup", onPointerUp);
  };

  return (
    <section className="dhan-dashboard dhan-workspace" style={{ "--dhan-rail-width": `${railWidth}px` } as CSSProperties}>
      <aside className="dhan-control-panel">
        <button
          type="button"
          className="dhan-rail-resize-handle"
          aria-label="Resize Dhan settings panel"
          onPointerDown={handleRailResizeStart}
        />
        <DhanRailSection
          className="dhan-fetch-panel"
          eyebrow={broker === "dhan" ? "Dhan API" : "Kotak Neo API"}
          title="Executed Trades"
          meta={result ? "Fetched trade analytics" : "Saved profiles, token refresh, and fetch range"}
          stat={result ? `${numberFormatter.format(result.trades.length)} fills` : null}
          open={fetchOpen}
          onToggle={() => setFetchOpen((current) => !current)}
        >
          <div className="dhan-fetch-strip" style={{ marginBottom: "12px", borderBottom: "1px solid var(--border)", paddingBottom: "12px" }}>
            <div className="dhan-fetch-strip-copy">
              <strong>Select Broker</strong>
              <span>Dhan or Kotak Neo</span>
            </div>
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "8px", marginTop: "8px" }}>
              <button
                type="button"
                className={`dhan-secondary-button ${broker === "dhan" ? "active" : ""}`}
                style={{
                  background: broker === "dhan" ? "rgba(255, 255, 255, 0.08)" : "transparent",
                  border: broker === "dhan" ? "1px solid var(--accent)" : "1px solid var(--border)",
                  color: broker === "dhan" ? "var(--accent)" : "var(--text-subtle)",
                  fontSize: "var(--font-xs)",
                  padding: "6px"
                }}
                onClick={() => setBroker("dhan")}
              >
                Dhan
              </button>
              <button
                type="button"
                className={`dhan-secondary-button ${broker === "kotak" ? "active" : ""}`}
                style={{
                  background: broker === "kotak" ? "rgba(255, 255, 255, 0.08)" : "transparent",
                  border: broker === "kotak" ? "1px solid var(--accent)" : "1px solid var(--border)",
                  color: broker === "kotak" ? "var(--accent)" : "var(--text-subtle)",
                  fontSize: "var(--font-xs)",
                  padding: "6px"
                }}
                onClick={() => setBroker("kotak")}
              >
                Kotak Neo
              </button>
            </div>
          </div>
          <div className="dhan-fetch-strip">
            <div className="dhan-fetch-strip-copy">
              <strong>Fetch range</strong>
              <span>{broker === "dhan" ? "Dhan historical trade API" : "Kotak Neo trade book"}</span>
            </div>
            <div className="dhan-fetch-controls">
              <label>
                <span>From</span>
                <input type="date" value={fromDate} onChange={(event) => setFromDate(event.target.value)} />
              </label>
              <label>
                <span>To</span>
                <input type="date" value={toDate} onChange={(event) => setToDate(event.target.value)} />
              </label>
              <label>
                <span>Max pages</span>
                <input type="number" min={1} max={250} value={maxPages} onChange={(event) => setMaxPages(Number(event.target.value))} />
              </label>
            </div>
          </div>
          <div className="dhan-fetch-actions">
            <button type="button" className="dhan-primary-button" onClick={() => void fetchTrades()} disabled={loading}>
              {loading ? "Fetching..." : "Fetch trades"}
            </button>
            <span>
              {(broker === "dhan" ? accounts : kotakAccounts).length} account
              {(broker === "dhan" ? accounts : kotakAccounts).length === 1 ? "" : "s"} selected
            </span>
          </div>
        </DhanRailSection>

        <DhanRailSection
          className="dhan-accounts-panel"
          title="Accounts"
          meta={`${broker === "dhan" ? accounts.length : kotakAccounts.length} profile${(broker === "dhan" ? accounts : kotakAccounts).length === 1 ? "" : "s"}`}
          open={accountsOpen}
          onToggle={() => setAccountsOpen((current) => !current)}
        >
          <div className="dhan-account-toolbar">
            <button type="button" className="dhan-secondary-button" onClick={saveAccountProfiles}>
              Save profiles
            </button>
            <button type="button" className="dhan-ghost-button" onClick={clearSavedProfiles}>
              Clear saved
            </button>
          </div>
          <div className="dhan-account-list">
            {broker === "dhan" ? (
              accounts.map((account, index) => (
                <div className="dhan-account-row" key={index}>
                  <div className="dhan-account-index">
                    <span>{String(index + 1).padStart(2, "0")}</span>
                  </div>
                  <label>
                    <span>Account label</span>
                    <input value={account.label} placeholder={`Account ${index + 1}`} onChange={(event) => updateAccount(index, { label: event.target.value })} />
                  </label>
                  <label>
                    <span>Client ID</span>
                    <input
                      value={account.client_id}
                      placeholder="Dhan client ID"
                      disabled={account.use_local_token}
                      onChange={(event) => updateAccount(index, { client_id: event.target.value })}
                    />
                  </label>
                  <label>
                    <span>Access token</span>
                    <input
                      type="password"
                      value={account.access_token}
                      placeholder="Daily Dhan token"
                      disabled={account.use_local_token}
                      onChange={(event) => updateAccount(index, { access_token: event.target.value })}
                    />
                  </label>
                  <label className="dhan-check-row">
                    <input
                      type="checkbox"
                      checked={Boolean(account.use_local_token)}
                      onChange={(event) => updateAccount(index, { use_local_token: event.target.checked })}
                    />
                    <span>Use saved local token</span>
                  </label>
                  <button type="button" className="dhan-secondary-button" onClick={() => removeAccount(index)} disabled={accounts.length === 1}>
                    Remove
                  </button>
                </div>
              ))
            ) : (
              kotakAccounts.map((account, index) => (
                <div className="dhan-account-row kotak-row" key={index}>
                  <div className="dhan-account-index">
                    <span>{String(index + 1).padStart(2, "0")}</span>
                  </div>
                  <label>
                    <span>Account label</span>
                    <input value={account.label} placeholder={`Kotak Account ${index + 1}`} onChange={(event) => updateKotakAccount(index, { label: event.target.value })} />
                  </label>
                  <label>
                    <span>UCC (Client ID)</span>
                    <input
                      value={account.client_id}
                      placeholder="Kotak UCC"
                      disabled={account.use_local_token}
                      onChange={(event) => updateKotakAccount(index, { client_id: event.target.value })}
                    />
                  </label>
                  <label>
                    <span>Access Token (Auth)</span>
                    <input
                      type="password"
                      value={account.access_token}
                      placeholder="Trading token"
                      disabled={account.use_local_token}
                      onChange={(event) => updateKotakAccount(index, { access_token: event.target.value })}
                    />
                  </label>
                  <label>
                    <span>Session ID (Sid)</span>
                    <input
                      type="password"
                      value={account.session_id}
                      placeholder="Session ID (Sid)"
                      disabled={account.use_local_token}
                      onChange={(event) => updateKotakAccount(index, { session_id: event.target.value })}
                    />
                  </label>
                  <label>
                    <span>Consumer Key</span>
                    <input
                      type="password"
                      value={account.consumer_key}
                      placeholder="Consumer Key (Auth)"
                      disabled={account.use_local_token}
                      onChange={(event) => updateKotakAccount(index, { consumer_key: event.target.value })}
                    />
                  </label>
                  <label style={{ gridColumn: "span 2" }}>
                    <span>Base URL</span>
                    <input
                      value={account.api_base_url}
                      placeholder="https://napi.kotaksecurities.com/"
                      disabled={account.use_local_token}
                      onChange={(event) => updateKotakAccount(index, { api_base_url: event.target.value })}
                    />
                  </label>
                  <label>
                    <span>Server ID (sId)</span>
                    <input
                      value={account.server_id}
                      placeholder="1"
                      disabled={account.use_local_token}
                      onChange={(event) => updateKotakAccount(index, { server_id: event.target.value })}
                    />
                  </label>
                  <label className="dhan-check-row" style={{ gridColumn: "span 2" }}>
                    <input
                      type="checkbox"
                      checked={Boolean(account.use_local_token)}
                      onChange={(event) => updateKotakAccount(index, { use_local_token: event.target.checked })}
                    />
                    <span>Use saved local credentials</span>
                  </label>
                  {broker === "kotak" && (
                    <div style={{ gridColumn: "span 2", marginTop: "12px", padding: "12px", border: "1px dashed var(--border)", borderRadius: "6px", display: "flex", flexDirection: "column", gap: "8px", background: "rgba(255, 255, 255, 0.02)" }}>
                      <span style={{ fontSize: "12px", color: "var(--text-normal)", fontWeight: 500 }}>Import Historical CSVs (Financial Years)</span>
                      <input
                        type="file"
                        multiple
                        accept=".csv"
                        className="dhan-input"
                        style={{ fontSize: "12px", padding: "6px" }}
                        onChange={async (event) => {
                          const files = event.target.files;
                          if (!files || files.length === 0) return;
                          
                          const ucc = account.client_id.trim() || "Y2Q7P";
                          
                          try {
                            setSavedAccountMessage(`Importing ${files.length} file(s)...`);
                            const fileList = Array.from(files);
                            const res = await api.importKotakTrades(ucc, fileList);
                            setSavedAccountMessage(`Successfully imported ${res.added_trades} trades!`);
                            if (res.min_date && res.max_date) {
                              setFromDate(res.min_date);
                              setToDate(res.max_date);
                              fetchTrades(res.min_date, res.max_date);
                            } else {
                              fetchTrades();
                            }
                          } catch (e) {
                            setSavedAccountMessage(`Import failed: ${(e as Error).message}`);
                          }
                        }}
                      />
                      <span style={{ fontSize: "10px", color: "var(--text-subtle)", lineHeight: "1.4" }}>
                        Upload one or more Kotak Neo Trade Report CSV files. Overlapping/duplicate records are automatically deduplicated.
                      </span>
                    </div>
                  )}
                  <button type="button" className="dhan-secondary-button" onClick={() => removeAccount(index)} disabled={kotakAccounts.length === 1}>
                    Remove
                  </button>
                </div>
              ))
            )}
          </div>
          <div className="dhan-account-footer">
            <button type="button" className="dhan-secondary-button" onClick={addAccount}>
              Add account
            </button>
            <p className="muted-text">
              {broker === "dhan"
                ? "Saved profiles keep label, client ID, and access token in this browser only. Update the token here after Dhan refreshes it."
                : "Saved profiles keep credentials locally in this browser. Keep access token and session ID updated."}
              {savedAccountMessage ? <span className="dhan-save-message">{savedAccountMessage}</span> : null}
            </p>
          </div>
        </DhanRailSection>

      {result ? (
        <DhanRailSection
          className="dhan-filter-panel"
          title="Controls"
          meta={`${numberFormatter.format(filteredRealized.length)} matched trades`}
          open={controlsOpen}
          onToggle={() => setControlsOpen((current) => !current)}
        >
          <div className="dhan-control-grid">
            <div className="dhan-control-block">
              <span>Trade Types</span>
              <div className="metrics-scope-row">
                {CATEGORY_OPTIONS.map((option) => (
                  <TogglePill
                    key={option.key}
                    active={enabledCategories[option.key]}
                    label={option.label}
                    onClick={() => toggleCategory(option.key)}
                  />
                ))}
              </div>
            </div>
            <label>
              <span>Account</span>
              <select value={accountFilter} onChange={(event) => setAccountFilter(event.target.value)}>
                <option value="all">All accounts</option>
                {accountOptions.map((account) => <option key={account} value={account}>{account}</option>)}
              </select>
            </label>
            <label>
              <span>Outcome</span>
              <select value={outcomeFilter} onChange={(event) => setOutcomeFilter(event.target.value as OutcomeFilter)}>
                <option value="all">All outcomes</option>
                <option value="winners">Winning trades</option>
                <option value="losers">Losing trades</option>
                <option value="flat">Flat trades</option>
              </select>
            </label>
            <label>
              <span>Side</span>
              <select value={sideFilter} onChange={(event) => setSideFilter(event.target.value as SideFilter)}>
                <option value="all">Long and short</option>
                <option value="LONG">Long only</option>
                <option value="SHORT">Short only</option>
              </select>
            </label>
            <label>
              <span>Strategy (Capital)</span>
              <select value={strategyFilter} onChange={(event) => setStrategyFilter(event.target.value as StrategyFilter)}>
                <option value="all">All strategies</option>
                <option value="bb_adx">BB_ADX (All dates, Deployed &lt; 25K)</option>
                <option value="bb_adx_legacy">BB_ADX (Legacy Phase &lt; 18-Jun-2026)</option>
                <option value="bb_adx_current">BB_ADX (Current Concluded &ge; 18-Jun-2026)</option>
                <option value="scalping">Scalping (Capital &ge; 25K)</option>
                <option value="nifty_liq">Nifty Liquidity Sweep (SL ~600-1K)</option>
                <option value="nifty_fibb">Nifty Fibb VWAP (SL ~2K, from 11-Jun)</option>
                <option value="custom">Custom capital range</option>
              </select>
            </label>
            {(strategyFilter === "nifty_liq" || strategyFilter === "nifty_fibb") && (
              <div style={{ padding: "8px 10px", borderRadius: "8px", background: "rgba(255,255,255,0.03)", border: "1px solid var(--border)", fontSize: "var(--font-2xs)", color: "var(--text-subtle)", marginTop: "-4px" }}>
                <strong>Classification Rules:</strong>
                <ul style={{ margin: "4px 0 0 12px", padding: 0 }}>
                  <li>Deployed: 11-Jun-2026</li>
                  <li>Fibb VWAP: SL ≥ ₹1.3K or Qty &gt; 25</li>
                  <li>Liq Sweep: SL &lt; ₹1.3K or Qty ≤ 25</li>
                </ul>
              </div>
            )}
            {strategyFilter === "custom" && (
              <div className="dhan-custom-strategy-inputs" style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "8px", gridColumn: "1 / -1" }}>
                <label style={{ gridColumn: "1 / -1" }}>
                  <span>Multiplier (X)</span>
                  <input
                    type="number"
                    min={1}
                    value={customMultiplier}
                    onChange={(event) => setCustomMultiplier(event.target.value)}
                  />
                </label>
                <label>
                  <span>Min Capital (₹)</span>
                  <input
                    type="number"
                    value={customMinCapital}
                    placeholder="Min Capital"
                    onChange={(event) => setCustomMinCapital(event.target.value)}
                  />
                </label>
                <label>
                  <span>Max Capital (₹)</span>
                  <input
                    type="number"
                    value={customMaxCapital}
                    placeholder="Max Capital"
                    onChange={(event) => setCustomMaxCapital(event.target.value)}
                  />
                </label>
              </div>
            )}
            <label>
              <span>Symbol</span>
              <input value={symbolQuery} placeholder="Search symbol" onChange={(event) => setSymbolQuery(event.target.value)} />
            </label>
            <label>
              <span>Min P&L</span>
              <input value={minPnl} type="number" placeholder="No floor" onChange={(event) => setMinPnl(event.target.value)} />
            </label>
            <label>
              <span>Max P&L</span>
              <input value={maxPnl} type="number" placeholder="No cap" onChange={(event) => setMaxPnl(event.target.value)} />
            </label>
            <label>
              <span>P&L Period</span>
              <select value={periodMode} onChange={(event) => setPeriodMode(event.target.value as PeriodMode)}>
                <option value="day">Day wise</option>
                <option value="week">Week wise</option>
              </select>
            </label>
          </div>
        </DhanRailSection>
      ) : (
        <DhanRailSection
          className="dhan-filter-panel dhan-filter-placeholder"
          title="Controls"
          meta="Available after fetch"
          open={controlsOpen}
          onToggle={() => setControlsOpen((current) => !current)}
        >
          <p className="empty-copy">Fetch trades to unlock type, account, outcome, side, symbol, and P&L filters.</p>
        </DhanRailSection>
      )}
      </aside>

      <section className="dhan-results-panel">
      {error ? <div className="error-box">{error}</div> : null}

      {result ? (
        <>
          <section className="dhan-metric-grid expanded">
            <MetricCard label="Net P&L" value={money(summary.netPnl)} tone={summary.netPnl >= 0 ? "profit" : "loss"} detail={`${summary.matchedTrades} matched`} />
            <MetricCard label="Win Rate" value={pct(summary.winRate)} detail={`${summary.winningTrades}/${summary.matchedTrades} winners`} />
            <MetricCard label="Profit Factor" value={numberFormatter.format(summary.profitFactor)} detail={`Avg ${money(summary.averageNetPnl)}`} />
            <MetricCard label="Turnover" value={money(summary.turnover)} detail={`${summary.fills} fills`} />
            <MetricCard label="Charges" value={money(summary.charges)} detail="Matched fills" />
            <MetricCard label="Best Trade" value={money(summary.bestTrade)} tone="profit" />
            <MetricCard label="Worst Trade" value={money(summary.worstTrade)} tone="loss" />
            <MetricCard label="Gross P&L" value={money(summary.grossPnl)} tone={summary.grossPnl >= 0 ? "profit" : "loss"} />
          </section>

          <section className="dhan-panel">
            <div className="dhan-panel-head">
              <h3>Latest Trading Day</h3>
              <span>{latestDay ? "Profit factor, R:R, win rate, and cost drag" : "Fetch trades to populate"}</span>
            </div>
            <LatestDayScorecard day={latestDay} />
          </section>

          <PeriodInsightStrip periods={periods} mode={periodMode} />

          <div className="dhan-analytics-grid">
            <section className="dhan-panel">
              <div className="dhan-panel-head">
                <h3>Equity Curve</h3>
                <span>{periodMode === "day" ? "Daily" : "Weekly"} · hover points</span>
              </div>
              <EquityCurve periods={periods} strategyFilter={strategyFilter} />
            </section>
            <section className="dhan-panel">
              <div className="dhan-panel-head">
                <h3>{periodMode === "day" ? "Day Wise P&L" : "Week Wise P&L"}</h3>
                <span>{periods.length} periods · hover bars</span>
              </div>
              <PeriodBars periods={periods} />
            </section>
          </div>



          <div className="dhan-analytics-grid rich">
            <section className="dhan-panel">
              <div className="dhan-panel-head">
                <h3>Daily Quality</h3>
                <span>Win %, PF, and R:R · PF/R:R capped at 4x for scale</span>
              </div>
              <DailyQualityChart periods={dailyPeriods} />
            </section>
            <section className="dhan-panel">
              <div className="dhan-panel-head">
                <h3>{latestDay ? `${latestDay.key} Symbol Drivers` : "Latest Day Symbol Drivers"}</h3>
                <span>Which stocks worked and failed today</span>
              </div>
              <SymbolContributionChart rows={latestDaySymbolRows} emptyLabel="No symbol-level trades for the latest day." />
            </section>
            <section className="dhan-panel">
              <div className="dhan-panel-head">
                <h3>Symbol Contribution</h3>
                <span>Top winners and losers in current filter</span>
              </div>
              <SymbolContributionChart rows={symbolRows} emptyLabel="No symbol contribution in the current filter." />
            </section>
            <section className="dhan-panel">
              <div className="dhan-panel-head">
                <h3>Loss Concentration</h3>
                <span>Largest gross-loss symbols to investigate first</span>
              </div>
              <LossConcentrationChart rows={symbolRows} />
            </section>
            <section className="dhan-panel dhan-heatmap-panel">
              <div className="dhan-panel-head">
                <h3>Instrument Type x Day Heatmap</h3>
                <span>Signed net P&L intensity · F&O, Intraday, Equity, and Other by day</span>
              </div>
              <CategoryDayHeatmap trades={filteredRealized} />
            </section>
          </div>

          <section className="dhan-panel">
            <div className="dhan-panel-head">
              <h3>Streaks</h3>
            </div>
            <div className="dhan-streak-grid">
              {streaks.length ? streaks.map((row) => (
                <div key={row.type} className={`dhan-streak-card ${row.type === "Winning" ? "profit" : "loss"}`}>
                  <span>{row.type} Streak</span>
                  <strong>{numberFormatter.format(row.count)} trades</strong>
                  <em>{money(row.pnl)} · {dateKey(row.start)} to {dateKey(row.end)}</em>
                </div>
              )) : <div className="empty-copy">No win/loss streaks in the current filter.</div>}
            </div>
          </section>

          <div className="dhan-summary-grid">
            <SummaryTable title="By Trade Type" rows={groupRows(filteredRealized, filteredFills, "trade_type")} />
            <SummaryTable title="By Product" rows={groupRows(filteredRealized, filteredFills, "product_type")} />
            <SummaryTable title="By Segment" rows={groupRows(filteredRealized, filteredFills, "exchange_segment")} />
            <SummaryTable title="By Symbol" rows={groupRows(filteredRealized, filteredFills, "symbol")} />
          </div>

          <section className="dhan-panel">
            <div className="dhan-panel-head">
              <h3>Ledger</h3>
              <div className="metrics-scope-row">
                <TogglePill active={ledgerMode === "realized"} label="Realized" onClick={() => setLedgerMode("realized")} />
                <TogglePill active={ledgerMode === "fills"} label="Fills" onClick={() => setLedgerMode("fills")} />
                <TogglePill active={ledgerMode === "periods"} label="Periods" onClick={() => setLedgerMode("periods")} />
              </div>
            </div>
            {ledgerMode === "realized" ? (
              <div className="dhan-table-wrap">
                <table className="trade-table">
                  <thead>
                    <tr>
                      <th><SortableHeader field="exit_time" sort={realizedSort} onSort={(field, direction) => setRealizedSort((current) => nextSort(current, field, direction))}>Exit</SortableHeader></th>
                      <th><SortableHeader field="account_label" sort={realizedSort} onSort={(field, direction) => setRealizedSort((current) => nextSort(current, field, direction))} defaultDirection="asc">Account</SortableHeader></th>
                      <th><SortableHeader field="symbol" sort={realizedSort} onSort={(field, direction) => setRealizedSort((current) => nextSort(current, field, direction))} defaultDirection="asc">Symbol</SortableHeader></th>
                      <th><SortableHeader field="trade_type" sort={realizedSort} onSort={(field, direction) => setRealizedSort((current) => nextSort(current, field, direction))} defaultDirection="asc">Type</SortableHeader></th>
                      <th><SortableHeader field="side" sort={realizedSort} onSort={(field, direction) => setRealizedSort((current) => nextSort(current, field, direction))} defaultDirection="asc">Side</SortableHeader></th>
                      <th><SortableHeader field="quantity" sort={realizedSort} onSort={(field, direction) => setRealizedSort((current) => nextSort(current, field, direction))} align="right">Qty</SortableHeader></th>
                      <th><SortableHeader field="entry_price" sort={realizedSort} onSort={(field, direction) => setRealizedSort((current) => nextSort(current, field, direction))} align="right">Entry</SortableHeader></th>
                      <th><SortableHeader field="exit_price" sort={realizedSort} onSort={(field, direction) => setRealizedSort((current) => nextSort(current, field, direction))} align="right">Exit Price</SortableHeader></th>
                      <th><SortableHeader field="net_pnl" sort={realizedSort} onSort={(field, direction) => setRealizedSort((current) => nextSort(current, field, direction))} align="right">Net P&amp;L</SortableHeader></th>
                    </tr>
                  </thead>
                  <tbody>
                    {latestRealized.length ? latestRealized.map((trade, index) => (
                      <tr key={`${trade.account_label}-${trade.symbol}-${trade.exit_time}-${index}`}>
                        <td>{trade.exit_time}</td>
                        <td>{trade.account_label}</td>
                        <td>{trade.symbol}</td>
                        <td>{labelize(trade.trade_type)}</td>
                        <td><span className={`trade-side-pill ${trade.side.toLowerCase()}`}>{trade.side}</span></td>
                        <td style={{ textAlign: "right" }}>{numberFormatter.format(trade.quantity)}</td>
                        <td style={{ textAlign: "right" }}>{money(trade.entry_price)}</td>
                        <td style={{ textAlign: "right" }}>{money(trade.exit_price)}</td>
                        <td style={{ textAlign: "right" }} className={trade.net_pnl >= 0 ? "profit" : "loss"}>{money(trade.net_pnl)}</td>
                      </tr>
                    )) : (
                      <tr><td colSpan={9}>No realized trades match the current filters.</td></tr>
                    )}
                  </tbody>
                </table>
              </div>
            ) : null}
            {ledgerMode === "fills" ? (
              <div className="dhan-table-wrap">
                <table className="trade-table">
                  <thead>
                    <tr>
                      <th><SortableHeader field="time" sort={fillsSort} onSort={(field, direction) => setFillsSort((current) => nextSort(current, field, direction))}>Time</SortableHeader></th>
                      <th><SortableHeader field="account_label" sort={fillsSort} onSort={(field, direction) => setFillsSort((current) => nextSort(current, field, direction))} defaultDirection="asc">Account</SortableHeader></th>
                      <th><SortableHeader field="symbol" sort={fillsSort} onSort={(field, direction) => setFillsSort((current) => nextSort(current, field, direction))} defaultDirection="asc">Symbol</SortableHeader></th>
                      <th><SortableHeader field="trade_type" sort={fillsSort} onSort={(field, direction) => setFillsSort((current) => nextSort(current, field, direction))} defaultDirection="asc">Type</SortableHeader></th>
                      <th><SortableHeader field="side" sort={fillsSort} onSort={(field, direction) => setFillsSort((current) => nextSort(current, field, direction))} defaultDirection="asc">Side</SortableHeader></th>
                      <th><SortableHeader field="quantity" sort={fillsSort} onSort={(field, direction) => setFillsSort((current) => nextSort(current, field, direction))} align="right">Qty</SortableHeader></th>
                      <th><SortableHeader field="price" sort={fillsSort} onSort={(field, direction) => setFillsSort((current) => nextSort(current, field, direction))} align="right">Price</SortableHeader></th>
                      <th><SortableHeader field="turnover" sort={fillsSort} onSort={(field, direction) => setFillsSort((current) => nextSort(current, field, direction))} align="right">Turnover</SortableHeader></th>
                      <th><SortableHeader field="charges" sort={fillsSort} onSort={(field, direction) => setFillsSort((current) => nextSort(current, field, direction))} align="right">Charges</SortableHeader></th>
                    </tr>
                  </thead>
                  <tbody>
                    {latestFills.length ? latestFills.map((trade, index) => (
                      <tr key={`${trade.account_label}-${trade.exchange_trade_id}-${trade.order_id}-${index}`}>
                        <td>{trade.exchange_time || trade.update_time || trade.create_time}</td>
                        <td>{trade.account_label}</td>
                        <td>{trade.symbol}</td>
                        <td>{labelize(trade.trade_type)}</td>
                        <td><span className={`trade-side-pill ${trade.transaction_type.toLowerCase()}`}>{trade.transaction_type}</span></td>
                        <td style={{ textAlign: "right" }}>{numberFormatter.format(trade.quantity)}</td>
                        <td style={{ textAlign: "right" }}>{money(trade.price)}</td>
                        <td style={{ textAlign: "right" }}>{money(trade.turnover)}</td>
                        <td style={{ textAlign: "right" }}>{money(trade.charges)}</td>
                      </tr>
                    )) : (
                      <tr><td colSpan={9}>No fills match the current filters.</td></tr>
                    )}
                  </tbody>
                </table>
              </div>
            ) : null}
            {ledgerMode === "periods" ? (
              <div className="dhan-table-wrap">
                <table className="trade-table">
                  <thead>
                    <tr>
                      <th><SortableHeader field="key" sort={periodSort} onSort={(field, direction) => setPeriodSort((current) => nextSort(current, field, direction))}>{periodMode === "day" ? "Day" : "Week Of"}</SortableHeader></th>
                      <th><SortableHeader field="trades" sort={periodSort} onSort={(field, direction) => setPeriodSort((current) => nextSort(current, field, direction))} align="right">Trades</SortableHeader></th>
                      <th><SortableHeader field="wins" sort={periodSort} onSort={(field, direction) => setPeriodSort((current) => nextSort(current, field, direction))} align="right">Wins</SortableHeader></th>
                      <th><SortableHeader field="losses" sort={periodSort} onSort={(field, direction) => setPeriodSort((current) => nextSort(current, field, direction))} align="right">Losses</SortableHeader></th>
                      <th><SortableHeader field="winRate" sort={periodSort} onSort={(field, direction) => setPeriodSort((current) => nextSort(current, field, direction))} align="right">Win %</SortableHeader></th>
                      <th><SortableHeader field="grossPnl" sort={periodSort} onSort={(field, direction) => setPeriodSort((current) => nextSort(current, field, direction))} align="right">Gross P&amp;L</SortableHeader></th>
                      <th><SortableHeader field="charges" sort={periodSort} onSort={(field, direction) => setPeriodSort((current) => nextSort(current, field, direction))} align="right">Charges</SortableHeader></th>
                      <th><SortableHeader field="netPnl" sort={periodSort} onSort={(field, direction) => setPeriodSort((current) => nextSort(current, field, direction))} align="right">Net P&amp;L</SortableHeader></th>
                      <th><SortableHeader field="equity" sort={periodSort} onSort={(field, direction) => setPeriodSort((current) => nextSort(current, field, direction))} align="right">Equity</SortableHeader></th>
                    </tr>
                  </thead>
                  <tbody>
                    {ledgerPeriods.length ? ledgerPeriods.map((row) => (
                      <tr key={row.key}>
                        <td>{row.key}</td>
                        <td style={{ textAlign: "right" }}>{numberFormatter.format(row.trades)}</td>
                        <td style={{ textAlign: "right" }}>{numberFormatter.format(row.wins)}</td>
                        <td style={{ textAlign: "right" }}>{numberFormatter.format(row.losses)}</td>
                        <td style={{ textAlign: "right" }}>{pct(row.winRate)}</td>
                        <td style={{ textAlign: "right" }} className={row.grossPnl >= 0 ? "profit" : "loss"}>{money(row.grossPnl)}</td>
                        <td style={{ textAlign: "right" }}>{money(row.charges)}</td>
                        <td style={{ textAlign: "right" }} className={row.netPnl >= 0 ? "profit" : "loss"}>{money(row.netPnl)}</td>
                        <td style={{ textAlign: "right" }} className={row.equity >= 0 ? "profit" : "loss"}>{money(row.equity)}</td>
                      </tr>
                    )) : (
                      <tr><td colSpan={9}>No period rows match the current filters.</td></tr>
                    )}
                  </tbody>
                </table>
              </div>
            ) : null}
          </section>

          <section className="dhan-panel" style={{ marginTop: "24px" }}>
            <div className="dhan-panel-head" style={{ borderBottom: "1px solid rgba(255,255,255,0.06)", paddingBottom: "12px", marginBottom: "16px" }}>
              <h3 style={{ display: "flex", alignItems: "center", gap: "8px" }}>📊 TradingView vs Dhan Execution Benchmark</h3>
              <span>Compare live executions directly with TradingView backtests loaded internally from ADXBB/BB_ADX_2021_To_JUNE26/</span>
            </div>
            
            <div className="dhan-comparison-view">
              {/* 1. Directory Scanner info */}
              <div style={{ display: "flex", gap: "20px", marginBottom: "20px", flexWrap: "wrap" }}>
                <div className="dhan-card" style={{ flex: 1, minWidth: "280px", padding: "16px", background: "rgba(255, 255, 255, 0.02)", border: "1px solid rgba(255,255,255,0.06)", borderRadius: "8px" }}>
                  <h4 style={{ marginBottom: "12px", display: "flex", alignItems: "center", gap: "8px", color: "var(--text-color)" }}>
                    📂 Internal Backtest Signals Directory
                  </h4>
                  <div style={{ padding: "16px", background: "rgba(255,255,255,0.01)", border: "1px dashed rgba(255, 255, 255, 0.1)", borderRadius: "6px" }}>
                    <p style={{ margin: "0 0 10px 0", fontSize: "12px", color: "var(--text-color)", fontWeight: "bold" }}>
                      Active Directory: <code>ADXBB/BB_ADX_2021_To_JUNE26/</code>
                    </p>
                    <p style={{ margin: 0, fontSize: "11px", color: "var(--text-subtle)", lineHeight: "1.5" }}>
                      The platform scans the workspace internally for all 73 stock CSV files, matches dates, and compares exit logs with your Dhan executed trades. No browser file upload is required.
                    </p>
                  </div>
                </div>
                
                {/* Settings / Actions */}
                <div className="dhan-card" style={{ width: "320px", padding: "16px", background: "rgba(255, 255, 255, 0.02)", border: "1px solid rgba(255,255,255,0.06)", borderRadius: "8px", display: "flex", flexDirection: "column" }}>
                  <h4 style={{ marginBottom: "12px", color: "var(--text-color)" }}>🔧 Settings & Actions</h4>
                  <div style={{ display: "flex", gap: "12px", flexDirection: "column", flex: 1 }}>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                      <span style={{ fontSize: "12px", color: "var(--text-subtle)" }}>Start Date:</span>
                      <input 
                        type="date" 
                        value={compareStartDate} 
                        onChange={(e) => setCompareStartDate(e.target.value)} 
                        style={{ background: "rgba(0,0,0,0.3)", border: "1px solid rgba(255,255,255,0.1)", borderRadius: "4px", padding: "2px 6px", color: "#fff", fontSize: "11px", width: "120px" }}
                      />
                    </div>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                      <span style={{ fontSize: "12px", color: "var(--text-subtle)" }}>End Date:</span>
                      <input 
                        type="date" 
                        value={compareEndDate} 
                        onChange={(e) => setCompareEndDate(e.target.value)} 
                        style={{ background: "rgba(0,0,0,0.3)", border: "1px solid rgba(255,255,255,0.1)", borderRadius: "4px", padding: "2px 6px", color: "#fff", fontSize: "11px", width: "120px" }}
                      />
                    </div>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                      <span style={{ fontSize: "12px", color: "var(--text-subtle)" }}>Date Tolerance (Days):</span>
                      <input 
                        type="number" 
                        value={compareDateTolerance} 
                        onChange={(e) => setCompareDateTolerance(Math.max(0, Number(e.target.value)))} 
                        style={{ width: "60px", background: "rgba(0,0,0,0.3)", border: "1px solid rgba(255,255,255,0.1)", borderRadius: "4px", padding: "2px 6px", color: "#fff", textAlign: "right" }}
                      />
                    </div>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                      <span style={{ fontSize: "12px", color: "var(--text-subtle)" }}>Capital Capping (₹):</span>
                      <input 
                        type="number" 
                        value={compareCapitalLimit} 
                        onChange={(e) => setCompareCapitalLimit(Math.max(0, Number(e.target.value)))} 
                        style={{ width: "90px", background: "rgba(0,0,0,0.3)", border: "1px solid rgba(255,255,255,0.1)", borderRadius: "4px", padding: "2px 6px", color: "#fff", textAlign: "right" }}
                      />
                    </div>
                    <button 
                      className="dhan-action-button" 
                      style={{ marginTop: "auto", width: "100%", height: "36px", fontWeight: "bold", background: "var(--primary-color, #eb5e28)", color: "#fff", border: "none", borderRadius: "4px", cursor: "pointer" }}
                      onClick={handleRunComparison}
                      disabled={isComparing}
                    >
                      {isComparing ? "Running Match..." : "⚡ Run Benchmarking"}
                    </button>
                  </div>
                </div>
              </div>

              {/* 2. Results Section */}
              {compareResult ? (
                <div className="dhan-comparison-results" style={{ marginTop: "24px" }}>
                  {/* Metric Cards Grid */}
                  <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))", gap: "16px", marginBottom: "24px" }}>
                    <div className="dhan-card" style={{ padding: "16px", background: "rgba(255, 255, 255, 0.02)", border: "1px solid rgba(255,255,255,0.06)", borderRadius: "8px" }}>
                      <span style={{ fontSize: "11px", color: "var(--text-subtle)", textTransform: "uppercase", letterSpacing: "0.5px" }}>Match Rate</span>
                      <div style={{ fontSize: "24px", fontWeight: "bold", color: "#eb5e28", marginTop: "6px" }}>
                        {compareResult.metrics.match_rate.toFixed(1)}%
                      </div>
                      <div style={{ fontSize: "11px", color: "var(--text-subtle)", marginTop: "4px" }}>
                        Matched {compareResult.matched_trades.length} of {compareResult.metrics.total_tv} TV signals
                      </div>
                    </div>
                    
                    <div className="dhan-card" style={{ padding: "16px", background: "rgba(255, 255, 255, 0.02)", border: "1px solid rgba(255,255,255,0.06)", borderRadius: "8px" }}>
                      <span style={{ fontSize: "11px", color: "var(--text-subtle)", textTransform: "uppercase", letterSpacing: "0.5px" }}>P&amp;L Discrepancy</span>
                      <div style={{ fontSize: "24px", fontWeight: "bold", color: compareResult.metrics.pnl_discrepancy >= 0 ? "var(--color-profit)" : "var(--color-loss)", marginTop: "6px" }}>
                        {money(compareResult.metrics.pnl_discrepancy)}
                      </div>
                      <div style={{ fontSize: "11px", color: "var(--text-subtle)", marginTop: "4px" }}>
                        TV {money(compareResult.metrics.net_pnl_tv)} vs Dhan {money(compareResult.metrics.net_pnl_dhan)}
                      </div>
                    </div>
                    
                    <div className="dhan-card" style={{ padding: "16px", background: "rgba(255, 255, 255, 0.02)", border: "1px solid rgba(255,255,255,0.06)", borderRadius: "8px" }}>
                      <span style={{ fontSize: "11px", color: "var(--text-subtle)", textTransform: "uppercase", letterSpacing: "0.5px" }}>Avg. Total Slippage</span>
                      <div style={{ fontSize: "24px", fontWeight: "bold", color: compareResult.metrics.avg_total_slip_pct >= 0.1 ? "var(--color-loss)" : "var(--color-profit)", marginTop: "6px" }}>
                        {compareResult.metrics.avg_total_slip_pct.toFixed(4)}%
                      </div>
                      <div style={{ fontSize: "11px", color: "var(--text-subtle)", marginTop: "4px" }}>
                        Entry {compareResult.metrics.avg_entry_slip_pct.toFixed(4)}% · Exit {compareResult.metrics.avg_exit_slip_pct.toFixed(4)}%
                      </div>
                    </div>

                    <div className="dhan-card" style={{ padding: "16px", background: "rgba(255, 255, 255, 0.02)", border: "1px solid rgba(255,255,255,0.06)", borderRadius: "8px" }}>
                      <span style={{ fontSize: "11px", color: "var(--text-subtle)", textTransform: "uppercase", letterSpacing: "0.5px" }}>Avg. Fill Delay</span>
                      <div style={{ fontSize: "24px", fontWeight: "bold", color: "var(--text-color)", marginTop: "6px" }}>
                        {compareResult.metrics.avg_exit_drift_mins.toFixed(2)}m
                      </div>
                      <div style={{ fontSize: "11px", color: "var(--text-subtle)", marginTop: "4px" }}>
                        Average timing drift to execute exits
                      </div>
                    </div>
                  </div>

                  {/* Discrepancy sub-tabs */}
                  <div style={{ display: "flex", gap: "10px", borderBottom: "1px solid rgba(255,255,255,0.06)", paddingBottom: "10px", marginBottom: "16px" }}>
                    <TogglePill active={comparisonSubTab === "matched"} label={`Matched (${compareResult.matched_trades.length})`} onClick={() => setComparisonSubTab("matched")} />
                    <TogglePill active={comparisonSubTab === "tv_only"} label={`Missed / TV Only (${compareResult.tv_only.length})`} onClick={() => setComparisonSubTab("tv_only")} />
                    <TogglePill active={comparisonSubTab === "dhan_only"} label={`Unplanned / Dhan Only (${compareResult.dhan_only.length})`} onClick={() => setComparisonSubTab("dhan_only")} />
                  </div>

                  {/* Matched Trades Table */}
                  {comparisonSubTab === "matched" && (
                    <div className="dhan-table-wrap">
                      <table className="trade-table">
                        <thead>
                          <tr>
                            <th>Exit Time (TV / Dhan)</th>
                            <th>Symbol</th>
                            <th>Side</th>
                            <th style={{ textAlign: "right" }}>Qty (TV / Dhan)</th>
                            <th style={{ textAlign: "right" }}>TV Entry / Exit Price</th>
                            <th style={{ textAlign: "right" }}>Dhan Entry / Exit Price</th>
                            <th style={{ textAlign: "right" }}>Slippage %</th>
                            <th style={{ textAlign: "right" }}>Drift</th>
                            <th style={{ textAlign: "right" }}>Net P&amp;L (TV / Dhan)</th>
                            <th style={{ textAlign: "right" }}>P&amp;L Diff</th>
                            <th>Signal</th>
                          </tr>
                        </thead>
                        <tbody>
                          {compareResult.matched_trades.length ? compareResult.matched_trades.map((t: any, idx: number) => (
                            <tr key={idx}>
                              <td>
                                <div style={{ fontSize: "11px" }}>{t.tv_exit_time}</div>
                                <div style={{ fontSize: "10px", color: "var(--text-subtle)" }}>{t.dhan_exit_time}</div>
                              </td>
                              <td><strong>{t.symbol}</strong></td>
                              <td><span className={`trade-side-pill ${t.direction.toLowerCase()}`}>{t.direction}</span></td>
                              <td style={{ textAlign: "right", fontSize: "11px" }}>{t.tv_quantity} / {t.dhan_quantity}</td>
                              <td style={{ textAlign: "right", fontSize: "11px", color: "var(--text-subtle)" }}>
                                {money(t.tv_entry_price)} → {money(t.tv_exit_price)}
                              </td>
                              <td style={{ textAlign: "right", fontSize: "11px" }}>
                                {money(t.dhan_entry_price)} → {money(t.dhan_exit_price)}
                              </td>
                              <td style={{ textAlign: "right", color: t.total_slippage_pct > 0.05 ? "var(--color-loss)" : "var(--color-profit)", fontWeight: "bold" }}>
                                {t.total_slippage_pct.toFixed(3)}%
                              </td>
                              <td style={{ textAlign: "right" }}>
                                {t.exit_drift_mins.toFixed(1)}m
                              </td>
                              <td style={{ textAlign: "right", fontSize: "11px" }}>
                                <span style={{ color: t.tv_net_pnl >= 0 ? "var(--color-profit)" : "var(--color-loss)" }}>{money(t.tv_net_pnl)}</span>
                                {" / "}
                                <span style={{ color: t.dhan_net_pnl >= 0 ? "var(--color-profit)" : "var(--color-loss)" }}>{money(t.dhan_net_pnl)}</span>
                              </td>
                              <td style={{ textAlign: "right" }} className={t.pnl_diff_inr >= 0 ? "profit" : "loss"}>
                                {money(t.pnl_diff_inr)}
                              </td>
                              <td style={{ fontSize: "11px", color: "var(--text-subtle)" }}>{t.signal}</td>
                            </tr>
                          )) : (
                            <tr><td colSpan={11}>No matched trades.</td></tr>
                          )}
                        </tbody>
                      </table>
                    </div>
                  )}

                  {/* Missed Trades Table */}
                  {comparisonSubTab === "tv_only" && (
                    <div className="dhan-table-wrap">
                      <table className="trade-table">
                        <thead>
                          <tr>
                            <th>Exit Date</th>
                            <th>Symbol</th>
                            <th>Side</th>
                            <th style={{ textAlign: "right" }}>TV Entry</th>
                            <th style={{ textAlign: "right" }}>TV Exit</th>
                            <th style={{ textAlign: "right" }}>TV Net P&amp;L</th>
                            <th>Exit Signal</th>
                          </tr>
                        </thead>
                        <tbody>
                          {compareResult.tv_only.length ? compareResult.tv_only.map((t: any, idx: number) => (
                            <tr key={idx}>
                              <td>{t.exit_time}</td>
                              <td><strong>{t.symbol}</strong></td>
                              <td><span className={`trade-side-pill ${t.direction.toLowerCase()}`}>{t.direction}</span></td>
                              <td style={{ textAlign: "right" }}>{money(t.entry_price)}</td>
                              <td style={{ textAlign: "right" }}>{money(t.exit_price)}</td>
                              <td style={{ textAlign: "right" }} className={t.net_pnl >= 0 ? "profit" : "loss"}>
                                {money(t.net_pnl)}
                              </td>
                              <td>{t.signal}</td>
                            </tr>
                          )) : (
                            <tr><td colSpan={7}>No missed signals found. Every backtest signal matched your live executions.</td></tr>
                          )}
                        </tbody>
                      </table>
                    </div>
                  )}

                  {/* Unplanned Trades Table */}
                  {comparisonSubTab === "dhan_only" && (
                    <div className="dhan-table-wrap">
                      <table className="trade-table">
                        <thead>
                          <tr>
                            <th>Exit Date</th>
                            <th>Symbol</th>
                            <th>Side</th>
                            <th style={{ textAlign: "right" }}>Dhan Entry</th>
                            <th style={{ textAlign: "right" }}>Dhan Exit</th>
                            <th style={{ textAlign: "right" }}>Dhan Net P&amp;L</th>
                            <th style={{ textAlign: "right" }}>Charges</th>
                          </tr>
                        </thead>
                        <tbody>
                          {compareResult.dhan_only.length ? compareResult.dhan_only.map((t: any, idx: number) => (
                            <tr key={idx}>
                              <td>{t.exit_time}</td>
                              <td><strong>{t.symbol}</strong></td>
                              <td><span className={`trade-side-pill ${t.side.toLowerCase()}`}>{t.side}</span></td>
                              <td style={{ textAlign: "right" }}>{money(t.entry_price)}</td>
                              <td style={{ textAlign: "right" }}>{money(t.exit_price)}</td>
                              <td style={{ textAlign: "right" }} className={t.net_pnl >= 0 ? "profit" : "loss"}>
                                {money(t.net_pnl)}
                              </td>
                              <td style={{ textAlign: "right" }}>{money(t.charges)}</td>
                            </tr>
                          )) : (
                            <tr><td colSpan={7}>No unplanned trades found. Every live execution matches TradingView backtest rules.</td></tr>
                          )}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>
              ) : (
                <div style={{ textAlign: "center", padding: "40px 20px", color: "var(--text-subtle)", background: "rgba(255,255,255,0.01)", border: "1px dashed rgba(255,255,255,0.06)", borderRadius: "8px" }}>
                  <p style={{ fontSize: "13px", marginBottom: "6px", color: "var(--text-color)", fontWeight: "bold" }}>No comparison results generated yet.</p>
                  <p style={{ fontSize: "11px", maxWidth: "450px", margin: "0 auto 12px" }}>Click the Run Benchmarking button to scan and compare against TradingView backtests.</p>
                  <span style={{ fontSize: "10px", color: "var(--primary-color)" }}>⚠️ Note: Please make sure you have successfully fetched your Dhan executed trades first.</span>
                </div>
              )}
            </div>
          </section>
        </>
      ) : (
        <section className="dhan-empty">
          Add one or more accounts, pick a date range, and fetch executed trades.
        </section>
      )}
      </section>
    </section>
  );
}
