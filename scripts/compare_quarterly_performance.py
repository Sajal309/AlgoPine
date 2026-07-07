import pandas as pd
import numpy as np
import os
import matplotlib.pyplot as plt
from openpyxl import load_workbook

# 1. Paths
trades_path = './hybrid_test/union_combined_trades_1337020.csv'
watchlist_dir = './nifty500_quarterwise_top80_tradingview_txt/'
hybrid_reverified_path = './hybrid_test/reverified_hybrid80_watchlist.txt'
hybrid_original_path = './hybrid_test/hybrid_80_watchlist (1).txt'
excel_path = './hybrid_test/quarterly_performance_comparison.xlsx'
workspace_dir = './hybrid_test/'

# Load and parse data
print("Loading trades dataset...")
df_trades = pd.read_csv(trades_path)

def parse_date(date_str):
    if pd.isna(date_str) or not date_str:
        return None
    try:
        return pd.to_datetime(date_str, format='%d/%m/%Y, %H:%M:%S')
    except Exception:
        try:
            return pd.to_datetime(date_str, format='%Y-%m-%d %H:%M:%S')
        except Exception:
            return pd.to_datetime(date_str)

print("Parsing exit dates...")
df_trades['parsed_exit_time'] = df_trades['exit_time'].apply(parse_date)
df_trades['exit_quarter'] = df_trades['parsed_exit_time'].dt.to_period('Q').apply(lambda q: str(q).replace('Q', '_Q'))

# Get list of quarters since 2020_Q2
quarters_list = sorted(df_trades['exit_quarter'].dropna().unique().tolist())
quarters_list = [q for q in quarters_list if q >= '2020_Q2']
print(f"Analyzing quarters: {quarters_list}")

# Load static watchlists
with open(hybrid_reverified_path) as f:
    hybrid_reverified_syms = set(line.strip() for line in f if line.strip())

with open(hybrid_original_path) as f:
    hybrid_original_syms = set(line.strip() for line in f if line.strip())

# Helper to map quarter to previous quarter watchlist filename
def get_watchlist_for_quarter(q_str):
    year = int(q_str.split('_')[0])
    q_num = int(q_str.split('_')[1][1])
    if q_num == 1:
        prev_year = year - 1
        prev_q_num = 4
    else:
        prev_year = year
        prev_q_num = q_num - 1
    prev_q_str = f"{prev_year}_Q{prev_q_num}"
    filename = f"top80_for_{q_str}_based_on_{prev_q_str}.txt"
    path = os.path.join(watchlist_dir, filename)
    if os.path.exists(path):
        with open(path) as f:
            return set(line.strip() for line in f if line.strip())
    else:
        print(f"Warning: Watchlist file not found at {path}")
        return None

# Helper to compute metrics
def calculate_metrics(df_subset):
    trades_count = len(df_subset)
    if trades_count == 0:
        return {'Trades': 0, 'Net_PnL': 0.0, 'Win_Rate': 0.0, 'Profit_Factor': 0.0, 'Expectancy': 0.0, 'Max_DD': 0.0}
    net_pnl = df_subset['net_pnl_inr'].sum()
    gps = df_subset[df_subset['net_pnl_inr'] > 0]['net_pnl_inr'].sum()
    gls = df_subset[df_subset['net_pnl_inr'] < 0]['net_pnl_inr'].abs().sum()
    win_rate = (df_subset['net_pnl_inr'] > 0).sum() / trades_count
    pf = gps / gls if gls != 0 else (float('inf') if gps > 0 else 1.0)
    expectancy = net_pnl / trades_count
    
    # Chronological Max Drawdown
    df_sorted = df_subset.sort_values(by='parsed_exit_time').reset_index(drop=True)
    df_sorted['cum_pnl'] = df_sorted['net_pnl_inr'].cumsum()
    df_sorted['peak'] = df_sorted['cum_pnl'].cummax()
    df_sorted['peak'] = np.maximum(df_sorted['peak'], 0.0)
    df_sorted['drawdown'] = df_sorted['peak'] - df_sorted['cum_pnl']
    max_dd = df_sorted['drawdown'].max()
    
    return {
        'Trades': trades_count,
        'Net_PnL': round(net_pnl, 2),
        'Win_Rate': round(win_rate * 100, 2),
        'Profit_Factor': round(pf, 3) if pf != float('inf') else 999.0,
        'Expectancy': round(expectancy, 2),
        'Max_DD': round(max_dd, 2)
    }

