import json
import math
import sys
from collections import defaultdict
from datetime import datetime, timezone
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import numpy as np

DATA_FILE = "/Users/sajal/Documents/AlgoPine/data/stock_live_backtests/2026-05-20/run_2026-05-20T18-41-52-152Z_update_report_panel_open/raw_selected_report.jsonl"
OUTPUT_DIR = "/Users/sajal/Documents/AlgoPine/"

# --- Parse data ---
trades = []
symbol_trades = defaultdict(list)

with open(DATA_FILE) as f:
    for line in f:
        obj = json.loads(line)
        symbol = obj["symbol"]
        for t in obj["trades"]:
            t["symbol"] = symbol
            trades.append(t)
            symbol_trades[symbol].append(t)

# Sort by entry time
trades.sort(key=lambda x: x["entryTime"])

print(f"Total symbols: {len(symbol_trades)}")
print(f"Total trades: {len(trades)}")
print("="*60)

# --- Helper: compute amounts from pct ---
# We don't have absolute profit values, only percentages.
# We'll compute normalized metrics assuming each trade is 1 unit of capital.
# For absolute values, we'll use the entry price as a proxy for notional.
# profitAbs = profitPct * entryPrice (approx)

for t in trades:
    if t["profitAbs"] is None and t["entryPrice"] and t["profitPct"] is not None:
        t["profitAbs_calc"] = t["profitPct"] * t["entryPrice"]
    else:
        t["profitAbs_calc"] = 0.0

# --- Classification ---
wins = [t for t in trades if t["profitPct"] is not None and t["profitPct"] > 0]
losses = [t for t in trades if t["profitPct"] is not None and t["profitPct"] < 0]
breakeven = [t for t in trades if t["profitPct"] is not None and t["profitPct"] == 0]

n_total = len(trades)
n_wins = len(wins)
n_losses = len(losses)
n_be = len(breakeven)

win_rate = n_wins / n_total * 100
loss_rate = n_losses / n_total * 100
be_rate = n_be / n_total * 100

print(f"\n{'KEY RATIOS':=^60}")
print(f"\nWin rate: {win_rate:.2f}%")
print(f"Loss rate: {loss_rate:.2f}%")
print(f"Breakeven trades: {be_rate:.2f}%")

# --- Gross profit / loss ---
# Since we only have percentages, sum of profitPct approximates total return
# For absolute values, sum of profitAbs_calc
gross_profit = sum(t["profitAbs_calc"] for t in wins)
gross_loss = abs(sum(t["profitAbs_calc"] for t in losses))

# Profit factor
profit_factor = gross_profit / gross_loss if gross_loss > 0 else float('inf')
print(f"Profit factor: {profit_factor:.3f}")

# --- Avg win / loss ---
avg_win_pct = sum(t["profitPct"] for t in wins) / n_wins * 100 if n_wins > 0 else 0
avg_loss_pct = sum(abs(t["profitPct"]) for t in losses) / n_losses * 100 if n_losses > 0 else 0

avg_win_abs = gross_profit / n_wins if n_wins > 0 else 0
avg_loss_abs = gross_loss / n_losses if n_losses > 0 else 0

print(f"Avg win: {avg_win_abs:,.2f} (abs) / {avg_win_pct:.2f}%")
print(f"Avg loss: {avg_loss_abs:,.2f} (abs) / {avg_loss_pct:.2f}%")

# --- Realized R:R / Payoff ---
rr_ratio = avg_win_pct / avg_loss_pct if avg_loss_pct > 0 else float('inf')
print(f"Realized R:R / payoff: {rr_ratio:.2f}")

# --- Breakeven win rate ---
be_win_rate = 1 / (1 + rr_ratio) * 100
print(f"Breakeven win rate at this R:R: {be_win_rate:.2f}%")

# --- Edge ---
edge = win_rate - be_win_rate
print(f"Edge over breakeven: {edge:+.2f} percentage points")

# --- Expectancy ---
avg_pct = sum(t["profitPct"] for t in trades) / n_total
expectancy_pct = avg_pct * 100
expectancy_abs = sum(t["profitAbs_calc"] for t in trades) / n_total
print(f"Expectancy per trade: {expectancy_abs:.2f}")
print(f"Expectancy % per trade: {expectancy_pct:.4f}%")

