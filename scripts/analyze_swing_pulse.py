#!/usr/bin/env python3
import os
import glob
import pandas as pd
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
from datetime import datetime

# Define directories and file paths
TARGET_DIR = "/Users/sajal/Documents/AlgoPine/Swing/Target"
OUTPUT_DIR = "/Users/sajal/Documents/AlgoPine/Swing"
COMBINED_TRADES_CSV = os.path.join(OUTPUT_DIR, "combined_trades.csv")
RATIOS_MD = os.path.join(OUTPUT_DIR, "swing_pulse_ratios.md")

# Helper to format currency
def format_rupees(val):
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return "₹0.00"
    if val < 0:
        return f"-₹{abs(val):,.2f}"
    return f"₹{val:,.2f}"

# 1. Parse and Aggregate Trades
print("Parsing and aggregating trades from target files...")
files = glob.glob(os.path.join(TARGET_DIR, "Swing_Impulse_Test_*.csv"))
print(f"Found {len(files)} CSV files to parse.")

all_trades = []

for idx, f in enumerate(files):
    basename = os.path.basename(f)
    parts = basename.replace("Swing_Impulse_Test_", "").split("_")
    if len(parts) >= 2:
        exchange = parts[0]
        symbol_name = "_".join(parts[1:-1])
        symbol = f"{exchange}:{symbol_name}"
    else:
        symbol = basename

    try:
        df = pd.read_csv(f)
    except Exception as e:
        print(f"Error reading {basename}: {e}")
        continue

    if df.empty:
        continue

    grouped = df.groupby('Trade number')
    for trade_num, group in grouped:
        entry_row = group[group['Type'] == 'Entry long']
        exit_row = group[group['Type'] == 'Exit long']

        if entry_row.empty and exit_row.empty:
            continue

        trade_info = {
            'symbol': symbol,
            'trade_number': trade_num,
        }

        # Entry fields
        if not entry_row.empty:
            row = entry_row.iloc[0]
            trade_info['entry_date'] = row['Date and time']
            trade_info['entry_price'] = row['Price INR']
            trade_info['entry_signal'] = row['Signal']
            trade_info['size_qty'] = row['Size (qty)']
            trade_info['size_value'] = row['Size (value)']
        else:
            trade_info['entry_date'] = None
            trade_info['entry_price'] = None
            trade_info['entry_signal'] = None
            trade_info['size_qty'] = None
            trade_info['size_value'] = None

        # Exit fields
        if not exit_row.empty:
            row = exit_row.iloc[0]
            trade_info['exit_date'] = row['Date and time']
            trade_info['exit_price'] = row['Price INR']
            trade_info['exit_signal'] = row['Signal']
            trade_info['pnl_inr'] = row['Net PnL INR']
            trade_info['pnl_pct'] = row['Net PnL %']
            trade_info['fav_excursion_inr'] = row['Favorable excursion INR']
            trade_info['fav_excursion_pct'] = row['Favorable excursion %']
            trade_info['adv_excursion_inr'] = row['Adverse excursion INR']
            trade_info['adv_excursion_pct'] = row['Adverse excursion %']
        else:
            trade_info['exit_date'] = None
            trade_info['exit_price'] = None
            trade_info['exit_signal'] = None
            trade_info['pnl_inr'] = None
            trade_info['pnl_pct'] = None
            trade_info['fav_excursion_inr'] = None
            trade_info['fav_excursion_pct'] = None
            trade_info['adv_excursion_inr'] = None
            trade_info['adv_excursion_pct'] = None

        all_trades.append(trade_info)

trades_df = pd.DataFrame(all_trades)
print(f"Successfully aggregated {len(trades_df)} trades.")

# Convert date columns to datetime
trades_df['entry_datetime'] = pd.to_datetime(trades_df['entry_date'], errors='coerce')
trades_df['exit_datetime'] = pd.to_datetime(trades_df['exit_date'], errors='coerce')

# Drop trades that are completely missing exit dates (still open) for performance ratios calculation
open_trades_count = trades_df['exit_date'].isna().sum()
if open_trades_count > 0:
    print(f"Warning: {open_trades_count} trades are still open (missing exit date). They will be excluded from ratios.")
    trades_df = trades_df.dropna(subset=['exit_date']).copy()

# Calculate days held
trades_df['days_held'] = (trades_df['exit_datetime'] - trades_df['entry_datetime']).dt.days

# Sort chronologically by exit date for equity curve calculations
trades_df = trades_df.sort_values(by=['exit_datetime', 'entry_datetime']).reset_index(drop=True)

# Save combined trades to CSV
trades_df.to_csv(COMBINED_TRADES_CSV, index=False)
print(f"Saved combined trades to {COMBINED_TRADES_CSV}")

# Helper: calculate concurrency stats
def calculate_concurrency(df_subset):
    if df_subset.empty:
        return 0.0, 0
        
    active_dates = []
    for _, row in df_subset.iterrows():
        if pd.notna(row['entry_datetime']) and pd.notna(row['exit_datetime']):
            active_dates.extend(pd.date_range(start=row['entry_datetime'], end=row['exit_datetime']))
            
    if not active_dates:
        return 0.0, 0
        
    daily_counts = pd.Series(active_dates).value_counts()
    full_range = pd.date_range(start=df_subset['entry_datetime'].min(), end=df_subset['exit_datetime'].max())
    daily_counts = daily_counts.reindex(full_range, fill_value=0)
    
    return daily_counts.mean(), daily_counts.max()

