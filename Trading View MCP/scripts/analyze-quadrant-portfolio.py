#!/usr/bin/env python3
"""Multi-day quadrant portfolio analyzer.

Reads FINAL_RUNS.json and all selected run directories to produce a consolidated
backtest insight report with executive quadrant recommendations, data-quality
flags, CSVs, report.md, and dashboard.html.

Usage:
  python3 scripts/analyze-quadrant-portfolio.py \
    --manifest /path/to/FINAL_RUNS.json \
    --include strict_final,repair_merged,completed_needs_repair \
    --out-dir /path/to/output

Or all defaults:
  python3 scripts/analyze-quadrant-portfolio.py
"""

import argparse
import csv
import json
import math
import os
import sys
import textwrap
from datetime import datetime, timezone
from itertools import combinations, permutations

import numpy as np
import pandas as pd

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_MANIFEST = os.path.join(REPO_ROOT, "data", "tradingview_quadrant_scans", "FINAL_RUNS.json")
DEFAULT_INSIGHTS_DIR = os.path.join(REPO_ROOT, "data", "tradingview_quadrant_scans", "insights")

QUADRANTS = ["Q1", "Q2", "Q3", "Q4"]
WEEKDAY_MAP = {0: "Mon", 1: "Tue", 2: "Wed", 3: "Thu", 4: "Fri", 5: "Sat", 6: "Sun"}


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
        with open(filepath, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def safe_float(val, default=None):
    if val is None:
        return default
    try:
        if isinstance(val, pd.Series):
            return float(val.iloc[0]) if len(val) > 0 else default
        f = float(val)
        if np.isnan(f):
            return default
        return f
    except (ValueError, TypeError, IndexError):
        return default


def normalize_bool(series):
    return series.apply(lambda x: str(x).lower() in ("true", "1", "1.0", "yes") if pd.notna(x) else False)


def derive_exit_type(exit_label):
    if pd.isna(exit_label):
        return "unknown"
    el = str(exit_label).strip()
    if "EOD" in el.upper():
        return "eod"
    if "Long Exit" in el or "Short Exit" in el:
        return "trailing_sl"
    return "unknown"


def make_week_id(d):
    return d.strftime("%Y-W%W")


def load_manifest(manifest_path):
    return read_json_safe(manifest_path, {})


def load_trades_from_run(run_dir, scan_date, run_id):
    df = read_csv_safe(os.path.join(run_dir, "trades.csv"))
    if len(df) == 0:
        return df
    df["scan_date"] = scan_date
    df["run_id"] = run_id
    if "has_net_pnl_inr" in df.columns:
        df["has_net_pnl_inr"] = normalize_bool(df["has_net_pnl_inr"])
    if "has_mfe_mae" in df.columns:
        df["has_mfe_mae"] = normalize_bool(df["has_mfe_mae"])
    for col in ["net_pnl_inr", "net_pnl_pct", "favorable_excursion_inr", "favorable_excursion_pct",
                "adverse_excursion_inr", "adverse_excursion_pct", "cumulative_pnl_inr",
                "cumulative_pnl_pct", "mfe_capture_pct", "pnl_to_mae", "move_pct",
                "duration_minutes", "entry_price", "exit_price", "size"]:
        if col in df.columns:
            df[col] = df[col].apply(safe_float)
    return df


def load_verification_from_run(run_dir, scan_date, run_id):
    df = read_csv_safe(os.path.join(run_dir, "verification_status.csv"))
    if len(df) == 0:
        df = read_csv_safe(os.path.join(run_dir, "symbol_quadrant_status.csv"))
    if len(df) > 0:
        df["scan_date"] = scan_date
        df["run_id"] = run_id
    return df


def load_certification_from_run(run_dir):
    return read_json_safe(os.path.join(run_dir, "run_certification.json"), {})


def build_effective_dataset(manifest):
    all_trades = []
    all_verification = []
    data_quality_log = []

    full_manifest = dict(manifest)

    # 1. strict_final
    for date_key, entry in full_manifest.get("final_runs", {}).items():
        run_dir = entry["run_dir"]
        trades = load_trades_from_run(run_dir, date_key, entry["run_name"])
        verification = load_verification_from_run(run_dir, date_key, entry["run_name"])
        cert = load_certification_from_run(run_dir)
        cert_count = entry.get("validation", {}).get("certified_count", 0)
        failed_count = entry.get("validation", {}).get("failed_count", 0)
        planned = entry.get("planned_symbol_count", 0)

        if len(trades) > 0:
            trades["data_quality"] = "strict_final"
            all_trades.append(trades)
        if len(verification) > 0:
            verification["data_quality"] = "strict_final"
            all_verification.append(verification)

        data_quality_log.append({
            "date": date_key,
            "run_id": entry["run_name"],
            "data_quality": "strict_final",
            "trade_count": len(trades),
            "certified_count": cert_count,
            "failed_count": failed_count,
            "planned_symbols": planned,
            "failed_quadrants": "",
        })

    # 2. repair_merged (base + patch)
    repair_bases = manifest.get("repair_base_runs", {})
    repair_patches = manifest.get("repair_patch_runs", {})
    for date_key in set(list(repair_bases.keys()) + list(repair_patches.keys())):
        base_entry = repair_bases.get(date_key, {})
        patch_entry = repair_patches.get(date_key, {})

        base_dir = base_entry.get("run_dir", "")
        base_trades = pd.DataFrame()
        base_verification = pd.DataFrame()
        if base_dir:
            base_trades = load_trades_from_run(base_dir, date_key, base_entry.get("run_name", ""))
            base_verification = load_verification_from_run(base_dir, date_key, base_entry.get("run_name", ""))

        patch_dir = patch_entry.get("run_dir", "")
        patch_trades = pd.DataFrame()
        patch_verification = pd.DataFrame()
        if patch_dir:
            patch_trades = load_trades_from_run(patch_dir, date_key, patch_entry.get("run_name", ""))
            patch_verification = load_verification_from_run(patch_dir, date_key, patch_entry.get("run_name", ""))

        # Merge strategy: base is primary, patch overrides verification for overlapping (symbol, quadrant)
        merged_trades = base_trades.copy()
        if len(patch_trades) > 0 and len(base_trades) > 0:
            key_cols = ["symbol", "quadrant", "trade_number", "entry_time", "exit_time"]
            available = [c for c in key_cols if c in base_trades.columns and c in patch_trades.columns]
            if available:
                base_keys = base_trades[available].astype(str).agg("|".join, axis=1)
                patch_keys = patch_trades[available].astype(str).agg("|".join, axis=1)
                new_trades = patch_trades[~patch_keys.isin(base_keys)]
                merged_trades = pd.concat([base_trades, new_trades], ignore_index=True)
        elif len(patch_trades) > 0:
            merged_trades = patch_trades
        elif len(base_trades) > 0:
            merged_trades = base_trades

        merged_verification = base_verification.copy()
        if len(patch_verification) > 0 and len(base_verification) > 0:
            key_cols = ["symbol", "quadrant"]
            available = [c for c in key_cols if c in base_verification.columns and c in patch_verification.columns]
            if available:
                b_keys = base_verification[available].astype(str).agg("|".join, axis=1)
                p_keys = patch_verification[available].astype(str).agg("|".join, axis=1)
                new_patch = patch_verification[~p_keys.isin(b_keys)]
                merged_verification = pd.concat([base_verification, new_patch], ignore_index=True)
        elif len(patch_verification) > 0:
            merged_verification = patch_verification

        if len(merged_trades) > 0:
            merged_trades["data_quality"] = "repair_merged"
            all_trades.append(merged_trades)

        cert_count = 0
        failed_count = 0
        planned = 0
        base_cert_count = base_entry.get("validation", {}).get("certified_count", 0)
        base_fail = base_entry.get("validation", {}).get("failed_count", 0)
        patch_cert = patch_entry.get("validation", {}).get("certified_count", 0)
        planned = base_entry.get("planned_symbol_count", patch_entry.get("planned_symbol_count", 0))

        if merged_verification.shape[0] > 0:
            merged_verification["data_quality"] = "repair_merged"
            all_verification.append(merged_verification)
            if "certification_status" in merged_verification.columns:
                cert_count = len(merged_verification[merged_verification["certification_status"] == "certified_closed"])
                failed_count = len(merged_verification[merged_verification["certification_status"].apply(
                    lambda x: str(x) not in ("certified_closed", "certified_no_trade")
                )])

        data_quality_log.append({
            "date": date_key,
            "run_id": base_entry.get("run_name", "") + " | " + patch_entry.get("run_name", ""),
            "data_quality": "repair_merged",
            "trade_count": len(merged_trades),
            "certified_count": cert_count,
            "failed_count": failed_count,
            "planned_symbols": planned,
            "failed_quadrants": "",
        })

    # 3. completed_needs_repair
    for date_key, entry in full_manifest.get("completed_needs_repair_runs", {}).items():
        run_dir = entry.get("path", "")
        if not run_dir:
            continue
        run_name = os.path.basename(run_dir)
        trades = load_trades_from_run(run_dir, date_key, run_name)
        verification = load_verification_from_run(run_dir, date_key, run_name)
        cert = load_certification_from_run(run_dir)
        planned = entry.get("planned_symbols", 0)
        failed_quads = entry.get("failed_quadrants", [])

        if len(trades) > 0:
            trades["data_quality"] = "completed_needs_repair"
            all_trades.append(trades)
        if len(verification) > 0:
            verification["data_quality"] = "completed_needs_repair"
            all_verification.append(verification)

        data_quality_log.append({
            "date": date_key,
            "run_id": run_name,
            "data_quality": "completed_needs_repair",
            "trade_count": len(trades),
            "certified_count": cert.get("certified_count", 0),
            "failed_count": cert.get("failed_count", 0),
            "planned_symbols": planned,
            "failed_quadrants": ", ".join(failed_quads) if failed_quads else "",
        })

    if not all_trades:
        return pd.DataFrame(), pd.DataFrame(), pd.DataFrame()

    import warnings
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=FutureWarning)
        combined_trades = pd.concat([df for df in all_trades if len(df) > 0], ignore_index=True)

    # Derive exit_type
    if "exit_type" not in combined_trades.columns:
        if "exit_label" in combined_trades.columns:
            combined_trades["exit_type"] = combined_trades["exit_label"].apply(derive_exit_type)
        else:
            combined_trades["exit_type"] = "unknown"
    else:
        missing_mask = combined_trades["exit_type"].isna() | (combined_trades["exit_type"].astype(str).str.strip() == "")
        if missing_mask.any() and "exit_label" in combined_trades.columns:
            derived = combined_trades.loc[missing_mask, "exit_label"].apply(derive_exit_type)
            combined_trades["exit_type"] = combined_trades["exit_type"].astype(str)
            combined_trades.loc[missing_mask, "exit_type"] = derived.astype(str).values

    # Derived columns
    combined_trades["scan_date_dt"] = pd.to_datetime(combined_trades["scan_date"], errors="coerce")
    combined_trades["day_of_week"] = combined_trades["scan_date_dt"].dt.dayofweek.map(WEEKDAY_MAP)
    combined_trades["week_id"] = combined_trades["scan_date_dt"].apply(
        lambda d: make_week_id(d) if pd.notna(d) else ""
    )
    combined_trades["pnl_pct_effective"] = net_pnl_pct_series(combined_trades)

    combined_verification = pd.concat(all_verification, ignore_index=True) if all_verification else pd.DataFrame()

    data_quality_df = pd.DataFrame(data_quality_log)
    # Deduplicate by date keeping the "best" quality
    if len(data_quality_df) > 0:
        q_priority = {"strict_final": 1, "repair_merged": 2, "completed_needs_repair": 3}
        data_quality_df["_qp"] = data_quality_df["data_quality"].map(q_priority).fillna(99)
        data_quality_df = data_quality_df.sort_values("_qp").drop_duplicates("date", keep="first").drop(columns=["_qp"])
        data_quality_df = data_quality_df.sort_values("date").reset_index(drop=True)

    return combined_trades, combined_verification, data_quality_df


