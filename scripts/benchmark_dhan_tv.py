#!/usr/bin/env python3
import os
import sys
import glob
import json
import argparse
import pandas as pd
import numpy as np
from datetime import datetime, date, timezone
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker

# Helper to clean and normalize symbol names
def clean_symbol(sym):
    if not isinstance(sym, str):
        return ""
    sym = sym.upper().strip()
    if sym.startswith("NSE:"):
        sym = sym[4:]
    if sym.startswith("BSE:"):
        sym = sym[4:]
    # Remove suffixes like -EQ, -BE
    for suffix in ["-EQ", "-BE", ".NS", ".BO"]:
        if sym.endswith(suffix):
            sym = sym[:-len(suffix)]
    return sym.strip()

# Helper to parse dates robustly
def parse_date(date_str):
    if pd.isna(date_str) or not date_str:
        return None
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%d/%m/%Y, %H:%M:%S', '%d/%m/%Y, %H:%M', '%Y-%m-%d'):
        try:
            return pd.to_datetime(date_str, format=fmt)
        except Exception:
            continue
    try:
        return pd.to_datetime(date_str)
    except Exception:
        return None

# Load BB_ADX Watchlist
def load_bb_adx_watchlist(watchlist_path):
    if not os.path.exists(watchlist_path):
        print(f"Warning: Watchlist file {watchlist_path} not found.")
        return set()
    with open(watchlist_path, "r") as f:
        content = f.read()
    symbols = [clean_symbol(s) for s in content.split(",") if s.strip()]
    return set(symbols)

# Load TV trades from folder
def load_tv_trades(tv_dir, start_date):
    csv_files = glob.glob(os.path.join(tv_dir, "*.csv"))
    print(f"Found {len(csv_files)} TradingView CSV files in {tv_dir}")
    
    all_tv_trades = []
    
    for f in csv_files:
        filename = os.path.basename(f)
        # Extract symbol from filename e.g. BB_ADX_main_Live_NSE_3MINDIA_2026-07-04_2dda7.csv
        sym = filename
        if 'NSE_' in filename:
            parts = filename.split('NSE_')
            if len(parts) > 1:
                sym = parts[1].split('_202')[0]
        sym = clean_symbol(sym)
        
        try:
            df = pd.read_csv(f)
            df.columns = [c.strip() for c in df.columns]
            if 'Type' not in df.columns or 'Date and time' not in df.columns or 'Trade number' not in df.columns:
                continue
                
            # Clean numeric columns
            for col in ['Price INR', 'Size (qty)', 'Size (value)', 'Net PnL INR', 'Return %']:
                if col in df.columns:
                    df[col] = pd.to_numeric(df[col].astype(str).str.replace(',', '').str.strip(), errors='coerce')
            
            df['parsed_date'] = df['Date and time'].apply(parse_date)
            
            exits = df[df['Type'].str.contains('Exit', case=False, na=False)].copy()
            entries = df[df['Type'].str.contains('Entry', case=False, na=False)].copy()
            
            merged = pd.merge(exits, entries, on='Trade number', suffixes=('_exit', '_entry'))
            
            for _, row in merged.iterrows():
                exit_time = row['parsed_date_exit']
                entry_time = row['parsed_date_entry']
                
                if exit_time is None or exit_time < start_date:
                    continue
                
                direction = 'LONG' if 'long' in str(row['Type_entry']).lower() else 'SHORT'
                
                all_tv_trades.append({
                    'symbol': sym,
                    'trade_no': row['Trade_number'] if 'Trade_number' in row else row['Trade number'],
                    'direction': direction,
                    'entry_time': entry_time,
                    'exit_time': exit_time,
                    'entry_price': float(row['Price INR_entry']),
                    'exit_price': float(row['Price INR_exit']),
                    'quantity': float(row['Size (qty)_entry']),
                    'net_pnl_inr': float(row['Net PnL INR_exit']),
                    'return_pct': float(row['Return %_exit']),
                    'signal': str(row['Signal_exit']),
                    'source_file': filename
                })
        except Exception as e:
            print(f"Error reading TradingView file {filename}: {e}")
            
    df_tv = pd.DataFrame(all_tv_trades)
    if not df_tv.empty:
        df_tv = df_tv.sort_values(by='exit_time').reset_index(drop=True)
    return df_tv