# 2. Performance Metrics Calculator
def calculate_ratios(df_subset):
    if df_subset.empty:
        return {}

    total_trades = len(df_subset)
    wins = df_subset[df_subset['pnl_pct'] > 0]
    losses = df_subset[df_subset['pnl_pct'] < 0]
    breakeven = df_subset[df_subset['pnl_pct'] == 0]

    n_wins = len(wins)
    n_losses = len(losses)
    n_be = len(breakeven)

    win_rate = (n_wins / total_trades) * 100 if total_trades > 0 else 0
    loss_rate = (n_losses / total_trades) * 100 if total_trades > 0 else 0
    be_rate = (n_be / total_trades) * 100 if total_trades > 0 else 0

    net_pnl_pct = df_subset['pnl_pct'].sum()
    net_pnl_inr = df_subset['pnl_inr'].sum()

    avg_win = wins['pnl_pct'].mean() if n_wins > 0 else 0
    avg_loss = losses['pnl_pct'].mean() if n_losses > 0 else 0
    median_win = wins['pnl_pct'].median() if n_wins > 0 else 0
    median_loss = losses['pnl_pct'].median() if n_losses > 0 else 0

    avg_win_inr = wins['pnl_inr'].mean() if n_wins > 0 else 0
    avg_loss_inr = losses['pnl_inr'].mean() if n_losses > 0 else 0
    median_win_inr = wins['pnl_inr'].median() if n_wins > 0 else 0
    median_loss_inr = losses['pnl_inr'].median() if n_losses > 0 else 0

    mean_return = df_subset['pnl_pct'].mean() if total_trades > 0 else 0
    median_return = df_subset['pnl_pct'].median() if total_trades > 0 else 0
    
    mean_return_inr = df_subset['pnl_inr'].mean() if total_trades > 0 else 0
    median_return_inr = df_subset['pnl_inr'].median() if total_trades > 0 else 0

    max_win = df_subset['pnl_pct'].max() if total_trades > 0 else 0
    max_loss = df_subset['pnl_pct'].min() if total_trades > 0 else 0
    
    max_win_inr = df_subset['pnl_inr'].max() if total_trades > 0 else 0
    max_loss_inr = df_subset['pnl_inr'].min() if total_trades > 0 else 0

    realized_rr = avg_win / abs(avg_loss) if avg_loss != 0 else 0
    profit_factor = wins['pnl_pct'].sum() / abs(losses['pnl_pct'].sum()) if losses['pnl_pct'].sum() != 0 else float('inf')

    std_dev = df_subset['pnl_pct'].std()
    sqn = (mean_return / std_dev) * np.sqrt(total_trades) if (std_dev and std_dev > 0) else 0

    # Kelly Estimate
    kelly = win_rate / 100.0 - (loss_rate / 100.0) / realized_rr if realized_rr > 0 else 0
    be_win_rate = (1 / (1 + realized_rr)) * 100 if realized_rr > 0 else 0
    edge = win_rate - be_win_rate

    # Chronological Max Drawdown
    sorted_sub = df_subset.sort_values(by='exit_datetime').reset_index(drop=True)
    sorted_sub['cum_pnl'] = sorted_sub['pnl_pct'].cumsum()
    sorted_sub['peak'] = sorted_sub['cum_pnl'].cummax()
    sorted_sub['peak'] = np.maximum(sorted_sub['peak'], 0)
    sorted_sub['drawdown'] = sorted_sub['peak'] - sorted_sub['cum_pnl']
    max_dd = sorted_sub['drawdown'].max()
    
    # Chronological Max Drawdown in Rupees
    sorted_sub['cum_pnl_inr'] = sorted_sub['pnl_inr'].cumsum()
    sorted_sub['peak_inr'] = sorted_sub['cum_pnl_inr'].cummax()
    sorted_sub['peak_inr'] = np.maximum(sorted_sub['peak_inr'], 0)
    sorted_sub['drawdown_inr'] = sorted_sub['peak_inr'] - sorted_sub['cum_pnl_inr']
    max_dd_inr = sorted_sub['drawdown_inr'].max()

    # Consecutive wins and losses
    consecutive_wins = 0
    consecutive_losses = 0
    max_cons_wins = 0
    max_cons_losses = 0
    for val in sorted_sub['pnl_pct']:
        if val > 0:
            consecutive_wins += 1
            consecutive_losses = 0
            max_cons_wins = max(max_cons_wins, consecutive_wins)
        elif val < 0:
            consecutive_losses += 1
            consecutive_wins = 0
            max_cons_losses = max(max_cons_losses, consecutive_losses)
        else:
            consecutive_wins = 0
            consecutive_losses = 0

    # Days held
    avg_days_held = df_subset['days_held'].mean()
    avg_days_wins = wins['days_held'].mean() if n_wins > 0 else 0
    avg_days_losses = losses['days_held'].mean() if n_losses > 0 else 0

    avg_concurrent, peak_concurrent = calculate_concurrency(df_subset)

    return {
        'total_trades': total_trades,
        'wins': n_wins,
        'wins_pct': win_rate,
        'losses': n_losses,
        'losses_pct': loss_rate,
        'be': n_be,
        'be_pct': be_rate,
        'net_pnl': net_pnl_pct,
        'net_pnl_inr': net_pnl_inr,
        'profit_factor': profit_factor,
        'realized_rr': realized_rr,
        'mean_return': mean_return,
        'median_return': median_return,
        'mean_return_inr': mean_return_inr,
        'median_return_inr': median_return_inr,
        'std_dev': std_dev,
        'sqn': sqn,
        'kelly': kelly * 100,
        'edge': edge,
        'max_dd': max_dd,
        'max_dd_inr': max_dd_inr,
        'avg_win': avg_win,
        'avg_loss': avg_loss,
        'avg_win_inr': avg_win_inr,
        'avg_loss_inr': avg_loss_inr,
        'median_win': median_win,
        'median_loss': median_loss,
        'median_win_inr': median_win_inr,
        'median_loss_inr': median_loss_inr,
        'max_win': max_win,
        'max_loss': max_loss,
        'max_win_inr': max_win_inr,
        'max_loss_inr': max_loss_inr,
        'max_cons_wins': max_cons_wins,
        'max_cons_losses': max_cons_losses,
        'avg_days_held': avg_days_held,
        'avg_days_wins': avg_days_wins,
        'avg_days_losses': avg_days_losses,
        'avg_concurrent': avg_concurrent,
        'peak_concurrent': peak_concurrent
    }

# 3. Define Periods and Generate Metrics
periods = {
    'Full Period': (trades_df['entry_datetime'].min(), trades_df['entry_datetime'].max()),
    '1995-2000': (pd.Timestamp('1995-01-01'), pd.Timestamp('2000-12-31')),
    '2000-2005': (pd.Timestamp('2000-01-01'), pd.Timestamp('2005-12-31')),
    '2005-2010': (pd.Timestamp('2005-01-01'), pd.Timestamp('2010-12-31')),
    '2010-2015': (pd.Timestamp('2010-01-01'), pd.Timestamp('2015-12-31')),
    '2015-2020': (pd.Timestamp('2015-01-01'), pd.Timestamp('2020-12-31')),
    '2020-2025': (pd.Timestamp('2020-01-01'), pd.Timestamp('2025-12-31')),
    '2021-current': (pd.Timestamp('2021-01-01'), trades_df['entry_datetime'].max())
}

ratios_results = {}
ratios_results_no_outliers = {}
subsets_clean = {}