# ─── Metrics engine ───────────────────────────────────────────────────────────

def compute_drawdown_series(equity_curve):
    if len(equity_curve) == 0:
        return pd.Series(dtype=float), 0.0
    ec = pd.concat([pd.Series([0.0]), pd.Series(equity_curve)], ignore_index=True)
    running_max = ec.cummax()
    dd = ec - running_max
    max_dd = abs(dd.min()) if len(dd) > 0 else 0.0
    return dd.iloc[1:].reset_index(drop=True), max_dd


def net_pnl_pct_series(df):
    if len(df) == 0:
        return pd.Series(dtype=float)
    vals = pd.Series([np.nan] * len(df), index=df.index, dtype="float64")
    if "move_pct" in df.columns:
        move_vals = df["move_pct"].apply(safe_float)
        vals = vals.fillna(move_vals * 100.0)
    if "net_pnl_pct" in df.columns:
        vals = vals.fillna(df["net_pnl_pct"].apply(safe_float))
    return vals.fillna(0.0)


def compute_streaks(wl_series):
    longest_win = 0
    longest_loss = 0
    cur_win = 0
    cur_loss = 0
    for wl in wl_series:
        if str(wl) == "win":
            cur_win += 1
            cur_loss = 0
            longest_win = max(longest_win, cur_win)
        elif str(wl) == "loss":
            cur_loss += 1
            cur_win = 0
            longest_loss = max(longest_loss, cur_loss)
        else:
            cur_win = 0
            cur_loss = 0
    return longest_win, longest_loss


def compute_metrics(df, label="", pnl_col="net_pnl_inr"):
    if len(df) == 0:
        return {
            "label": label,
            "total_trades": 0, "win_trades": 0, "loss_trades": 0, "breakeven_trades": 0,
            "net_pnl_inr": 0.0, "gross_profit_inr": 0.0, "gross_loss_inr": 0.0,
            "win_rate": None, "profit_factor": None, "payoff_ratio": None,
            "expectancy_inr": None, "avg_win_inr": None, "avg_loss_inr": None,
            "largest_win_inr": None, "largest_loss_inr": None,
            "max_drawdown_inr": 0.0, "recovery_factor": None,
            "longest_win_streak": 0, "longest_loss_streak": 0,
            "avg_mfe_inr": None, "max_mfe_inr": None,
            "avg_mae_inr": None, "max_mae_inr": None,
            "net_pnl_pct": 0.0, "gross_profit_pct": 0.0, "gross_loss_pct": 0.0,
            "profit_factor_pct": None, "payoff_ratio_pct": None,
            "expectancy_pct": None, "avg_win_pct": None, "avg_loss_pct": None,
            "largest_win_pct": None, "largest_loss_pct": None,
            "max_drawdown_pct": 0.0, "recovery_factor_pct": None,
            "avg_mfe_pct": None, "max_mfe_pct": None,
            "avg_mae_pct": None, "max_mae_pct": None,
            "mfe_mae_pct_ratio": None,
            "avg_mfe_capture_pct": None, "avg_pnl_to_mae": None,
            "avg_move_pct": None, "median_move_pct": None,
            "mfe_mae_ratio": None,
            "avg_duration_minutes": None,
        }

    wins = df[df["win_loss"] == "win"]
    losses = df[df["win_loss"] == "loss"]
    breakeven = df[df["win_loss"].eq("breakeven")]
    win_count = len(wins)
    loss_count = len(losses)
    be_count = len(breakeven)
    total_trades = len(df)

    net_pnl_vals = df[pnl_col].apply(safe_float, default=0.0)
    total_net = net_pnl_vals.sum()
    net_pct_vals = net_pnl_pct_series(df)
    total_net_pct = net_pct_vals.sum()

    win_pnl = wins[pnl_col].apply(safe_float, default=0.0) if len(wins) > 0 else pd.Series([0.0])
    loss_pnl = losses[pnl_col].apply(safe_float, default=0.0) if len(losses) > 0 else pd.Series([0.0])
    gross_profit = win_pnl.sum()
    gross_loss = abs(loss_pnl.sum())

    win_pct = net_pct_vals.loc[wins.index] if len(wins) > 0 else pd.Series([0.0])
    loss_pct = net_pct_vals.loc[losses.index] if len(losses) > 0 else pd.Series([0.0])
    gross_profit_pct = win_pct.sum()
    gross_loss_pct = abs(loss_pct.sum())

    win_rate = (win_count / total_trades * 100) if total_trades > 0 else None
    profit_factor = (gross_profit / gross_loss) if gross_loss > 0 else (None if gross_profit == 0 else float("inf"))
    profit_factor_pct = (gross_profit_pct / gross_loss_pct) if gross_loss_pct > 0 else (None if gross_profit_pct == 0 else float("inf"))
    avg_win = win_pnl.mean() if len(win_pnl) > 0 else None
    avg_loss = loss_pnl.mean() if len(loss_pnl) > 0 else None
    avg_win_pct = win_pct.mean() if len(win_pct) > 0 else None
    avg_loss_pct = loss_pct.mean() if len(loss_pct) > 0 else None
    payoff_ratio = (avg_win / abs(avg_loss)) if (avg_win is not None and avg_loss is not None and avg_loss != 0) else None
    payoff_ratio_pct = (avg_win_pct / abs(avg_loss_pct)) if (avg_win_pct is not None and avg_loss_pct is not None and avg_loss_pct != 0) else None
    expectancy = total_net / total_trades if total_trades > 0 else None
    expectancy_pct = total_net_pct / total_trades if total_trades > 0 else None
    largest_win = win_pnl.max() if len(win_pnl) > 0 else None
    largest_loss = loss_pnl.min() if len(loss_pnl) > 0 else None
    largest_win_pct = win_pct.max() if len(win_pct) > 0 else None
    largest_loss_pct = loss_pct.min() if len(loss_pct) > 0 else None

    cum_pnl = net_pnl_vals.cumsum()
    dd_series, max_dd = compute_drawdown_series(cum_pnl)
    recovery_factor = (total_net / max_dd) if max_dd > 0 else (None if total_net <= 0 else float("inf"))
    pct_dd_series, max_dd_pct = compute_drawdown_series(net_pct_vals.cumsum())
    recovery_factor_pct = (total_net_pct / max_dd_pct) if max_dd_pct > 0 else (None if total_net_pct <= 0 else float("inf"))

    longest_win, longest_loss = compute_streaks(df["win_loss"])

    mfe_vals = df["favorable_excursion_inr"].apply(safe_float).dropna()
    mae_vals = df["adverse_excursion_inr"].apply(safe_float).dropna()
    avg_mfe = float(mfe_vals.mean()) if len(mfe_vals) > 0 else None
    max_mfe = float(mfe_vals.max()) if len(mfe_vals) > 0 else None
    mae_abs = mae_vals.abs()
    avg_mae = float(mae_abs.mean()) if len(mae_abs) > 0 else None
    max_mae = float(mae_abs.max()) if len(mae_abs) > 0 else None

    mfe_pct_vals = df["favorable_excursion_pct"].apply(safe_float).dropna() if "favorable_excursion_pct" in df.columns else pd.Series(dtype=float)
    mae_pct_vals = df["adverse_excursion_pct"].apply(safe_float).dropna() if "adverse_excursion_pct" in df.columns else pd.Series(dtype=float)
    avg_mfe_pct = float(mfe_pct_vals.mean()) if len(mfe_pct_vals) > 0 else None
    max_mfe_pct = float(mfe_pct_vals.max()) if len(mfe_pct_vals) > 0 else None
    mae_pct_abs = mae_pct_vals.abs()
    avg_mae_pct = float(mae_pct_abs.mean()) if len(mae_pct_abs) > 0 else None
    max_mae_pct = float(mae_pct_abs.max()) if len(mae_pct_abs) > 0 else None

    mfe_cap = df["mfe_capture_pct"].apply(safe_float).dropna()
    avg_mfe_cap = float(mfe_cap.mean()) if len(mfe_cap) > 0 else None

    p2m = df["pnl_to_mae"].apply(safe_float).dropna()
    avg_p2m = float(p2m.mean()) if len(p2m) > 0 else None

    move_pcts = df["move_pct"].apply(safe_float).dropna()
    avg_move = float(move_pcts.mean()) if len(move_pcts) > 0 else None
    median_move = float(move_pcts.median()) if len(move_pcts) > 0 else None

    mfe_mae_ratio = None
    if avg_mfe is not None and avg_mae is not None and avg_mae > 0:
        mfe_mae_ratio = round(avg_mfe / avg_mae, 4)
    mfe_mae_pct_ratio = None
    if avg_mfe_pct is not None and avg_mae_pct is not None and avg_mae_pct > 0:
        mfe_mae_pct_ratio = round(avg_mfe_pct / avg_mae_pct, 4)

    duration_mins = df["duration_minutes"].apply(safe_float).dropna()
    avg_dur = float(duration_mins.mean()) if len(duration_mins) > 0 else None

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
        "net_pnl_pct": round(total_net_pct, 4),
        "gross_profit_pct": round(gross_profit_pct, 4),
        "gross_loss_pct": round(gross_loss_pct, 4),
        "profit_factor_pct": round(profit_factor_pct, 4) if profit_factor_pct is not None and profit_factor_pct != float("inf") else (None if profit_factor_pct is None else "inf"),
        "payoff_ratio_pct": round(payoff_ratio_pct, 4) if payoff_ratio_pct is not None else None,
        "expectancy_pct": round(expectancy_pct, 4) if expectancy_pct is not None else None,
        "avg_win_pct": round(avg_win_pct, 4) if avg_win_pct is not None else None,
        "avg_loss_pct": round(avg_loss_pct, 4) if avg_loss_pct is not None else None,
        "largest_win_pct": round(largest_win_pct, 4) if largest_win_pct is not None else None,
        "largest_loss_pct": round(largest_loss_pct, 4) if largest_loss_pct is not None else None,
        "max_drawdown_pct": round(max_dd_pct, 4),
        "recovery_factor_pct": round(recovery_factor_pct, 4) if recovery_factor_pct is not None and recovery_factor_pct != float("inf") else (None if recovery_factor_pct is None else "inf"),
        "avg_mfe_pct": round(avg_mfe_pct, 4) if avg_mfe_pct is not None else None,
        "max_mfe_pct": round(max_mfe_pct, 4) if max_mfe_pct is not None else None,
        "avg_mae_pct": round(avg_mae_pct, 4) if avg_mae_pct is not None else None,
        "max_mae_pct": round(max_mae_pct, 4) if max_mae_pct is not None else None,
        "mfe_mae_pct_ratio": mfe_mae_pct_ratio,
        "avg_mfe_capture_pct": round(avg_mfe_cap, 2) if avg_mfe_cap is not None else None,
        "avg_pnl_to_mae": round(avg_p2m, 4) if avg_p2m is not None else None,
        "avg_move_pct": round(avg_move, 6) if avg_move is not None else None,
        "median_move_pct": round(median_move, 6) if median_move is not None else None,
        "mfe_mae_ratio": mfe_mae_ratio,
        "avg_duration_minutes": round(avg_dur, 2) if avg_dur is not None else None,
    }