# Load Dhan realized trades from API or file
def load_dhan_trades(args, whitelist_symbols):
    # Check if a Dhan file was passed
    if args.dhan_file and os.path.exists(args.dhan_file):
        print(f"Loading Dhan trades from file: {args.dhan_file}")
        with open(args.dhan_file, 'r') as f:
            raw_data = json.load(f)
        
        realized_raw = []
        if isinstance(raw_data, dict):
            realized_raw = raw_data.get("realized_trades", [])
            if not realized_raw and "trades" in raw_data:
                # If only raw fills are present, run matcher
                from algopine_platform.dhan_trades import _realized_trades
                realized_raw = _realized_trades(raw_data["trades"])
        elif isinstance(raw_data, list):
            realized_raw = raw_data
            
        df_dhan = pd.DataFrame(realized_raw)
    else:
        # Fetch from Dhan API
        print("Fetching Dhan executed trades from Dhan API...")
        sys.path.append("/Users/sajal/Documents/AlgoPine")
        from algopine_platform.dhan_trades import collect_dhan_trade_performance, DhanTradeFetchPayload, DhanAccountPayload
        
        payload = DhanTradeFetchPayload(
            accounts=[DhanAccountPayload(use_local_token=True)],
            from_date=parse_date(args.start_date).date(),
            to_date=date.today(),
            max_pages=args.max_pages
        )
        try:
            res = collect_dhan_trade_performance(payload)
            df_dhan = pd.DataFrame(res.get("realized_trades", []))
        except Exception as e:
            print(f"API Fetch failed: {e}")
            print("Falling back to reading from expired local data caches or returning empty.")
            df_dhan = pd.DataFrame()
            
    if df_dhan.empty:
        return df_dhan
        
    # Clean columns
    df_dhan['symbol'] = df_dhan['symbol'].apply(clean_symbol)
    df_dhan['entry_time'] = df_dhan['entry_time'].apply(parse_date)
    df_dhan['exit_time'] = df_dhan['exit_time'].apply(parse_date)
    df_dhan['side'] = df_dhan['side'].str.upper()
    
    # Clean numeric fields
    for col in ['quantity', 'entry_price', 'exit_price', 'gross_pnl', 'charges', 'net_pnl']:
        if col in df_dhan.columns:
            df_dhan[col] = pd.to_numeric(df_dhan[col], errors='coerce')
            
    # Apply Whitelist Filter (Only trades for symbols in our BB_ADX watchlist)
    if whitelist_symbols:
        df_dhan = df_dhan[df_dhan['symbol'].isin(whitelist_symbols)].copy()
        
    # Apply Sizing Filter (Capital deployed < 25K for BB_ADX, assuming 5x margin)
    df_dhan['capital'] = (df_dhan['entry_price'] * df_dhan['quantity']) / 5.0
    df_dhan = df_dhan[df_dhan['capital'] < args.capital_limit].copy()
    
    # Filter by date
    start_dt = parse_date(args.start_date)
    df_dhan = df_dhan[df_dhan['exit_time'] >= start_dt].copy()
    
    df_dhan = df_dhan.sort_values(by='exit_time').reset_index(drop=True)
    return df_dhan

