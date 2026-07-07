import json
import math
from collections import defaultdict
from datetime import datetime, timezone
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import numpy as np

DATA_FILE = "/Users/sajal/Documents/AlgoPine/data/stock_live_backtests/2026-05-20/run_2026-05-20T18-41-52-152Z_update_report_panel_open/raw_selected_report.jsonl"
OUTPUT_DIR = "/Users/sajal/Documents/AlgoPine/"
NOTIONAL = 100000  # assumed fixed capital per trade for abs estimates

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

trades.sort(key=lambda x: x["entryTime"])

print(f"Total symbols: {len(symbol_trades)}")
print(f"Total trades: {len(trades)}")
print("=" * 65)

# --- Classification ---
wins = [t for t in trades if t["profitPct"] is not None and t["profitPct"] > 0]
losses = [t for t in trades if t["profitPct"] is not None and t["profitPct"] < 0]
breakeven = [t for t in trades if t["profitPct"] is not None and t["profitPct"] == 0]

n_total = len(trades)
n_wins = len(wins)
n_losses = len(losses)
n_be = len(breakeven)

# --- Core ratios ---
win_rate = n_wins / n_total * 100
loss_rate = n_losses / n_total * 100
be_rate = n_be / n_total * 100

total_win_pct = sum(t["profitPct"] for t in wins) * 100
total_loss_pct = sum(t["profitPct"] for t in losses) * 100
net_pnl_pct = sum(t["profitPct"] for t in trades) * 100

avg_win_pct = total_win_pct / n_wins if n_wins > 0 else 0
avg_loss_pct = abs(total_loss_pct) / n_losses if n_losses > 0 else 0

gross_profit_pct = total_win_pct
gross_loss_pct = abs(total_loss_pct)

profit_factor = gross_profit_pct / gross_loss_pct if gross_loss_pct > 0 else float('inf')

rr_ratio = avg_win_pct / avg_loss_pct if avg_loss_pct > 0 else float('inf')
be_win_rate = 1 / (1 + rr_ratio) * 100
edge = win_rate - be_win_rate

expectancy_pct = net_pnl_pct / n_total

# SQN
pcts = [t["profitPct"] * 100 for t in trades]
std_pct = np.std(pcts)
sqn = (expectancy_pct / std_pct) * math.sqrt(n_total) if std_pct > 0 else 0

# Kelly
kelly = win_rate/100 - (loss_rate/100) / (avg_win_pct / avg_loss_pct) if avg_loss_pct > 0 else 0

# Chronological drawdown %
cumulative_pct = []
running = 0.0
peak = 0.0
max_dd_pct = 0.0
for t in trades:
    running += t["profitPct"] * 100
    cumulative_pct.append(running)
    if running > peak:
        peak = running
    dd = peak - running
    if dd > max_dd_pct:
        max_dd_pct = dd

# -- Absolute estimates --
gross_profit_abs = sum(t["profitPct"] * NOTIONAL for t in wins)
gross_loss_abs = abs(sum(t["profitPct"] * NOTIONAL for t in losses))
net_pnl_abs = sum(t["profitPct"] * NOTIONAL for t in trades)

avg_win_abs = gross_profit_abs / n_wins if n_wins > 0 else 0
avg_loss_abs = gross_loss_abs / n_losses if n_losses > 0 else 0
expectancy_abs = net_pnl_abs / n_total

# Chronological max drawdown (abs)
cumulative_abs = []
running_abs = 0.0
peak_abs = 0.0
max_dd_abs = 0.0
for t in trades:
    running_abs += t["profitPct"] * NOTIONAL
    cumulative_abs.append(running_abs)
    if running_abs > peak_abs:
        peak_abs = running_abs
    dd = peak_abs - running_abs
    if dd > max_dd_abs:
        max_dd_abs = dd

# Max win / max loss
max_win_pct = max(t["profitPct"] * 100 for t in wins) if n_wins > 0 else 0
max_loss_pct = min(t["profitPct"] * 100 for t in trades) if n_losses > 0 else 0
max_win_abs = max_win_pct / 100 * NOTIONAL
max_loss_abs = abs(max_loss_pct) / 100 * NOTIONAL

# Consecutive wins/losses
consecutive_wins = 0
consecutive_losses = 0
max_cons_wins = 0
max_cons_losses = 0
for t in trades:
    if t["profitPct"] > 0:
        consecutive_wins += 1
        consecutive_losses = 0
        max_cons_wins = max(max_cons_wins, consecutive_wins)
    elif t["profitPct"] < 0:
        consecutive_losses += 1
        consecutive_wins = 0
        max_cons_losses = max(max_cons_losses, consecutive_losses)
    else:
        consecutive_wins = 0
        consecutive_losses = 0

# --- OUTPUT ---
print(f"\n{' WIN/LOSS/BREAKEVEN ':-^65}")
print(f"  Win rate:                {win_rate:.2f}%")
print(f"  Loss rate:               {loss_rate:.2f}%")
print(f"  Breakeven trades:        {be_rate:.2f}%  ({n_be} trades)")