def compute_quadrant_reliability(trades_df, verification_df, data_quality_df):
    if len(verification_df) == 0:
        return pd.DataFrame()

    vdf = verification_df.copy()
    rows = []
    for q in QUADRANTS:
        qv = vdf[vdf["quadrant"].astype(str) == q] if "quadrant" in vdf.columns else pd.DataFrame()
        total = len(qv)
        certified_closed = 0
        certified_no_trade = 0
        failed = 0
        if "certification_status" in qv.columns:
            certified_closed = len(qv[qv["certification_status"] == "certified_closed"])
            certified_no_trade = len(qv[qv["certification_status"] == "certified_no_trade"])
            failed = total - certified_closed - certified_no_trade

        qt_trades = trades_df[trades_df["quadrant"].astype(str) == q] if len(trades_df) > 0 and "quadrant" in trades_df.columns else pd.DataFrame()
        trade_count = len(qt_trades)
        dates_traded = qt_trades["scan_date"].nunique() if len(qt_trades) > 0 else 0
        dates_total = trades_df["scan_date"].nunique() if len(trades_df) > 0 else 0
        trade_frequency = trade_count / dates_total if dates_total > 0 else 0

        # days profitable
        if len(qt_trades) > 0 and "scan_date" in qt_trades.columns:
            qtp = qt_trades.copy()
            qtp["_effective_pnl_pct"] = net_pnl_pct_series(qtp)
            daily_pnl = qtp.groupby("scan_date")["_effective_pnl_pct"].sum()
            if isinstance(daily_pnl, (pd.Series, np.ndarray)):
                days_profitable = int((daily_pnl > 0).sum())
            else:
                days_profitable = 1 if float(daily_pnl) > 0 else 0
            profitable_days_pct = (days_profitable / dates_traded * 100) if dates_traded > 0 else None
        else:
            days_profitable = 0
            profitable_days_pct = None

        # weeks profitable
        if len(qt_trades) > 0 and "week_id" in qt_trades.columns:
            qtp = qt_trades.copy()
            qtp["_effective_pnl_pct"] = net_pnl_pct_series(qtp)
            weekly_pnl = qtp.groupby("week_id")["_effective_pnl_pct"].sum()
            if isinstance(weekly_pnl, pd.Series):
                weeks_profitable = int((weekly_pnl > 0).sum())
                weeks_traded = len(weekly_pnl)
            else:
                weeks_profitable = 1 if float(weekly_pnl) > 0 else 0
                weeks_traded = 1
            profitable_weeks_pct = (weeks_profitable / weeks_traded * 100) if weeks_traded > 0 else None
        else:
            weeks_profitable = 0
            profitable_weeks_pct = None

        rows.append({
            "quadrant": q,
            "certified_closed": certified_closed,
            "certified_no_trade": certified_no_trade,
            "failed_quadrant_count": failed,
            "total_quadrant_count": total,
            "failure_rate_pct": round(failed / total * 100, 2) if total > 0 else None,
            "no_trade_rate_pct": round(certified_no_trade / total * 100, 2) if total > 0 else None,
            "trade_frequency_per_day": round(trade_frequency, 2),
            "days_traded": dates_traded,
            "days_profitable": int(days_profitable),
            "profitable_days_pct": round(profitable_days_pct, 2) if profitable_days_pct is not None else None,
            "weeks_traded": int(weeks_traded) if weeks_profitable is not None else None,
            "weeks_profitable": int(weeks_profitable) if weeks_profitable is not None else None,
            "profitable_weeks_pct": round(profitable_weeks_pct, 2) if profitable_weeks_pct is not None else None,
        })
    return pd.DataFrame(rows)


# ─── Quadrant decision rules ──────────────────────────────────────────────────

def decide_quadrant(row, trades_df):
    label = "ignore"
    reasons = []

    q = row.get("quadrant", row.get("label", ""))
    qt = trades_df[trades_df["quadrant"].astype(str) == q] if len(trades_df) > 0 and "quadrant" in trades_df.columns else pd.DataFrame()

    net_pnl = safe_float(row.get("net_pnl_pct"), safe_float(row.get("net_pnl_inr"), 0))
    expectancy = safe_float(row.get("expectancy_pct"), safe_float(row.get("expectancy_inr"), -99))
    pf_val = row.get("profit_factor_pct", row.get("profit_factor"))
    pf = float(pf_val) if pf_val is not None and pf_val != "inf" and pf_val != float("inf") else None
    recovery_val = row.get("recovery_factor_pct", row.get("recovery_factor"))
    rec_f = float(recovery_val) if recovery_val is not None and recovery_val != "inf" and recovery_val != float("inf") else None
    trade_count = safe_float(row.get("total_trades"), 0)
    win_rate = safe_float(row.get("win_rate"), 0)
    profitable_pct = safe_float(row.get("profitable_days_pct"), 0)
    failure_rate = safe_float(row.get("failure_rate_pct"), 0)

    severe_quality = False
    if failure_rate is not None and failure_rate > 20:
        severe_quality = True
        reasons.append(f"severe data quality (failure rate {failure_rate:.1f}%)")

    if pf is not None and pf >= 1.25 and rec_f is not None and rec_f > 1 and trade_count >= 20 and expectancy > 0:
        if not severe_quality and profitable_pct is not None and profitable_pct >= 50:
            label = "choose"
        elif severe_quality:
            label = "ignore"
            if "severe data quality" not in reasons:
                reasons.append("severe data quality")
        else:
            label = "watch"
            if profitable_pct is not None and profitable_pct < 50:
                reasons.append(f"profitable on only {profitable_pct:.1f}% of traded dates")
            if severe_quality:
                reasons.append("data quality issues")
    elif net_pnl > 0 and pf is not None and pf >= 1.0 and trade_count > 0:
        if severe_quality:
            label = "ignore"
            reasons.append(f"severe data quality (failure rate {failure_rate:.1f}%)")
        else:
            if trade_count < 20:
                reasons.append(f"low sample size ({int(trade_count)} trades)")
            if rec_f is not None and rec_f < 1:
                reasons.append(f"recovery factor {rec_f:.4f} < 1")
            if pf is not None and pf < 1.25:
                reasons.append(f"profit factor {pf:.4f} < 1.25")
            label = "watch"
    else:
        reasons.append(f"profit factor {pf}, net P&L {net_pnl}%")
        if severe_quality:
            reasons.append(f"data quality failure rate {failure_rate:.1f}%")

    return label, "; ".join(reasons) if reasons else ""