# Core matching and benchmarking logic
def perform_benchmarking(df_tv, df_dhan, date_tolerance):
    if df_tv.empty:
        print("TradingView trades list is empty. Cannot perform match.")
        return pd.DataFrame(), pd.DataFrame(), pd.DataFrame()
        
    matched_records = []
    tv_only_records = []
    dhan_only_records = list(df_dhan.to_dict('records')) if not df_dhan.empty else []
    
    for idx, tv_row in df_tv.iterrows():
        tv_sym = tv_row['symbol']
        tv_side = tv_row['direction']
        tv_entry_date = tv_row['entry_time'].date()
        
        # Search for a match in dhan_only_records
        match_idx = -1
        for i, d_row in enumerate(dhan_only_records):
            d_sym = d_row['symbol']
            d_side = d_row['side']
            d_entry_date = d_row['entry_time'].date()
            
            # Check symbol and side matches
            if tv_sym == d_sym and tv_side == d_side:
                # Check date tolerance
                days_diff = abs((tv_entry_date - d_entry_date).days)
                if days_diff <= date_tolerance:
                    match_idx = i
                    break
                    
        if match_idx != -1:
            # Found match!
            d_row = dhan_only_records.pop(match_idx)
            
            # Calculate Slippage metrics
            # Entry Slippage: Long -> Dhan Entry - TV Entry (Dhan bought higher = slippage)
            #                 Short -> TV Entry - Dhan Entry (Dhan sold lower = slippage)
            if tv_side == 'LONG':
                entry_slippage_price = d_row['entry_price'] - tv_row['entry_price']
                exit_slippage_price = tv_row['exit_price'] - d_row['exit_price']
            else:
                entry_slippage_price = tv_row['entry_price'] - d_row['entry_price']
                exit_slippage_price = d_row['exit_price'] - tv_row['exit_price']
                
            entry_slippage_pct = (entry_slippage_price / tv_row['entry_price']) * 100
            exit_slippage_pct = (exit_slippage_price / tv_row['exit_price']) * 100
            total_slippage_pct = entry_slippage_pct + exit_slippage_pct
            
            # Timing drift in minutes
            entry_drift_mins = (d_row['entry_time'] - tv_row['entry_time']).total_seconds() / 60.0
            exit_drift_mins = (d_row['exit_time'] - tv_row['exit_time']).total_seconds() / 60.0
            
            # P&L comparison
            pnl_diff_inr = d_row['net_pnl'] - tv_row['net_pnl_inr']
            
            matched_records.append({
                'symbol': tv_sym,
                'direction': tv_side,
                'tv_entry_time': tv_row['entry_time'],
                'dhan_entry_time': d_row['entry_time'],
                'tv_exit_time': tv_row['exit_time'],
                'dhan_exit_time': d_row['exit_time'],
                'tv_entry_price': tv_row['entry_price'],
                'dhan_entry_price': d_row['entry_price'],
                'tv_exit_price': tv_row['exit_price'],
                'dhan_exit_price': d_row['exit_price'],
                'tv_quantity': tv_row['quantity'],
                'dhan_quantity': d_row['quantity'],
                'tv_net_pnl': tv_row['net_pnl_inr'],
                'dhan_net_pnl': d_row['net_pnl'],
                'tv_return_pct': tv_row['return_pct'],
                'dhan_charges': d_row['charges'],
                'entry_slippage_price': entry_slippage_price,
                'entry_slippage_pct': entry_slippage_pct,
                'exit_slippage_price': exit_slippage_price,
                'exit_slippage_pct': exit_slippage_pct,
                'total_slippage_pct': total_slippage_pct,
                'entry_drift_mins': entry_drift_mins,
                'exit_drift_mins': exit_drift_mins,
                'pnl_diff_inr': pnl_diff_inr,
                'signal': tv_row['signal']
            })
        else:
            # Missed trade (TV executed but Dhan didn't)
            tv_only_records.append(tv_row)
            
    df_matched = pd.DataFrame(matched_records)
    df_tv_only = pd.DataFrame(tv_only_records)
    df_dhan_only = pd.DataFrame(dhan_only_records)
    
    return df_matched, df_tv_only, df_dhan_only