# --- Gross profit / loss absolute ---
print(f"Gross profit (approx): {gross_profit:,.2f}")
print(f"Gross loss (approx): {gross_loss:,.2f}")

# --- Net P&L ---
net_pnl = sum(t["profitAbs_calc"] for t in trades)
print(f"Net P&L (approx): {net_pnl:,.2f}")

# --- Chronological max drawdown (on cumulative P&L) ---
cumulative = []
running = 0
peak = 0
max_dd = 0
max_dd_pct = 0
for t in trades:
    running += t["profitAbs_calc"]
    cumulative.append(running)
    if running > peak:
        peak = running
    dd = peak - running
    if dd > max_dd:
        max_dd = dd
    dd_pct = dd / peak * 100 if peak > 0 else 0
    if dd_pct > max_dd_pct:
        max_dd_pct = dd_pct

print(f"Chronological max drawdown (approx abs): {max_dd:,.2f}")
print(f"Chronological max drawdown (%): {max_dd_pct:.2f}%")

# --- SQN (System Quality Number) ---
# SQN = (Expectancy / StdDev of trade results) * sqrt(n_trades)
# Using pct returns
pcts = [t["profitPct"] * 100 for t in trades]  # convert to %
std_pct = np.std(pcts)
sqn = (expectancy_pct / std_pct) * math.sqrt(n_total) if std_pct > 0 else 0
print(f"SQN: {sqn:.2f}")

# --- Kelly estimate ---
# Kelly % = win_rate - (1 - win_rate) / (avg_win/avg_loss)
if avg_loss_pct > 0:
    kelly = win_rate/100 - (loss_rate/100) / (avg_win_pct / avg_loss_pct)
    print(f"Kelly estimate: {kelly*100:.2f}%")
else:
    kelly = 0
    print("Kelly estimate: N/A")

# --- Chart 1: Cumulative P&L over time ---
fig, axes = plt.subplots(3, 2, figsize=(16, 14))

# 1. Equity curve
ax1 = axes[0, 0]
times = [datetime.fromtimestamp(t["entryTime"]/1000, tz=timezone.utc) for t in trades]
ax1.plot(times, cumulative, linewidth=0.8, color='#1f77b4')
ax1.fill_between(times, 0, cumulative, alpha=0.1, color='#1f77b4')
ax1.axhline(y=0, color='gray', linestyle='--', linewidth=0.5)
ax1.set_title('Cumulative P&L (Approx)', fontweight='bold')
ax1.set_ylabel('P&L')
ax1.grid(True, alpha=0.3)
ax1.yaxis.set_major_formatter(mticker.FuncFormatter(lambda x, p: f'{x:,.0f}'))

# 2. Drawdown
ax2 = axes[0, 1]
dd_series = []
running_val = 0
peak_val = 0
for val in cumulative:
    running_val = val
    if running_val > peak_val:
        peak_val = running_val
    dd_series.append(peak_val - running_val)
ax2.fill_between(times, 0, dd_series, color='#d62728', alpha=0.7)
ax2.set_title('Drawdown', fontweight='bold')
ax2.set_ylabel('Drawdown')
ax2.grid(True, alpha=0.3)
ax2.yaxis.set_major_formatter(mticker.FuncFormatter(lambda x, p: f'{x:,.0f}'))

# 3. P&L Distribution (%)
ax3 = axes[1, 0]
pct_values = [t["profitPct"] * 100 for t in trades]  # percentage
bins = 40
ax3.hist(pct_values, bins=bins, color='#2ca02c', edgecolor='white', alpha=0.8)
ax3.axvline(x=0, color='gray', linestyle='--', linewidth=0.8)
ax3.axvline(x=expectancy_pct, color='red', linestyle='--', linewidth=0.8, label=f'Mean: {expectancy_pct:.2f}%')
ax3.set_title('P&L % Distribution', fontweight='bold')
ax3.set_xlabel('P&L %')
ax3.set_ylabel('Frequency')
ax3.legend(fontsize=8)
ax3.grid(True, alpha=0.3)

# 4. Win/Loss/BE Pie
ax4 = axes[1, 1]
sizes = [n_wins, n_losses, n_be]
labels = [f'Wins\n({n_wins}, {win_rate:.1f}%)',
          f'Losses\n({n_losses}, {loss_rate:.1f}%)',
          f'BE\n({n_be}, {be_rate:.1f}%)']