# ─── Report generators ────────────────────────────────────────────────────────

def build_report_md(overall, by_day, by_week, quadrant_summary, quadrant_by_day, quadrant_by_week,
                    side_summary, exit_type_summary, symbol_summary, tod_summary,
                    reliability_df, decision_ranking, trades_df, data_quality_df,
                    quadrant_side_summary, trades_by_day_quadrant):
    lines = []
    lines.append("# Quadrant Backtest Insight Report")
    lines.append("")
    lines.append(f"Generated: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}")
    lines.append("")

    # Executive recommendation
    lines.append("## Executive Recommendation")
    lines.append("")
    if len(decision_ranking) > 0:
        for _, dr in decision_ranking.iterrows():
            lines.append(f"### {dr.get('quadrant', '')} - **{dr.get('decision', 'ignore').upper()}** {dr.get('decision', '')}")
            lines.append(f"- Net P&L: {dr.get('net_pnl_pct', 0)}%")
            lines.append(f"- Profit Factor: {dr.get('profit_factor_pct', dr.get('profit_factor', 'N/A'))}")
            lines.append(f"- Risk:Reward: {dr.get('payoff_ratio_pct', dr.get('payoff_ratio', 'N/A'))}")
            lines.append(f"- Expectancy: {dr.get('expectancy_pct', 'N/A')}%/trade")
            lines.append(f"- Win Rate: {dr.get('win_rate', 'N/A')}%")
            lines.append(f"- Trades: {dr.get('total_trades', 0)}")
            lines.append(f"- Recovery Factor: {dr.get('recovery_factor_pct', dr.get('recovery_factor', 'N/A'))}")
            if dr.get('decision_reasons'):
                lines.append(f"- Reasons: {dr['decision_reasons']}")
            lines.append("")
    else:
        lines.append("No data available for decision ranking.")

    lines.append("---")
    lines.append("")

    # Overall stats
    lines.append("## Overall Portfolio Metrics")
    lines.append("")
    o = overall
    lines.append(f"| Metric | Value |")
    lines.append(f"|---|---|")
    lines.append(f"| Total Trades | {o.get('total_trades', 0)} |")
    lines.append(f"| Wins / Losses / BE | {o.get('win_trades', 0)} / {o.get('loss_trades', 0)} / {o.get('breakeven_trades', 0)} |")
    lines.append(f"| Win Rate | {o.get('win_rate', 'N/A')}% |")
    lines.append(f"| Net P&L | {o.get('net_pnl_pct', 0)}% |")
    lines.append(f"| Profit Factor | {o.get('profit_factor_pct', o.get('profit_factor', 'N/A'))} |")
    lines.append(f"| Risk:Reward | {o.get('payoff_ratio_pct', o.get('payoff_ratio', 'N/A'))} |")
    lines.append(f"| Expectancy | {o.get('expectancy_pct', 'N/A')}%/trade |")
    lines.append(f"| Avg Win / Avg Loss | {o.get('avg_win_pct', 'N/A')}% / {o.get('avg_loss_pct', 'N/A')}% |")
    lines.append(f"| Payoff Ratio | {o.get('payoff_ratio_pct', o.get('payoff_ratio', 'N/A'))} |")
    lines.append(f"| Max Drawdown | {o.get('max_drawdown_pct', 0)}% |")
    lines.append(f"| Recovery Factor | {o.get('recovery_factor_pct', o.get('recovery_factor', 'N/A'))} |")
    lines.append(f"| Longest Win Streak | {o.get('longest_win_streak', 0)} |")
    lines.append(f"| Longest Loss Streak | {o.get('longest_loss_streak', 0)} |")
    lines.append(f"| MFE/MAE Ratio | {o.get('mfe_mae_ratio', 'N/A')} |")
    lines.append(f"| Avg Duration | {o.get('avg_duration_minutes', 'N/A')} mins |")
    lines.append("")

    # Quadrant ranking
    lines.append("## Quadrant Performance")
    lines.append("")
    q_headers = ["Quadrant", "Decision", "Trades", "Win%", "Net P&L %", "PF", "R:R", "Exp.%", "Recovery", "Max DD %", "Long T/P&L%", "Short T/P&L%"]
    lines.append("| " + " | ".join(q_headers) + " |")
    lines.append("|" + "|".join(["---"] * len(q_headers)) + "|")
    for _, r in decision_ranking.iterrows():
        lines.append(
            f"| {r.get('quadrant', '')} | {r.get('decision', '')} | {r.get('total_trades', 0)} | "
            f"{r.get('win_rate', '')} | {r.get('net_pnl_pct', '')} | {r.get('profit_factor_pct', r.get('profit_factor', ''))} | "
            f"{r.get('payoff_ratio_pct', r.get('payoff_ratio', ''))} | {r.get('expectancy_pct', '')} | "
            f"{r.get('recovery_factor_pct', r.get('recovery_factor', ''))} | {r.get('max_drawdown_pct', '')} | "
            f"{r.get('long_trades', 0)} / {r.get('long_net_pnl_pct', 0)} | {r.get('short_trades', 0)} / {r.get('short_net_pnl_pct', 0)} |"
        )
    lines.append("")

    # Daily P&L
    lines.append("## Daily Summary")
    lines.append("")
    if len(by_day) > 0:
        dh = ["Date", "Day", "Quality", "Trades", "Wins", "Losses", "Win%", "Net P&L %"]
        lines.append("| " + " | ".join(dh) + " |")
        lines.append("|" + "|".join(["---"] * len(dh)) + "|")
        for _, r in by_day.iterrows():
            lines.append(
                f"| {r.get('date', '')} | {r.get('day_of_week', '')} | {r.get('data_quality', '')} | "
                f"{r.get('total_trades', '')} | {r.get('win_trades', '')} | {r.get('loss_trades', '')} | "
                f"{r.get('win_rate', '')} | {r.get('net_pnl_pct', '')} |"
            )
        lines.append("")

    lines.append("## Daily Trades by Quadrant")
    lines.append("")
    if len(quadrant_by_day) > 0:
        dh = ["Date", "Quadrant", "Trades", "Wins", "Losses", "Win%", "Net P&L %"]
        lines.append("| " + " | ".join(dh) + " |")
        lines.append("|" + "|".join(["---"] * len(dh)) + "|")
        qbd_nonzero = quadrant_by_day[quadrant_by_day["total_trades"] > 0] if "total_trades" in quadrant_by_day.columns else quadrant_by_day
        for _, r in qbd_nonzero.iterrows():
            lines.append(
                f"| {r.get('date', '')} | {r.get('quadrant', '')} | {r.get('total_trades', '')} | "
                f"{r.get('win_trades', '')} | {r.get('loss_trades', '')} | {r.get('win_rate', '')} | {r.get('net_pnl_pct', '')} |"
            )
        lines.append("")

    lines.append("## Quadrant Long/Short Breakdown")
    lines.append("")
    if len(quadrant_side_summary) > 0:
        sh = ["Quadrant", "Side", "Trades", "Wins", "Losses", "Win%", "Net P&L %", "PF", "R:R", "Expectancy %"]
        lines.append("| " + " | ".join(sh) + " |")
        lines.append("|" + "|".join(["---"] * len(sh)) + "|")
        for _, r in quadrant_side_summary.iterrows():
            lines.append(
                f"| {r.get('quadrant', '')} | {r.get('side', '')} | {r.get('total_trades', '')} | "
                f"{r.get('win_trades', '')} | {r.get('loss_trades', '')} | {r.get('win_rate', '')} | "
                f"{r.get('net_pnl_pct', '')} | {r.get('profit_factor_pct', r.get('profit_factor', ''))} | "
                f"{r.get('payoff_ratio_pct', r.get('payoff_ratio', ''))} | {r.get('expectancy_pct', '')} |"
            )
        lines.append("")

    lines.append("## Trade List by Day and Quadrant")
    lines.append("")
    lines.append("Full trade-level list is exported to `trades_by_day_quadrant.csv`; the same rows are also shown in the dashboard.")
    lines.append("")

    # Data quality
    lines.append("## Data Quality Log")
    lines.append("")
    if len(data_quality_df) > 0:
        qh = ["Date", "Data Quality", "Trades", "Certified", "Failed", "Failed Quadrants"]
        lines.append("| " + " | ".join(qh) + " |")
        lines.append("|" + "|".join(["---"] * len(qh)) + "|")
        for _, r in data_quality_df.iterrows():
            lines.append(
                f"| {r.get('date', '')} | {r.get('data_quality', '')} | {r.get('trade_count', '')} | "
                f"{r.get('certified_count', '')} | {r.get('failed_count', '')} | {r.get('failed_quadrants', '')} |"
            )
        lines.append("")

    # Side
    lines.append("## Side Analysis")
    lines.append("")
    if len(side_summary) > 0:
        sh = ["Side", "Trades", "Wins", "Losses", "Win%", "Net P&L %", "PF", "Expectancy %"]
        lines.append("| " + " | ".join(sh) + " |")
        lines.append("|" + "|".join(["---"] * len(sh)) + "|")
        for _, r in side_summary.iterrows():
            lines.append(
                f"| {r.get('label', '')} | {r.get('total_trades', '')} | {r.get('win_trades', '')} | "
                f"{r.get('loss_trades', '')} | {r.get('win_rate', '')} | {r.get('net_pnl_pct', '')} | "
                f"{r.get('profit_factor_pct', r.get('profit_factor', ''))} | {r.get('expectancy_pct', '')} |"
            )
        lines.append("")

    # Exit type
    lines.append("## Exit Type Analysis")
    lines.append("")
    if len(exit_type_summary) > 0:
        eh = ["Exit Type", "Trades", "Wins", "Losses", "Win%", "Net P&L %", "PF", "Expectancy %"]
        lines.append("| " + " | ".join(eh) + " |")
        lines.append("|" + "|".join(["---"] * len(eh)) + "|")
        for _, r in exit_type_summary.iterrows():
            lines.append(
                f"| {r.get('label', '')} | {r.get('total_trades', '')} | {r.get('win_trades', '')} | "
                f"{r.get('loss_trades', '')} | {r.get('win_rate', '')} | {r.get('net_pnl_pct', '')} | "
                f"{r.get('profit_factor_pct', r.get('profit_factor', ''))} | {r.get('expectancy_pct', '')} |"
            )
        lines.append("")

    # Quadrant details
    lines.append("## Quadrant Details")
    lines.append("")
    for q in QUADRANTS:
        q_row = quadrant_summary[quadrant_summary["label"].astype(str) == q] if len(quadrant_summary) > 0 else pd.DataFrame()
        if len(q_row) > 0:
            r = q_row.iloc[0]
            lines.append(f"### {q}")
            lines.append(f"- Trades: {r.get('total_trades', 0)} | Win%: {r.get('win_rate', 'N/A')}% | Net P&L: {r.get('net_pnl_pct', 0)}%")
            lines.append(f"- PF: {r.get('profit_factor_pct', r.get('profit_factor', 'N/A'))} | Expectancy: {r.get('expectancy_pct', 'N/A')}% | Max DD: {r.get('max_drawdown_pct', 0)}%")
            lines.append(f"- Recovery: {r.get('recovery_factor_pct', r.get('recovery_factor', 'N/A'))} | Payoff: {r.get('payoff_ratio_pct', r.get('payoff_ratio', 'N/A'))} | MFE/MAE: {r.get('mfe_mae_pct_ratio', r.get('mfe_mae_ratio', 'N/A'))}")
            rel = reliability_df[reliability_df["quadrant"].astype(str) == q] if len(reliability_df) > 0 else pd.DataFrame()
            if len(rel) > 0:
                rl = rel.iloc[0]
                lines.append(f"- Reliability: cert_closed={rl.get('certified_closed', 0)}, "
                             f"cert_no_trade={rl.get('certified_no_trade', 0)}, "
                             f"failed={rl.get('failed_quadrant_count', 0)}, "
                             f"profitable_days={rl.get('profitable_days_pct', 'N/A')}%")
            lines.append("")

    lines.append("---")
    lines.append("*Report generated by analyze-quadrant-portfolio.py*")
    return "\n".join(lines)