# Generate analysis charts
def generate_charts(df_matched, df_tv, df_dhan, output_dir):
    os.makedirs(output_dir, exist_ok=True)
    
    if df_matched.empty:
        print("No matched trades to plot.")
        return
        
    plt.style.use('seaborn-v0_8-whitegrid' if 'seaborn-v0_8-whitegrid' in plt.style.available else 'default')
    
    # Chart 1: Cumulative Equity Curve Comparison
    fig, ax = plt.subplots(figsize=(10, 6))
    
    # Sort chronologically by exit time for plotting
    df_matched = df_matched.sort_values(by='dhan_exit_time').reset_index(drop=True)
    df_matched['tv_cum_pnl'] = df_matched['tv_net_pnl'].cumsum()
    df_matched['dhan_cum_pnl'] = df_matched['dhan_net_pnl'].cumsum()
    
    ax.plot(df_matched['dhan_exit_time'], df_matched['tv_cum_pnl'], label='TradingView (Benchmark)', color='#1f77b4', linewidth=1.5)
    ax.plot(df_matched['dhan_exit_time'], df_matched['dhan_cum_pnl'], label='Dhan (Live Execution)', color='#ff7f0e', linewidth=1.5)
    
    ax.axhline(0, color='gray', linestyle='--', linewidth=0.5)
    ax.set_title('Cumulative Realized P&L: TradingView vs Dhan', fontsize=12, fontweight='bold', pad=15)
    ax.set_xlabel('Exit Time')
    ax.set_ylabel('Net P&L (INR)')
    ax.yaxis.set_major_formatter(mticker.FuncFormatter(lambda x, p: f'₹{x:,.0f}'))
    ax.legend(loc='upper left', frameon=True)
    ax.grid(True, alpha=0.3)
    
    plt.tight_layout()
    chart1_path = os.path.join(output_dir, 'benchmark_equity_curve.png')
    plt.savefig(chart1_path, dpi=150)
    plt.close()
    
    # Chart 2: Slippage Distribution Histogram
    fig, ax = plt.subplots(figsize=(8, 5))
    slippage_pcts = df_matched['total_slippage_pct']
    
    ax.hist(slippage_pcts, bins=25, color='#2ca02c', edgecolor='white', alpha=0.8)
    ax.axvline(0, color='red', linestyle='--', linewidth=1.0)
    ax.axvline(slippage_pcts.mean(), color='blue', linestyle=':', linewidth=1.0, label=f'Mean: {slippage_pcts.mean():+.3f}%')
    
    ax.set_title('Total Slippage % Distribution (Dhan vs TV)', fontsize=12, fontweight='bold', pad=15)
    ax.set_xlabel('Slippage % (Positive is unfavorable)')
    ax.set_ylabel('Frequency')
    ax.legend()
    ax.grid(True, alpha=0.3)
    
    plt.tight_layout()
    chart2_path = os.path.join(output_dir, 'benchmark_slippage_distribution.png')
    plt.savefig(chart2_path, dpi=150)
    plt.close()
    
    # Chart 3: Slippage by Exit Signal Type
    fig, ax = plt.subplots(figsize=(8, 5))
    signal_groups = df_matched.groupby('signal')['total_slippage_pct'].mean().reset_index()
    signal_groups = signal_groups.sort_values(by='total_slippage_pct')
    
    colors = ['#d62728' if x > 0 else '#2ca02c' for x in signal_groups['total_slippage_pct']]
    bars = ax.barh(signal_groups['signal'], signal_groups['total_slippage_pct'], color=colors, height=0.5, edgecolor='black', alpha=0.8)
    
    ax.axvline(0, color='gray', linestyle='-', linewidth=0.5)
    ax.set_title('Average Total Slippage % by Exit Signal', fontsize=12, fontweight='bold', pad=15)
    ax.set_xlabel('Average Slippage % (Lower is better)')
    
    # Add values on bars
    for bar in bars:
        width = bar.get_width()
        label_x = width + (0.01 if width >= 0 else -0.05)
        ax.text(label_x, bar.get_y() + bar.get_height()/2, f'{width:+.3f}%', 
                va='center', ha='left' if width >= 0 else 'right', fontsize=9, fontweight='bold')
                
    ax.grid(True, alpha=0.3)
    plt.tight_layout()
    chart3_path = os.path.join(output_dir, 'benchmark_slippage_by_signal.png')
    plt.savefig(chart3_path, dpi=150)
    plt.close()
    
    print(f"Charts saved to {output_dir}")

