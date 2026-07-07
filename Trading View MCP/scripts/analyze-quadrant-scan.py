#!/usr/bin/env python3
"""Quadrant scan analytics engine.

Reads trades.csv, open_trades.csv, symbol_quadrant_status.csv, and
scan_health.json from a scanner run directory and produces daily, quadrant,
symbol, and side-level analytics reports.

Usage:
  python3 scripts/analyze-quadrant-scan.py --run-dir <run_dir>
"""

import argparse
import csv
import json
import os
from datetime import datetime, timezone

import numpy as np
import pandas as pd

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MASTER_DIR = os.path.join(REPO_ROOT, "data", "tradingview_quadrant_scans", "master")

# ─── I/O Helpers ──────────────────────────────────────────────────────────────

def read_csv_safe(filepath):
    if not os.path.exists(filepath) or os.path.getsize(filepath) == 0:
        return pd.DataFrame()
    try:
        return pd.read_csv(filepath)
    except Exception:
        return pd.DataFrame()


def read_json_safe(filepath, default=None):
    if not os.path.exists(filepath):
        return default
    try:
        with open(filepath, "r") as f:
            return json.load(f)
    except Exception:
        return default


def safe_float(val, default=None):
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return default
    try:
        return float(val)
    except (ValueError, TypeError):
        return default