# 3. Quarter-by-quarter simulation loop
quarterly_details = []

for q in quarters_list:
    df_q = df_trades[df_trades['exit_quarter'] == q].copy()
    
    # Load Quarterwise WF Top 80
    wf_syms = get_watchlist_for_quarter(q)
    
    # Compute Retrospective Top 80 symbols for this quarter
    sym_pnl_q = df_q.groupby('symbol')['net_pnl_inr'].sum()
    retro_syms = set(sym_pnl_q.sort_values(ascending=False).head(80).index.tolist())
    
    # Subsets of trades
    trades_wf = df_q[df_q['symbol'].isin(wf_syms)] if wf_syms is not None else pd.DataFrame(columns=df_q.columns)
    trades_hybrid_rever = df_q[df_q['symbol'].isin(hybrid_reverified_syms)]
    trades_hybrid_orig = df_q[df_q['symbol'].isin(hybrid_original_syms)]
    trades_retro = df_q[df_q['symbol'].isin(retro_syms)]
    trades_market = df_q
    
    # Calculate metrics
    m_wf = calculate_metrics(trades_wf)
    m_rever = calculate_metrics(trades_hybrid_rever)
    m_orig = calculate_metrics(trades_hybrid_orig)
    m_retro = calculate_metrics(trades_retro)
    m_market = calculate_metrics(trades_market)
    
    quarterly_details.append({
        'Quarter': q,
        
        'WF_Trades': m_wf['Trades'],
        'WF_PnL': m_wf['Net_PnL'],
        'WF_WinRate': m_wf['Win_Rate'],
        'WF_PF': m_wf['Profit_Factor'],
        'WF_Exp': m_wf['Expectancy'],
        'WF_MaxDD': m_wf['Max_DD'],
        
        'Hybrid_Rever_Trades': m_rever['Trades'],
        'Hybrid_Rever_PnL': m_rever['Net_PnL'],
        'Hybrid_Rever_WinRate': m_rever['Win_Rate'],
        'Hybrid_Rever_PF': m_rever['Profit_Factor'],
        'Hybrid_Rever_Exp': m_rever['Expectancy'],
        'Hybrid_Rever_MaxDD': m_rever['Max_DD'],
        
        'Hybrid_Orig_Trades': m_orig['Trades'],
        'Hybrid_Orig_PnL': m_orig['Net_PnL'],
        'Hybrid_Orig_WinRate': m_orig['Win_Rate'],
        'Hybrid_Orig_PF': m_orig['Profit_Factor'],
        'Hybrid_Orig_Exp': m_orig['Expectancy'],
        'Hybrid_Orig_MaxDD': m_orig['Max_DD'],
        
        'Retro_Trades': m_retro['Trades'],
        'Retro_PnL': m_retro['Net_PnL'],
        'Retro_WinRate': m_retro['Win_Rate'],
        'Retro_PF': m_retro['Profit_Factor'],
        'Retro_Exp': m_retro['Expectancy'],
        'Retro_MaxDD': m_retro['Max_DD'],
        
        'Market_Trades': m_market['Trades'],
        'Market_PnL': m_market['Net_PnL'],
        'Market_WinRate': m_market['Win_Rate'],
        'Market_PF': m_market['Profit_Factor'],
        'Market_Exp': m_market['Expectancy'],
        'Market_MaxDD': m_market['Max_DD']
    })

df_sim = pd.DataFrame(quarterly_details)