# Generate report markdown
def generate_report(df_matched, df_tv_only, df_dhan_only, args, whitelist_symbols):
    report_path = os.path.join(args.output_dir, 'tv_vs_dhan_benchmarking_report.md')
    
    total_tv = len(df_tv_only) + (len(df_matched) if not df_matched.empty else 0)
    total_dhan = len(df_dhan_only) + (len(df_matched) if not df_matched.empty else 0)
    match_rate = (len(df_matched) / total_tv) * 100 if total_tv > 0 else 0.0
    
    avg_entry_slip = df_matched['entry_slippage_pct'].mean() if not df_matched.empty else 0
    avg_exit_slip = df_matched['exit_slippage_pct'].mean() if not df_matched.empty else 0
    avg_total_slip = df_matched['total_slippage_pct'].mean() if not df_matched.empty else 0
    
    avg_entry_drift = df_matched['entry_drift_mins'].mean() if not df_matched.empty else 0
    avg_exit_drift = df_matched['exit_drift_mins'].mean() if not df_matched.empty else 0
    
    net_pnl_tv = df_matched['tv_net_pnl'].sum() if not df_matched.empty else 0
    net_pnl_dhan = df_matched['dhan_net_pnl'].sum() if not df_matched.empty else 0
    total_charges = df_matched['dhan_charges'].sum() if not df_matched.empty else 0
    
    # Calculate performance metrics for Matched trades
    tv_wins = df_matched[df_matched['tv_net_pnl'] > 0] if not df_matched.empty else pd.DataFrame()
    dhan_wins = df_matched[df_matched['dhan_net_pnl'] > 0] if not df_matched.empty else pd.DataFrame()
    tv_losses = df_matched[df_matched['tv_net_pnl'] < 0] if not df_matched.empty else pd.DataFrame()
    dhan_losses = df_matched[df_matched['dhan_net_pnl'] < 0] if not df_matched.empty else pd.DataFrame()
    
    tv_win_rate = (len(tv_wins) / len(df_matched)) * 100 if not df_matched.empty else 0.0
    dhan_win_rate = (len(dhan_wins) / len(df_matched)) * 100 if not df_matched.empty else 0.0
    
    tv_pf = tv_wins['tv_net_pnl'].sum() / abs(tv_losses['tv_net_pnl'].sum()) if not tv_losses.empty else float('inf')
    dhan_pf = dhan_wins['dhan_net_pnl'].sum() / abs(dhan_losses['dhan_net_pnl'].sum()) if not dhan_losses.empty else float('inf')
    
    # Phase specific highlights
    phase_start_date = pd.to_datetime("2026-06-18")
    df_matched_phase = df_matched[df_matched['tv_exit_time'] >= phase_start_date] if not df_matched.empty else pd.DataFrame()
    
    report_md = f"""# TradingView vs Dhan Benchmarking & Slippage Report (BB_ADX)

This report presents a detailed trade-by-trade benchmarking between signal execution in **TradingView (Benchmark)** and actual trade execution in **Dhan (Live Execution)** for the `BB_ADX` strategy since June 1, 2026. 

A critical focus is placed on the current phase starting **June 18, 2026**, when the new ADX filter went live and position sizes were capped under ₹25K.

---

## 📊 Executive Summary & Key Metrics

| Metric | TradingView (Benchmark) | Dhan (Live Execution) | Comparison / Drift |
| :--- | :---: | :---: | :--- |
| **Total Strategy Signals** | {total_tv} | {total_dhan} | {len(df_tv_only)} missed / {len(df_dhan_only)} unplanned |
| **Matched Executions** | {len(df_matched)} | {len(df_matched)} | **{match_rate:.2f}% Match Rate** |
| **Net P&L (INR) [Matched]** | ₹{net_pnl_tv:,.2f} | ₹{net_pnl_dhan:,.2f} | **₹{net_pnl_dhan - net_pnl_tv:,.2f} Discrepancy** |
| **Win Rate (%) [Matched]** | {tv_win_rate:.2f}% | {dhan_win_rate:.2f}% | {dhan_win_rate - tv_win_rate:+.2f} pp |
| **Profit Factor [Matched]** | {tv_pf:.3f} | {dhan_pf:.3f} | {dhan_pf - tv_pf:+.3f} |
| **Avg. Entry Price Slippage** | — | {avg_entry_slip:+.4f}% | Positive is unfavorable |
| **Avg. Exit Price Slippage** | — | {avg_exit_slip:+.4f}% | Positive is unfavorable |
| **Avg. Total Slippage %** | — | **{avg_total_slip:+.4f}%** | **Unfavorable price drift** |
| **Avg. Entry Time Delay** | — | {avg_entry_drift:+.2f} mins | Signal-to-fill drift |
| **Avg. Exit Time Delay** | — | {avg_exit_drift:+.2f} mins | Signal-to-fill drift |
| **Total Realized Charges (Dhan)**| — | ₹{total_charges:,.2f} | Brokerage + Tax friction |

---

## 📈 Visual Performance Comparison

````carousel
![Cumulative Equity Curve Comparison](file://{os.path.join(args.output_dir, 'benchmark_equity_curve.png')})
<!-- slide -->
![Slippage Distribution Histogram](file://{os.path.join(args.output_dir, 'benchmark_slippage_distribution.png')})
<!-- slide -->
![Average Slippage by Exit Signal Type](file://{os.path.join(args.output_dir, 'benchmark_slippage_by_signal.png')})
````

---

## 🔍 Slippage Analysis by Exit Signal Type

Slippage varies dramatically based on how the trade exits. Below is the breakdown of slippage and timing drift grouped by TradingView exit conditions:

| Exit Signal Type | Matched Trades | Avg. Entry Slippage % | Avg. Exit Slippage % | Avg. Total Slippage % | Avg. Exit Delay (mins) |
| :--- | :---: | :---: | :---: | :---: | :---: |
"""
    
    if not df_matched.empty:
        signal_breakdown = df_matched.groupby('signal').agg({
            'symbol': 'count',
            'entry_slippage_pct': 'mean',
            'exit_slippage_pct': 'mean',
            'total_slippage_pct': 'mean',
            'exit_drift_mins': 'mean'
        }).reset_index()
        for _, row in signal_breakdown.iterrows():
            report_md += f"| **{row['signal']}** | {row['symbol']} | {row['entry_slippage_pct']:+.4f}% | {row['exit_slippage_pct']:+.4f}% | **{row['total_slippage_pct']:+.4f}%** | {row['exit_drift_mins']:+.2f} mins |\n"
    else:
        report_md += "| No matched trades | — | — | — | — | — |\n"
        
    report_md += f"""
---

## 🗓️ Phase 2 Highlight: Performance Since June 18, 2026

This sub-period represents the current system setup:

* **Matched Trades**: {len(df_matched_phase)}
* **TradingView Net P&L**: ₹{df_matched_phase['tv_net_pnl'].sum() if not df_matched_phase.empty else 0:,.2f}
* **Dhan Net P&L**: ₹{df_matched_phase['dhan_net_pnl'].sum() if not df_matched_phase.empty else 0:,.2f}
* **Realized Charges (Dhan)**: ₹{df_matched_phase['dhan_charges'].sum() if not df_matched_phase.empty else 0:,.2f}
* **Average Total Slippage**: {df_matched_phase['total_slippage_pct'].mean() if not df_matched_phase.empty else 0:+.4f}%

---

## ⚠️ Execution Discrepancy & Missed Trades

### 1. Missed Signals (TradingView Only: {len(df_tv_only)} Trades)
These signals triggered in the backtest but did not result in an execution on Dhan. Common causes include API disconnection, delayed alert trigger, or margin issues.

| Exit Date | Symbol | Side | TV Entry Price | TV Exit Price | TV P&L (INR) | TV Exit Signal |
| :--- | :--- | :---: | :---: | :---: | :---: | :--- |
"""
    
    if not df_tv_only.empty:
        for _, row in df_tv_only.head(15).iterrows():
            report_md += f"| {row['exit_time'].strftime('%Y-%m-%d')} | **{row['symbol']}** | {row['direction']} | ₹{row['entry_price']:,.2f} | ₹{row['exit_price']:,.2f} | ₹{row['net_pnl_inr']:+,.2f} | {row['signal']} |\n"
        if len(df_tv_only) > 15:
            report_md += f"| *...and {len(df_tv_only) - 15} more* | | | | | | |\n"
    else:
        report_md += "| No missed trades | — | — | — | — | — | — |\n"
        
    report_md += f"""
### 2. Unplanned Trades (Dhan Only: {len(df_dhan_only)} Trades)
These executions occurred in Dhan but were not found in the TradingView backtest directory for this period. Common causes include manual overrides, leftover positions from prior runs, or symbol watchlist mismatch.

| Exit Date | Symbol | Side | Dhan Entry Price | Dhan Exit Price | Dhan Net P&L (INR) | Dhan Charges |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
"""
    
    if not df_dhan_only.empty:
        df_dhan_only_df = pd.DataFrame(df_dhan_only)
        for _, row in df_dhan_only_df.head(15).iterrows():
            report_md += f"| {row['exit_time'].strftime('%Y-%m-%d')} | **{row['symbol']}** | {row['side']} | ₹{row['entry_price']:,.2f} | ₹{row['exit_price']:,.2f} | ₹{row['net_pnl']:+,.2f} | ₹{row['charges']:,.2f} |\n"
        if len(df_dhan_only) > 15:
            report_md += f"| *...and {len(df_dhan_only) - 15} more* | | | | | | |\n"
    else:
        report_md += "| No unplanned trades | — | — | — | — | — | — |\n"
        
    report_md += """
---

## 🛠️ Recommendations for Slippage & Discrepancy Reduction

1. **Webhook Response Latency Audit:** Analyze the time delays between TradingView alerts firing and Dhan orders completing. If entry drift averages more than 5 seconds, check network routing or consider optimizing the API server connection.
2. **Trailing SL Execution Slippage:** If Trailing SL shows the highest negative slippage, it is likely due to market order fills when the stop triggers. Consider switching to limit stop orders or reducing size during high-volatility sessions.
3. **API Integrity checks:** The missed trades represents a significant drag. Implement a daily alert-trade reconciliation script to identify disconnections before they persist.
"""

    with open(report_path, "w") as f:
        f.write(report_md)
    print(f"Report written to {report_path}")

