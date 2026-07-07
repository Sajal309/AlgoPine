from __future__ import annotations

import csv
import json
import math
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from .chartink_watchlists import DEFAULT_WATCHLISTS, list_watchlists
from .managed_alerts import ManagedAlertRegistry, load_managed_alert_config, managed_alert_name
from .models import ChartinkWatchlistState, DailyReportSummary, ManagedAlertRecord
from .tradingview_strategy_alerts import StrategyAlert, TradingViewStrategyAlertClient, TradingViewStrategyAlertError


ROOT = Path("/Users/sajal/Documents/AlgoPine")
DB_PATH = ROOT / "data/sqlite/algopine_platform.db"
REPORT_ROOT = ROOT / "data/daily_strategy_reports"
TRADINGVIEW_HEALTHCHECK = ROOT / "scripts/tradingview_healthcheck.mjs"
MARKET_TZ = ZoneInfo("Asia/Kolkata")
CAPITAL_PER_TRADE_INR = 10_000.0
INTRADAY_LEVERAGE = 5.0
EFFECTIVE_TRADE_VALUE_INR = CAPITAL_PER_TRADE_INR * INTRADAY_LEVERAGE
DEFAULT_TRADINGVIEW_REPORT_LAYOUT = os.environ.get("ALGOPINE_DAILY_REPORT_TV_LAYOUT", "Stock Live")


class TradingViewDailyInspector(Protocol):
    def list_alerts(self) -> list[StrategyAlert]:
        ...

    def read_strategy_trades(self, *, symbol: str, slug: str, target_date: date) -> list[dict[str, Any]]:
        ...

    def read_alert_trigger_status(self, *, alert: StrategyAlert | None, alert_name: str, target_date: date) -> tuple[str, str | None]:
        ...


@dataclass(frozen=True)
class DailyReportArtifacts:
    date: date
    root: Path
    files: dict[str, Path]
    status: str
    warnings: list[str]

    def to_summary(self, metrics: dict[str, Any]) -> DailyReportSummary:
        return DailyReportSummary(
            date=self.date,
            status=self.status,  # type: ignore[arg-type]
            root_path=str(self.root),
            files={name: str(path) for name, path in self.files.items()},
            metrics=metrics,
            warnings=self.warnings,
        )


class DailyReportStore:
    def __init__(self, path: Path = DB_PATH) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with closing(self._connect()) as conn:
            conn.executescript(
                """
                create table if not exists daily_candidates (
                    event_id text primary key,
                    date text not null,
                    slug text not null,
                    symbol text not null,
                    side text not null,
                    received_at text not null,
                    regime_status text,
                    accepted_status text not null,
                    blocked_reason text,
                    raw_payload_json text not null
                );
                create table if not exists daily_watchlist_audit (
                    id text primary key,
                    date text not null,
                    slug text not null,
                    symbol text not null,
                    desired_present integer not null,
                    applied_present integer not null,
                    sync_status text not null,
                    failure_reason text,
                    recorded_at text not null,
                    unique(date, slug, symbol)
                );
                create table if not exists daily_alert_audit (
                    id text primary key,
                    date text not null,
                    slug text not null,
                    symbol text not null,
                    side text not null,
                    expected_alert_name text not null,
                    actual_alert_id text,
                    actual_alert_present integer not null,
                    alert_status text not null,
                    alert_trigger_status text not null,
                    failure_reason text,
                    recorded_at text not null,
                    unique(date, slug, symbol, expected_alert_name)
                );
                create table if not exists daily_trades (
                    id text primary key,
                    date text not null,
                    slug text not null,
                    symbol text not null,
                    side text not null,
                    trade_number text not null,
                    entry_time text,
                    exit_time text,
                    entry_price real,
                    exit_price real,
                    quantity real,
                    notional_inr real not null,
                    net_pnl_inr real not null,
                    net_pnl_pct real not null,
                    outcome text not null,
                    rr_ratio real,
                    realized_r real,
                    mfe_inr real,
                    mae_inr real,
                    matched_alert_name text,
                    matched_alert_id text,
                    rank_score real not null,
                    review_notes text not null,
                    raw_trade_json text not null,
                    unique(date, slug, symbol, side, trade_number)
                );
                create table if not exists daily_regime_audit (
                    id text primary key,
                    date text not null,
                    slug text not null,
                    regime_status text not null,
                    allowed integer not null,
                    changed integer not null,
                    checked_at text not null,
                    reason text,
                    unique(date, slug, checked_at, regime_status)
                );
                create table if not exists daily_report_runs (
                    date text primary key,
                    status text not null,
                    root_path text not null,
                    metrics_json text not null,
                    warnings_json text not null,
                    files_json text not null,
                    generated_at text not null
                );
                """
            )
            conn.commit()

    def upsert_rows(self, table: str, rows: list[dict[str, Any]]) -> None:
        if not rows:
            return
        keys = list(rows[0])
        placeholders = ", ".join("?" for _ in keys)
        assignments = ", ".join(f"{key} = excluded.{key}" for key in keys if key != "id" and key != "event_id")
        sql = (
            f"insert into {table} ({', '.join(keys)}) values ({placeholders}) "
            f"on conflict do update set {assignments}"
        )
        with closing(self._connect()) as conn:
            conn.executemany(sql, [[row.get(key) for key in keys] for row in rows])
            conn.commit()

    def replace_daily_report_run(self, target_date: date, *, status: str, root: Path, metrics: dict[str, Any], warnings: list[str], files: dict[str, Path]) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                """
                insert into daily_report_runs (date, status, root_path, metrics_json, warnings_json, files_json, generated_at)
                values (?, ?, ?, ?, ?, ?, ?)
                on conflict(date) do update set
                    status = excluded.status,
                    root_path = excluded.root_path,
                    metrics_json = excluded.metrics_json,
                    warnings_json = excluded.warnings_json,
                    files_json = excluded.files_json,
                    generated_at = excluded.generated_at
                """,
                (
                    target_date.isoformat(),
                    status,
                    str(root),
                    json.dumps(metrics, sort_keys=True),
                    json.dumps(warnings),
                    json.dumps({name: str(path) for name, path in files.items()}, sort_keys=True),
                    utcnow().isoformat(),
                ),
            )
            conn.commit()

    def list_report_runs(self) -> list[DailyReportSummary]:
        with closing(self._connect()) as conn:
            rows = conn.execute("select * from daily_report_runs order by date desc").fetchall()
        return [_summary_from_run(dict(row)) for row in rows]

    def get_report_run(self, target_date: date) -> DailyReportSummary | None:
        with closing(self._connect()) as conn:
            row = conn.execute("select * from daily_report_runs where date = ?", (target_date.isoformat(),)).fetchone()
        return _summary_from_run(dict(row)) if row else None

    def rows_for_date(self, table: str, target_date: date) -> list[dict[str, Any]]:
        with closing(self._connect()) as conn:
            rows = conn.execute(f"select * from {table} where date = ? order by rowid", (target_date.isoformat(),)).fetchall()
        return [dict(row) for row in rows]

    def delete_rows_for_date(self, table: str, target_date: date) -> None:
        with closing(self._connect()) as conn:
            conn.execute(f"delete from {table} where date = ?", (target_date.isoformat(),))
            conn.commit()


