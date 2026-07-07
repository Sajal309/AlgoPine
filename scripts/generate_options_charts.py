import os
import csv
import json
import matplotlib.pyplot as plt
from pathlib import Path

# Paths
OUTPUT_DIR = Path("/Users/sajal/Documents/AlgoPine/output/nifty_options_backtest/Fib._Pvt_+_VWAP_TWAP_Trend__NSE_NIFTY_2026-06-11_13d27")
ARTIFACTS_DIR = Path("/Users/sajal/.gemini/antigravity/brain/ad6cfda2-1831-4a18-8c7d-c5046701fbc3")

# Strikes configuration
STRIKES = ["Deep ITM", "ITM", "ATM", "OTM", "Deep OTM"]
COLORS = {
    "Deep ITM": "#1e3a8a",   # Deep Blue
    "ITM": "#3b82f6",        # Blue
    "ATM": "#10b981",        # Emerald Green
    "OTM": "#f59e0b",        # Amber/Orange
    "Deep OTM": "#ef4444"    # Rose/Red
}

def load_cumulative_pnl(csv_path: Path):
    if not csv_path.exists():
        return []
    pnl_points = []
    with open(csv_path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            try:
                # Accumulate PnL points (only valid rows)
                val = float(row.get("option_pnl_points") or 0.0)
                # Skip if both prices were None (untraded/empty dates)
                if row.get("option_entry_price") and row.get("option_exit_price"):
                    pnl_points.append(val)
            except ValueError:
                pass
    
    # Calculate cumulative sum
    cum_sum = []
    current = 0.0
    for p in pnl_points:
        current += p
        cum_sum.append(current)
    return cum_sum

def plot_charts():
    # Set premium style overrides
    plt.rcParams['font.family'] = 'sans-serif'
    plt.rcParams['text.color'] = '#0f172a'
    plt.rcParams['axes.labelcolor'] = '#334155'
    plt.rcParams['xtick.color'] = '#475569'
    plt.rcParams['ytick.color'] = '#475569'
    
    # 1. Equity Curves Plot
    fig, ax = plt.subplots(figsize=(11, 6), facecolor='#f8fafc')
    ax.set_facecolor('#ffffff')
    
    for strike in STRIKES:
        filename = OUTPUT_DIR / f"{strike.lower().replace(' ', '_')}_option_trades.csv"
        cum_pnl = load_cumulative_pnl(filename)
        if cum_pnl:
            ax.plot(cum_pnl, label=f"{strike} (Net: {cum_pnl[-1]:.1f} pts)", color=COLORS[strike], linewidth=2.5)
            
    ax.set_title("Compounding Strike Performance (Cumulative Option Points Captured)", fontsize=14, fontweight='bold', pad=15)
    ax.set_xlabel("Number of Trades (F&O Active Period)", fontsize=11, labelpad=10)
    ax.set_ylabel("Cumulative Option Points Captured", fontsize=11, labelpad=10)
    ax.grid(True, linestyle='--', alpha=0.5, color='#cbd5e1')
    ax.legend(frameon=True, facecolor='#ffffff', edgecolor='#e2e8f0', fontsize=10, loc="upper left")
    
    # Clean spines
    for spine in ['top', 'right', 'left', 'bottom']:
        ax.spines[spine].set_color('#cbd5e1')
        
    plt.tight_layout()
    fig.savefig(ARTIFACTS_DIR / "strategy3_equity_curves.png", dpi=150, facecolor=fig.get_facecolor())
    plt.close()
    
    # 2. Expectancy & Net P&L Bar Charts
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13, 5.5), facecolor='#f8fafc')
    
    # Data values
    net_pnl_values = [8580.45, 6881.60, 5572.90, 4512.45, 2746.15]
    expectancy_values = [7.67, 6.17, 5.02, 4.07, 2.46]
    
    # Net P&L Chart
    ax1.set_facecolor('#ffffff')
    bars1 = ax1.bar(STRIKES, net_pnl_values, color=[COLORS[s] for s in STRIKES], edgecolor='#cbd5e1', width=0.55)
    ax1.set_title("Total Net P&L Captured (Points)", fontsize=12, fontweight='bold', pad=12)
    ax1.set_ylabel("Points", fontsize=10)
    ax1.grid(True, linestyle='--', alpha=0.5, color='#cbd5e1', axis='y')
    for bar in bars1:
        yval = bar.get_height()
        ax1.text(bar.get_x() + bar.get_width()/2.0, yval + 150, f"{yval:,.1f}", ha='center', va='bottom', fontsize=9, fontweight='bold', color='#1e293b')
    for spine in ['top', 'right', 'left', 'bottom']:
        ax1.spines[spine].set_color('#cbd5e1')
        
    # Expectancy Chart
    ax2.set_facecolor('#ffffff')
    bars2 = ax2.bar(STRIKES, expectancy_values, color=[COLORS[s] for s in STRIKES], edgecolor='#cbd5e1', width=0.55)
    ax2.set_title("Expectancy per Trade (Points)", fontsize=12, fontweight='bold', pad=12)
    ax2.set_ylabel("Points", fontsize=10)
    ax2.grid(True, linestyle='--', alpha=0.5, color='#cbd5e1', axis='y')
    for bar in bars2:
        yval = bar.get_height()
        ax2.text(bar.get_x() + bar.get_width()/2.0, yval + 0.15, f"{yval:.2f}", ha='center', va='bottom', fontsize=9, fontweight='bold', color='#1e293b')
    for spine in ['top', 'right', 'left', 'bottom']:
        ax2.spines[spine].set_color('#cbd5e1')
        
    plt.suptitle("Strike Performance Metrics Comparison - 1,110 Trades Run", fontsize=15, fontweight='bold', y=0.98)
    plt.tight_layout(rect=[0, 0.02, 1, 0.94])
    fig.savefig(ARTIFACTS_DIR / "strategy3_comparison_bars.png", dpi=150, facecolor=fig.get_facecolor())
    plt.close()
    
    print("Charts successfully generated!")

if __name__ == "__main__":
    plot_charts()