for p_name, (start_t, end_t) in periods.items():
    subset = trades_df[(trades_df['entry_datetime'] >= start_t) & (trades_df['entry_datetime'] <= end_t)]
    ratios_results[p_name] = calculate_ratios(subset)
    
    # Identify outliers using 3-sigma filter on the specific period
    if not subset.empty:
        mean_pnl = subset['pnl_pct'].mean()
        std_pnl = subset['pnl_pct'].std()
        if pd.isna(std_pnl) or std_pnl == 0:
            subset_clean = subset.copy()
        else:
            lower_limit = mean_pnl - 3 * std_pnl
            upper_limit = mean_pnl + 3 * std_pnl
            subset_clean = subset[(subset['pnl_pct'] >= lower_limit) & (subset['pnl_pct'] <= upper_limit)].copy()
    else:
        subset_clean = pd.DataFrame()
        
    subsets_clean[p_name] = subset_clean
    ratios_results_no_outliers[p_name] = calculate_ratios(subset_clean)

# 4. Chart Plotting Functions
def plot_original_charts(p_name, subset, chart_path):
    if subset.empty:
        return
    
    sorted_sub = subset.sort_values(by='exit_datetime').reset_index(drop=True)
    sorted_sub['cum_pnl'] = sorted_sub['pnl_pct'].cumsum()
    sorted_sub['cum_pnl_inr'] = sorted_sub['pnl_inr'].cumsum()
    
    sorted_sub['peak'] = sorted_sub['cum_pnl'].cummax()
    sorted_sub['peak'] = np.maximum(sorted_sub['peak'], 0)
    sorted_sub['dd'] = sorted_sub['peak'] - sorted_sub['cum_pnl']
    
    dates = sorted_sub['exit_datetime']
    
    plt.style.use('seaborn-v0_8-whitegrid' if 'seaborn-v0_8-whitegrid' in plt.style.available else 'default')
    fig, (ax1, ax2, ax3) = plt.subplots(3, 1, figsize=(11, 11), sharex=True)
    fig.suptitle(f'Swing Pulse Performance Curves (Original) - {p_name}', fontsize=14, fontweight='bold', color='#1a1a1a')
    
    # 1. Equity Curve
    ax1.plot(dates, sorted_sub['cum_pnl'], color='#0f9d58', linewidth=1.5, label='Equity Curve (Cum P&L %)')
    ax1.fill_between(dates, 0, sorted_sub['cum_pnl'], color='#0f9d58', alpha=0.1)
    ax1.set_title('Equity Curve (Cumulative Return)', fontsize=11, fontweight='bold')
    ax1.set_ylabel('Total Return %')
    ax1.yaxis.set_major_formatter(mticker.PercentFormatter(xmax=100.0))
    ax1.grid(True, linestyle='--', alpha=0.5)
    
    # Add twin axis for INR
    ax1_twin = ax1.twinx()
    ax1_twin.plot(dates, sorted_sub['cum_pnl_inr'], color='#0f9d58', alpha=0.0) # invisible
    ax1_twin.set_ylabel('Rupees (INR)')
    ax1_twin.yaxis.set_major_formatter(mticker.FuncFormatter(lambda x, p: f'INR {x:,.0f}'))
    ax1_twin.grid(False)
    lim1 = ax1.get_ylim()
    ax1_twin.set_ylim(lim1[0] * 1000, lim1[1] * 1000)
    
    # 2. Drawdown Curve
    ax2.fill_between(dates, 0, -sorted_sub['dd'], color='#db4437', alpha=0.7, label='Drawdown %')
    ax2.set_title('Drawdown Curve', fontsize=11, fontweight='bold')
    ax2.set_ylabel('Drawdown %')
    ax2.yaxis.set_major_formatter(mticker.PercentFormatter(xmax=100.0))
    ax2.grid(True, linestyle='--', alpha=0.5)
    
    ax2_twin = ax2.twinx()
    ax2_twin.set_ylabel('Drawdown (INR)')
    ax2_twin.yaxis.set_major_formatter(mticker.FuncFormatter(lambda x, p: f'INR {x:,.0f}'))
    ax2_twin.grid(False)
    lim2 = ax2.get_ylim()
    ax2_twin.set_ylim(lim2[0] * 1000, lim2[1] * 1000)
    
    # 3. Rolling metrics
    window = max(20, len(sorted_sub) // 20)
    rolling_mean = sorted_sub['pnl_pct'].rolling(window).mean()
    sorted_sub['is_win'] = (sorted_sub['pnl_pct'] > 0).astype(int)
    rolling_wr = sorted_sub['is_win'].rolling(window).mean() * 100
    
    ax3.plot(dates, rolling_mean, color='#ab47bc', linewidth=1.2, label=f'Rolling Return (w={window})')
    ax3.axhline(y=0, color='grey', linestyle='--', linewidth=0.8)
    ax3.set_title(f'Rolling Expectancy & Win Rate (Window size: {window} trades)', fontsize=11, fontweight='bold')
    ax3.set_ylabel('Rolling Expectancy %', color='#ab47bc')
    ax3.yaxis.set_major_formatter(mticker.PercentFormatter(xmax=100.0))
    ax3.tick_params(axis='y', labelcolor='#ab47bc')
    ax3.grid(True, linestyle='--', alpha=0.5)
    
    ax3_twin = ax3.twinx()
    ax3_twin.plot(dates, rolling_wr, color='#4285f4', linewidth=1.2, linestyle=':', label=f'Rolling Win Rate (w={window})')
    ax3_twin.set_ylabel('Rolling Win Rate %', color='#4285f4')
    ax3_twin.yaxis.set_major_formatter(mticker.PercentFormatter(xmax=100.0))
    ax3_twin.tick_params(axis='y', labelcolor='#4285f4')
    ax3_twin.grid(False)
    
    lines, labels = ax3.get_legend_handles_labels()
    lines2, labels2 = ax3_twin.get_legend_handles_labels()
    ax3.legend(lines + lines2, labels + labels2, loc='upper left', fontsize=9)
    
    plt.tight_layout(pad=2.0)
    plt.savefig(chart_path, dpi=120, bbox_inches='tight')
    plt.close()

def plot_original_monthly_chart(p_name, subset, chart_path):
    if subset.empty:
        return
    
    subset_copy = subset.copy()
    subset_copy['exit_month'] = subset_copy['exit_datetime'].dt.to_period('M')
    monthly_pnl_inr = subset_copy.groupby('exit_month')['pnl_inr'].sum()
    
    months = [str(m) for m in monthly_pnl_inr.index]
    values_inr = monthly_pnl_inr.values
    
    plt.style.use('seaborn-v0_8-whitegrid' if 'seaborn-v0_8-whitegrid' in plt.style.available else 'default')
    fig_width = max(10, len(months) * 0.25)
    fig, ax = plt.subplots(figsize=(fig_width, 6))
    
    colors = ['#0f9d58' if v >= 0 else '#db4437' for v in values_inr]
    ax.bar(months, values_inr, color=colors, edgecolor='grey', alpha=0.8)
    ax.axhline(y=0, color='black', linestyle='-', linewidth=0.8)
    
    ax.set_title(f'Monthly Realized P&L (INR) - {p_name}', fontsize=14, fontweight='bold')
    ax.set_xlabel('Month (YYYY-MM)')
    ax.set_ylabel('Net P&L (INR)')
    ax.yaxis.set_major_formatter(mticker.FuncFormatter(lambda x, p: f'INR {x:,.0f}'))
    
    plt.xticks(rotation=90, fontsize=8)
    
    ax_twin = ax.twinx()
    ax_twin.set_ylabel('Total Return %')
    ax_twin.yaxis.set_major_formatter(mticker.PercentFormatter(xmax=100.0))
    ax_twin.grid(False)
    
    lim = ax.get_ylim()
    ax_twin.set_ylim(lim[0] / 1000, lim[1] / 1000)
    
    plt.tight_layout()
    plt.savefig(chart_path, dpi=120, bbox_inches='tight')
    plt.close()

# Comparison plot (Original vs Normalized)
def plot_normalized_comparison_charts(p_name, subset, subset_clean, chart_path):
    if subset.empty:
        return
    
    sorted_sub = subset.sort_values(by='exit_datetime').reset_index(drop=True)
    sorted_sub['cum_pnl'] = sorted_sub['pnl_pct'].cumsum()
    sorted_sub['cum_pnl_inr'] = sorted_sub['pnl_inr'].cumsum()
    sorted_sub['peak'] = sorted_sub['cum_pnl'].cummax()
    sorted_sub['peak'] = np.maximum(sorted_sub['peak'], 0)
    sorted_sub['dd'] = sorted_sub['peak'] - sorted_sub['cum_pnl']
    
    if not subset_clean.empty:
        sorted_clean = subset_clean.sort_values(by='exit_datetime').reset_index(drop=True)
        sorted_clean['cum_pnl'] = sorted_clean['pnl_pct'].cumsum()
        sorted_clean['cum_pnl_inr'] = sorted_clean['pnl_inr'].cumsum()
        sorted_clean['peak'] = sorted_clean['cum_pnl'].cummax()
        sorted_clean['peak'] = np.maximum(sorted_clean['peak'], 0)
        sorted_clean['dd'] = sorted_clean['peak'] - sorted_clean['cum_pnl']
    else:
        sorted_clean = pd.DataFrame()
        
    dates = sorted_sub['exit_datetime']
    
    plt.style.use('seaborn-v0_8-whitegrid' if 'seaborn-v0_8-whitegrid' in plt.style.available else 'default')
    fig, (ax1, ax2, ax3) = plt.subplots(3, 1, figsize=(11, 11), sharex=True)
    fig.suptitle(f'Normalized Performance Curves (Comparison) - {p_name}', fontsize=14, fontweight='bold', color='#1a1a1a')
    
    # 1. Equity Curve Comparison
    ax1.plot(dates, sorted_sub['cum_pnl'], color='#0f9d58', linewidth=1.5, label='Original (With Outliers)')
    ax1.fill_between(dates, 0, sorted_sub['cum_pnl'], color='#0f9d58', alpha=0.06)
    
    if not sorted_clean.empty:
        ax1.plot(sorted_clean['exit_datetime'], sorted_clean['cum_pnl'], color='#4285f4', linewidth=1.5, linestyle='--', label='Clean (Without Outliers)')
        ax1.fill_between(sorted_clean['exit_datetime'], 0, sorted_clean['cum_pnl'], color='#4285f4', alpha=0.06)
        
    ax1.set_title('Equity Curve Comparison (Cumulative Return %)', fontsize=11, fontweight='bold')
    ax1.set_ylabel('Total Return %')
    ax1.yaxis.set_major_formatter(mticker.PercentFormatter(xmax=100.0))
    ax1.legend(loc='upper left', fontsize=9)
    ax1.grid(True, linestyle='--', alpha=0.5)
    
    ax1_twin = ax1.twinx()
    ax1_twin.plot(dates, sorted_sub['cum_pnl_inr'], color='#0f9d58', alpha=0.0) # invisible
    ax1_twin.set_ylabel('Rupees (INR)')
    ax1_twin.yaxis.set_major_formatter(mticker.FuncFormatter(lambda x, p: f'INR {x:,.0f}'))
    ax1_twin.grid(False)
    lim1 = ax1.get_ylim()
    ax1_twin.set_ylim(lim1[0] * 1000, lim1[1] * 1000)
    
    # 2. Drawdown Curve Comparison
    ax2.fill_between(dates, 0, -sorted_sub['dd'], color='#db4437', alpha=0.4, label='Original Drawdown')
    if not sorted_clean.empty:
        ax2.plot(sorted_clean['exit_datetime'], -sorted_clean['dd'], color='#e377c2', linewidth=1.2, linestyle='--', label='Clean Drawdown')
        
    ax2.set_title('Drawdown Curve Comparison (Percentage)', fontsize=11, fontweight='bold')
    ax2.set_ylabel('Drawdown %')
    ax2.yaxis.set_major_formatter(mticker.PercentFormatter(xmax=100.0))
    ax2.legend(loc='lower left', fontsize=9)
    ax2.grid(True, linestyle='--', alpha=0.5)
    
    ax2_twin = ax2.twinx()
    ax2_twin.yaxis.set_major_formatter(mticker.FuncFormatter(lambda x, p: f'INR {x:,.0f}'))
    ax2_twin.grid(False)
    lim2 = ax2.get_ylim()
    ax2_twin.set_ylim(lim2[0] * 1000, lim2[1] * 1000)
    
    # 3. Rolling Expectancy Comparison
    window = max(20, len(sorted_sub) // 20)
    rolling_mean_orig = sorted_sub['pnl_pct'].rolling(window).mean()
    ax3.plot(dates, rolling_mean_orig, color='#ab47bc', linewidth=1.2, label=f'Original Rolling Return (w={window})')
    
    if not sorted_clean.empty:
        window_clean = max(20, len(sorted_clean) // 20)
        rolling_mean_clean = sorted_clean['pnl_pct'].rolling(window_clean).mean()
        ax3.plot(sorted_clean['exit_datetime'], rolling_mean_clean, color='#ff7f0e', linewidth=1.2, linestyle='--', label=f'Clean Rolling Return (w={window_clean})')
        
    ax3.axhline(y=0, color='grey', linestyle='--', linewidth=0.8)
    ax3.set_title('Rolling Expectancy Comparison (Moving Average Return %)', fontsize=11, fontweight='bold')
    ax3.set_ylabel('Expectancy %')
    ax3.yaxis.set_major_formatter(mticker.PercentFormatter(xmax=100.0))
    ax3.legend(loc='upper left', fontsize=9)
    ax3.grid(True, linestyle='--', alpha=0.5)
    
    plt.tight_layout(pad=2.0)
    plt.savefig(chart_path, dpi=120, bbox_inches='tight')
    plt.close()

def plot_normalized_monthly_chart(p_name, subset, subset_clean, chart_path):
    if subset.empty:
        return
    
    sub_orig = subset.copy()
    sub_orig['exit_month'] = sub_orig['exit_datetime'].dt.to_period('M')
    monthly_orig = sub_orig.groupby('exit_month')['pnl_inr'].sum()
    
    if not subset_clean.empty:
        sub_clean = subset_clean.copy()
        sub_clean['exit_month'] = sub_clean['exit_datetime'].dt.to_period('M')
        monthly_clean = sub_clean.groupby('exit_month')['pnl_inr'].sum()
    else:
        monthly_clean = pd.Series()
        
    all_months = sorted(list(set(monthly_orig.index).union(set(monthly_clean.index))))
    months_str = [str(m) for m in all_months]
    
    monthly_orig = monthly_orig.reindex(all_months, fill_value=0.0)
    monthly_clean = monthly_clean.reindex(all_months, fill_value=0.0)
    
    plt.style.use('seaborn-v0_8-whitegrid' if 'seaborn-v0_8-whitegrid' in plt.style.available else 'default')
    fig_width = max(10, len(months_str) * 0.35)
    fig, ax = plt.subplots(figsize=(fig_width, 6))
    
    x = np.arange(len(months_str))
    width = 0.35
    
    ax.bar(x - width/2, monthly_orig.values, width, label='Original Realized P&L', color='#db4437', alpha=0.7)
    ax.bar(x + width/2, monthly_clean.values, width, label='Clean (No Outliers)', color='#0f9d58', alpha=0.7)
    
    ax.axhline(y=0, color='black', linestyle='-', linewidth=0.8)
    ax.set_title(f'Monthly Realized P&L Outlier Comparison - {p_name}', fontsize=14, fontweight='bold')
    ax.set_xlabel('Month (YYYY-MM)')
    ax.set_ylabel('Net P&L (INR)')
    ax.set_xticks(x)
    ax.set_xticklabels(months_str, rotation=90, fontsize=8)
    ax.yaxis.set_major_formatter(mticker.FuncFormatter(lambda x, p: f'INR {x:,.0f}'))
    ax.legend(loc='upper right', fontsize=10)
    
    ax_twin = ax.twinx()
    ax_twin.set_ylabel('Total Return %')
    ax_twin.yaxis.set_major_formatter(mticker.PercentFormatter(xmax=100.0))
    ax_twin.grid(False)
    
    lim = ax.get_ylim()
    ax_twin.set_ylim(lim[0] / 1000, lim[1] / 1000)
    
    plt.tight_layout()
    plt.savefig(chart_path, dpi=120, bbox_inches='tight')
    plt.close()

# 5. Function to generate detailed reports
def generate_detailed_report(p_name, subset, r, file_path, chart_filename, monthly_chart_filename, output_abs_dir, is_normalized=False):
    if subset.empty:
        return

    # Yearly breakdown
    subset_copy = subset.copy()
    subset_copy['entry_year'] = subset_copy['entry_datetime'].dt.year
    y_stats = []
    y_groups = subset_copy.groupby('entry_year')
    for yr, group in sorted(y_groups):
        y_wins = group[group['pnl_pct'] > 0]
        y_losses = group[group['pnl_pct'] < 0]
        y_total = len(group)
        y_win_rate = (len(y_wins) / y_total) * 100 if y_total > 0 else 0
        y_pnl_pct = group['pnl_pct'].sum()
        y_pnl_inr = group['pnl_inr'].sum()
        y_stats.append(f"| {int(yr)} | {y_total:,} | {len(y_wins):,} | {len(y_losses):,} | {y_win_rate:.2f}% | {format_rupees(y_pnl_inr)} ({y_pnl_pct:+.2f}%) |")

    # Exit Signals Performance
    exit_counts = subset_copy['exit_signal'].fillna('Unknown').value_counts()
    exit_reasons = []
    for label, count in exit_counts.items():
        sub = subset_copy[subset_copy['exit_signal'] == label]
        avg_ret_pct = sub['pnl_pct'].mean()
        avg_ret_inr = sub['pnl_inr'].mean()
        tot_ret_pct = sub['pnl_pct'].sum()
        tot_ret_inr = sub['pnl_inr'].sum()
        exit_reasons.append(f"| {label} | {count:,} | {format_rupees(avg_ret_inr)} ({avg_ret_pct:+.4f}%) | {format_rupees(tot_ret_inr)} ({tot_ret_pct:+.2f}%) |")

    # Top/Bottom symbols
    symbol_groups = subset_copy.groupby('symbol')
    symbol_pnl = []
    for sym, group in symbol_groups:
        symbol_pnl.append({
            'symbol': sym,
            'trades': len(group),
            'net_pnl_pct': group['pnl_pct'].sum(),
            'net_pnl_inr': group['pnl_inr'].sum(),
            'avg_pnl_pct': group['pnl_pct'].mean(),
            'avg_pnl_inr': group['pnl_inr'].mean()
        })
    symbol_pnl_df = pd.DataFrame(symbol_pnl)
    top_syms = symbol_pnl_df.sort_values(by='net_pnl_pct', ascending=False).head(10)
    bottom_syms = symbol_pnl_df.sort_values(by='net_pnl_pct', ascending=True).head(10)

    top_symbols_table = []
    for idx, (_, row) in enumerate(top_syms.iterrows(), 1):
        top_symbols_table.append(f"| {idx} | {row['symbol']} | {row['trades']:,} | {format_rupees(row['net_pnl_inr'])} ({row['net_pnl_pct']:+.2f}%) | {format_rupees(row['avg_pnl_inr'])} ({row['avg_pnl_pct']:+.4f}%) |")

    bottom_symbols_table = []
    for idx, (_, row) in enumerate(bottom_syms.iterrows(), 1):
        bottom_symbols_table.append(f"| {idx} | {row['symbol']} | {row['trades']:,} | {format_rupees(row['net_pnl_inr'])} ({row['net_pnl_pct']:+.2f}%) | {format_rupees(row['avg_pnl_inr'])} ({row['avg_pnl_pct']:+.4f}%) |")

    # Format ratios overview
    ratios_overview = f"""| Metric | Value |
|---|---:|
| **Total Trades** | {r.get('total_trades', 0):,} |
| **Wins** | {r.get('wins', 0):,} ({r.get('wins_pct', 0):.2f}%) |
| **Losses** | {r.get('losses', 0):,} ({r.get('losses_pct', 0):.2f}%) |
| **Breakeven** | {r.get('be', 0):,} ({r.get('be_pct', 0):.2f}%) |
| **Average Running Trades** | **{r.get('avg_concurrent', 0):.2f} open positions** (concurrency) |
| **Peak Running Trades** | **{r.get('peak_concurrent', 0):,} open positions** (max capacity) |
| **Net P&L (INR / %)** | **{format_rupees(r.get('net_pnl_inr', 0))} ({r.get('net_pnl', 0):+.2f}%)** |
| **Profit Factor** | {r.get('profit_factor', 0):.3f} |
| **Realized R:R / Payoff Ratio** | {r.get('realized_rr', 0):.3f} |
| **Mean Return per Trade** | {format_rupees(r.get('mean_return_inr', 0))} ({r.get('mean_return', 0):+.4f}%) |
| **Median Return per Trade** | {format_rupees(r.get('median_return_inr', 0))} ({r.get('median_return', 0):+.4f}%) |
| **Average Win** | {format_rupees(r.get('avg_win_inr', 0))} ({r.get('avg_win', 0):+.4f}%) |
| **Average Loss** | {format_rupees(r.get('avg_loss_inr', 0))} ({r.get('avg_loss', 0):+.4f}%) |
| **Median Win** | {format_rupees(r.get('median_win_inr', 0))} ({r.get('median_win', 0):+.4f}%) |
| **Median Loss** | {format_rupees(r.get('median_loss_inr', 0))} ({r.get('median_loss', 0):+.4f}%) |
| **Standard Deviation of Returns** | {r.get('std_dev', 0):.4f}% |
| **System Quality Number (SQN)** | {r.get('sqn', 0):.2f} |
| **Kelly Estimate** | {r.get('kelly', 0):.2f}% (Edge: {r.get('edge', 0):+.2f}%) |
| **Max Drawdown** | {format_rupees(r.get('max_dd_inr', 0))} ({r.get('max_dd', 0):.2f}%) |
| **Max Single Win** | {format_rupees(r.get('max_win_inr', 0))} ({r.get('max_win', 0):+.2f}%) |
| **Max Single Loss** | {format_rupees(r.get('max_loss_inr', 0))} ({r.get('max_loss', 0):+.2f}%) |
| **Average Days Held** | {r.get('avg_days_held', 0):.2f} days |
| **Average Days Held (Wins)** | {r.get('avg_days_wins', 0):.2f} days |
| **Average Days Held (Losses)** | {r.get('avg_days_losses', 0):.2f} days |"""

    chart_abs_path = os.path.join(output_abs_dir, chart_filename)
    monthly_chart_abs_path = os.path.join(output_abs_dir, monthly_chart_filename)
    
    title_suffix = " (Normalized)" if is_normalized else " (Original)"
    
    md_content = f"""# Swing Pulse Performance Ratios & Analysis - {p_name}{title_suffix}

Period Date Range: {subset['entry_date'].min()} to {subset['exit_date'].max()}
Initial Capital Allocation per Stock setup: **₹1,00,000 (1 Lakh)**
Total Trades: {len(subset):,}

## Performance Visualizations

### 1. Performance Curves
![Performance Curves]({chart_filename})
👉 **[Open High-Resolution Chart File](file://{chart_abs_path})**

### 2. Monthly Realized P&L
![Monthly Realized P&L]({monthly_chart_filename})
👉 **[Open High-Resolution Monthly P&L Chart](file://{monthly_chart_abs_path})**

---

## Ratios Overview

{ratios_overview}

---

## Yearly Performance Breakdown

| Year | Trades | Wins | Losses | Win Rate | Total P&L (Rupees / %) |
|---|---:|---:|---:|---:|---:|
{"\n".join(y_stats)}

---

## Exit Signals Performance

| Exit Reason / Signal | Count | Average Return (Rupees / %) | Total Return (Rupees / %) |
|---|---:|---:|---:|
{"\n".join(exit_reasons)}

---

## Top 10 Symbols By P&L %

| Rank | Symbol | Trades | Net P&L (Rupees / %) | Avg Return (Rupees / %) |
|---|---|---:|---:|---:|
{"\n".join(top_symbols_table)}

---

## Bottom 10 Symbols By P&L %

| Rank | Symbol | Trades | Net P&L (Rupees / %) | Avg Return (Rupees / %) |
|---|---|---:|---:|---:|
{"\n".join(bottom_symbols_table)}
"""
    with open(file_path, "w") as f:
        f.write(md_content)
    print(f"Saved ratios report to {file_path}")

# Generate all separate files
print("Generating separate charts and reports for Original and Normalized datasets...")
for p_name, (start_t, end_t) in periods.items():
    subset = trades_df[(trades_df['entry_datetime'] >= start_t) & (trades_df['entry_datetime'] <= end_t)]
    r_orig = ratios_results.get(p_name, {})
    r_clean = ratios_results_no_outliers.get(p_name, {})
    subset_clean = subsets_clean.get(p_name, pd.DataFrame())
    
    suffix = p_name.lower().replace(" ", "_").replace("-", "_")
    
    # 1. Original files
    orig_chart = f"swing_pulse_chart_{suffix}.png"
    orig_monthly = f"swing_pulse_monthly_bar_{suffix}.png"
    orig_report = os.path.join(OUTPUT_DIR, f"swing_pulse_ratios_{suffix}.md")
    
    plot_original_charts(p_name, subset, os.path.join(OUTPUT_DIR, orig_chart))
    plot_original_monthly_chart(p_name, subset, os.path.join(OUTPUT_DIR, orig_monthly))
    generate_detailed_report(p_name, subset, r_orig, orig_report, orig_chart, orig_monthly, OUTPUT_DIR, is_normalized=False)
    
    # 2. Normalized files (separate)
    norm_chart = f"swing_pulse_chart_{suffix}_normalized.png"
    norm_monthly = f"swing_pulse_monthly_bar_{suffix}_normalized.png"
    norm_report = os.path.join(OUTPUT_DIR, f"swing_pulse_ratios_{suffix}_normalized.md")
    
    plot_normalized_comparison_charts(p_name, subset, subset_clean, os.path.join(OUTPUT_DIR, norm_chart))
    plot_normalized_monthly_chart(p_name, subset, subset_clean, os.path.join(OUTPUT_DIR, norm_monthly))
    generate_detailed_report(p_name, subset_clean, r_clean, norm_report, norm_chart, norm_monthly, OUTPUT_DIR, is_normalized=True)

# 6. Generate Combined Comparison Markdown Report
print("Generating combined Markdown report...")
headers = ["Metric", "Full Period", "1995-2000", "2000-2005", "2005-2010", "2010-2015", "2015-2020", "2020-2025", "2021-current"]
markdown_table = []

metric_mapping = [
    ("Total Trades", lambda r: f"{r.get('total_trades', 0):,}"),
    ("Wins", lambda r: f"{r.get('wins', 0):,} ({r.get('wins_pct', 0):.2f}%)"),
    ("Losses", lambda r: f"{r.get('losses', 0):,} ({r.get('losses_pct', 0):.2f}%)"),
    ("Average Running Trades", lambda r: f"{r.get('avg_concurrent', 0):.2f} open"),
    ("Peak Running Trades", lambda r: f"{r.get('peak_concurrent', 0):,} open"),
    ("Net P&L (INR)", lambda r: f"{format_rupees(r.get('net_pnl_inr', 0))}"),
    ("Net P&L % (Sum)", lambda r: f"{r.get('net_pnl', 0):+.2f}%"),
    ("Profit Factor", lambda r: f"{r.get('profit_factor', 0):.3f}"),
    ("Realized R:R / Payoff", lambda r: f"{r.get('realized_rr', 0):.3f}"),
    ("Mean Return / Trade", lambda r: f"{format_rupees(r.get('mean_return_inr', 0))} ({r.get('mean_return', 0):+.4f}%)"),
    ("Median Return / Trade", lambda r: f"{format_rupees(r.get('median_return_inr', 0))} ({r.get('median_return', 0):+.4f}%)"),
    ("Std Dev of Returns", lambda r: f"{r.get('std_dev', 0):.4f}%"),
    ("System Quality No (SQN)", lambda r: f"{r.get('sqn', 0):.2f}"),
    ("Kelly Estimate", lambda r: f"{r.get('kelly', 0):.2f}% (Edge: {r.get('edge', 0):+.2f}%)"),
    ("Max Drawdown (INR)", lambda r: f"{format_rupees(r.get('max_dd_inr', 0))}"),
    ("Max Drawdown %", lambda r: f"{r.get('max_dd', 0):.2f}%"),
    ("Max Single Win", lambda r: f"{format_rupees(r.get('max_win_inr', 0))} ({r.get('max_win', 0):+.2f}%)"),
    ("Max Single Loss", lambda r: f"{format_rupees(r.get('max_loss_inr', 0))} ({r.get('max_loss', 0):+.2f}%)"),
    ("Avg Days Held", lambda r: f"{r.get('avg_days_held', 0):.2f} days"),
]

for m_label, m_func in metric_mapping:
    row = [f"**{m_label}**"]
    for h in headers[1:]:
        r = ratios_results.get(h, {})
        row.append(m_func(r) if r else "N/A")
    markdown_table.append("| " + " | ".join(row) + " |")

# Full Yearly Breakdown
trades_df['entry_year'] = trades_df['entry_datetime'].dt.year
yearly_stats = []
yearly_groups = trades_df.groupby('entry_year')
for yr, group in sorted(yearly_groups):
    y_wins = group[group['pnl_pct'] > 0]
    y_losses = group[group['pnl_pct'] < 0]
    y_total = len(group)
    y_win_rate = (len(y_wins) / y_total) * 100 if y_total > 0 else 0
    y_pnl_pct = group['pnl_pct'].sum()
    y_pnl_inr = group['pnl_inr'].sum()
    yearly_stats.append(f"| {int(yr)} | {y_total:,} | {len(y_wins):,} | {len(y_losses):,} | {y_win_rate:.2f}% | {format_rupees(y_pnl_inr)} ({y_pnl_pct:+.2f}%) |")

md_content = f"""# Swing Pulse Backtest Ratios & Analysis

Source Directory: `Swing/Target` (Aggregated 500 Symbol CSV Runs)
Date Range: {trades_df['entry_date'].min()} to {trades_df['exit_date'].max()}

## Comparison Matrix across Periods (Original Stats)

| Metric | {" | ".join(headers[1:])} |
|---|{"|---:" * len(headers[1:])}|
{"\n".join(markdown_table)}

---

## Yearly Performance Breakdown (Original)

| Year | Trades | Wins | Losses | Win Rate | Total P&L (Rupees / %) |
|---|---:|---:|---:|---:|---:|
{"\n".join(yearly_stats)}
"""

with open(RATIOS_MD, "w") as f:
    f.write(md_content)
print(f"Combined ratios report saved to {RATIOS_MD}")


# 7. Generate Dashboard Charts
print("Generating performance charts...")
fig, axes = plt.subplots(3, 2, figsize=(18, 15))
fig.suptitle('Swing Pulse Strategy - Full Period Performance Dashboard', fontsize=16, fontweight='bold', color='#1a1a1a', y=0.98)

# 1. Equity Curve
ax = axes[0, 0]
trades_df['cum_pnl'] = trades_df['pnl_pct'].cumsum()
dates = trades_df['exit_datetime']
ax.plot(dates, trades_df['cum_pnl'], color='#0f9d58', linewidth=1.5, label='Cumulative P&L %')
ax.fill_between(dates, 0, trades_df['cum_pnl'], color='#0f9d58', alpha=0.1)
ax.set_title('Equity Curve (Cumulative P&L %)', fontsize=12, fontweight='bold', color='#333333')
ax.set_ylabel('Total P&L %')
ax.yaxis.set_major_formatter(mticker.PercentFormatter(xmax=100.0))
ax.grid(True, linestyle='--', alpha=0.5)

# 2. Drawdown Curve
ax = axes[0, 1]
trades_df['peak'] = trades_df['cum_pnl'].cummax()
trades_df['peak'] = np.maximum(trades_df['peak'], 0)
trades_df['drawdown'] = trades_df['peak'] - trades_df['cum_pnl']
ax.fill_between(dates, 0, -trades_df['drawdown'], color='#db4437', alpha=0.7)
ax.set_title('Drawdown Curve %', fontsize=12, fontweight='bold', color='#333333')
ax.set_ylabel('Drawdown %')
ax.yaxis.set_major_formatter(mticker.PercentFormatter(xmax=100.0))
ax.grid(True, linestyle='--', alpha=0.5)

# 3. Distribution of returns
ax = axes[1, 0]
pnl_vals = trades_df['pnl_pct']
ax.hist(pnl_vals, bins=100, color='#4285f4', edgecolor='white', alpha=0.8, range=(-15, 20))
ax.axvline(x=0, color='grey', linestyle='--', linewidth=0.8)
ax.axvline(x=pnl_vals.mean(), color='red', linestyle='--', linewidth=1.2, label=f'Mean Return ({pnl_vals.mean():+.2f}%)')
ax.set_title('Distribution of Returns per Trade', fontsize=12, fontweight='bold', color='#333333')
ax.set_xlabel('P&L %')
ax.set_ylabel('Trade Count')
ax.legend(fontsize=9, loc='upper right')
ax.grid(True, linestyle='--', alpha=0.5)

# 4. Win/Loss/BE Pie
ax = axes[1, 1]
n_wins = len(trades_df[trades_df['pnl_pct'] > 0])
n_losses = len(trades_df[trades_df['pnl_pct'] < 0])
n_be = len(trades_df[trades_df['pnl_pct'] == 0])
ax.pie([n_wins, n_losses, n_be], labels=['Wins', 'Losses', 'Breakeven'], 
       colors=['#0f9d58', '#db4437', '#9e9e9e'], autopct='%1.1f%%', 
       startangle=140, textprops={'fontweight': 'bold', 'fontsize': 10})
ax.set_title('Trade Outcome Breakdown', fontsize=12, fontweight='bold', color='#333333')

# 5. Rolling Expectancy
ax = axes[2, 0]
rolling_window = 500
if len(trades_df) >= rolling_window:
    rolling_mean = trades_df['pnl_pct'].rolling(rolling_window).mean()
    ax.plot(dates, rolling_mean, color='#ab47bc', linewidth=1.5, label=f'{rolling_window}-Trade Rolling Mean')
    ax.axhline(y=0, color='grey', linestyle='--', linewidth=0.8)
    ax.axhline(y=pnl_vals.mean(), color='red', linestyle=':', linewidth=1.0, label=f'Overall Expectancy ({pnl_vals.mean():+.3f}%)')
    ax.set_title(f'Rolling Expectancy ({rolling_window}-Trade Window)', fontsize=12, fontweight='bold', color='#333333')
    ax.set_ylabel('Expectancy %')
    ax.yaxis.set_major_formatter(mticker.PercentFormatter(xmax=100.0))
    ax.legend(fontsize=9, loc='lower left')
    ax.grid(True, linestyle='--', alpha=0.5)
else:
    ax.text(0.5, 0.5, 'Insufficient trades for rolling analysis', ha='center', va='center')

# 6. Yearly P&L Bar Chart
ax = axes[2, 1]
yearly_groups_pnl = trades_df.groupby('entry_year')
yearly_pnl_sum = yearly_groups_pnl['pnl_pct'].sum()
yearly_pnl_sum.plot(kind='bar', color='#f4b400', ax=ax, edgecolor='grey', alpha=0.8)
ax.set_title('Net P&L % by Year', fontsize=12, fontweight='bold', color='#333333')
ax.set_xlabel('Year')
ax.set_ylabel('Net P&L %')
ax.yaxis.set_major_formatter(mticker.PercentFormatter(xmax=100.0))
plt.xticks(rotation=45)
ax.grid(True, linestyle='--', alpha=0.5)

plt.tight_layout(pad=3.0)
main_chart_path = os.path.join(OUTPUT_DIR, "swing_pulse_charts.png")
plt.savefig(main_chart_path, dpi=150, bbox_inches='tight')
plt.close()

# Sub-periods comparison chart panel
print("Generating sub-periods comparison chart...")
fig, axes = plt.subplots(4, 2, figsize=(18, 20))
fig.suptitle('Swing Pulse Strategy - Performance by Sub-Period', fontsize=16, fontweight='bold', color='#1a1a1a', y=0.98)
axes_flat = axes.flatten()

for idx, (p_name, (start_t, end_t)) in enumerate(periods.items()):
    ax = axes_flat[idx]
    sub = trades_df[(trades_df['entry_datetime'] >= start_t) & (trades_df['entry_datetime'] <= end_t)].copy()
    if sub.empty:
        ax.text(0.5, 0.5, f"{p_name}\nNo trades found", ha='center', va='center', fontsize=12)
        continue
    
    sub['sub_cum_pnl'] = sub['pnl_pct'].cumsum()
    sub['sub_peak'] = sub['sub_cum_pnl'].cummax()
    sub['sub_peak'] = np.maximum(sub['sub_peak'], 0)
    sub['sub_dd'] = sub['sub_peak'] - sub['sub_cum_pnl']
    
    sub_dates = sub['exit_datetime']
    ax.plot(sub_dates, sub['sub_cum_pnl'], color='#0f9d58', linewidth=1.2, label='Equity Curve')
    ax.fill_between(sub_dates, 0, sub['sub_cum_pnl'], color='#0f9d58', alpha=0.08)
    ax.fill_between(sub_dates, 0, -sub['sub_dd'], color='#db4437', alpha=0.5, label='Drawdown')
    ax.set_title(f"{p_name} (Trades: {len(sub):,}, Net P&L: {sub['pnl_pct'].sum():+.1f}%)", fontsize=12, fontweight='bold', color='#333333')
    ax.yaxis.set_major_formatter(mticker.PercentFormatter(xmax=100.0))
    ax.grid(True, linestyle='--', alpha=0.5)
    
    if idx == 0:
        ax.legend(fontsize=9, loc='upper left')

plt.tight_layout(pad=3.0)
sub_chart_path = os.path.join(OUTPUT_DIR, "swing_pulse_subperiods.png")
plt.savefig(sub_chart_path, dpi=150, bbox_inches='tight')
plt.close()
print("All tasks finished successfully.")