# 4. Cumulative running sums
df_cum = pd.DataFrame({'Quarter': df_sim['Quarter']})
df_cum['WF_CumPnL'] = df_sim['WF_PnL'].cumsum()
df_cum['Hybrid_Rever_CumPnL'] = df_sim['Hybrid_Rever_PnL'].cumsum()
df_cum['Hybrid_Orig_CumPnL'] = df_sim['Hybrid_Orig_PnL'].cumsum()
df_cum['Retro_CumPnL'] = df_sim['Retro_PnL'].cumsum()
df_cum['Market_CumPnL'] = df_sim['Market_PnL'].cumsum()

# 5. Overall strategy summary (aggregated raw trades over the entire period)
def get_overall_summary(strategy_name, mode):
    all_selected_trades = []
    
    for q in quarters_list:
        df_q = df_trades[df_trades['exit_quarter'] == q]
        
        if mode == 'wf':
            wf_syms = get_watchlist_for_quarter(q)
            if wf_syms is not None:
                df_q_wl = df_q[df_q['symbol'].isin(wf_syms)]
            else:
                df_q_wl = pd.DataFrame(columns=df_q.columns)
        elif mode == 'hybrid_rever':
            df_q_wl = df_q[df_q['symbol'].isin(hybrid_reverified_syms)]
        elif mode == 'hybrid_orig':
            df_q_wl = df_q[df_q['symbol'].isin(hybrid_original_syms)]
        elif mode == 'retro':
            sym_pnl_q = df_q.groupby('symbol')['net_pnl_inr'].sum()
            retro_syms = sym_pnl_q.sort_values(ascending=False).head(80).index.tolist()
            df_q_wl = df_q[df_q['symbol'].isin(retro_syms)]
        else: # market
            df_q_wl = df_q
            
        all_selected_trades.append(df_q_wl)
        
    df_all_selected = pd.concat(all_selected_trades, ignore_index=True)
    metrics = calculate_metrics(df_all_selected)
    
    return {
        'Strategy': strategy_name,
        'Total_Trades': metrics['Trades'],
        'Net_PnL_INR': metrics['Net_PnL'],
        'Win_Rate_Pct': metrics['Win_Rate'],
        'Profit_Factor': metrics['Profit_Factor'],
        'Expectancy_INR': metrics['Expectancy'],
        'Max_DD_INR': metrics['Max_DD']
    }

summary_rows = [
    get_overall_summary('Quarterwise WF Top 80 (Walk-Forward)', 'wf'),
    get_overall_summary('Hybrid 80 Watchlist (Static Reverified)', 'hybrid_rever'),
    get_overall_summary('Hybrid 80 Watchlist (Static Original)', 'hybrid_orig'),
    get_overall_summary('Retrospective Top 80 (Ceiling)', 'retro'),
    get_overall_summary('All Nifty 500 (Market Baseline)', 'market')
]
df_summary = pd.DataFrame(summary_rows)

# 6. Save sheets to Excel workbook
print(f"Writing results to Excel: {excel_path}")
if os.path.exists(excel_path):
    os.remove(excel_path)
pd.DataFrame().to_excel(excel_path)

with pd.ExcelWriter(excel_path, engine='openpyxl', mode='a', if_sheet_exists='replace') as writer:
    df_sim.to_excel(writer, sheet_name='Quarterly_Details', index=False)
    df_cum.to_excel(writer, sheet_name='Cumulative_PnL', index=False)
    df_summary.to_excel(writer, sheet_name='Overall_Summary', index=False)

wb = load_workbook(excel_path)
if 'Sheet' in wb.sheetnames:
    wb.remove(wb['Sheet'])
wb.save(excel_path)

# 7. Chart Generation: Cumulative P&L curve
print("Generating Cumulative P&L Plot...")
plt.rcParams['figure.facecolor'] = '#121214'
plt.rcParams['axes.facecolor'] = '#1e1e24'
plt.rcParams['text.color'] = '#e4e4e7'
plt.rcParams['axes.labelcolor'] = '#e4e4e7'
plt.rcParams['xtick.color'] = '#a1a1aa'
plt.rcParams['ytick.color'] = '#a1a1aa'
plt.rcParams['axes.edgecolor'] = '#2e2e38'
plt.rcParams['grid.color'] = '#2e2e38'