class TradingViewPostMarketInspector:
    def __init__(
        self,
        client: TradingViewStrategyAlertClient | None = None,
        *,
        layout_name: str | None = DEFAULT_TRADINGVIEW_REPORT_LAYOUT,
        max_attempts: int = 3,
    ) -> None:
        self.client = client or TradingViewStrategyAlertClient()
        self.layout_name = layout_name
        self.max_attempts = max(1, max_attempts)
        self._layout_loaded = False
        self._current_symbol: str | None = None
        self._current_timeframe: str | None = None

    def list_alerts(self) -> list[StrategyAlert]:
        return self._with_repair("list alerts", self.client.list_alerts)

    def read_strategy_trades(self, *, symbol: str, slug: str, target_date: date) -> list[dict[str, Any]]:
        return self._with_repair(
            f"read trades {slug} {symbol}",
            lambda: self._read_strategy_trades_once(symbol=symbol, slug=slug, target_date=target_date),
        )

    def _read_strategy_trades_once(self, *, symbol: str, slug: str, target_date: date) -> list[dict[str, Any]]:
        config = load_managed_alert_config()
        variant = config.variants.get(slug)
        if not variant:
            raise RuntimeError(f"No managed-alert variant configured for {slug}.")
        self._ensure_report_layout()
        if _normalize_report_symbol(self._current_symbol) != _normalize_report_symbol(symbol):
            self.client._switch_chart_symbol(symbol)  # type: ignore[attr-defined]
            self._current_symbol = symbol
            self._current_timeframe = None
        if self._current_timeframe != variant.timeframe:
            self.client._run_tv("timeframe", variant.timeframe, timeout=60)  # type: ignore[attr-defined]
            self._current_timeframe = variant.timeframe
        self.client._sleep(1.2)  # type: ignore[attr-defined]
        payload = self.client._eval_ui_sync(  # type: ignore[attr-defined]
            _strategy_report_trades_dom_script(direction=variant.direction, strategy_name=variant.strategy_name),
            timeout=45,
        )
        if payload.get("error"):
            raise RuntimeError(str(payload["error"]))
        return [trade for trade in payload.get("trades") or [] if _trade_belongs_to_date(trade, target_date)]

    def _with_repair(self, action: str, callback: Any) -> Any:
        last_error: Exception | None = None
        for attempt in range(1, self.max_attempts + 1):
            try:
                return callback()
            except Exception as error:
                last_error = error
                if attempt >= self.max_attempts or not _is_repairable_tradingview_error(error):
                    break
                self._repair_tradingview(reason=f"{action}: {type(error).__name__}: {error}")
        assert last_error is not None
        raise last_error

    def _repair_tradingview(self, *, reason: str) -> None:
        self._layout_loaded = False
        self._current_symbol = None
        self._current_timeframe = None
        if not TRADINGVIEW_HEALTHCHECK.exists():
            return
        env = os.environ.copy()
        env.setdefault("ALGOPINE_TRADINGVIEW_HEALTHCHECK_TIMEOUT_MS", "180000")
        subprocess.run(
            ["node", str(TRADINGVIEW_HEALTHCHECK), "--repair"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=240,
            check=False,
            env=env,
        )

    def _ensure_report_layout(self) -> None:
        if self._layout_loaded or not self.layout_name:
            return
        payload = self.client._eval_ui(  # type: ignore[attr-defined]
            _load_saved_layout_dom_script(self.layout_name),
            timeout=30,
        )
        if isinstance(payload, dict) and payload.get("error"):
            raise RuntimeError(str(payload["error"]))
        self.client._sleep(4.0)  # type: ignore[attr-defined]
        self._layout_loaded = True

    def read_alert_trigger_status(self, *, alert: StrategyAlert | None, alert_name: str, target_date: date) -> tuple[str, str | None]:
        if not alert:
            return ("missing", "TradingView alert was not found.")
        raw = alert.raw or {}
        last_fired = _parse_dt(raw.get("last_fired"))
        if last_fired and local_date(last_fired) == target_date:
            return ("triggered", None)
        if raw.get("last_fired"):
            return ("not_triggered_today", f"Last fired at {raw.get('last_fired')}.")
        return ("not_triggered", None)


def record_chartink_candidates(slug: str, state: ChartinkWatchlistState) -> None:
    side = _side_from_slug(slug)
    rows = []
    received_at = state.updated_at
    target_date = local_date(received_at)
    for symbol in state.latest_alert_symbols:
        accepted = symbol in state.symbols and state.regime_allowed is not False
        rows.append(
            {
                "event_id": _stable_id(target_date, slug, symbol, received_at.isoformat(), "candidate"),
                "date": target_date.isoformat(),
                "slug": slug,
                "symbol": symbol,
                "side": side,
                "received_at": _format_dt(received_at),
                "regime_status": state.regime_status,
                "accepted_status": "accepted" if accepted else "blocked",
                "blocked_reason": None if accepted else state.regime_blocked_reason,
                "raw_payload_json": json.dumps(state.last_payload, sort_keys=True),
            }
        )
    DailyReportStore().upsert_rows("daily_candidates", rows)


def record_regime_audit(slug: str, *, regime_status: str, allowed: bool, changed: bool, reason: str | None, checked_at: datetime | None = None) -> None:
    observed_at = checked_at or utcnow()
    target_date = local_date(observed_at)
    DailyReportStore().upsert_rows(
        "daily_regime_audit",
        [
            {
                "id": _stable_id(target_date, slug, regime_status, observed_at.isoformat(), "regime"),
                "date": target_date.isoformat(),
                "slug": slug,
                "regime_status": regime_status,
                "allowed": 1 if allowed else 0,
                "changed": 1 if changed else 0,
                "checked_at": _format_dt(observed_at),
                "reason": reason,
            }
        ],
    )


def record_watchlist_audit(state: ChartinkWatchlistState, *, recorded_at: datetime | None = None) -> None:
    DailyReportStore().upsert_rows("daily_watchlist_audit", build_watchlist_audit_rows(state, recorded_at=recorded_at))


def build_watchlist_audit_rows(state: ChartinkWatchlistState, *, recorded_at: datetime | None = None) -> list[dict[str, Any]]:
    observed_at = recorded_at or utcnow()
    target_date = local_date(observed_at)
    desired = set(state.symbols)
    applied = set(state.applied_symbols)
    rows = []
    for symbol in sorted(desired | applied):
        rows.append(
            {
                "id": _stable_id(target_date, state.slug, symbol, "watchlist"),
                "date": target_date.isoformat(),
                "slug": state.slug,
                "symbol": symbol,
                "desired_present": 1 if symbol in desired else 0,
                "applied_present": 1 if symbol in applied else 0,
                "sync_status": state.tradingview_sync_status,
                "failure_reason": state.last_error or state.tradingview_sync_detail,
                "recorded_at": _format_dt(observed_at),
            }
        )
    return rows


def generate_daily_strategy_report(
    target_date: date,
    *,
    store: DailyReportStore | None = None,
    inspector: TradingViewDailyInspector | None = None,
    inspect_tradingview: bool = True,
    inspect_trades: bool = True,
) -> DailyReportSummary:
    report_store = store or DailyReportStore()
    warnings: list[str] = []
    watchlists = [state for state in list_watchlists() if state.slug in DEFAULT_WATCHLISTS]
    records = ManagedAlertRegistry().list_records()

    watchlist_audit_rows: list[dict[str, Any]] = []
    for state in watchlists:
        watchlist_audit_rows.extend(build_watchlist_audit_rows(state))
    report_store.upsert_rows("daily_watchlist_audit", watchlist_audit_rows)

    alerts: list[StrategyAlert] = []
    tv = inspector
    if inspect_tradingview:
        tv = tv or TradingViewPostMarketInspector()
        try:
            alerts = tv.list_alerts()
        except Exception as error:
            warnings.append(f"TradingView alert list unavailable: {type(error).__name__}: {error}")
    else:
        warnings.append("TradingView inspection skipped.")

    alert_rows = build_alert_audit_rows(target_date, records, watchlists, alerts, tv if inspect_tradingview else None)
    unavailable_alert_logs = [row for row in alert_rows if row.get("alert_trigger_status") == "unavailable"]
    if unavailable_alert_logs:
        warnings.append(f"TradingView alert trigger logs unavailable for {len(unavailable_alert_logs)} expected alerts.")
    report_store.upsert_rows("daily_alert_audit", alert_rows)

    trade_rows: list[dict[str, Any]] = []
    if inspect_tradingview and inspect_trades:
        report_store.delete_rows_for_date("daily_trades", target_date)
        for item in _symbols_to_inspect(records, watchlists):
            try:
                raw_trades = tv.read_strategy_trades(symbol=item["symbol"], slug=item["slug"], target_date=target_date)
            except Exception as error:
                warnings.append(f"Trade inspection failed for {item['slug']} {item['symbol']}: {type(error).__name__}: {error}")
                continue
            matching_alert = _find_alert(alerts, item["alert_name"])
            item_rows: list[dict[str, Any]] = []
            for raw_trade in raw_trades:
                item_rows.append(build_trade_row(target_date, item, raw_trade, matching_alert))
            if item_rows:
                report_store.upsert_rows("daily_trades", item_rows)
                trade_rows.extend(item_rows)
    elif inspect_tradingview and not inspect_trades:
        warnings.append("TradingView alert audit collected; per-symbol chart trade inspection skipped.")
    report_store.upsert_rows("daily_trades", trade_rows)

    candidates = report_store.rows_for_date("daily_candidates", target_date)
    watchlist_rows = report_store.rows_for_date("daily_watchlist_audit", target_date)
    alert_rows = report_store.rows_for_date("daily_alert_audit", target_date)
    trades = report_store.rows_for_date("daily_trades", target_date)
    regimes = report_store.rows_for_date("daily_regime_audit", target_date)
    metrics = calculate_daily_metrics(trades=trades, candidates=candidates, alert_rows=alert_rows)
    status = "complete" if not warnings else ("partial" if trades or candidates or alert_rows else "failed")
    artifacts = write_report_artifacts(
        target_date,
        summary_rows=[metrics],
        candidates=candidates,
        watchlist_audit=watchlist_rows,
        alert_audit=alert_rows,
        trades=trades,
        regime_audit=regimes,
        metrics=metrics,
        warnings=warnings,
        status=status,
    )
    report_store.replace_daily_report_run(target_date, status=status, root=artifacts.root, metrics=metrics, warnings=warnings, files=artifacts.files)
    upsert_master_exports(target_date, candidates=candidates, alert_audit=alert_rows, trades=trades, metrics=metrics)
    return artifacts.to_summary(metrics)


def build_alert_audit_rows(
    target_date: date,
    records: list[ManagedAlertRecord],
    watchlists: list[ChartinkWatchlistState],
    alerts: list[StrategyAlert],
    inspector: TradingViewDailyInspector | None,
) -> list[dict[str, Any]]:
    items = _symbols_to_inspect(records, watchlists)
    rows = []
    now = utcnow()
    for item in items:
        alert = _find_alert(alerts, item["alert_name"])
        if inspector:
            trigger_status, failure = inspector.read_alert_trigger_status(alert=alert, alert_name=item["alert_name"], target_date=target_date)
        else:
            trigger_status, failure = ("unavailable", "TradingView inspection skipped.")
        status = "present" if alert else "missing"
        if item.get("record_status") == "failed":
            status = "failed"
            failure = item.get("record_error") or failure
        rows.append(
            {
                "id": _stable_id(target_date, item["slug"], item["symbol"], item["alert_name"], "alert"),
                "date": target_date.isoformat(),
                "slug": item["slug"],
                "symbol": item["symbol"],
                "side": item["side"],
                "expected_alert_name": item["alert_name"],
                "actual_alert_id": alert.alert_id if alert else item.get("alert_id"),
                "actual_alert_present": 1 if alert else 0,
                "alert_status": status,
                "alert_trigger_status": trigger_status,
                "failure_reason": failure,
                "recorded_at": _format_dt(now),
            }
        )
    return rows


def build_trade_row(target_date: date, item: dict[str, Any], raw_trade: dict[str, Any], alert: StrategyAlert | None = None) -> dict[str, Any]:
    side = _trade_side(raw_trade) or item["side"]
    trade_number = str(raw_trade.get("trade_number") or raw_trade.get("tradeNumber") or raw_trade.get("id") or len(json.dumps(raw_trade)))
    entry_price = _number(raw_trade.get("entry_price") or raw_trade.get("entryPrice"))
    exit_price = _number(raw_trade.get("exit_price") or raw_trade.get("exitPrice"))
    net_pnl_inr = _number(raw_trade.get("net_pnl_inr") or raw_trade.get("netPnl") or raw_trade.get("net_pnl_amount") or raw_trade.get("netProfit") or raw_trade.get("profit") or raw_trade.get("pnl") or raw_trade.get("closedProfit"))
    net_pnl_pct = _number(raw_trade.get("net_pnl_pct") or raw_trade.get("netPnlPct") or raw_trade.get("profitPercent") or raw_trade.get("pnlPercent") or raw_trade.get("percent"))
    if net_pnl_inr is None and net_pnl_pct is not None:
        net_pnl_inr = EFFECTIVE_TRADE_VALUE_INR * net_pnl_pct / 100.0
    if net_pnl_inr is None and entry_price and exit_price:
        direction = 1 if side == "long" else -1
        net_pnl_inr = EFFECTIVE_TRADE_VALUE_INR * direction * (exit_price - entry_price) / entry_price
    net_pnl_inr = float(net_pnl_inr or 0.0)
    net_pnl_pct = float(net_pnl_pct if net_pnl_pct is not None else (net_pnl_inr / EFFECTIVE_TRADE_VALUE_INR) * 100.0)
    quantity = EFFECTIVE_TRADE_VALUE_INR / entry_price if entry_price and entry_price > 0 else None
    outcome = classify_trade_outcome(raw_trade, net_pnl_inr)
    realized_r = _calculate_realized_r(raw_trade, net_pnl_inr)
    rr_ratio = _number(raw_trade.get("rr_ratio") or raw_trade.get("risk_reward") or raw_trade.get("riskReward"))
    mfe = _number(raw_trade.get("favorable_excursion_inr") or raw_trade.get("favorableExcursion"))
    mae = _number(raw_trade.get("adverse_excursion_inr") or raw_trade.get("adverseExcursion"))
    rank_score = trade_rank_score(realized_r=realized_r, net_pnl_pct=net_pnl_pct, alert_matched=alert is not None, outcome=outcome)
    notes = trade_review_notes(outcome=outcome, realized_r=realized_r, alert_matched=alert is not None, net_pnl_inr=net_pnl_inr)
    return {
        "id": _stable_id(target_date, item["slug"], item["symbol"], side, trade_number, "trade"),
        "date": target_date.isoformat(),
        "slug": item["slug"],
        "symbol": item["symbol"],
        "side": side,
        "trade_number": trade_number,
        "entry_time": _trade_time(raw_trade, "entry"),
        "exit_time": _trade_time(raw_trade, "exit"),
        "entry_price": entry_price,
        "exit_price": exit_price,
        "quantity": quantity,
        "notional_inr": EFFECTIVE_TRADE_VALUE_INR,
        "net_pnl_inr": round(net_pnl_inr, 2),
        "net_pnl_pct": round(net_pnl_pct, 4),
        "outcome": outcome,
        "rr_ratio": rr_ratio,
        "realized_r": realized_r,
        "mfe_inr": mfe,
        "mae_inr": mae,
        "matched_alert_name": alert.name if alert else None,
        "matched_alert_id": alert.alert_id if alert else None,
        "rank_score": rank_score,
        "review_notes": notes,
        "raw_trade_json": json.dumps(raw_trade, sort_keys=True),
    }


def calculate_daily_metrics(*, trades: list[dict[str, Any]], candidates: list[dict[str, Any]], alert_rows: list[dict[str, Any]]) -> dict[str, Any]:
    pnls = [float(row.get("net_pnl_inr") or 0.0) for row in trades]
    wins = [value for value in pnls if value > 0]
    losses = [value for value in pnls if value < 0]
    gross_profit = sum(wins)
    gross_loss = abs(sum(losses))
    total_pnl = sum(pnls)
    total_trades = len(trades)
    avg_win = gross_profit / len(wins) if wins else 0.0
    avg_loss = gross_loss / len(losses) if losses else 0.0
    returns = [(value / EFFECTIVE_TRADE_VALUE_INR) * 100.0 for value in pnls]
    avg_return = sum(returns) / len(returns) if returns else 0.0
    std_return = _stddev(returns)
    active_alerts = [row for row in alert_rows if int(row.get("actual_alert_present") or 0) == 1]
    triggered_alerts = [row for row in alert_rows if row.get("alert_trigger_status") == "triggered"]
    return {
        "date_generated_at": utcnow().isoformat(),
        "capital_per_trade_inr": CAPITAL_PER_TRADE_INR,
        "intraday_leverage": INTRADAY_LEVERAGE,
        "effective_trade_value_inr": EFFECTIVE_TRADE_VALUE_INR,
        "total_candidates": len(candidates),
        "accepted_candidates": sum(1 for row in candidates if row.get("accepted_status") == "accepted"),
        "total_alerts_expected": len(alert_rows),
        "active_alerts_found": len(active_alerts),
        "triggered_alerts_logged": len(triggered_alerts),
        "alert_to_trade_conversion_pct": round((total_trades / len(active_alerts)) * 100.0, 2) if active_alerts else 0.0,
        "total_trades": total_trades,
        "long_trades": sum(1 for row in trades if row.get("side") == "long"),
        "short_trades": sum(1 for row in trades if row.get("side") == "short"),
        "net_pnl_inr": round(total_pnl, 2),
        "net_pnl_pct_on_margin": round((total_pnl / CAPITAL_PER_TRADE_INR) * 100.0, 4),
        "net_pnl_pct_on_exposure": round((total_pnl / EFFECTIVE_TRADE_VALUE_INR) * 100.0, 4),
        "win_rate_pct": round((len(wins) / total_trades) * 100.0, 2) if total_trades else 0.0,
        "profit_factor": round(gross_profit / gross_loss, 4) if gross_loss else (round(gross_profit, 4) if gross_profit else 0.0),
        "payoff_ratio": round(avg_win / avg_loss, 4) if avg_loss else 0.0,
        "average_win_inr": round(avg_win, 2),
        "average_loss_inr": round(avg_loss, 2),
        "expectancy_inr": round(total_pnl / total_trades, 2) if total_trades else 0.0,
        "average_r": round(sum(float(row.get("realized_r") or 0.0) for row in trades) / total_trades, 4) if total_trades else 0.0,
        "max_win_inr": round(max(wins), 2) if wins else 0.0,
        "max_loss_inr": round(min(losses), 2) if losses else 0.0,
        "max_drawdown_inr": round(_max_drawdown(pnls), 2),
        "recovery_factor": round(total_pnl / _max_drawdown(pnls), 4) if _max_drawdown(pnls) else 0.0,
        "sqn_score": round((avg_return / std_return) * math.sqrt(total_trades), 4) if std_return and total_trades else 0.0,
        "exposure_count": total_trades,
    }


def write_report_artifacts(
    target_date: date,
    *,
    summary_rows: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
    watchlist_audit: list[dict[str, Any]],
    alert_audit: list[dict[str, Any]],
    trades: list[dict[str, Any]],
    regime_audit: list[dict[str, Any]],
    metrics: dict[str, Any],
    warnings: list[str],
    status: str,
) -> DailyReportArtifacts:
    root = REPORT_ROOT / target_date.isoformat()
    root.mkdir(parents=True, exist_ok=True)
    csv_specs = {
        "summary.csv": summary_rows,
        "candidates.csv": candidates,
        "watchlist_audit.csv": watchlist_audit,
        "alert_audit.csv": alert_audit,
        "trades.csv": trades,
        "regime_audit.csv": regime_audit,
        "metrics.csv": [metrics],
    }
    files: dict[str, Path] = {}
    for name, rows in csv_specs.items():
        path = root / name
        write_csv(path, rows)
        files[name] = path
    report_json = root / "report.json"
    report_json.write_text(
        json.dumps(
            {
                "date": target_date.isoformat(),
                "status": status,
                "metrics": metrics,
                "warnings": warnings,
                "files": {name: str(path) for name, path in files.items()},
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    files["report.json"] = report_json
    summary_md = root / "summary.md"
    summary_md.write_text(render_summary_markdown(target_date, status=status, metrics=metrics, warnings=warnings), encoding="utf-8")
    files["summary.md"] = summary_md
    xlsx = write_xlsx_best_effort(root / "daily_report.xlsx", csv_specs)
    if xlsx:
        files["daily_report.xlsx"] = xlsx
    return DailyReportArtifacts(date=target_date, root=root, files=files, status=status, warnings=warnings)


def upsert_master_exports(target_date: date, *, candidates: list[dict[str, Any]], alert_audit: list[dict[str, Any]], trades: list[dict[str, Any]], metrics: dict[str, Any]) -> None:
    REPORT_ROOT.mkdir(parents=True, exist_ok=True)
    upsert_master_csv(REPORT_ROOT / "master_candidates.csv", candidates, ["date", "slug", "symbol", "received_at"])
    upsert_master_csv(REPORT_ROOT / "master_alert_audit.csv", alert_audit, ["date", "slug", "symbol", "expected_alert_name"])
    upsert_master_csv(REPORT_ROOT / "master_trades.csv", trades, ["date", "slug", "symbol", "side", "trade_number"])
    upsert_master_csv(REPORT_ROOT / "master_daily_metrics.csv", [{**metrics, "date": target_date.isoformat()}], ["date"])


def upsert_master_csv(path: Path, rows: list[dict[str, Any]], key_fields: list[str]) -> None:
    if not rows:
        if not path.exists():
            write_csv(path, [])
        return
    existing = read_csv(path)
    by_key = {_row_key(row, key_fields): row for row in existing}
    for row in rows:
        by_key[_row_key(row, key_fields)] = row
    write_csv(path, list(by_key.values()))


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = sorted({key for row in rows for key in row}) if rows else []
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        if fieldnames:
            writer.writeheader()
            for row in rows:
                writer.writerow({key: row.get(key) for key in fieldnames})


def read_csv(path: Path) -> list[dict[str, Any]]:
    if not path.exists() or path.stat().st_size == 0:
        return []
    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def write_xlsx_best_effort(path: Path, sheets: dict[str, list[dict[str, Any]]]) -> Path | None:
    try:
        import openpyxl  # type: ignore[import-not-found]
    except ModuleNotFoundError:
        bundled = Path("/Users/sajal/.cache/codex-runtimes/codex-primary-runtime/dependencies/python")
        if bundled.exists():
            sys.path.insert(0, str(bundled))
            try:
                import openpyxl  # type: ignore[import-not-found,no-redef]
            except ModuleNotFoundError:
                return None
        else:
            return None
    workbook = openpyxl.Workbook()
    default_sheet = workbook.active
    workbook.remove(default_sheet)
    for name, rows in sheets.items():
        sheet = workbook.create_sheet(title=name.replace(".csv", "")[:31])
        fieldnames = sorted({key for row in rows for key in row}) if rows else []
        if not fieldnames:
            continue
        sheet.append(fieldnames)
        for row in rows:
            sheet.append([row.get(key) for key in fieldnames])
    workbook.save(path)
    return path


def render_summary_markdown(target_date: date, *, status: str, metrics: dict[str, Any], warnings: list[str]) -> str:
    lines = [
        f"# Daily Strategy Report - {target_date.isoformat()}",
        "",
        f"Status: {status}",
        "",
        "| Metric | Value |",
        "| --- | ---: |",
    ]
    for key in (
        "total_candidates",
        "total_alerts_expected",
        "active_alerts_found",
        "total_trades",
        "net_pnl_inr",
        "net_pnl_pct_on_margin",
        "win_rate_pct",
        "profit_factor",
        "payoff_ratio",
        "average_r",
        "sqn_score",
    ):
        lines.append(f"| {key} | {metrics.get(key, '')} |")
    if warnings:
        lines.extend(["", "## Warnings"])
        lines.extend(f"- {warning}" for warning in warnings)
    return "\n".join(lines) + "\n"


def classify_trade_outcome(raw_trade: dict[str, Any], net_pnl_inr: float) -> str:
    text = json.dumps(raw_trade, sort_keys=True).lower()
    if "target" in text or "take profit" in text or "tp" in text:
        return "target_hit"
    if "stop" in text or "sl" in text:
        return "stop_hit"
    if net_pnl_inr != 0:
        return "manual_or_other_exit"
    return "unknown"


def trade_rank_score(*, realized_r: float | None, net_pnl_pct: float, alert_matched: bool, outcome: str) -> float:
    score = (realized_r if realized_r is not None else net_pnl_pct / 2.0) + (1.0 if alert_matched else -1.0)
    if outcome == "target_hit":
        score += 1.0
    if outcome == "stop_hit":
        score -= 1.0
    return round(score, 4)


def trade_review_notes(*, outcome: str, realized_r: float | None, alert_matched: bool, net_pnl_inr: float) -> str:
    parts = []
    parts.append("Alert matched." if alert_matched else "Alert match missing; review alert setup/logs.")
    if outcome == "target_hit":
        parts.append("Trade reached target.")
    elif outcome == "stop_hit":
        parts.append("Trade hit stop loss.")
    else:
        parts.append("Exit reason needs manual review.")
    if realized_r is not None:
        parts.append(f"Realized R={round(realized_r, 2)}.")
    parts.append("Positive contribution." if net_pnl_inr > 0 else "Negative or flat contribution.")
    return " ".join(parts)


def local_date(value: datetime) -> date:
    return value.astimezone(MARKET_TZ).date()


def utcnow() -> datetime:
    return datetime.now(UTC)


def _symbols_to_inspect(records: list[ManagedAlertRecord], watchlists: list[ChartinkWatchlistState]) -> list[dict[str, Any]]:
    config = load_managed_alert_config()
    items: dict[tuple[str, str], dict[str, Any]] = {}
    for state in watchlists:
        variant = config.variants.get(state.slug)
        side = variant.direction if variant else _side_from_slug(state.slug)
        for symbol in state.symbols:
            items[(state.slug, symbol)] = {
                "slug": state.slug,
                "symbol": symbol,
                "side": side,
                "alert_name": managed_alert_name(state.slug, symbol, side),
            }
    for record in records:
        items[(record.slug, record.symbol)] = {
            "slug": record.slug,
            "symbol": record.symbol,
            "side": record.direction,
            "alert_name": record.alert_name,
            "alert_id": record.alert_id,
            "record_status": record.status,
            "record_error": record.last_error,
        }
    return [items[key] for key in sorted(items, key=lambda key: (key[1], key[0]))]


def _find_alert(alerts: list[StrategyAlert], alert_name: str) -> StrategyAlert | None:
    for alert in alerts:
        if alert.name == alert_name or alert.message == alert_name:
            return alert
    return None


def _trade_belongs_to_date(raw_trade: dict[str, Any], target_date: date) -> bool:
    for key in (
        "entry_time",
        "entryTime",
        "entryIso",
        "entry_time_utc",
        "entryTimeUtc",
        "entry_bar_time",
        "entryBarTime",
        "entry_timestamp",
        "entryTimestamp",
        "exit_time",
        "exitTime",
        "exitIso",
        "exit_time_utc",
        "exitTimeUtc",
        "exit_bar_time",
        "exitBarTime",
        "exit_timestamp",
        "exitTimestamp",
        "time",
        "timestamp",
    ):
        parsed = _parse_dt(raw_trade.get(key))
        if parsed and local_date(parsed) == target_date:
            return True
    return False


def _trade_side(raw_trade: dict[str, Any]) -> str | None:
    value = str(raw_trade.get("side") or raw_trade.get("direction") or "").lower()
    if "long" in value:
        return "long"
    if "short" in value:
        return "short"
    return None


def _trade_time(raw_trade: dict[str, Any], prefix: str) -> str | None:
    for key in (
        f"{prefix}_time",
        f"{prefix}Time",
        f"{prefix}Iso",
        f"{prefix}_time_utc",
        f"{prefix}TimeUtc",
        f"{prefix}_bar_time",
        f"{prefix}BarTime",
        f"{prefix}_timestamp",
        f"{prefix}Timestamp",
    ):
        value = raw_trade.get(key)
        if value:
            parsed = _parse_dt(value)
            return _format_dt(parsed) if parsed else str(value)
    return None


def _calculate_realized_r(raw_trade: dict[str, Any], net_pnl_inr: float) -> float | None:
    risk = _number(raw_trade.get("risk_inr") or raw_trade.get("riskAmount") or raw_trade.get("initial_risk_inr"))
    if risk and risk > 0:
        return round(net_pnl_inr / risk, 4)
    mae = _number(raw_trade.get("adverse_excursion_inr") or raw_trade.get("adverseExcursion"))
    if mae and mae > 0:
        return round(net_pnl_inr / mae, 4)
    return None


def _number(value: Any) -> float | None:
    if isinstance(value, (int, float)) and math.isfinite(float(value)):
        return float(value)
    if isinstance(value, str) and value.strip():
        cleaned = value.replace(",", "").replace("%", "").replace("Rs.", "").replace("₹", "").strip()
        try:
            return float(cleaned)
        except ValueError:
            return None
    return None


def _max_drawdown(pnls: list[float]) -> float:
    equity = 0.0
    peak = 0.0
    drawdown = 0.0
    for pnl in pnls:
        equity += pnl
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
    return drawdown


def _stddev(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    mean = sum(values) / len(values)
    return math.sqrt(sum((value - mean) ** 2 for value in values) / (len(values) - 1))


def _row_key(row: dict[str, Any], keys: list[str]) -> tuple[str, ...]:
    return tuple(str(row.get(key, "")) for key in keys)


def _side_from_slug(slug: str) -> str:
    return "short" if "short" in slug else "long"


def _stable_id(*parts: Any) -> str:
    return "|".join(str(part) for part in parts)


def _normalize_report_symbol(symbol: str | None) -> str:
    return (symbol or "").strip().upper().replace(" ", "")


def _format_dt(value: datetime | None) -> str | None:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z") if value else None


def _parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, (int, float)) and math.isfinite(float(value)):
        timestamp = float(value)
        if timestamp > 10_000_000_000:
            timestamp = timestamp / 1000.0
        try:
            return datetime.fromtimestamp(timestamp, tz=UTC)
        except (OSError, OverflowError, ValueError):
            return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    except ValueError:
        return None


def _is_repairable_tradingview_error(error: Exception) -> bool:
    text = f"{type(error).__name__}: {error}".lower()
    return any(
        marker in text
        for marker in (
            "cdp connection failed",
            "fetch failed",
            "timed out",
            "target closed",
            "websocket",
            "tradingview chart data sources unavailable",
            "tradingview load chart service unavailable",
        )
    )


def _strategy_report_trades_dom_script(*, direction: str, strategy_name: str) -> str:
    return f"""
    (function(){{
      try {{
        const direction = {json.dumps(direction.lower())};
        const configuredName = {json.dumps(strategy_name.lower())};
        const api = window.TradingViewApi && window.TradingViewApi._activeChartWidgetWV && window.TradingViewApi._activeChartWidgetWV.value();
        const chart = api && api._chartWidget;
        const sources = chart && chart.model().model().dataSources();
        if (!sources) return {{ error: "TradingView chart data sources unavailable." }};

        const primitive = (value) => value === null || ["string", "number", "boolean"].includes(typeof value);
        const copyPrimitiveFields = (source) => {{
          const out = {{}};
          if (!source || typeof source !== "object") return out;
          Object.keys(source).forEach((key) => {{
            try {{
              const value = source[key];
              if (primitive(value)) out[key] = value;
            }} catch (_) {{}}
          }});
          return out;
        }};
        const readTime = (obj, keys) => {{
          for (const key of keys) {{
            try {{
              const value = obj && obj[key];
              if (primitive(value) && value) return value;
              if (value && typeof value === "object") {{
                if (primitive(value.time)) return value.time;
                if (primitive(value.value)) return value.value;
              }}
            }} catch (_) {{}}
          }}
          return null;
        }};
        const readNumber = (obj, keys) => {{
          for (const key of keys) {{
            try {{
              const value = obj && obj[key];
              if (typeof value === "number" && Number.isFinite(value)) return value;
              if (typeof value === "string" && value.trim()) {{
                const parsed = Number(value.replace(/[,₹%]/g, ""));
                if (Number.isFinite(parsed)) return parsed;
              }}
            }} catch (_) {{}}
          }}
          return null;
        }};
        const normalizeTrade = (trade, index, studyName) => {{
          const row = copyPrimitiveFields(trade);
          row.trade_number = row.trade_number || row.tradeNumber || row.id || String(index + 1);
          row.strategy_name = studyName;
          const entry = trade && typeof trade.e === "object" ? trade.e : null;
          const exit = trade && typeof trade.x === "object" ? trade.x : null;
          const profit = trade && typeof trade.tp === "object" ? trade.tp : null;
          const entryLabel = entry && typeof entry.c === "string" ? entry.c.toLowerCase() : "";
          row.side = row.side || row.direction || (entryLabel.includes("short") ? "short" : entryLabel.includes("long") ? "long" : direction);
          row.entry_time = readTime(trade, ["entry_time", "entryTime", "entryTimeUtc", "entry_bar_time", "entryBarTime", "entry_timestamp", "entryTimestamp", "entryTimeUnix"]) || (entry && entry.tm) || null;
          row.exit_time = readTime(trade, ["exit_time", "exitTime", "exitTimeUtc", "exit_bar_time", "exitBarTime", "exit_timestamp", "exitTimestamp", "exitTimeUnix"]) || (exit && exit.tm) || null;
          row.entry_price = readNumber(trade, ["entry_price", "entryPrice", "entry", "entryAvgPrice", "entryAvg"]) || (entry && typeof entry.p === "number" ? entry.p : null);
          row.exit_price = readNumber(trade, ["exit_price", "exitPrice", "exit", "exitAvgPrice", "exitAvg"]) || (exit && typeof exit.p === "number" ? exit.p : null);
          row.net_pnl_inr = readNumber(trade, ["net_pnl_inr", "netPnl", "netProfit", "profit", "pnl", "closedProfit"]);
          row.net_pnl_pct = readNumber(trade, ["net_pnl_pct", "netPnlPct", "profitPercent", "pnlPercent", "percent"]);
          if (row.net_pnl_pct === null && profit && typeof profit.p === "number") row.net_pnl_pct = Math.abs(profit.p) <= 1 ? profit.p * 100 : profit.p;
          if (profit && typeof profit.v === "number") row.tradingview_profit_value = profit.v;
          row.size = readNumber(trade, ["size", "qty", "quantity", "contracts"]);
          if (row.size === null && typeof trade.q === "number") row.size = trade.q;
          if (exit && typeof exit.c === "string") row.exit_label = exit.c;
          if (exit && typeof exit.tp === "string") row.exit_type = exit.tp;
          try {{ row.raw_keys = Object.keys(trade).join(","); }} catch (_) {{}}
          return row;
        }};

        const matches = [];
        let strategyCount = 0;
        for (let i = 0; i < sources.length; i++) {{
          const source = sources[i];
          let meta = null;
          try {{ meta = source.metaInfo && source.metaInfo(); }} catch (_) {{}}
          const name = String((meta && (meta.description || meta.shortDescription || meta.id || meta.scriptIdPart)) || "");
          const lowerName = name.toLowerCase();
          const isStrategy = !!(source._reportData || source._reportDataBuffer || source.reportData || source.ordersData);
          if (!isStrategy) continue;
          if (!lowerName.includes("liquidity sweep confirm") && !lowerName.includes(configuredName)) continue;
          if (direction === "long" && lowerName.includes("short")) continue;
          if (direction === "short" && lowerName.includes("long")) continue;
          strategyCount += 1;
          let report = source._reportData || source._reportDataBuffer || null;
          try {{ if (!report && source.reportData) report = source.reportData(); }} catch (_) {{}}
          const trades = Array.isArray(report && report.trades) ? report.trades : [];
          trades.forEach((trade, idx) => {{
            const row = normalizeTrade(trade, idx, name);
            if (String(row.side || "").toLowerCase() === direction) matches.push(row);
          }});
        }}
        if (strategyCount === 0) return {{ error: "Expected stock strategy not found on chart for " + direction + ". Load the Stock Live layout with stock long/short studies applied." }};
        return {{ trades: matches, strategy_count: strategyCount }};
      }} catch (error) {{
        return {{ error: error && error.message ? error.message : String(error) }};
      }}
    }})()
    """


def _load_saved_layout_dom_script(layout_name: str) -> str:
    return f"""
    new Promise((resolve) => {{
      try {{
        const target = {json.dumps(layout_name)};
        window.TradingViewApi.getSavedCharts(async (charts) => {{
          try {{
            const list = Array.isArray(charts) ? charts : [];
            const lowered = target.toLowerCase();
            const match = list.find((chart) => String(chart.name || chart.title || "").toLowerCase() === lowered)
              || list.find((chart) => String(chart.name || chart.title || "").toLowerCase().includes(lowered));
            if (!match) {{
              resolve({{ error: "TradingView layout not found: " + target }});
              return;
            }}
            const service = window.TradingViewApi._loadChartService;
            if (!service || typeof service.loadChart !== "function") {{
              resolve({{ error: "TradingView load chart service unavailable." }});
              return;
            }}
            await service.loadChart(match, false, true);
            resolve({{ success: true, name: match.name || match.title, id: match.id || match.chartId, url: match.url || null }});
          }} catch (error) {{
            resolve({{ error: error && error.message ? error.message : String(error) }});
          }}
        }});
      }} catch (error) {{
        resolve({{ error: error && error.message ? error.message : String(error) }});
      }}
      setTimeout(() => resolve({{ error: "TradingView layout load timed out." }}), 10000);
    }})
    """


def _summary_from_run(row: dict[str, Any]) -> DailyReportSummary:
    return DailyReportSummary(
        date=date.fromisoformat(row["date"]),
        status=row["status"],
        root_path=row["root_path"],
        files=json.loads(row["files_json"]),
        metrics=json.loads(row["metrics_json"]),
        warnings=json.loads(row["warnings_json"]),
    )
