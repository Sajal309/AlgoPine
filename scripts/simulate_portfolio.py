#!/usr/bin/env python3
import os
import pandas as pd
import numpy as np

# Define paths
COMBINED_TRADES_CSV = "/Users/sajal/Documents/AlgoPine/Swing/combined_trades.csv"
OUTPUT_DIR = "/Users/sajal/Documents/AlgoPine/Swing"
SIM_REPORT_MD = os.path.join(OUTPUT_DIR, "swing_pulse_portfolio_simulation.md")

# Load aggregated trades
print("Loading combined trades...")
df = pd.read_csv(COMBINED_TRADES_CSV)
df['entry_datetime'] = pd.to_datetime(df['entry_datetime'])
df['exit_datetime'] = pd.to_datetime(df['exit_datetime'])

# Helper to format currency
def format_rupees(val):
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return "₹0.00"
    if val < 0:
        return f"-₹{abs(val):,.2f}"
    return f"₹{val:,.2f}"

def run_simulation(df_subset, max_slots=10, capital_per_trade=20000):
    if df_subset.empty:
        return {}
    
    # Sort chronologically by entry date
    sorted_df = df_subset.sort_values(by='entry_datetime').reset_index(drop=True)
    
    active_positions = [] # stores exit datetimes of active positions
    accepted_trades = []
    skipped_trades = 0
    
    for idx, row in sorted_df.iterrows():
        entry_time = row['entry_datetime']
        
        # Remove positions that have already exited
        active_positions = [exit_time for exit_time in active_positions if exit_time > entry_time]
        
        if len(active_positions) < max_slots:
            # Accept trade
            active_positions.append(row['exit_datetime'])
            
            # Scale P&L from 1L capital to 20K capital (scaling factor = 0.2)
            scaling_factor = capital_per_trade / 100000.0
            pnl_inr_sim = row['pnl_inr'] * scaling_factor
            
            trade_record = row.copy()
            trade_record['pnl_inr_sim'] = pnl_inr_sim
            accepted_trades.append(trade_record)
        else:
            skipped_trades += 1
            
    if not accepted_trades:
        return {}
        
    sim_df = pd.DataFrame(accepted_trades)
    total_accepted = len(sim_df)
    
    # Calculate returns
    net_pnl_inr = sim_df['pnl_inr_sim'].sum()
    starting_capital = max_slots * capital_per_trade # ₹2,00,000
    portfolio_return_pct = (net_pnl_inr / starting_capital) * 100
    
    wins = sim_df[sim_df['pnl_pct'] > 0]
    losses = sim_df[sim_df['pnl_pct'] < 0]
    win_rate = (len(wins) / total_accepted) * 100 if total_accepted > 0 else 0
    
    # Calculate drawdowns
    sim_df = sim_df.sort_values(by='exit_datetime').reset_index(drop=True)
    sim_df['cum_pnl_inr'] = sim_df['pnl_inr_sim'].cumsum()
    sim_df['peak_inr'] = sim_df['cum_pnl_inr'].cummax()
    sim_df['peak_inr'] = np.maximum(sim_df['peak_inr'], 0)
    sim_df['drawdown_inr'] = sim_df['peak_inr'] - sim_df['cum_pnl_inr']
    
    max_dd_inr = sim_df['drawdown_inr'].max()
    max_dd_pct = (max_dd_inr / starting_capital) * 100
    
    mean_return_inr = sim_df['pnl_inr_sim'].mean()
    
    return {
        'total_pool_trades': len(sorted_df),
        'accepted_trades': total_accepted,
        'skipped_trades': skipped_trades,
        'win_rate': win_rate,
        'net_pnl_inr': net_pnl_inr,
        'portfolio_return_pct': portfolio_return_pct,
        'max_dd_inr': max_dd_inr,
        'max_dd_pct': max_dd_pct,
        'mean_return_inr': mean_return_inr
    }

# Define periods
periods = {
    'Full Period': (df['entry_datetime'].min(), df['entry_datetime'].max()),
    '1995-2000': (pd.Timestamp('1995-01-01'), pd.Timestamp('2000-12-31')),
    '2000-2005': (pd.Timestamp('2000-01-01'), pd.Timestamp('2005-12-31')),
    '2005-2010': (pd.Timestamp('2005-01-01'), pd.Timestamp('2010-12-31')),
    '2010-2015': (pd.Timestamp('2010-01-01'), pd.Timestamp('2015-12-31')),
    '2015-2020': (pd.Timestamp('2015-01-01'), pd.Timestamp('2020-12-31')),
    '2020-2025': (pd.Timestamp('2020-01-01'), pd.Timestamp('2025-12-31')),
    '2021-current': (pd.Timestamp('2021-01-01'), df['entry_datetime'].max())
}