def build_dashboard_html(overall, by_day, by_week, quadrant_summary, quadrant_by_day, quadrant_by_week,
                         side_summary, exit_type_summary, symbol_summary, reliability_df,
                         decision_ranking, trades_df, data_quality_df,
                         quadrant_side_summary, trades_by_day_quadrant):
    def fmt(val, decimals=2):
        if val is None:
            return "N/A"
        if isinstance(val, float):
            return f"{val:.{decimals}f}"
        return str(val)

    def color_pnl(val):
        if val is None:
            return ""
        try:
            v = float(val)
            if v > 0:
                return f'<span style="color:#22c55e">{v:+.2f}</span>'
            elif v < 0:
                return f'<span style="color:#ef4444">{v:+.2f}</span>'
            return str(v)
        except (ValueError, TypeError):
            return str(val)

    def color_pct(val):
        if val is None or (isinstance(val, float) and np.isnan(val)):
            return "N/A"
        rendered = color_pnl(val)
        if rendered.startswith("<span"):
            return rendered.replace("</span>", "%</span>")
        return f"{rendered}%"

    html = []
    html.append("""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Quadrant Backtest Insight Dashboard</title>
<style>
body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; margin: 20px; background: #0f172a; color: #e2e8f0; }
h1, h2, h3 { color: #f8fafc; }
table { border-collapse: collapse; width: 100%; margin-bottom: 24px; font-size: 13px; }
th, td { border: 1px solid #334155; padding: 6px 10px; text-align: right; }
th { background: #1e293b; color: #94a3b8; font-weight: 600; }
tr:nth-child(even) { background: #1e293b; }
.badge-choose { display: inline-block; background: #166534; color: #4ade80; padding: 2px 8px; border-radius: 4px; font-weight: 700; }
.badge-watch { display: inline-block; background: #854d0e; color: #fbbf24; padding: 2px 8px; border-radius: 4px; font-weight: 700; }
.badge-ignore { display: inline-block; background: #7f1d1d; color: #fca5a5; padding: 2px 8px; border-radius: 4px; font-weight: 700; }
.heatmap-cell { width: 64px; height: 32px; text-align: center; line-height: 32px; font-size: 11px; border-radius: 3px; color: #fff; }
.panel { background: #1e293b; border: 1px solid #334155; border-radius: 8px; padding: 16px; margin-bottom: 24px; }
.warning { background: #451a03; border-left: 4px solid #f59e0b; padding: 8px 12px; margin: 4px 0; border-radius: 4px; font-size: 12px; }
.section { display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 16px; }
</style>
</head>
<body>
<h1>Quadrant Backtest Insight Dashboard</h1>
""")

    html.append(f'<p>Generated: {datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")}</p>')

    # Executive recommendation
    html.append('<div class="panel"><h2>Executive Recommendation</h2>')
    for _, dr in decision_ranking.iterrows():
        dec = dr.get("decision", "ignore")
        dec_class = f"badge-{dec}"
        html.append(f'<p><strong>{dr.get("quadrant", "")}</strong> '
                    f'<span class="{dec_class}">{dec.upper()}</span> '
                    f'P&L: {color_pct(dr.get("net_pnl_pct"))} | '
                    f'PF: {fmt(dr.get("profit_factor_pct", dr.get("profit_factor")))} | '
                    f'Trades: {dr.get("total_trades", 0)} | '
                    f'Win%: {fmt(dr.get("win_rate"))}%</p>')
        if dr.get("decision_reasons"):
            html.append(f'<p><small>{dr["decision_reasons"]}</small></p>')
    html.append("</div>")

    # Quadrant ranking table
    html.append('<div class="panel"><h2>Quadrant Ranking</h2><table><thead><tr>')
    for col in ["Quadrant", "Decision", "Trades", "Wins", "Losses", "Win%", "Net P&L %", "PF", "R:R", "Expectancy %", "Recovery", "Max DD %", "Long T/P&L%", "Short T/P&L%"]:
        html.append(f"<th>{col}</th>")
    html.append("</tr></thead><tbody>")
    for _, r in decision_ranking.iterrows():
        dec = r.get("decision", "ignore")
        html.append('<tr>')
        html.append(f'<td>{r.get("quadrant", "")}</td>')
        html.append(f'<td><span class="badge-{dec}">{dec.upper()}</span></td>')
        html.append(f'<td>{r.get("total_trades", 0)}</td>')
        html.append(f'<td>{r.get("win_trades", "")}</td>')
        html.append(f'<td>{r.get("loss_trades", "")}</td>')
        html.append(f'<td>{fmt(r.get("win_rate"))}%</td>')
        html.append(f'<td>{color_pct(r.get("net_pnl_pct"))}</td>')
        html.append(f'<td>{fmt(r.get("profit_factor_pct", r.get("profit_factor")))}</td>')
        html.append(f'<td>{fmt(r.get("payoff_ratio_pct", r.get("payoff_ratio")))}</td>')
        html.append(f'<td>{fmt(r.get("expectancy_pct"))}%</td>')
        html.append(f'<td>{fmt(r.get("recovery_factor_pct", r.get("recovery_factor")))}</td>')
        html.append(f'<td>{fmt(r.get("max_drawdown_pct"))}%</td>')
        html.append(f'<td>{r.get("long_trades", 0)} / {fmt(r.get("long_net_pnl_pct", 0))}%</td>')
        html.append(f'<td>{r.get("short_trades", 0)} / {fmt(r.get("short_net_pnl_pct", 0))}%</td>')
        html.append("</tr>")
    html.append("</tbody></table></div>")

    # Cumulative stats box
    o = overall
    html.append('<div class="panel"><h2>Portfolio Overview</h2><div class="section">')
    html.append(f'<div><strong>Total Trades:</strong> {o.get("total_trades", 0)}</div>')
    html.append(f'<div><strong>Net P&L:</strong> {color_pct(o.get("net_pnl_pct"))}</div>')
    html.append(f'<div><strong>Win Rate:</strong> {fmt(o.get("win_rate"))}%</div>')
    html.append(f'<div><strong>Profit Factor:</strong> {fmt(o.get("profit_factor_pct", o.get("profit_factor")))}</div>')
    html.append(f'<div><strong>Risk:Reward:</strong> {fmt(o.get("payoff_ratio_pct", o.get("payoff_ratio")))}</div>')
    html.append(f'<div><strong>Expectancy:</strong> {fmt(o.get("expectancy_pct"))}%/trade</div>')
    html.append(f'<div><strong>Recovery Factor:</strong> {fmt(o.get("recovery_factor_pct", o.get("recovery_factor")))}</div>')
    html.append(f'<div><strong>Avg Win/Loss:</strong> {fmt(o.get("avg_win_pct"))}% / {fmt(o.get("avg_loss_pct"))}%</div>')
    html.append(f'<div><strong>Max DD:</strong> {fmt(o.get("max_drawdown_pct"))}%</div>')
    html.append("</div></div>")

    # Daily P&L heatmap by quadrant
    html.append('<div class="panel"><h2>Daily P&L by Quadrant</h2><table><thead><tr><th>Date</th>')
    for q in QUADRANTS:
        html.append(f"<th>{q}</th>")
    html.append("<th>Total</th></tr></thead><tbody>")
    all_dates = sorted(trades_df["scan_date"].unique()) if len(trades_df) > 0 else []
    for d in all_dates:
        html.append(f"<tr><td>{d}</td>")
        day_total = 0.0
        for q in QUADRANTS:
            qd = trades_df[(trades_df["scan_date"] == d) & (trades_df["quadrant"].astype(str) == q)]
            if len(qd) > 0:
                qpnl = float(net_pnl_pct_series(qd).sum())
            else:
                qpnl = 0.0
            day_total += qpnl
            bg = "#22c55e44" if qpnl > 0 else ("#ef444444" if qpnl < 0 else "#64748b44")
            html.append(f'<td style="background:{bg};text-align:center;">{qpnl:+.2f}%</td>')
        html.append(f'<td style="font-weight:bold;text-align:center;">{color_pct(day_total)}</td>')
        html.append("</tr>")
    html.append("</tbody></table></div>")

    # Daily trades by quadrant
    html.append('<div class="panel"><h2>Daily Trades by Quadrant</h2><table><thead><tr>')
    for col in ["Date", "Quadrant", "Trades", "Wins", "Losses", "Win%", "Net P&L %"]:
        html.append(f"<th>{col}</th>")
    html.append("</tr></thead><tbody>")
    qbd_nonzero = quadrant_by_day[quadrant_by_day["total_trades"] > 0] if len(quadrant_by_day) > 0 and "total_trades" in quadrant_by_day.columns else pd.DataFrame()
    for _, r in qbd_nonzero.iterrows():
        html.append(f'<tr><td>{r.get("date","")}</td><td>{r.get("quadrant","")}</td>'
                    f'<td>{r.get("total_trades","")}</td><td>{r.get("win_trades","")}</td>'
                    f'<td>{r.get("loss_trades","")}</td><td>{fmt(r.get("win_rate"))}%</td>'
                    f'<td>{color_pct(r.get("net_pnl_pct"))}</td></tr>')
    html.append("</tbody></table></div>")

    # Quadrant long/short breakdown
    html.append('<div class="panel"><h2>Quadrant Long/Short Breakdown</h2><table><thead><tr>')
    for col in ["Quadrant", "Side", "Trades", "Wins", "Losses", "Win%", "Net P&L %", "PF", "R:R", "Expectancy %"]:
        html.append(f"<th>{col}</th>")
    html.append("</tr></thead><tbody>")
    for _, r in quadrant_side_summary.iterrows():
        html.append(f'<tr><td>{r.get("quadrant","")}</td><td>{r.get("side","")}</td>'
                    f'<td>{r.get("total_trades","")}</td><td>{r.get("win_trades","")}</td>'
                    f'<td>{r.get("loss_trades","")}</td><td>{fmt(r.get("win_rate"))}%</td>'
                    f'<td>{color_pct(r.get("net_pnl_pct"))}</td>'
                    f'<td>{fmt(r.get("profit_factor_pct", r.get("profit_factor")))}</td>'
                    f'<td>{fmt(r.get("payoff_ratio_pct", r.get("payoff_ratio")))}</td>'
                    f'<td>{fmt(r.get("expectancy_pct"))}%</td></tr>')
    html.append("</tbody></table></div>")

    # Weekly heatmap
    html.append('<div class="panel"><h2>Weekly P&L by Quadrant</h2><table><thead><tr><th>Week</th>')
    for q in QUADRANTS:
        html.append(f"<th>{q}</th>")
    html.append("<th>Total</th></tr></thead><tbody>")
    all_weeks = sorted(trades_df["week_id"].unique()) if len(trades_df) > 0 and "week_id" in trades_df.columns else []
    for w in all_weeks:
        html.append(f"<tr><td>{w}</td>")
        week_total = 0.0
        for q in QUADRANTS:
            qw = trades_df[(trades_df["week_id"] == w) & (trades_df["quadrant"].astype(str) == q)]
            if len(qw) > 0:
                qpnl = float(net_pnl_pct_series(qw).sum())
            else:
                qpnl = 0.0
            week_total += qpnl
            bg = "#22c55e44" if qpnl > 0 else ("#ef444444" if qpnl < 0 else "#64748b44")
            html.append(f'<td style="background:{bg};text-align:center;">{qpnl:+.2f}%</td>')
        html.append(f'<td style="font-weight:bold;text-align:center;">{color_pct(week_total)}</td>')
        html.append("</tr>")
    html.append("</tbody></table></div>")

    # Full trade list
    html.append('<div class="panel"><h2>Trade List by Day and Quadrant</h2><table><thead><tr>')
    for col in ["Date", "Quadrant", "#", "Symbol", "Side", "Entry", "Exit", "Exit Type", "Result", "P/L %"]:
        html.append(f"<th>{col}</th>")
    html.append("</tr></thead><tbody>")
    for _, r in trades_by_day_quadrant.iterrows():
        html.append(f'<tr><td>{r.get("scan_date","")}</td><td>{r.get("quadrant","")}</td>'
                    f'<td>{r.get("trade_in_day_quadrant","")}</td><td>{r.get("symbol","")}</td>'
                    f'<td>{r.get("side","")}</td><td>{r.get("entry_time","")}</td>'
                    f'<td>{r.get("exit_time","")}</td><td>{r.get("exit_type","")}</td>'
                    f'<td>{r.get("win_loss","")}</td><td>{color_pct(r.get("pnl_pct"))}</td></tr>')
    html.append("</tbody></table></div>")

    # Side analysis
    html.append('<div class="panel"><h2>Side & Exit Type Analysis</h2>')
    html.append('<h3>By Side</h3><table><thead><tr>')
    for col in ["Side", "Trades", "Wins", "Losses", "Win%", "Net P&L %", "PF", "Expectancy %"]:
        html.append(f"<th>{col}</th>")
    html.append("</tr></thead><tbody>")
    for _, r in side_summary.iterrows():
        html.append(f'<tr><td>{r.get("label","")}</td><td>{r.get("total_trades","")}</td>'
                    f'<td>{r.get("win_trades","")}</td><td>{r.get("loss_trades","")}</td>'
                    f'<td>{fmt(r.get("win_rate"))}%</td><td>{color_pct(r.get("net_pnl_pct"))}</td>'
                    f'<td>{fmt(r.get("profit_factor_pct", r.get("profit_factor")))}</td><td>{fmt(r.get("expectancy_pct"))}%</td></tr>')
    html.append("</tbody></table>")

    html.append('<h3>By Exit Type</h3><table><thead><tr>')
    for col in ["Exit Type", "Trades", "Wins", "Losses", "Win%", "Net P&L %", "PF", "Expectancy %"]:
        html.append(f"<th>{col}</th>")
    html.append("</tr></thead><tbody>")
    for _, r in exit_type_summary.iterrows():
        html.append(f'<tr><td>{r.get("label","")}</td><td>{r.get("total_trades","")}</td>'
                    f'<td>{r.get("win_trades","")}</td><td>{r.get("loss_trades","")}</td>'
                    f'<td>{fmt(r.get("win_rate"))}%</td><td>{color_pct(r.get("net_pnl_pct"))}</td>'
                    f'<td>{fmt(r.get("profit_factor_pct", r.get("profit_factor")))}</td><td>{fmt(r.get("expectancy_pct"))}%</td></tr>')
    html.append("</tbody></table></div>")

    # Data quality warnings
    html.append('<div class="panel"><h2>Data Quality</h2>')
    if len(data_quality_df) > 0:
        for _, r in data_quality_df.iterrows():
            dq = r.get("data_quality", "")
            dq_class = "warning"
            if r.get("failed_quadrants"):
                html.append(f'<div class="{dq_class}"><strong>{r.get("date","")}</strong> ({dq}) '
                            f'— {r.get("failed_quadrants","")}</div>')
            elif dq == "completed_needs_repair":
                html.append(f'<div class="{dq_class}"><strong>{r.get("date","")}</strong> ({dq}) '
                            f'— {r.get("failed_count", 0)} failures</div>')
    html.append("</div>")

    # Symbol contribution
    html.append('<div class="panel"><h2>Top Symbols</h2><table><thead><tr>')
    for col in ["Symbol", "Trades", "Wins", "Losses", "Win%", "Net P&L %", "Top Quadrant"]:
        html.append(f"<th>{col}</th>")
    html.append("</tr></thead><tbody>")
    if len(symbol_summary) > 0:
        top_syms = symbol_summary.sort_values("net_pnl_pct", ascending=False).head(30)
        for _, r in top_syms.iterrows():
            html.append(f'<tr><td>{r.get("label","")}</td><td>{r.get("total_trades","")}</td>'
                        f'<td>{r.get("win_trades","")}</td><td>{r.get("loss_trades","")}</td>'
                        f'<td>{fmt(r.get("win_rate"))}%</td><td>{color_pct(r.get("net_pnl_pct"))}</td>')
            # Find top quadrant for this symbol
            sym_name = r.get("label", "")
            sq = trades_df[trades_df["symbol"].astype(str) == sym_name] if len(trades_df) > 0 else pd.DataFrame()
            best_q = ""
            if len(sq) > 0 and "quadrant" in sq.columns:
                q_pnl = sq.groupby("quadrant")["net_pnl_pct"].sum()
                best_q = str(q_pnl.idxmax()) if not q_pnl.empty else ""
            html.append(f'<td>{best_q}</td></tr>')
    html.append("</tbody></table></div>")

    # Reliability metrics
    html.append('<div class="panel"><h2>Reliability Metrics</h2><table><thead><tr>')
    for col in ["Quadrant", "Cert Closed", "Cert No-Trade", "Failed", "Fail%", "Trade Freq/Day", "Days Profitable%", "Weeks Profitable%"]:
        html.append(f"<th>{col}</th>")
    html.append("</tr></thead><tbody>")
    for _, r in reliability_df.iterrows():
        html.append(f'<tr><td>{r.get("quadrant","")}</td><td>{r.get("certified_closed","")}</td>'
                    f'<td>{r.get("certified_no_trade","")}</td><td>{r.get("failed_quadrant_count","")}</td>'
                    f'<td>{fmt(r.get("failure_rate_pct"))}%</td><td>{fmt(r.get("trade_frequency_per_day"))}</td>'
                    f'<td>{fmt(r.get("profitable_days_pct"))}%</td><td>{fmt(r.get("profitable_weeks_pct"))}%</td></tr>')
    html.append("</tbody></table></div>")

    html.append("</body></html>")
    return "\n".join(html)