print(f"\n{' PROFIT FACTOR & AVERAGES ':-^65}")
print(f"  Profit factor:           {profit_factor:.3f}")
print(f"  Avg win:                 ₹{avg_win_abs:,.2f}  ({avg_win_pct:.4f}%)")
print(f"  Avg loss:                ₹{avg_loss_abs:,.2f}  ({avg_loss_pct:.4f}%)")
print(f"  Max single win:          ₹{max_win_abs:,.2f}  ({max_win_pct:.2f}%)")
print(f"  Max single loss:         ₹{max_loss_abs:,.2f}  ({max_loss_pct:.2f}%)")

print(f"\n{' RISK/REWARD & EDGE ':-^65}")
print(f"  Realized R:R / payoff:   {rr_ratio:.2f}")
print(f"  Breakeven win rate:      {be_win_rate:.2f}%")
print(f"  Edge over breakeven:     {edge:+.2f} percentage points")

print(f"\n{' EXPECTANCY ':-^65}")
print(f"  Expectancy per trade:    ₹{expectancy_abs:,.2f}")
print(f"  Expectancy % per trade:  {expectancy_pct:.4f}%")

print(f"\n{' GROSS P&L (est. ₹1L notional/trade) ':-^65}")
print(f"  Gross profit:            ₹{gross_profit_abs:,.2f}")
print(f"  Gross loss:              ₹{gross_loss_abs:,.2f}")
print(f"  Net P&L:                 ₹{net_pnl_abs:,.2f}")

print(f"\n{' DRAWDOWN & RISK ':-^65}")
print(f"  Chronological max DD:    ₹{max_dd_abs:,.2f}  ({max_dd_pct:.2f}%)")
print(f"  Max consecutive wins:    {max_cons_wins}")
print(f"  Max consecutive losses:  {max_cons_losses}")

print(f"\n{' PERFORMANCE RATIOS ':-^65}")
print(f"  SQN:                     {sqn:.2f}")
print(f"  Kelly estimate:          {kelly*100:.2f}%")

print(f"\n{' LONG/SHORT SPLIT ':-^65}")
print(f"  NOT AVAILABLE — 'side' field is empty for all 1,297 trades in source data")

print(f"\n{' EXIT MIX ':-^65}")
print(f"  NOT AVAILABLE — no exit reason / exit method field in source data")

print(f"\n{' MAE/MFE (Adverse/Favorable Excursion) ':-^65}")
print(f"  NOT AVAILABLE — mfeAbs, mfePct, maeAbs, maePct are all null in source data")

# --- CHARTS ---
fig, axes = plt.subplots(3, 2, figsize=(18, 15))
times = [datetime.fromtimestamp(t["entryTime"]/1000, tz=timezone.utc) for t in trades]

# 1. Cumulative P&L %
ax1 = axes[0, 0]
ax1.plot(times, cumulative_pct, linewidth=0.8, color='#1f77b4')
ax1.fill_between(times, 0, cumulative_pct, alpha=0.12, color='#1f77b4')
ax1.axhline(y=0, color='gray', linestyle='--', linewidth=0.5)
ax1.set_title('Cumulative P&L %', fontweight='bold', fontsize=11)
ax1.set_ylabel('Cumulative Return %')
ax1.grid(True, alpha=0.3)
ax1.yaxis.set_major_formatter(mticker.FuncFormatter(lambda x, p: f'{x:.1f}%'))

# 2. Drawdown %
ax2 = axes[0, 1]
dd_series_pct = []
running2 = 0.0
peak2 = 0.0
for v in cumulative_pct:
    running2 = v
    if running2 > peak2:
        peak2 = running2
    dd_series_pct.append(peak2 - running2)
ax2.fill_between(times, 0, dd_series_pct, color='#d62728', alpha=0.7)
ax2.set_title('Drawdown %', fontweight='bold', fontsize=11)
ax2.set_ylabel('Drawdown %')
ax2.grid(True, alpha=0.3)
ax2.yaxis.set_major_formatter(mticker.FuncFormatter(lambda x, p: f'{x:.1f}%'))

# 3. P&L % Distribution
ax3 = axes[1, 0]
bins = 50
ax3.hist(pcts, bins=bins, color='#2ca02c', edgecolor='white', alpha=0.85)
ax3.axvline(x=0, color='gray', linestyle='--', linewidth=0.8)
ax3.axvline(x=expectancy_pct, color='red', linestyle='--', linewidth=1.0,
            label=f'Mean: {expectancy_pct:.3f}%')
ax3.axvline(x=avg_win_pct, color='green', linestyle=':', linewidth=0.8, alpha=0.5)
ax3.axvline(x=-avg_loss_pct, color='darkred', linestyle=':', linewidth=0.8, alpha=0.5)
ax3.set_title('P&L % Distribution per Trade', fontweight='bold', fontsize=11)
ax3.set_xlabel('P&L %')
ax3.set_ylabel('Frequency')
ax3.legend(fontsize=8)
ax3.grid(True, alpha=0.3)

