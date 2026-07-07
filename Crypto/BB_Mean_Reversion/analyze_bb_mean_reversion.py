import os
import glob
import pandas as pd
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
from datetime import datetime

# Define directories
DATA_DIR = "/Users/sajal/Documents/AlgoPine/Crypto/BB_Mean_Reversion"
INITIAL_CAPITAL_PER_SYMBOL = 100000.0

def load_trades_from_csv(filepath):
    """
    Parses a TradingView Strategy Tester List of Trades CSV.
    Each trade has an Entry row and an Exit row.
    We merge them to obtain a single trade record with entry and exit details.
    """
    df = pd.read_csv(filepath)
    
    # Filter entries and exits
    entries = df[df['Type'].str.contains('Entry', na=False, case=False)].copy()
    exits = df[df['Type'].str.contains('Exit', na=False, case=False)].copy()
    
    # Clean trade numbers to be integers
    entries['Trade number'] = pd.to_numeric(entries['Trade number'], errors='coerce')
    exits['Trade number'] = pd.to_numeric(exits['Trade number'], errors='coerce')
    
    # Merge entries and exits on Trade number
    trades = pd.merge(
        entries[['Trade number', 'Date and time', 'Price USD']],
        exits,
        on='Trade number',
        suffixes=('_entry', '_exit')
    )
    
    # Convert numeric fields
    trades['Net PnL USD'] = pd.to_numeric(trades['Net PnL USD'], errors='coerce')
    trades['Net PnL %'] = pd.to_numeric(trades['Net PnL %'], errors='coerce')
    trades['Size (qty)'] = pd.to_numeric(trades['Size (qty)'], errors='coerce')
    trades['Size (value)'] = pd.to_numeric(trades['Size (value)'], errors='coerce')
    
    # Parse dates
    trades['parsed_entry_time'] = pd.to_datetime(trades['Date and time_entry'])
    trades['parsed_exit_time'] = pd.to_datetime(trades['Date and time_exit'])
    
    # Sort chronologically by exit time
    trades = trades.sort_values(by='parsed_exit_time').reset_index(drop=True)
    
    return trades

def calculate_ratios(symbol, trades):
    """
    Calculates performance ratios for a single symbol.
    """
    if len(trades) == 0:
        return {
            "Symbol": symbol, "Trades": 0, "Wins": 0, "Losses": 0, "Win Rate (%)": 0.0,
            "Net Profit (USD)": 0.0, "Return (%)": 0.0, "Gross Profit (USD)": 0.0, "Gross Loss (USD)": 0.0,
            "Profit Factor": 0.0, "Avg Win (USD)": 0.0, "Avg Loss (USD)": 0.0,
            "Avg Win (%)": 0.0, "Avg Loss (%)": 0.0, "R:R Ratio": 0.0,
            "Max Drawdown (USD)": 0.0, "Max Drawdown (%)": 0.0
        }
        
    net_profit = trades['Net PnL USD'].sum()
    ret_pct = (net_profit / INITIAL_CAPITAL_PER_SYMBOL) * 100
    
    wins = trades[trades['Net PnL USD'] > 0]
    losses = trades[trades['Net PnL USD'] < 0]
    
    n_trades = len(trades)
    n_wins = len(wins)
    n_losses = len(losses)
    
    win_rate = (n_wins / n_trades) * 100 if n_trades > 0 else 0.0
    
    gross_profit = wins['Net PnL USD'].sum()
    gross_loss = abs(losses['Net PnL USD'].sum())
    
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else float('inf')
    
    avg_win_usd = wins['Net PnL USD'].mean() if n_wins > 0 else 0.0
    avg_loss_usd = abs(losses['Net PnL USD'].mean()) if n_losses > 0 else 0.0
    
    avg_win_pct = wins['Net PnL %'].mean() if n_wins > 0 else 0.0
    avg_loss_pct = abs(losses['Net PnL %'].mean()) if n_losses > 0 else 0.0
    
    rr_ratio = avg_win_usd / avg_loss_usd if avg_loss_usd > 0 else float('inf')
    
    # Calculate drawdown series
    cum_pnl = trades['Net PnL USD'].cumsum()
    equity = INITIAL_CAPITAL_PER_SYMBOL + cum_pnl
    peak = equity.cummax()
    # If peak is below initial capital at start, make it start at initial capital
    peak = np.maximum(peak, INITIAL_CAPITAL_PER_SYMBOL)
    
    dd_usd = peak - equity
    dd_pct = (dd_usd / peak) * 100
    
    max_dd_usd = dd_usd.max()
    max_dd_pct = dd_pct.max()
    
    return {
        "Symbol": symbol,
        "Trades": n_trades,
        "Wins": n_wins,
        "Losses": n_losses,
        "Win Rate (%)": win_rate,
        "Net Profit (USD)": net_profit,
        "Return (%)": ret_pct,
        "Gross Profit (USD)": gross_profit,
        "Gross Loss (USD)": gross_loss,
        "Profit Factor": profit_factor,
        "Avg Win (USD)": avg_win_usd,
        "Avg Loss (USD)": avg_loss_usd,
        "Avg Win (%)": avg_win_pct,
        "Avg Loss (%)": avg_loss_pct,
        "R:R Ratio": rr_ratio,
        "Max Drawdown (USD)": max_dd_usd,
        "Max Drawdown (%)": max_dd_pct
    }