colors = ['#2ca02c', '#d62728', '#7f7f7f']
explode = (0.02, 0.02, 0)
wedges, texts, autotexts = ax4.pie(sizes, explode=explode, labels=labels, colors=colors,
                                    autopct='%1.1f%%', startangle=140,
                                    textprops={'fontsize': 9})
for at in autotexts:
    at.set_fontweight('bold')
ax4.set_title('Trade Outcome Breakdown', fontweight='bold')

# 5. Rolling expectancy (30-trade window)
ax5 = axes[2, 0]
window = min(30, n_total // 3)
if window > 1:
    rolling_avg = [np.mean(pcts[max(0,i-window):i+1]) for i in range(len(pcts))]
    ax5.plot(times, rolling_avg, linewidth=0.8, color='#9467bd')
    ax5.axhline(y=0, color='gray', linestyle='--', linewidth=0.5)
    ax5.axhline(y=expectancy_pct, color='red', linestyle='--', linewidth=0.5, alpha=0.5)
    ax5.set_title(f'Rolling Avg P&L % ({window}-trade window)', fontweight='bold')
    ax5.set_ylabel('Avg P&L %')
    ax5.grid(True, alpha=0.3)

# 6. Trade outcomes over time (scatter)
ax6 = axes[2, 1]
win_times = [datetime.fromtimestamp(t["entryTime"]/1000, tz=timezone.utc) for t in wins]
loss_times = [datetime.fromtimestamp(t["entryTime"]/1000, tz=timezone.utc) for t in losses]
be_times = [datetime.fromtimestamp(t["entryTime"]/1000, tz=timezone.utc) for t in breakeven]
win_pcts = [t["profitPct"]*100 for t in wins]
loss_pcts = [t["profitPct"]*100 for t in losses]
be_pcts = [t["profitPct"]*100 for t in breakeven]

ax6.scatter(win_times, win_pcts, s=8, alpha=0.6, color='#2ca02c', label='Win')
ax6.scatter(loss_times, loss_pcts, s=8, alpha=0.6, color='#d62728', label='Loss')
ax6.scatter(be_times, be_pcts, s=8, alpha=0.6, color='#7f7f7f', label='BE')
ax6.axhline(y=0, color='gray', linestyle='--', linewidth=0.5)
ax6.set_title('Individual Trade P&L % Over Time', fontweight='bold')
ax6.set_ylabel('P&L %')
ax6.legend(fontsize=7, loc='upper left')
ax6.grid(True, alpha=0.3)

plt.tight_layout(pad=2)
plt.savefig(OUTPUT_DIR + 'trade_analysis_charts.png', dpi=150, bbox_inches='tight')
print(f"\nCharts saved to: {OUTPUT_DIR}trade_analysis_charts.png")

# --- Additional Stats ---
print(f"\n{'ADDITIONAL STATISTICS':=^60}")
print(f"Total winning P&L: {sum(t['profitPct']*100 for t in wins):.2f}%")
print(f"Total losing P&L: {sum(t['profitPct']*100 for t in losses):.2f}%")
print(f"Net P&L %: {sum(t['profitPct']*100 for t in trades):.2f}%")
print(f"Max single win: {max(t['profitPct']*100 for t in wins):.2f}%")
print(f"Max single loss: {min(t['profitPct']*100 for t in trades):.2f}%")
print(f"Std dev of P&L %: {std_pct:.4f}%")
print(f"Sharpe-ish (mean/std): {expectancy_pct/std_pct:.4f}" if std_pct > 0 else "N/A")

# Best/worst symbols
symbol_pnl = {}
for sym, tlist in symbol_trades.items():
    symbol_pnl[sym] = sum(t["profitPct"]*100 for t in tlist)

best_symbols = sorted(symbol_pnl.items(), key=lambda x: x[1], reverse=True)[:5]
worst_symbols = sorted(symbol_pnl.items(), key=lambda x: x[1])[:5]
print(f"\nTop 5 symbols by net P&L%:")
for sym, pnl in best_symbols:
    print(f"  {sym}: {pnl:+.2f}% ({len(symbol_trades[sym])} trades)")
print(f"\nBottom 5 symbols by net P&L%:")
for sym, pnl in worst_symbols:
    print(f"  {sym}: {pnl:+.2f}% ({len(symbol_trades[sym])} trades)")

print("\nDone.")