# Mock data generator for dry run validation
def generate_mock_data(tv_dir, mock_file_path):
    print("Generating mock Dhan executed trades data for dry run validation...")
    tv_files = glob.glob(os.path.join(tv_dir, "*.csv"))
    if not tv_files:
        print("No TV CSV files found to generate mock data.")
        return
        
    # Read trades from 1 random CSV file
    df_tv = load_tv_trades(tv_dir, pd.to_datetime("2026-06-01"))
    if df_tv.empty:
        print("No TV trades loaded. Cannot generate mock data.")
        return
        
    mock_realized = []
    # Sample 80% of TV trades to simulate executed trades with minor slippage and delay
    sampled_tv = df_tv.sample(frac=0.8, random_state=42)
    
    for idx, tv in sampled_tv.iterrows():
        # Inject minor slippage
        # Long Entry: Buy higher by 0.05%
        # Long Exit: Sell lower by 0.08%
        # Short Entry: Sell lower by 0.05%
        # Short Exit: Buy higher by 0.08%
        if tv['direction'] == 'LONG':
            entry_slip = 1.0005
            exit_slip = 0.9992
        else:
            entry_slip = 0.9995
            exit_slip = 1.0008
            
        entry_price = tv['entry_price'] * entry_slip
        exit_price = tv['exit_price'] * exit_slip
        qty = tv['quantity']
        
        # Gross pnl
        side_mult = 1 if tv['direction'] == 'LONG' else -1
        gross_pnl = (exit_price - entry_price) * qty * side_mult
        charges = 20.0 + (entry_price + exit_price) * qty * 0.0003  # simulated broker charges
        net_pnl = gross_pnl - charges
        
        # Inject timing drift (30s to 3 mins delay)
        entry_delay = np.random.uniform(30, 180) # seconds
        exit_delay = np.random.uniform(30, 180) # seconds
        
        entry_time = tv['entry_time'] + pd.to_timedelta(entry_delay, unit='s')
        exit_time = tv['exit_time'] + pd.to_timedelta(exit_delay, unit='s')
        
        mock_realized.append({
            'account_label': 'Mock Live Account',
            'client_id': '1110998323',
            'symbol': tv['symbol'],
            'side': tv['direction'],
            'quantity': qty,
            'entry_price': entry_price,
            'exit_price': exit_price,
            'gross_pnl': gross_pnl,
            'charges': charges,
            'net_pnl': net_pnl,
            'entry_time': entry_time.strftime('%Y-%m-%d %H:%M:%S'),
            'exit_time': exit_time.strftime('%Y-%m-%d %H:%M:%S'),
            'product_type': 'MIS',
            'trade_type': 'equity_intraday',
            'exchange_segment': 'NSE_CM'
        })
        
    # Add 2 completely unplanned trades to simulate Dhan only trades
    for i in range(2):
        symbol = "RELIANCE" if i == 0 else "TCS"
        mock_realized.append({
            'account_label': 'Mock Live Account',
            'client_id': '1110998323',
            'symbol': symbol,
            'side': 'LONG',
            'quantity': 10,
            'entry_price': 2500.0,
            'exit_price': 2520.0,
            'gross_pnl': 200.0,
            'charges': 15.0,
            'net_pnl': 185.0,
            'entry_time': '2026-06-20 10:00:00',
            'exit_time': '2026-06-20 11:30:00',
            'product_type': 'MIS',
            'trade_type': 'equity_intraday',
            'exchange_segment': 'NSE_CM'
        })
        
    os.makedirs(os.path.dirname(mock_file_path), exist_ok=True)
    with open(mock_file_path, 'w') as f:
        json.dump({'realized_trades': mock_realized}, f, indent=2)
    print(f"Mock executed trades saved to {mock_file_path}")