fig, ax = plt.subplots(figsize=(14, 8))

ax.plot(df_cum['Quarter'], df_cum['Retro_CumPnL'] / 1000, label='Retrospective Top 80 (Lookahead Ceiling)', color='#a855f7', linewidth=3, marker='D', markersize=4)
ax.plot(df_cum['Quarter'], df_cum['WF_CumPnL'] / 1000, label='Quarterwise WF Top 80 (Walk-Forward)', color='#06b6d4', linewidth=3, marker='o', markersize=4)
ax.plot(df_cum['Quarter'], df_cum['Hybrid_Rever_CumPnL'] / 1000, label='Hybrid 80 (Static Reverified)', color='#10b981', linewidth=2.5, marker='s', markersize=4)
ax.plot(df_cum['Quarter'], df_cum['Hybrid_Orig_CumPnL'] / 1000, label='Hybrid 80 (Static Original)', color='#f59e0b', linewidth=2, linestyle='--', marker='^', alpha=0.8)
ax.plot(df_cum['Quarter'], df_cum['Market_CumPnL'] / 1000, label='All Nifty 500 (Market Baseline)', color='#ef4444', linewidth=2, linestyle='--', alpha=0.7)

ax.grid(axis='both', linestyle='--', alpha=0.3)
ax.set_ylabel('Cumulative P&L (in Thousands INR)', fontsize=11)
ax.set_xlabel('Quarter', fontsize=11)
ax.set_title('Cumulative Watchlist Strategy Performance Comparison\n(Quarterwise Walk-Forward vs. Static Hybrid & Retrospective Ceiling)', fontsize=14, fontweight='bold', pad=15)
plt.xticks(rotation=45, ha='right')
ax.legend(facecolor='#121214', edgecolor='#2e2e38', loc='upper left')

plt.tight_layout()
plt.savefig(os.path.join(workspace_dir, 'watchlist_quarterly_comparison_cumulative.png'), dpi=150, facecolor='#121214')
plt.close()

# 8. Chart Generation: Quarterly non-cumulative bar chart
print("Generating Quarterly Non-Cumulative Plot...")
fig, ax = plt.subplots(figsize=(16, 8))

x = np.arange(len(quarters_list))
width = 0.2

rects1 = ax.bar(x - 1.5*width, df_sim['WF_PnL'] / 1000, width, label='Quarterwise WF Top 80 (Walk-Forward)', color='#06b6d4')
rects2 = ax.bar(x - 0.5*width, df_sim['Hybrid_Rever_PnL'] / 1000, width, label='Hybrid 80 (Static Reverified)', color='#10b981')
rects3 = ax.bar(x + 0.5*width, df_sim['Hybrid_Orig_PnL'] / 1000, width, label='Hybrid 80 (Static Original)', color='#f59e0b')
rects4 = ax.bar(x + 1.5*width, df_sim['Market_PnL'] / 1000, width, label='All Nifty 500 (Market Baseline)', color='#ef4444')

ax.axhline(0, color='#e4e4e7', linewidth=1, linestyle='-', alpha=0.5)
ax.set_ylabel('Quarterly Net P&L (in Thousands INR)', fontsize=11)
ax.set_xlabel('Quarter', fontsize=11)
ax.set_title('Quarterly Non-Cumulative Performance Comparison\n(Walk-Forward vs. Static & Market)', fontsize=14, fontweight='bold', pad=15)
ax.set_xticks(x)
ax.set_xticklabels(quarters_list, rotation=45, ha='right')
ax.grid(axis='y', linestyle='--', alpha=0.3)
ax.legend(facecolor='#121214', edgecolor='#2e2e38', loc='upper right')

plt.tight_layout()
plt.savefig(os.path.join(workspace_dir, 'watchlist_quarterly_comparison_noncum.png'), dpi=150, facecolor='#121214')
plt.close()

print("All charts and Excel reports generated successfully!")