def write_csv_safe(filepath, rows, fieldnames):
    if not rows:
        with open(filepath, "w") as f:
            f.write(",".join(fieldnames) + "\n")
        return
    with open(filepath, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def write_df_csv(filepath, df, fieldnames=None):
    if len(df) == 0:
        fnames = fieldnames or (df.columns.tolist() if len(df.columns) > 0 else ["label"])
        write_csv_safe(filepath, [], fnames)
        return
    df.to_csv(filepath, index=False)


def compute_group_rows(trades_df, group_col, values):
    rows = []
    for v in values:
        sdf = trades_df[trades_df[group_col].astype(str).str.lower() == str(v).lower()] if group_col in trades_df.columns else trades_df
        m = compute_metrics(sdf, label=str(v))
        rows.append(m)
    return rows


def build_quadrant_side_summary(trades_df):
    rows = []
    for q in QUADRANTS:
        for side in ["long", "short"]:
            sdf = trades_df[
                (trades_df["quadrant"].astype(str) == q)
                & (trades_df["side"].astype(str).str.lower() == side)
            ] if len(trades_df) > 0 and {"quadrant", "side"}.issubset(trades_df.columns) else pd.DataFrame()
            m = compute_metrics(sdf, label=f"{q}/{side}")
            m["quadrant"] = q
            m["side"] = side
            rows.append(m)
    return pd.DataFrame(rows)


def build_trades_by_day_quadrant(trades_df):
    if len(trades_df) == 0:
        return pd.DataFrame(columns=[
            "scan_date", "quadrant", "trade_in_day_quadrant", "symbol", "side",
            "entry_time", "exit_time", "exit_type", "win_loss", "pnl_pct", "net_pnl_inr",
        ])
    cols = [
        "scan_date", "quadrant", "symbol", "side", "entry_time", "exit_time",
        "exit_type", "win_loss", "pnl_pct_effective", "net_pnl_inr",
    ]
    out = trades_df[[c for c in cols if c in trades_df.columns]].copy()
    if "pnl_pct_effective" in out.columns:
        out["pnl_pct"] = out["pnl_pct_effective"].round(4)
        out = out.drop(columns=["pnl_pct_effective"])
    else:
        out["pnl_pct"] = net_pnl_pct_series(trades_df).round(4)
    out = out.sort_values(["scan_date", "quadrant", "entry_time", "symbol"], kind="stable").reset_index(drop=True)
    out.insert(2, "trade_in_day_quadrant", out.groupby(["scan_date", "quadrant"]).cumcount() + 1)
    ordered = [
        "scan_date", "quadrant", "trade_in_day_quadrant", "symbol", "side",
        "entry_time", "exit_time", "exit_type", "win_loss", "pnl_pct", "net_pnl_inr",
    ]
    return out[[c for c in ordered if c in out.columns]]


# ─── Main ─────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Multi-day quadrant portfolio analyzer")
    parser.add_argument("--manifest", default=DEFAULT_MANIFEST, help="Path to FINAL_RUNS.json")
    parser.add_argument("--out-dir", default=None, help="Output directory (default: insights/run_TIMESTAMP)")
    parser.add_argument("--include", default="strict_final,repair_merged,completed_needs_repair",
                        help="Comma-separated categories to include")
    args = parser.parse_args()

    manifest = load_manifest(args.manifest)
    if not manifest:
        print("Error: Could not load manifest", file=sys.stderr)
        sys.exit(1)

    include_cats = set(c.strip() for c in args.include.split(","))

    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%SZ")
    if args.out_dir:
        out_dir = args.out_dir
    else:
        out_dir = os.path.join(DEFAULT_INSIGHTS_DIR, f"run_{timestamp}")
    os.makedirs(out_dir, exist_ok=True)

    print(f"Manifest: {args.manifest}")
    print(f"Output:   {out_dir}")
    print(f"Include:  {include_cats}")

    # Filter manifest to only included categories
    filtered_manifest = {}
    for cat in include_cats:
        if cat == "strict_final":
            filtered_manifest["final_runs"] = manifest.get("final_runs", {})
        elif cat == "repair_merged":
            filtered_manifest["repair_base_runs"] = manifest.get("repair_base_runs", {})
            filtered_manifest["repair_patch_runs"] = manifest.get("repair_patch_runs", {})
        elif cat == "completed_needs_repair":
            filtered_manifest["completed_needs_repair_runs"] = manifest.get("completed_needs_repair_runs", {})

    trades_df, verification_df, data_quality_df = build_effective_dataset(filtered_manifest)

    if len(trades_df) == 0:
        print("No trades found in selected runs. Check manifest and run dates.")
        sys.exit(1)

    print(f"Loaded {len(trades_df)} trades across {trades_df['scan_date'].nunique()} dates")
    print(f"  strict_final: {len(trades_df[trades_df['data_quality'] == 'strict_final'])} trades")
    repair_merged = trades_df[trades_df["data_quality"] == "repair_merged"]
    if len(repair_merged) > 0:
        print(f"  repair_merged: {len(repair_merged)} trades on {repair_merged['scan_date'].nunique()} dates")
    cnr = trades_df[trades_df["data_quality"] == "completed_needs_repair"]
    if len(cnr) > 0:
        print(f"  completed_needs_repair: {len(cnr)} trades on {cnr['scan_date'].nunique()} dates")

    # ── Compute all metrics ──

    # Overall
    overall = compute_metrics(trades_df, label="overall")

    # By day
    by_day_rows = []
    for d in sorted(trades_df["scan_date"].unique()):
        dd = trades_df[trades_df["scan_date"] == d]
        m = compute_metrics(dd, label=str(d))
        m["date"] = d
        m["day_of_week"] = dd["day_of_week"].iloc[0] if len(dd) > 0 else ""
        m["week_id"] = dd["week_id"].iloc[0] if len(dd) > 0 else ""
        m["data_quality"] = dd["data_quality"].iloc[0] if len(dd) > 0 else ""
        by_day_rows.append(m)
    by_day_df = pd.DataFrame(by_day_rows)

    # By week
    by_week_rows = []
    for w in sorted(trades_df["week_id"].unique()):
        wd = trades_df[trades_df["week_id"] == w]
        m = compute_metrics(wd, label=str(w))
        m["week_id"] = w
        by_week_rows.append(m)
    by_week_df = pd.DataFrame(by_week_rows)

    # By quadrant
    quadrant_summary_rows = [compute_metrics(trades_df[trades_df["quadrant"].astype(str) == q], label=q) for q in QUADRANTS]
    quadrant_summary_df = pd.DataFrame(quadrant_summary_rows)

    # By quadrant x day
    qbd_rows = []
    for d in sorted(trades_df["scan_date"].unique()):
        for q in QUADRANTS:
            qd = trades_df[(trades_df["scan_date"] == d) & (trades_df["quadrant"].astype(str) == q)]
            m = compute_metrics(qd, label=f"{d}/{q}")
            m["date"] = d
            m["quadrant"] = q
            qbd_rows.append(m)
    qbd_df = pd.DataFrame(qbd_rows)

    # By quadrant x week
    qbw_rows = []
    for w in sorted(trades_df["week_id"].unique()):
        for q in QUADRANTS:
            qw = trades_df[(trades_df["week_id"] == w) & (trades_df["quadrant"].astype(str) == q)]
            m = compute_metrics(qw, label=f"{w}/{q}")
            m["week_id"] = w
            m["quadrant"] = q
            qbw_rows.append(m)
    qbw_df = pd.DataFrame(qbw_rows)

    # By side
    side_summary_rows = compute_group_rows(trades_df, "side", ["long", "short"])
    side_summary_df = pd.DataFrame(side_summary_rows)

    # By quadrant x side
    quadrant_side_df = build_quadrant_side_summary(trades_df)

    # By exit type
    exit_types = sorted(trades_df["exit_type"].dropna().unique()) if "exit_type" in trades_df.columns else []
    exit_type_rows = compute_group_rows(trades_df, "exit_type", exit_types)
    exit_type_df = pd.DataFrame(exit_type_rows)

    # By symbol
    symbols = sorted(trades_df["symbol"].unique()) if "symbol" in trades_df.columns else []
    symbol_rows = compute_group_rows(trades_df, "symbol", symbols)
    symbol_df = pd.DataFrame(symbol_rows)

    # By time of day
    tod_rows = []
    if "entry_time" in trades_df.columns and len(trades_df) > 0:
        trades_df["hour"] = pd.to_datetime(trades_df["entry_time"], errors="coerce").dt.hour
        for h in sorted(trades_df["hour"].dropna().unique()):
            hdf = trades_df[trades_df["hour"] == h]
            m = compute_metrics(hdf, label=f"{int(h):02d}:00")
            m["hour"] = int(h)
            tod_rows.append(m)
    tod_df = pd.DataFrame(tod_rows)

    # Reliability
    reliability_df = compute_quadrant_reliability(trades_df, verification_df, data_quality_df)

    # Explicit trade list by day/quadrant
    trades_by_day_quadrant_df = build_trades_by_day_quadrant(trades_df)

    # Merge reliability into quadrant summary for decision making
    decision_rows = []
    for _, qr in quadrant_summary_df.iterrows():
        q = qr.get("label", "")
        row = dict(qr)
        rel = reliability_df[reliability_df["quadrant"].astype(str) == q] if len(reliability_df) > 0 else pd.DataFrame()
        if len(rel) > 0:
            for col in rel.columns:
                if col != "quadrant":
                    row[col] = rel.iloc[0][col]
        else:
            row["certified_closed"] = 0
            row["certified_no_trade"] = 0
            row["failed_quadrant_count"] = 0
            row["total_quadrant_count"] = 0
            row["failure_rate_pct"] = None
            row["no_trade_rate_pct"] = None
            row["trade_frequency_per_day"] = None
            row["profitable_days_pct"] = None
            row["profitable_weeks_pct"] = None

        qs = quadrant_side_df[quadrant_side_df["quadrant"].astype(str) == q] if len(quadrant_side_df) > 0 else pd.DataFrame()
        for side in ["long", "short"]:
            srow = qs[qs["side"].astype(str) == side] if len(qs) > 0 else pd.DataFrame()
            if len(srow) > 0:
                s = srow.iloc[0]
                row[f"{side}_trades"] = s.get("total_trades", 0)
                row[f"{side}_net_pnl_pct"] = s.get("net_pnl_pct", 0)
                row[f"{side}_win_rate"] = s.get("win_rate", None)
                row[f"{side}_profit_factor_pct"] = s.get("profit_factor_pct", None)
            else:
                row[f"{side}_trades"] = 0
                row[f"{side}_net_pnl_pct"] = 0
                row[f"{side}_win_rate"] = None
                row[f"{side}_profit_factor_pct"] = None

        decision, reasons = decide_quadrant(row, trades_df)
        row["decision"] = decision
        row["decision_reasons"] = reasons
        row["quadrant"] = q
        decision_rows.append(row)
    decision_df = pd.DataFrame(decision_rows)

    # ── Write outputs ──

    # Enriched trades
    enriched_cols = [
        "scan_date", "run_id", "data_quality", "day_of_week", "week_id",
        "symbol", "quadrant", "strategy_name", "trade_number", "side",
        "entry_time", "exit_time", "duration_minutes", "entry_price", "exit_price",
        "size", "notional", "net_pnl_inr", "net_pnl_pct", "cumulative_pnl_inr",
        "cumulative_pnl_pct", "pnl_pct_effective", "favorable_excursion_inr", "favorable_excursion_pct",
        "adverse_excursion_inr", "adverse_excursion_pct", "mfe_capture_pct",
        "pnl_to_mae", "win_loss", "move_pct", "entry_label", "exit_label",
        "exit_type", "pnl_source", "has_net_pnl_inr", "has_mfe_mae", "extraction_warning",
    ]
    available_cols = [c for c in enriched_cols if c in trades_df.columns]
    write_df_csv(os.path.join(out_dir, "all_trades_enriched.csv"), trades_df[available_cols])

    # Daily summary
    write_df_csv(os.path.join(out_dir, "daily_summary.csv"), by_day_df)

    # Weekly summary
    write_df_csv(os.path.join(out_dir, "weekly_summary.csv"), by_week_df)

    # Quadrant summary
    write_df_csv(os.path.join(out_dir, "quadrant_summary.csv"), quadrant_summary_df)

    # Quadrant by day
    write_df_csv(os.path.join(out_dir, "quadrant_by_day.csv"), qbd_df)

    # Quadrant by week
    write_df_csv(os.path.join(out_dir, "quadrant_by_week.csv"), qbw_df)

    # Quadrant by side
    write_df_csv(os.path.join(out_dir, "quadrant_side_summary.csv"), quadrant_side_df)

    # Side summary
    write_df_csv(os.path.join(out_dir, "side_summary.csv"), side_summary_df)

    # Exit type summary
    write_df_csv(os.path.join(out_dir, "exit_type_summary.csv"), exit_type_df)

    # Symbol summary
    write_df_csv(os.path.join(out_dir, "symbol_summary.csv"), symbol_df)

    # Time of day summary
    write_df_csv(os.path.join(out_dir, "time_of_day_summary.csv"), tod_df)

    # Trade list by day/quadrant
    write_df_csv(os.path.join(out_dir, "trades_by_day_quadrant.csv"), trades_by_day_quadrant_df)

    # Data quality summary
    write_df_csv(os.path.join(out_dir, "data_quality_summary.csv"), data_quality_df)

    # Quadrant decision ranking
    decision_cols = ["label", "decision", "decision_reasons", "total_trades", "win_trades", "loss_trades",
                     "win_rate", "net_pnl_pct", "profit_factor_pct", "expectancy_pct", "avg_win_pct", "avg_loss_pct",
                     "payoff_ratio_pct", "max_drawdown_pct", "recovery_factor_pct", "mfe_mae_pct_ratio",
                     "net_pnl_inr", "profit_factor", "expectancy_inr", "avg_win_inr", "avg_loss_inr",
                     "payoff_ratio", "max_drawdown_inr", "recovery_factor", "mfe_mae_ratio",
                     "long_trades", "long_net_pnl_pct", "long_win_rate", "long_profit_factor_pct",
                     "short_trades", "short_net_pnl_pct", "short_win_rate", "short_profit_factor_pct",
                     "avg_move_pct", "trade_frequency_per_day", "profitable_days_pct", "profitable_weeks_pct",
                     "failure_rate_pct", "certified_closed", "certified_no_trade", "failed_quadrant_count"]
    decision_avail = [c for c in decision_cols if c in decision_df.columns]
    write_df_csv(os.path.join(out_dir, "quadrant_decision_ranking.csv"), decision_df[decision_avail])

    # Report markdown
    report_md = build_report_md(overall, by_day_df, by_week_df, quadrant_summary_df,
                                qbd_df, qbw_df, side_summary_df, exit_type_df,
                                symbol_df, tod_df, reliability_df, decision_df,
                                trades_df, data_quality_df, quadrant_side_df,
                                trades_by_day_quadrant_df)
    with open(os.path.join(out_dir, "report.md"), "w") as f:
        f.write(report_md)

    # Dashboard HTML
    dashboard_html = build_dashboard_html(overall, by_day_df, by_week_df, quadrant_summary_df,
                                          qbd_df, qbw_df, side_summary_df, exit_type_df,
                                          symbol_df, reliability_df, decision_df,
                                          trades_df, data_quality_df, quadrant_side_df,
                                          trades_by_day_quadrant_df)
    with open(os.path.join(out_dir, "dashboard.html"), "w") as f:
        f.write(dashboard_html)

    print(f"\nOutput files written to {out_dir}:")
    for fn in sorted(os.listdir(out_dir)):
        fpath = os.path.join(out_dir, fn)
        if os.path.isfile(fpath):
            print(f"  {fn} ({os.path.getsize(fpath):,} bytes)")

    print(f"\nQuadrant Decision Summary:")
    for _, dr in decision_df.iterrows():
        print(f"  {dr.get('quadrant', '')}: {dr.get('decision', 'ignore').upper()} (P&L={dr.get('net_pnl_pct', 0)}%, PF={dr.get('profit_factor_pct', dr.get('profit_factor', 'N/A'))}, Trades={dr.get('total_trades', 0)})")


if __name__ == "__main__":
    main()