def main():
    parser = argparse.ArgumentParser(description="Bollinger Band ADX Dhan vs TV Benchmarking System")
    parser.add_argument("--tv-dir", default="/Users/sajal/Documents/AlgoPine/ADXBB/BB_ADX_2021_To_JUNE26", help="Path to TradingView CSV directory")
    parser.add_argument("--watchlist", default="/Users/sajal/Documents/AlgoPine/ADXBB/BB_ADX_LIVE.txt", help="Path to BB_ADX symbol whitelist file")
    parser.add_argument("--dhan-file", help="Path to Dhan realized trades JSON file (loads locally instead of API)")
    parser.add_argument("--token", help="Fresh Dhan access token to override default config lookup")
    parser.add_argument("--client-id", default="1110998323", help="Dhan Client ID")
    parser.add_argument("--start-date", default="2026-06-01", help="Benchmarking start date filter (exits on or after this date)")
    parser.add_argument("--date-tolerance", type=int, default=0, help="Entry date tolerance in days to match trades")
    parser.add_argument("--capital-limit", type=float, default=25000.0, help="Capital boundary for BB_ADX strategy classification")
    parser.add_argument("--max-pages", type=int, default=50, help="Maximum API request pages for trade history")
    parser.add_argument("--output-dir", default="/Users/sajal/.gemini/antigravity/brain/3db646fc-0f6b-4065-9de1-1854e7eb69a8", help="Output folder to save reports and charts")
    parser.add_argument("--dry-run", action="store_true", help="Generate mock live trade records and validate benchmarking logic without live API query")
    args = parser.parse_args()
    
    # Overriding token in environment/secrets if passed as arg
    if args.token:
        secrets_dir = "/Users/sajal/Documents/AlgoPine/.secrets"
        os.makedirs(secrets_dir, exist_ok=True)
        # Update dhan_data_api.json
        dhan_api_creds = {
            "client_id": args.client_id,
            "access_token": args.token,
            "updated_at": datetime.now().isoformat()
        }
        with open(os.path.join(secrets_dir, "dhan_data_api.json"), "w") as f:
            json.dump(dhan_api_creds, f, indent=2)
        print("Updated local dhan_data_api.json with provided access token.")
        
    start_dt = parse_date(args.start_date)
    
    # 1. Load Whitelist symbols
    whitelist_symbols = load_bb_adx_watchlist(args.watchlist)
    print(f"Loaded whitelist of {len(whitelist_symbols)} symbols from BB_ADX_LIVE.txt")
    
    # 2. Load TV Benchmark Trades
    df_tv = load_tv_trades(args.tv_dir, start_dt)
    print(f"Loaded {len(df_tv)} total TradingView closed trades on or after {args.start_date}")
    
    # 3. Dry run mock data generation if requested
    if args.dry_run:
        mock_file = "/Users/sajal/Documents/AlgoPine/scratch/dhan_trades_mock.json"
        generate_mock_data(args.tv_dir, mock_file)
        args.dhan_file = mock_file
        
    # 4. Load Dhan executed trades
    df_dhan = load_dhan_trades(args, whitelist_symbols)
    print(f"Loaded {len(df_dhan)} total Dhan executed closed trades matching strategy criteria")
    
    if df_dhan.empty and not args.dry_run:
        print("\nDhan trade list is empty. Note: Either no trades matched the sizing filter (<25K capital) and symbol whitelist, or the Dhan API token is expired/invalid.")
        print("To proceed with a dry-run validation of the benchmarking logic, rerun with the '--dry-run' flag:")
        print("  python3 scripts/benchmark_dhan_tv.py --dry-run")
        sys.exit(0)
        
    # 5. Perform trade matching
    df_matched, df_tv_only, df_dhan_only = perform_benchmarking(df_tv, df_dhan, args.date_tolerance)
    print(f"\nBenchmarking Results:")
    print(f"  Matched trades: {len(df_matched)}")
    print(f"  TradingView only (Missed): {len(df_tv_only)}")
    print(f"  Dhan only (Unplanned): {len(df_dhan_only)}")
    
    # 6. Save data frames to CSV
    os.makedirs(args.output_dir, exist_ok=True)
    df_matched.to_csv(os.path.join(args.output_dir, 'benchmark_matched_trades.csv'), index=False)
    df_tv_only.to_csv(os.path.join(args.output_dir, 'benchmark_missed_trades.csv'), index=False)
    df_dhan_only.to_csv(os.path.join(args.output_dir, 'benchmark_unplanned_trades.csv'), index=False)
    
    # 7. Generate reports and plots
    generate_charts(df_matched, df_tv, df_dhan, args.output_dir)
    generate_report(df_matched, df_tv_only, df_dhan_only, args, whitelist_symbols)
    print("\nBenchmarking complete. View reports in the artifacts directory.")

if __name__ == '__main__':
    main()