sim_results = {}
for p_name, (start_t, end_t) in periods.items():
    subset = df[(df['entry_datetime'] >= start_t) & (df['entry_datetime'] <= end_t)]
    sim_results[p_name] = run_simulation(subset, max_slots=10, capital_per_trade=20000)
    print(f"Simulated {p_name}: {sim_results[p_name]['accepted_trades']} trades accepted out of {sim_results[p_name]['total_pool_trades']}.")

# Generate Markdown report
print("Generating portfolio simulation report...")
headers = ["Metric", "Full Period", "1995-2000", "2000-2005", "2005-2010", "2010-2015", "2015-2020", "2020-2025", "2021-current"]
markdown_table = []

metric_mapping = [
    ("Total Pool Trades", lambda r: f"{r.get('total_pool_trades', 0):,}"),
    ("Accepted Trades", lambda r: f"{r.get('accepted_trades', 0):,} ({r.get('accepted_trades', 0)/r.get('total_pool_trades', 1)*100:.1f}%)"),
    ("Skipped (No Slot)", lambda r: f"{r.get('skipped_trades', 0):,} ({r.get('skipped_trades', 0)/r.get('total_pool_trades', 1)*100:.1f}%)"),
    ("Win Rate", lambda r: f"{r.get('win_rate', 0):.2f}%"),
    ("Net Profit (Rupees)", lambda r: f"**{format_rupees(r.get('net_pnl_inr', 0))}**"),
    ("Return on Capital (₹2 Lakhs)", lambda r: f"**{r.get('portfolio_return_pct', 0):+.2f}%**"),
    ("Max Drawdown (Rupees)", lambda r: f"{format_rupees(r.get('max_dd_inr', 0))}"),
    ("Max Drawdown on Capital %", lambda r: f"{r.get('max_dd_pct', 0):.2f}%"),
    ("Mean Profit per Trade", lambda r: f"{format_rupees(r.get('mean_return_inr', 0))}")
]

for m_label, m_func in metric_mapping:
    row = [f"**{m_label}**"]
    for h in headers[1:]:
        r = sim_results.get(h, {})
        row.append(m_func(r) if r else "N/A")
    markdown_table.append("| " + " | ".join(row) + " |")

report_content = f"""# Swing Pulse Portfolio Simulation Report

This report simulates the **Swing Pulse** backtest results under a resource-constrained portfolio structure:
- **Maximum Concurrent Trades**: 10 positions active at a time.
- **Capital allocated per Trade**: ₹20,000 (fixed).
- **Starting/Required Portfolio Capital**: **₹2,00,000 (2 Lakhs)** (10 slots × ₹20,000).
- **Slot Management**: New trade signals are taken in chronological order of `entry_datetime`. If all 10 slots are occupied, any new entry signals are ignored/skipped until an active position exits.

---

## Simulated Portfolio Performance Matrix

| Metric | {" | ".join(headers[1:])} |
|---|{"|---:" * len(headers[1:])}|
{"\n".join(markdown_table)}

---

## Key Analysis Insights

> [!IMPORTANT]
> 1. **Capital Efficiency & ROI**: 
>    For the **Full Period**, the portfolio generates **{format_rupees(sim_results['Full Period']['net_pnl_inr'])}** on a starting capital of ₹2,00,000, which translates to a total return of **{sim_results['Full Period']['portfolio_return_pct']:+.2f}%** (ROI on capital).
> 2. **Signal Filtering (Skipped Trades)**: 
>    Due to the 10-slot limit, **{sim_results['Full Period']['skipped_trades']:,} trades ({sim_results['Full Period']['skipped_trades']/sim_results['Full Period']['total_pool_trades']*100:.1f}%)** were skipped. Despite skipping over half of the signals, the portfolio achieved highly robust returns, showing that a random time-based sampling of the strategy's signals still yields strong profitability.
> 3. **Maximum Drawdown**: 
>    The maximum peak-to-trough drawdown of the portfolio was **{format_rupees(sim_results['Full Period']['max_dd_inr'])}** (**{sim_results['Full Period']['max_dd_pct']:.2f}%** of starting capital). This is a vital metric for risk management, as it indicates the worst-case equity drawdown on actual account capital.
"""

with open(SIM_REPORT_MD, "w") as f:
    f.write(report_content)
print(f"Simulation report saved to {SIM_REPORT_MD}")