# 4. Win/Loss/BE Pie
ax4 = axes[1, 1]
sizes = [n_wins, n_losses, n_be]
labels = [f'Wins\n{n_wins} ({win_rate:.1f}%)',
          f'Losses\n{n_losses} ({loss_rate:.1f}%)',
          f'BE ({n_be})']
colors = ['#2ca02c', '#d62728', '#7f7f7f']
explode = (0.03, 0.03, 0)
wedges, texts, autotexts = ax4.pie(sizes, explode=explode, labels=labels, colors=colors,
                                    autopct='%1.1f%%', startangle=140,
                                    textprops={'fontsize': 9})
for at in autotexts:
    at.set_fontweight('bold')
ax4.set_title('Trade Outcome Breakdown', fontweight='bold', fontsize=11)

# 5. Rolling expectancy
ax5 = axes[2, 0]
window = max(20, n_total // 30)
if window > 1:
    rolling_avg = [np.mean(pcts[max(0,i-window):i+1]) for i in range(len(pcts))]
    ax5.plot(times, rolling_avg, linewidth=0.8, color='#9467bd')
    ax5.axhline(y=0, color='gray', linestyle='--', linewidth=0.5)
    ax5.axhline(y=expectancy_pct, color='red', linestyle='--', linewidth=0.5, alpha=0.5,
                label=f'Overall mean: {expectancy_pct:.3f}%')
    ax5.set_title(f'Rolling Avg P&L % ({window}-trade window)', fontweight='bold', fontsize=11)
    ax5.set_ylabel('Avg P&L %')
    ax5.legend(fontsize=7)
    ax5.grid(True, alpha=0.3)

# 6. Cumulative P&L Absolute
ax6 = axes[2, 1]
ax6.plot(times, cumulative_abs, linewidth=0.8, color='#ff7f0e')
ax6.fill_between(times, 0, cumulative_abs, alpha=0.12, color='#ff7f0e')
ax6.axhline(y=0, color='gray', linestyle='--', linewidth=0.5)
k_label = int(NOTIONAL / 1000)
ax6.set_title(f'Cumulative P&L (est ₹{k_label}K notional/trade)', fontweight='bold', fontsize=11)
ax6.set_ylabel('P&L (₹)')
ax6.grid(True, alpha=0.3)
ax6.yaxis.set_major_formatter(mticker.FuncFormatter(lambda x, p: f'₹{x:,.0f}'))

plt.tight_layout(pad=2.5)
plt.savefig(OUTPUT_DIR + 'trade_analysis_charts.png', dpi=150, bbox_inches='tight')
print(f"\nCharts saved: {OUTPUT_DIR}trade_analysis_charts.png")

# --- Additional Stats ---
print(f"\n{' TOP/BOTTOM SYMBOLS ':-^65}")
symbol_pnl = {}
for sym, tlist in symbol_trades.items():
    symbol_pnl[sym] = (sum(t["profitPct"]*100 for t in tlist), len(tlist))

best = sorted(symbol_pnl.items(), key=lambda x: x[1][0], reverse=True)[:8]
worst = sorted(symbol_pnl.items(), key=lambda x: x[1][0])[:8]

print(f"\n  Top 8 symbols:")
for sym, (pnl, n) in best:
    print(f"    {sym:30s} {pnl:+.2f}%  ({n} trades)")

print(f"\n  Bottom 8 symbols:")
for sym, (pnl, n) in worst:
    print(f"    {sym:30s} {pnl:+.2f}%  ({n} trades)")

# Monthly breakdown
monthly_pnl = defaultdict(lambda: {'pnl': 0, 'count': 0, 'wins': 0, 'losses': 0})
for t in trades:
    m = datetime.fromtimestamp(t["entryTime"]/1000, tz=timezone.utc).strftime('%Y-%m')
    monthly_pnl[m]['pnl'] += t["profitPct"] * 100
    monthly_pnl[m]['count'] += 1
    if t["profitPct"] > 0:
        monthly_pnl[m]['wins'] += 1
    elif t["profitPct"] < 0:
        monthly_pnl[m]['losses'] += 1

print(f"\n{' MONTHLY BREAKDOWN ':-^65}")
print(f"  {'Month':<10} {'Trades':>7} {'Wins':>6} {'Losses':>7} {'P&L %':>9} {'Win Rate':>9}")
print(f"  {'-'*50}")
for m in sorted(monthly_pnl.keys()):
    d = monthly_pnl[m]
    wr = d['wins']/d['count']*100 if d['count'] > 0 else 0
    print(f"  {m:<10} {d['count']:>7} {d['wins']:>6} {d['losses']:>7} {d['pnl']:>+8.2f}% {wr:>8.1f}%")

print("\n" + "=" * 65)
print("Done.")