def main():
    # Find all CSV files
    csv_files = glob.glob(os.path.join(DATA_DIR, "Mean_Reversion_RSI_-_Jesse_Conversion_*.csv"))
    if not csv_files:
        print(f"No backtest CSV files found in {DATA_DIR}!")
        return
        
    print(f"Found {len(csv_files)} backtest CSV files. Processing...")
    
    all_symbol_trades = {}
    symbol_ratios = []
    
    for filepath in csv_files:
        # Extract symbol
        basename = os.path.basename(filepath)
        parts = basename.replace(".csv", "").split("_")
        symbol = parts[-2]
        
        # Load and clean trades
        trades = load_trades_from_csv(filepath)
        trades['Symbol'] = symbol
        
        all_symbol_trades[symbol] = trades
        
        # Calculate ratios
        ratios = calculate_ratios(symbol, trades)
        symbol_ratios.append(ratios)
        
        print(f"Processed {symbol}: {len(trades)} trades, Net Profit: ${ratios['Net Profit (USD)']:.2f}, Win Rate: {ratios['Win Rate (%)']:.2f}%")
        
    # Convert ratios to DataFrame
    df_ratios = pd.DataFrame(symbol_ratios)
    
    # ------------------ Portfolio / Combined Calculations ------------------
    # Combine all trades into a single dataframe and sort chronologically by exit time
    portfolio_trades_list = []
    for sym, trades in all_symbol_trades.items():
        portfolio_trades_list.append(trades)
        
    portfolio_trades = pd.concat(portfolio_trades_list, ignore_index=True)
    portfolio_trades = portfolio_trades.sort_values(by='parsed_exit_time').reset_index(drop=True)
    
    n_symbols = len(all_symbol_trades)
    total_portfolio_capital = n_symbols * INITIAL_CAPITAL_PER_SYMBOL
    
    portfolio_net_profit = portfolio_trades['Net PnL USD'].sum()
    portfolio_return_pct = (portfolio_net_profit / total_portfolio_capital) * 100
    
    portfolio_wins = portfolio_trades[portfolio_trades['Net PnL USD'] > 0]
    portfolio_losses = portfolio_trades[portfolio_trades['Net PnL USD'] < 0]
    
    portfolio_n_trades = len(portfolio_trades)
    portfolio_n_wins = len(portfolio_wins)
    portfolio_n_losses = len(portfolio_losses)
    
    portfolio_win_rate = (portfolio_n_wins / portfolio_n_trades) * 100 if portfolio_n_trades > 0 else 0.0
    
    portfolio_gross_profit = portfolio_wins['Net PnL USD'].sum()
    portfolio_gross_loss = abs(portfolio_losses['Net PnL USD'].sum())
    
    portfolio_profit_factor = portfolio_gross_profit / portfolio_gross_loss if portfolio_gross_loss > 0 else float('inf')
    
    portfolio_avg_win_usd = portfolio_wins['Net PnL USD'].mean() if portfolio_n_wins > 0 else 0.0
    portfolio_avg_loss_usd = abs(portfolio_losses['Net PnL USD'].mean()) if portfolio_n_losses > 0 else 0.0
    
    portfolio_avg_win_pct = portfolio_wins['Net PnL %'].mean() if portfolio_n_wins > 0 else 0.0
    portfolio_avg_loss_pct = abs(portfolio_losses['Net PnL %'].mean()) if portfolio_n_losses > 0 else 0.0
    
    portfolio_rr_ratio = portfolio_avg_win_usd / portfolio_avg_loss_usd if portfolio_avg_loss_usd > 0 else float('inf')
    
    # Portfolio chronological drawdown
    portfolio_cum_pnl = portfolio_trades['Net PnL USD'].cumsum()
    portfolio_equity = total_portfolio_capital + portfolio_cum_pnl
    portfolio_peak = portfolio_equity.cummax()
    portfolio_peak = np.maximum(portfolio_peak, total_portfolio_capital)
    
    portfolio_dd_usd = portfolio_peak - portfolio_equity
    portfolio_dd_pct = (portfolio_dd_usd / portfolio_peak) * 100
    
    portfolio_max_dd_usd = portfolio_dd_usd.max()
    portfolio_max_dd_pct = portfolio_dd_pct.max()
    
    portfolio_expectancy_usd = portfolio_trades['Net PnL USD'].mean()
    portfolio_expectancy_pct = portfolio_trades['Net PnL %'].mean()
    
    # SQN for Portfolio
    pnl_series = portfolio_trades['Net PnL USD']
    portfolio_sqn = (pnl_series.mean() / pnl_series.std()) * np.sqrt(portfolio_n_trades) if pnl_series.std() > 0 else 0.0
    
    portfolio_ratio = {
        "Symbol": "PORTFOLIO",
        "Trades": portfolio_n_trades,
        "Wins": portfolio_n_wins,
        "Losses": portfolio_n_losses,
        "Win Rate (%)": portfolio_win_rate,
        "Net Profit (USD)": portfolio_net_profit,
        "Return (%)": portfolio_return_pct,
        "Gross Profit (USD)": portfolio_gross_profit,
        "Gross Loss (USD)": portfolio_gross_loss,
        "Profit Factor": portfolio_profit_factor,
        "Avg Win (USD)": portfolio_avg_win_usd,
        "Avg Loss (USD)": portfolio_avg_loss_usd,
        "Avg Win (%)": portfolio_avg_win_pct,
        "Avg Loss (%)": portfolio_avg_loss_pct,
        "R:R Ratio": portfolio_rr_ratio,
        "Max Drawdown (USD)": portfolio_max_dd_usd,
        "Max Drawdown (%)": portfolio_max_dd_pct
    }
    
    # Append portfolio row to the dataframe copy for output CSV
    df_all_ratios = pd.concat([df_ratios, pd.DataFrame([portfolio_ratio])], ignore_index=True)
    df_all_ratios.to_csv(os.path.join(DATA_DIR, "combined_ratios.csv"), index=False)
    print(f"Ratios saved to CSV at: {os.path.join(DATA_DIR, 'combined_ratios.csv')}")
    
    # Calculate average win/loss across all symbols (i.e. mean of individual symbol's average win/loss)
    avg_win_across_symbols = df_ratios['Avg Win (USD)'].mean()
    avg_loss_across_symbols = df_ratios['Avg Loss (USD)'].mean()
    avg_win_pct_across_symbols = df_ratios['Avg Win (%)'].mean()
    avg_loss_pct_across_symbols = df_ratios['Avg Loss (%)'].mean()
    
    # Overall pooled trade average win/loss
    overall_avg_win_usd = portfolio_avg_win_usd
    overall_avg_loss_usd = portfolio_avg_loss_usd
    overall_avg_win_pct = portfolio_avg_win_pct
    overall_avg_loss_pct = portfolio_avg_loss_pct
    
    # ------------------ Plotting Charts ------------------
    fig, axes = plt.subplots(2, 2, figsize=(18, 12), sharex=False)
    
    # Color palette
    colors = {
        'ADAUSD': '#1f77b4',
        'BNBUSD': '#ff7f0e',
        'DOGEUSD': '#2ca02c',
        'ETHUSD': '#d62728',
        'SOLUSD': '#9467bd',
        'XRPUSD': '#8c564b',
        'BTCUSD': '#e377c2'
    }
    default_colors = ['#1f77b4', '#ff7f0e', '#2ca02c', '#d62728', '#9467bd', '#8c564b', '#e377c2', '#7f7f7f', '#bcbd22', '#17becf']
    
    # Determine the min and max date across all trades to align X-axis
    min_date = portfolio_trades['parsed_entry_time'].min()
    max_date = portfolio_trades['parsed_exit_time'].max()
    
    # 1. Portfolio Cumulative Equity Curve
    ax_port_eq = axes[0, 0]
    # Add initial capital point
    port_dates = [min_date] + list(portfolio_trades['parsed_exit_time'])
    port_eq_values = [total_portfolio_capital] + list(portfolio_equity)
    
    ax_port_eq.plot(port_dates, port_eq_values, color='#006400', linewidth=1.5, label='Portfolio Realized Equity')
    ax_port_eq.fill_between(port_dates, total_portfolio_capital, port_eq_values, color='#006400', alpha=0.1)
    ax_port_eq.axhline(y=total_portfolio_capital, color='grey', linestyle='--', linewidth=0.8, alpha=0.7, label='Initial Capital ($700k)')
    ax_port_eq.set_title('Portfolio Cumulative Equity Curve', fontsize=14, fontweight='bold', pad=10)
    ax_port_eq.set_ylabel('Equity (USD)', fontsize=12)
    ax_port_eq.grid(True, linestyle='--', alpha=0.5)
    ax_port_eq.legend(loc='upper left', fontsize=10)
    ax_port_eq.yaxis.set_major_formatter(mticker.FuncFormatter(lambda x, p: f"${x:,.0f}"))
    
    # 2. Symbol-wise Cumulative Equity Curves
    ax_sym_eq = axes[0, 1]
    for i, (symbol, trades) in enumerate(all_symbol_trades.items()):
        color = colors.get(symbol, default_colors[i % len(default_colors)])
        # Create symbol equity series
        sym_cum_pnl = trades['Net PnL USD'].cumsum()
        sym_equity = INITIAL_CAPITAL_PER_SYMBOL + sym_cum_pnl
        
        sym_dates = [min_date] + list(trades['parsed_exit_time'])
        sym_eq_values = [INITIAL_CAPITAL_PER_SYMBOL] + list(sym_equity)
        
        ax_sym_eq.plot(sym_dates, sym_eq_values, color=color, linewidth=1.2, label=symbol)
        
    ax_sym_eq.axhline(y=INITIAL_CAPITAL_PER_SYMBOL, color='grey', linestyle='--', linewidth=0.8, alpha=0.7)
    ax_sym_eq.set_title('Symbol-Wise Cumulative Equity Curves', fontsize=14, fontweight='bold', pad=10)
    ax_sym_eq.set_ylabel('Equity (USD)', fontsize=12)
    ax_sym_eq.grid(True, linestyle='--', alpha=0.5)
    ax_sym_eq.legend(loc='upper left', fontsize=10, ncol=2)
    ax_sym_eq.yaxis.set_major_formatter(mticker.FuncFormatter(lambda x, p: f"${x:,.0f}"))
    
    # 3. Portfolio Drawdown Curve (%)
    ax_port_dd = axes[1, 0]
    port_dd_values = [0.0] + list(portfolio_dd_pct)
    ax_port_dd.fill_between(port_dates, 0, port_dd_values, color='#8b0000', alpha=0.6, label='Portfolio Drawdown %')
    ax_port_dd.plot(port_dates, port_dd_values, color='#d62728', linewidth=0.8)
    ax_port_dd.set_title(f'Portfolio Drawdown Profile (Max: {portfolio_max_dd_pct:.2f}%)', fontsize=14, fontweight='bold', pad=10)
    ax_port_dd.set_ylabel('Drawdown (%)', fontsize=12)
    ax_port_dd.grid(True, linestyle='--', alpha=0.5)
    ax_port_dd.legend(loc='lower left', fontsize=10)
    ax_port_dd.yaxis.set_major_formatter(mticker.PercentFormatter(decimals=2))
    ax_port_dd.invert_yaxis() # Traditional drawdown charts go downwards
    
    # 4. Symbol-wise Drawdown Curves (%)
    ax_sym_dd = axes[1, 1]
    for i, (symbol, trades) in enumerate(all_symbol_trades.items()):
        color = colors.get(symbol, default_colors[i % len(default_colors)])
        
        sym_cum_pnl = trades['Net PnL USD'].cumsum()
        sym_equity = INITIAL_CAPITAL_PER_SYMBOL + sym_cum_pnl
        sym_peak = sym_equity.cummax()
        sym_peak = np.maximum(sym_peak, INITIAL_CAPITAL_PER_SYMBOL)
        
        sym_dd_usd = sym_peak - sym_equity
        sym_dd_pct = (sym_dd_usd / sym_peak) * 100
        
        sym_dates = [min_date] + list(trades['parsed_exit_time'])
        sym_dd_values = [0.0] + list(sym_dd_pct)
        
        ax_sym_dd.plot(sym_dates, sym_dd_values, color=color, linewidth=1.0, label=symbol)
        
    ax_sym_dd.set_title('Symbol-Wise Drawdown Profiles (%)', fontsize=14, fontweight='bold', pad=10)
    ax_sym_dd.set_ylabel('Drawdown (%)', fontsize=12)
    ax_sym_dd.grid(True, linestyle='--', alpha=0.5)
    ax_sym_dd.legend(loc='lower left', fontsize=10, ncol=2)
    ax_sym_dd.yaxis.set_major_formatter(mticker.PercentFormatter(decimals=1))
    ax_sym_dd.invert_yaxis()
    
    # Format X axes nicely for date representation
    for ax in axes.flat:
        ax.xaxis.set_major_locator(matplotlib.dates.AutoDateLocator())
        ax.xaxis.set_major_formatter(matplotlib.dates.DateFormatter('%Y-%m'))
        plt.setp(ax.get_xticklabels(), rotation=30, ha='right')
        
    plt.tight_layout()
    chart_path = os.path.join(DATA_DIR, "equity_drawdown_charts.png")
    plt.savefig(chart_path, dpi=150, bbox_inches='tight')
    print(f"Chart saved to: {chart_path}")
    
    # ------------------ Generate ratios.md Report ------------------
    report_content = f"""# Bollinger Band Mean Reversion Backtest Analysis Report
Generated on: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}

This report summarizes the performance of the **Bollinger Band Mean Reversion** strategy across **{n_symbols}** crypto symbols. 
Each symbol is allocated **${INITIAL_CAPITAL_PER_SYMBOL:,.2f} USD** initial capital, for a combined portfolio capital of **${total_portfolio_capital:,.2f} USD**.

---

## 1. Key Performance Ratios (Combined Portfolio)

| Metric | Value |
| :--- | :--- |
| **Unique Symbols** | {n_symbols} |
| **Total Closed Trades** | {portfolio_n_trades} |
| **Win Rate** | {portfolio_win_rate:.2f}% |
| **Loss Rate** | {portfolio_n_losses / portfolio_n_trades * 100:.2f}% |
| **Net Portfolio P&L** | **${portfolio_net_profit:,.2f} USD** |
| **Portfolio Return** | **{portfolio_return_pct:.2f}%** |
| **Gross Profit** | ${portfolio_gross_profit:,.2f} USD |
| **Gross Loss** | ${portfolio_gross_loss:,.2f} USD |
| **Profit Factor** | **{portfolio_profit_factor:.3f}** |
| **Average Win (Pooled)** | ${portfolio_avg_win_usd:,.2f} USD ({portfolio_avg_win_pct:.2f}% of position) |
| **Average Loss (Pooled)** | ${portfolio_avg_loss_usd:,.2f} USD ({portfolio_avg_loss_pct:.2f}% of position) |
| **Realized R:R (Payoff)** | **{portfolio_rr_ratio:.2f}** |
| **Expectancy** | ${portfolio_expectancy_usd:,.2f} USD ({portfolio_expectancy_pct:.2f}%) |
| **Max Portfolio Drawdown** | **-${portfolio_max_dd_usd:,.2f} USD (-{portfolio_max_dd_pct:.2f}%)** |
| **SQN (System Quality Number)** | **{portfolio_sqn:.2f}** |

---

## 2. Average Win/Loss Statistics

- **Across Symbols (Unweighted average of individual symbol metrics)**:
  - Average Winning Trade: **${avg_win_across_symbols:,.2f} USD** ({avg_win_pct_across_symbols:.2f}%)
  - Average Losing Trade: **${avg_loss_across_symbols:,.2f} USD** ({avg_loss_pct_across_symbols:.2f}%)
  - Average R:R Ratio: **{avg_win_across_symbols / avg_loss_across_symbols:.2f}**
- **Pooled Trades (Weighted average of all trades)**:
  - Average Winning Trade: **${overall_avg_win_usd:,.2f} USD** ({overall_avg_win_pct:.2f}%)
  - Average Losing Trade: **${overall_avg_loss_usd:,.2f} USD** ({overall_avg_loss_pct:.2f}%)
  - Pooled R:R Ratio: **{portfolio_rr_ratio:.2f}**

---

## 3. Equity and Drawdown Curves

The charts below illustrate the portfolio equity growth, individual symbol performance, and drawdown profiles.

![Equity and Drawdown Curves](equity_drawdown_charts.png)

---

## 4. Symbol-Wise Metrics Summary

| Symbol | Trades | Net Profit (USD) | Return (%) | Win Rate (%) | Profit Factor | R:R Ratio | Max DD (%) | Avg Win (USD) | Avg Loss (USD) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
"""
    
    for _, row in df_ratios.iterrows():
        report_content += (
            f"| **{row['Symbol']}** | {int(row['Trades'])} | ${row['Net Profit (USD)']:,.2f} | "
            f"{row['Return (%)']:.2f}% | {row['Win Rate (%)']:.2f}% | {row['Profit Factor']:.2f} | "
            f"{row['R:R Ratio']:.2f} | {row['Max Drawdown (%)']:.2f}% | ${row['Avg Win (USD)']:,.2f} | ${row['Avg Loss (USD)']:,.2f} |\n"
        )
        
    report_path = os.path.join(DATA_DIR, "combined_ratios.md")
    with open(report_path, 'w') as f:
        f.write(report_content)
    print(f"Markdown report generated at: {report_path}")
    
    print("\n" + "="*50)
    print("ANALYSIS SUMMARY")
    print("="*50)
    print(f"Total Trades: {portfolio_n_trades}")
    print(f"Combined Win Rate: {portfolio_win_rate:.2f}%")
    print(f"Net Portfolio P&L: ${portfolio_net_profit:,.2f} USD ({portfolio_return_pct:.2f}% Return)")
    print(f"Portfolio Max Drawdown: -${portfolio_max_dd_usd:,.2f} USD (-{portfolio_max_dd_pct:.2f}%)")
    print("-"*50)
    print(f"Average Win across symbols (Unweighted): ${avg_win_across_symbols:,.2f} USD ({avg_win_pct_across_symbols:.2f}%)")
    print(f"Average Loss across symbols (Unweighted): ${avg_loss_across_symbols:,.2f} USD ({avg_loss_pct_across_symbols:.2f}%)")
    print(f"Average Win across all trades (Pooled):    ${overall_avg_win_usd:,.2f} USD ({overall_avg_win_pct:.2f}%)")
    print(f"Average Loss across all trades (Pooled):    ${overall_avg_loss_usd:,.2f} USD ({overall_avg_loss_pct:.2f}%)")
    print("="*50)

if __name__ == "__main__":
    main()