def write_csv_safe(filepath, rows, fieldnames):
    """Always write a CSV with a header row, even if no data rows."""
    if not rows:
        with open(filepath, "w") as f:
            f.write(",".join(fieldnames) + "\n")
        return
    with open(filepath, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


# ─── Metrics ──────────────────────────────────────────────────────────────────

def compute_drawdown_series(equity_curve):
    """Compute drawdown series. A first losing trade creates drawdown from zero."""
    if len(equity_curve) == 0:
        return pd.Series(dtype=float), 0.0

    # Prepend zero baseline so a first losing trade creates drawdown
    ec = pd.concat([pd.Series([0.0]), equity_curve], ignore_index=True)
    running_max = ec.cummax()
    drawdown_full = ec - running_max
    max_dd = abs(drawdown_full.min()) if len(drawdown_full) > 0 else 0.0
    return drawdown_full.iloc[1:].reset_index(drop=True), max_dd


def compute_streaks(wl_series):
    longest_win = 0
    longest_loss = 0
    current_win = 0
    current_loss = 0

    for wl in wl_series:
        if wl == "win":
            current_win += 1
            current_loss = 0
            longest_win = max(longest_win, current_win)
        elif wl == "loss":
            current_loss += 1
            current_win = 0
            longest_loss = max(longest_loss, current_loss)
        else:
            current_win = 0
            current_loss = 0

    return longest_win, longest_loss


def compute_metrics(df, label=""):
    """Compute statistics. INR totals use only rows with real net_pnl_inr."""
    if len(df) == 0:
        return {
            "label": label,
            "total_trades": 0,
            "win_trades": 0,
            "loss_trades": 0,
            "breakeven_trades": 0,
            "net_pnl_inr": 0.0,
            "gross_profit_inr": 0.0,
            "gross_loss_inr": 0.0,
            "win_rate": None,
            "profit_factor": None,
            "payoff_ratio": None,
            "expectancy_inr": None,
            "avg_win_inr": None,
            "avg_loss_inr": None,
            "largest_win_inr": None,
            "largest_loss_inr": None,
            "max_drawdown_inr": 0.0,
            "recovery_factor": None,
            "longest_win_streak": 0,
            "longest_loss_streak": 0,
            "avg_mfe_inr": None,
            "max_mfe_inr": None,
            "avg_mae_inr": None,
            "max_mae_inr": None,
            "avg_mfe_capture_pct": None,
            "avg_pnl_to_mae": None,
            "missing_net_pnl_count": 0,
        }

    # Win/loss counts use win_loss column (includes pct-only classifications)
    wins = df[df["win_loss"] == "win"]
    losses = df[df["win_loss"] == "loss"]
    breakeven = df[df["win_loss"] == "breakeven"]

    win_count = len(wins)
    loss_count = len(losses)
    be_count = len(breakeven)
    total_trades = len(df)

    # INR metrics use only rows with real net_pnl_inr
    has_inr = df["has_net_pnl_inr"] if "has_net_pnl_inr" in df.columns else pd.Series([True] * len(df))
    inr_rows = df[has_inr == True] if "has_net_pnl_inr" in df.columns else df
    missing_count = len(df) - len(inr_rows) if "has_net_pnl_inr" in df.columns else 0

    if len(inr_rows) > 0:
        net_pnl = inr_rows["net_pnl_inr"].apply(safe_float, default=0.0)
        total_net = net_pnl.sum()

        win_pnl = inr_rows[inr_rows["win_loss"] == "win"]["net_pnl_inr"].apply(safe_float, default=0.0)
        loss_pnl = inr_rows[inr_rows["win_loss"] == "loss"]["net_pnl_inr"].apply(safe_float, default=0.0)

        gross_profit = win_pnl.sum()
        gross_loss = abs(loss_pnl.sum())

        win_rate = (win_count / total_trades * 100) if total_trades > 0 else None
        profit_factor = (gross_profit / gross_loss) if gross_loss > 0 else (None if gross_profit == 0 else float("inf"))
        avg_win = win_pnl.mean() if len(win_pnl) > 0 else None
        avg_loss = loss_pnl.mean() if len(loss_pnl) > 0 else None
        payoff_ratio = (avg_win / abs(avg_loss)) if (avg_win is not None and avg_loss is not None and avg_loss != 0) else None

        # Expectancy = average net P&L per trade (all trades, including breakevens as zero)
        expectancy = total_net / total_trades if total_trades > 0 else None

        largest_win = win_pnl.max() if len(win_pnl) > 0 else None
        largest_loss = loss_pnl.min() if len(loss_pnl) > 0 else None

        # Drawdown from net_pnl cumsum with zero baseline
        cum_pnl = net_pnl.cumsum()
        dd_series, max_dd = compute_drawdown_series(cum_pnl)
        recovery_factor = (total_net / max_dd) if max_dd > 0 else (None if total_net <= 0 else float("inf"))
    else:
        total_net = 0.0
        gross_profit = 0.0
        gross_loss = 0.0
        win_rate = (win_count / total_trades * 100) if total_trades > 0 else None
        profit_factor = None
        avg_win = None
        avg_loss = None
        payoff_ratio = None
        expectancy = None
        largest_win = None
        largest_loss = None
        max_dd = 0.0
        recovery_factor = None

    longest_win, longest_loss = compute_streaks(df["win_loss"])

    # MFE/MAE — use absolute adverse excursion magnitude
    mfe_vals = df["favorable_excursion_inr"].apply(safe_float)
    mae_vals = df["adverse_excursion_inr"].apply(safe_float)
    mfe_vals_clean = mfe_vals.dropna()
    mae_vals_clean = mae_vals.dropna()

    avg_mfe = float(mfe_vals_clean.mean()) if len(mfe_vals_clean) > 0 else None
    max_mfe = float(mfe_vals_clean.max()) if len(mfe_vals_clean) > 0 else None
    # MAE magnitude (absolute)
    mae_abs = mae_vals_clean.abs()
    avg_mae = float(mae_abs.mean()) if len(mae_abs) > 0 else None
    max_mae = float(mae_abs.max()) if len(mae_abs) > 0 else None

    mfe_capture = df["mfe_capture_pct"].apply(safe_float)
    mfe_capture_clean = mfe_capture.dropna()
    avg_mfe_capture = float(mfe_capture_clean.mean()) if len(mfe_capture_clean) > 0 else None

    pnl_to_mae = df["pnl_to_mae"].apply(safe_float)
    pnl_to_mae_clean = pnl_to_mae.dropna()
    avg_pnl_to_mae = float(pnl_to_mae_clean.mean()) if len(pnl_to_mae_clean) > 0 else None

    return {
        "label": label,
        "total_trades": total_trades,
        "win_trades": win_count,
        "loss_trades": loss_count,
        "breakeven_trades": be_count,
        "net_pnl_inr": round(total_net, 2),
        "gross_profit_inr": round(gross_profit, 2),
        "gross_loss_inr": round(gross_loss, 2),
        "win_rate": round(win_rate, 2) if win_rate is not None else None,
        "profit_factor": round(profit_factor, 4) if profit_factor is not None and profit_factor != float("inf") else (None if profit_factor is None else "inf"),
        "payoff_ratio": round(payoff_ratio, 4) if payoff_ratio is not None else None,
        "expectancy_inr": round(expectancy, 2) if expectancy is not None else None,
        "avg_win_inr": round(avg_win, 2) if avg_win is not None else None,
        "avg_loss_inr": round(avg_loss, 2) if avg_loss is not None else None,
        "largest_win_inr": round(largest_win, 2) if largest_win is not None else None,
        "largest_loss_inr": round(largest_loss, 2) if largest_loss is not None else None,
        "max_drawdown_inr": round(max_dd, 2),
        "recovery_factor": round(recovery_factor, 4) if recovery_factor is not None and recovery_factor != float("inf") else (None if recovery_factor is None else "inf"),
        "longest_win_streak": int(longest_win),
        "longest_loss_streak": int(longest_loss),
        "avg_mfe_inr": round(avg_mfe, 2) if avg_mfe is not None else None,
        "max_mfe_inr": round(max_mfe, 2) if max_mfe is not None else None,
        "avg_mae_inr": round(avg_mae, 2) if avg_mae is not None else None,
        "max_mae_inr": round(max_mae, 2) if max_mae is not None else None,
        "avg_mfe_capture_pct": round(avg_mfe_capture, 2) if avg_mfe_capture is not None else None,
        "avg_pnl_to_mae": round(avg_pnl_to_mae, 4) if avg_pnl_to_mae is not None else None,
        "missing_net_pnl_count": missing_count,
    }


def compute_group_metrics(trades_df, group_col, group_val):
    sdf = trades_df[trades_df[group_col].astype(str).str.lower() == str(group_val).lower()] if len(trades_df) > 0 else trades_df
    return compute_metrics(sdf, label=str(group_val))


def append_or_update_master(master_path, new_rows, key_fields):
    """Append new rows deduplicating by ALL key_fields together (AND logic)."""
    os.makedirs(os.path.dirname(master_path), exist_ok=True)

    existing = read_csv_safe(master_path)
    new_df = pd.DataFrame(new_rows)

    if len(existing) > 0 and len(new_df) > 0:
        # Composite dedupe: rows match if ALL key_fields match
        for kf in key_fields:
            if kf not in existing.columns or kf not in new_df.columns:
                continue
        # Build composite keys
        available_keys = [kf for kf in key_fields if kf in existing.columns and kf in new_df.columns]
        if available_keys:
            existing_keys = existing[available_keys].astype(str).agg("|".join, axis=1)
            new_keys = new_df[available_keys].astype(str).agg("|".join, axis=1)
            mask = ~new_keys.isin(existing_keys)
            new_df = new_df[mask]

    if len(existing) > 0:
        combined = pd.concat([existing, new_df], ignore_index=True)
    else:
        combined = new_df

    combined.to_csv(master_path, index=False)


def build_summary_md(daily, quadrant_metrics, symbol_metrics, side_metrics, status_df, health, run_dir, scan_date):
    lines = []
    lines.append("# Quadrant Scan Analytics")
    lines.append("")

    lines.append(f"- **Scan date:** {scan_date}")
    lines.append(f"- **Run dir:** {run_dir}")
    if health:
        lines.append(f"- **Stop reason:** {health.get('stopReason', 'N/A')}")
    lines.append(f"- **Total trades:** {daily['total_trades']}")
    lines.append(f"- **Wins:** {daily['win_trades']} | **Losses:** {daily['loss_trades']} | **Breakeven:** {daily['breakeven_trades']}")
    lines.append(f"- **Win rate:** {daily['win_rate']}%")
    lines.append(f"- **Net P&L (INR rows only):** {daily['net_pnl_inr']} INR")
    lines.append(f"- **Missing INR rows:** {daily.get('missing_net_pnl_count', 0)}")
    lines.append(f"- **Profit factor:** {daily['profit_factor']}")
    lines.append(f"- **Expectancy:** {daily.get('expectancy_inr', 'N/A')} INR/trade")
    lines.append(f"- **Max drawdown:** {daily['max_drawdown_inr']} INR")
    lines.append("")

    lines.append("## Quadrant Metrics")
    lines.append("")
    q_headers = ["Quadrant", "Trades", "Wins", "Losses", "Win%", "Net P&L", "PF", "Avg Win", "Avg Loss", "Max DD"]
    lines.append("| " + " | ".join(q_headers) + " |")
    lines.append("|" + "|".join(["---"] * len(q_headers)) + "|")
    for qm in quadrant_metrics:
        lines.append(
            f"| {qm['label']} | {qm['total_trades']} | {qm['win_trades']} | {qm['loss_trades']} | "
            f"{qm['win_rate']} | {qm['net_pnl_inr']} | {qm['profit_factor']} | "
            f"{qm['avg_win_inr']} | {qm['avg_loss_inr']} | {qm['max_drawdown_inr']} |"
        )
    lines.append("")

    lines.append("## Symbol Metrics")
    lines.append("")
    s_headers = ["Symbol", "Trades", "Wins", "Losses", "Win%", "Net P&L"]
    lines.append("| " + " | ".join(s_headers) + " |")
    lines.append("|" + "|".join(["---"] * len(s_headers)) + "|")
    for sm in symbol_metrics:
        lines.append(
            f"| {sm['label']} | {sm['total_trades']} | {sm['win_trades']} | {sm['loss_trades']} | "
            f"{sm['win_rate']} | {sm['net_pnl_inr']} |"
        )
    lines.append("")

    lines.append("## Side Metrics")
    lines.append("")
    side_headers = ["Side", "Trades", "Wins", "Losses", "Win%", "Net P&L", "PF"]
    lines.append("| " + " | ".join(side_headers) + " |")
    lines.append("|" + "|".join(["---"] * len(side_headers)) + "|")
    for sm in side_metrics:
        lines.append(
            f"| {sm['label']} | {sm['total_trades']} | {sm['win_trades']} | {sm['loss_trades']} | "
            f"{sm['win_rate']} | {sm['net_pnl_inr']} | {sm['profit_factor']} |"
        )
    lines.append("")

    if len(status_df) > 0:
        no_trade = len(status_df[status_df["status"] == "no_trade"])
        open_trades = len(status_df[status_df["status"] == "open_trades"])
        closed = len(status_df[status_df["status"] == "closed_trades"])
        manual_review = len(status_df[status_df["status"] == "needs_manual_review"])
        missing_report = len(status_df[status_df["status"] == "missing_report"])
        lines.append("## Status Summary")
        lines.append(f"- Closed trades quadrants: {closed}")
        lines.append(f"- Open trades quadrants: {open_trades}")
        lines.append(f"- No-trade quadrants: {no_trade}")
        lines.append(f"- Needs manual review: {manual_review}")
        lines.append(f"- Missing report: {missing_report}")

    return "\n".join(lines)


# ─── Main ─────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Quadrant scan analytics")
    parser.add_argument("--run-dir", required=True, help="Path to scan run directory")
    args = parser.parse_args()

    run_dir = args.run_dir
    run_id = os.path.basename(run_dir)
    analytics_dir = os.path.join(run_dir, "analytics")
    os.makedirs(analytics_dir, exist_ok=True)

    trades_csv = os.path.join(run_dir, "trades.csv")
    open_trades_csv = os.path.join(run_dir, "open_trades.csv")
    status_csv = os.path.join(run_dir, "symbol_quadrant_status.csv")
    health_json = os.path.join(run_dir, "scan_health.json")

    trades_df = read_csv_safe(trades_csv)
    open_df = read_csv_safe(open_trades_csv)
    status_df = read_csv_safe(status_csv)
    health = read_json_safe(health_json, {})
    scan_date = health.get("date", os.path.basename(os.path.dirname(run_dir)))

    # Normalize bool columns (CSV roundtrip converts bools to strings/numbers)
    for col in ["has_net_pnl_inr", "has_mfe_mae"]:
        if col in trades_df.columns:
            trades_df[col] = trades_df[col].apply(
                lambda x: str(x).lower() in ("true", "1", "1.0", "yes") if pd.notna(x) else False
            )

    # --- Always write enriched trades CSV (even if zero-trade) ---
    enriched_fields = ["symbol", "quadrant", "strategy_name", "trade_number", "side",
                       "entry_time", "exit_time", "duration_minutes", "entry_price", "exit_price",
                       "size", "notional", "net_pnl_inr", "net_pnl_pct", "cumulative_pnl_inr",
                       "cumulative_pnl_pct", "favorable_excursion_inr", "favorable_excursion_pct",
                       "adverse_excursion_inr", "adverse_excursion_pct", "mfe_capture_pct",
                       "pnl_to_mae", "win_loss", "move_pct", "entry_label", "exit_label",
                       "pnl_source", "has_net_pnl_inr", "has_mfe_mae", "extraction_warning"]
    if len(trades_df) > 0:
        # Ensure numeric columns
        for col in ["net_pnl_inr", "net_pnl_pct", "favorable_excursion_inr", "favorable_excursion_pct",
                     "adverse_excursion_inr", "adverse_excursion_pct", "cumulative_pnl_inr",
                     "cumulative_pnl_pct", "mfe_capture_pct", "pnl_to_mae", "duration_minutes",
                     "entry_price", "exit_price", "size"]:
            if col in trades_df.columns:
                trades_df[col] = trades_df[col].apply(safe_float)

        trades_df.to_csv(os.path.join(analytics_dir, "trade_enriched.csv"), index=False)
    else:
        write_csv_safe(os.path.join(analytics_dir, "trade_enriched.csv"), [], enriched_fields)

    # --- Status counts ---
    no_trade_count = 0
    missing_report_count = 0
    if len(status_df) > 0:
        no_trade_count = len(status_df[status_df["status"] == "no_trade"])
        missing_report_count = len(status_df[status_df["status"] == "missing_report"])

    # --- Daily metrics ---
    daily = compute_metrics(trades_df, label="daily")
    daily["scan_date"] = scan_date
    daily["run_id"] = run_id
    daily["open_trades_count"] = len(open_df)
    daily["no_trade_quadrant_count"] = no_trade_count
    daily["missing_report_count"] = missing_report_count

    daily_fields = ["label", "total_trades", "win_trades", "loss_trades", "breakeven_trades",
                    "net_pnl_inr", "gross_profit_inr", "gross_loss_inr", "win_rate", "profit_factor",
                    "payoff_ratio", "expectancy_inr", "avg_win_inr", "avg_loss_inr",
                    "largest_win_inr", "largest_loss_inr", "max_drawdown_inr", "recovery_factor",
                    "longest_win_streak", "longest_loss_streak", "avg_mfe_inr", "max_mfe_inr",
                    "avg_mae_inr", "max_mae_inr", "avg_mfe_capture_pct", "avg_pnl_to_mae",
                    "missing_net_pnl_count", "open_trades_count", "no_trade_quadrant_count",
                    "missing_report_count", "scan_date", "run_id"]
    write_csv_safe(os.path.join(analytics_dir, "daily_metrics.csv"), [daily], daily_fields)

    # --- Quadrant metrics ---
    quadrants = ["Q1", "Q2", "Q3", "Q4"]
    quadrant_metrics = []
    for q in quadrants:
        qm = compute_group_metrics(trades_df, "quadrant", q)
        q_opens = len(open_df[open_df["quadrant"].astype(str) == q]) if len(open_df) > 0 else 0
        q_status = status_df[status_df["quadrant"] == q] if len(status_df) > 0 else pd.DataFrame()
        q_no_trade = len(q_status[q_status["status"] == "no_trade"]) if len(q_status) > 0 else 0
        qm["open_trades_count"] = q_opens
        qm["no_trade_count"] = q_no_trade
        qm["scan_date"] = scan_date
        qm["run_id"] = run_id
        quadrant_metrics.append(qm)

    quadrant_fields = list(daily_fields)
    quadrant_fields.extend(["scan_date", "run_id", "open_trades_count", "no_trade_count"])
    quadrant_fields = list(dict.fromkeys(quadrant_fields))  # dedupe order
    write_csv_safe(os.path.join(analytics_dir, "quadrant_metrics.csv"),
                   quadrant_metrics if quadrant_metrics else [],
                   quadrant_fields if quadrant_metrics else ["label", "total_trades"])

    # --- Symbol metrics ---
    symbols = sorted(trades_df["symbol"].unique()) if len(trades_df) > 0 and "symbol" in trades_df.columns else []
    symbol_metrics = []
    for s in symbols:
        sm = compute_group_metrics(trades_df, "symbol", s)
        sm["scan_date"] = scan_date
        sm["run_id"] = run_id
        symbol_metrics.append(sm)
    symbol_fields = list(daily_fields)
    write_csv_safe(os.path.join(analytics_dir, "symbol_metrics.csv"),
                   symbol_metrics if symbol_metrics else [],
                   symbol_fields if symbol_metrics else ["label", "total_trades"])

    # --- Side metrics ---
    side_metrics = []
    for side in ["long", "short"]:
        sm = compute_group_metrics(trades_df, "side", side)
        sm["scan_date"] = scan_date
        sm["run_id"] = run_id
        side_metrics.append(sm)
    side_fields = list(daily_fields)
    write_csv_safe(os.path.join(analytics_dir, "side_metrics.csv"),
                   side_metrics if side_metrics else [],
                   side_fields if side_metrics else ["label", "total_trades"])

    # --- Equity curve (always output, even zero-trade) ---
    equity_fields = ["trade_index", "net_pnl_inr", "cumulative_pnl_inr", "symbol", "quadrant", "win_loss"]
    if len(trades_df) > 0:
        equity_rows = []
        cumsum = 0.0
        for i, row in trades_df.iterrows():
            pnl = safe_float(row.get("net_pnl_inr"), 0.0)
            cumsum += pnl
            equity_rows.append({
                "trade_index": i + 1,
                "net_pnl_inr": pnl,
                "cumulative_pnl_inr": round(cumsum, 2),
                "symbol": str(row.get("symbol", "")),
                "quadrant": str(row.get("quadrant", "")),
                "win_loss": str(row.get("win_loss", "")),
            })
        write_csv_safe(os.path.join(analytics_dir, "equity_curve.csv"), equity_rows, equity_fields)

        # Drawdown curve
        if equity_rows:
            ec = pd.Series([r["cumulative_pnl_inr"] for r in equity_rows])
            dd, _ = compute_drawdown_series(ec)
            dd_rows = [{"trade_index": i + 1, "drawdown_inr": round(float(d), 2)} for i, d in enumerate(dd)]
            write_csv_safe(os.path.join(analytics_dir, "drawdown_curve.csv"), dd_rows,
                           ["trade_index", "drawdown_inr"])
        else:
            write_csv_safe(os.path.join(analytics_dir, "drawdown_curve.csv"), [],
                           ["trade_index", "drawdown_inr"])
    else:
        write_csv_safe(os.path.join(analytics_dir, "equity_curve.csv"), [], equity_fields)
        write_csv_safe(os.path.join(analytics_dir, "drawdown_curve.csv"), [],
                       ["trade_index", "drawdown_inr"])

    # --- Report JSON ---
    report = {
        "scan_date": scan_date,
        "run_id": run_id,
        "daily": daily,
        "quadrant_metrics": quadrant_metrics,
        "symbol_metrics": symbol_metrics,
        "side_metrics": side_metrics,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
    with open(os.path.join(analytics_dir, "report.json"), "w") as f:
        json.dump(report, f, indent=2, default=str)

    # --- Summary markdown ---
    summary_md = build_summary_md(daily, quadrant_metrics, symbol_metrics, side_metrics,
                                    status_df, health, run_dir, scan_date)
    with open(os.path.join(analytics_dir, "summary.md"), "w") as f:
        f.write(summary_md + "\n")

    # --- Master exports (composite dedupe) ---
    os.makedirs(MASTER_DIR, exist_ok=True)

    if len(trades_df) > 0:
        master_trades_path = os.path.join(MASTER_DIR, "master_trades.csv")
        trade_rows = trades_df.to_dict(orient="records")
        for tr in trade_rows:
            tr["scan_date"] = scan_date
            tr["run_id"] = run_id
        append_or_update_master(
            master_trades_path,
            trade_rows,
            key_fields=["scan_date", "run_id", "symbol", "quadrant", "trade_number", "entry_time", "exit_time"],
        )

    master_daily_path = os.path.join(MASTER_DIR, "master_daily_metrics.csv")
    daily_row = dict(daily)
    append_or_update_master(master_daily_path, [daily_row],
                            key_fields=["scan_date", "run_id"])

    master_quadrant_path = os.path.join(MASTER_DIR, "master_quadrant_metrics.csv")
    append_or_update_master(master_quadrant_path, quadrant_metrics,
                            key_fields=["scan_date", "run_id", "label"])

    print(json.dumps({
        "success": True,
        "total_trades": daily["total_trades"],
        "win_rate": daily["win_rate"],
        "net_pnl_inr": daily["net_pnl_inr"],
        "profit_factor": daily["profit_factor"],
        "expectancy_inr": daily.get("expectancy_inr"),
        "max_drawdown_inr": daily["max_drawdown_inr"],
        "missing_net_pnl_count": daily.get("missing_net_pnl_count", 0),
        "analytics_dir": analytics_dir,
    }, indent=2))


if __name__ == "__main__":
    main()
