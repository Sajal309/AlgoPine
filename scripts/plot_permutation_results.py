#!/usr/bin/env python3
import sys
import pandas as pd
import matplotlib.pyplot as plt
from pathlib import Path

def main():
    # Locate latest permutation results file
    data_dir = Path("/Users/sajal/Documents/AlgoPine/data/nifty50_permutations_backtests")
    csv_files = list(data_dir.glob("permutation_3000_results_*.csv"))
    if not csv_files:
        print("Error: No permutation results CSV files found.", file=sys.stderr)
        sys.exit(1)
        
    # Pick the latest CSV file
    csv_path = max(csv_files, key=lambda p: p.stat().st_mtime)
    print(f"Loading data from: {csv_path}")
    
    # Read the data
    df = pd.read_csv(csv_path)
    
    # Filter out failed runs
    df = df[df['Status'] == 'Success'].copy()
    
    # Set up dark, modern design theme
    plt.style.use('dark_background')
    
    plt.rcParams.update({
        'grid.color': '#333333',
        'grid.linestyle': '--',
        'axes.facecolor': '#111111',
        'figure.facecolor': '#0d0d0d',
        'text.color': '#e0e0e0',
        'axes.labelcolor': '#e0e0e0',
        'xtick.color': '#b0b0b0',
        'ytick.color': '#b0b0b0',
        'font.family': 'sans-serif'
    })
    
    fig, axes = plt.subplots(1, 3, figsize=(20, 6), facecolor='#0d0d0d')
    
    # Chart 1: Distribution of Net Profit (INR)
    axes[0].hist(df['Net Profit (INR)'], bins=30, color='#ff451c', edgecolor='#222222', alpha=0.8)
    axes[0].set_title('Distribution of Net Profit (INR)', fontsize=14, fontweight='bold', pad=15, color='#ffffff')
    axes[0].set_xlabel('Net Profit (INR)', fontsize=12)
    axes[0].set_ylabel('Count / Frequency', fontsize=12)
    axes[0].grid(True)
    
    # Chart 2: Trades Count vs Net Profit (INR) (Colored by Profit Factor)
    scatter2 = axes[1].scatter(
        df['Trades Count'], 
        df['Net Profit (INR)'], 
        c=df['Profit Factor'].clip(0, 4), 
        cmap='viridis', 
        alpha=0.8, 
        edgecolors='none', 
        s=35
    )
    cbar2 = fig.colorbar(scatter2, ax=axes[1])
    cbar2.set_label('Profit Factor', rotation=270, labelpad=15, fontsize=11, color='#e0e0e0')
    cbar2.ax.tick_params(labelsize=10, colors='#b0b0b0')
    axes[1].set_title('Trades Count vs Net Profit (INR)', fontsize=14, fontweight='bold', pad=15, color='#ffffff')
    axes[1].set_xlabel('Number of Trades', fontsize=12)
    axes[1].set_ylabel('Net Profit (INR)', fontsize=12)
    axes[1].grid(True)
    
    # Chart 3: Max Drawdown (%) vs Net Profit (INR) (Colored by Sharpe Ratio)
    scatter3 = axes[2].scatter(
        df['Max Drawdown (%)'], 
        df['Net Profit (INR)'], 
        c=df['Sharpe Ratio'].fillna(0).clip(-1, 1), 
        cmap='coolwarm', 
        alpha=0.8, 
        edgecolors='none', 
        s=35
    )
    cbar3 = fig.colorbar(scatter3, ax=axes[2])
    cbar3.set_label('Sharpe Ratio', rotation=270, labelpad=15, fontsize=11, color='#e0e0e0')
    cbar3.ax.tick_params(labelsize=10, colors='#b0b0b0')
    axes[2].set_title('Max Drawdown (%) vs Net Profit (INR)', fontsize=14, fontweight='bold', pad=15, color='#ffffff')
    axes[2].set_xlabel('Max Drawdown (%)', fontsize=12)
    axes[2].set_ylabel('Net Profit (INR)', fontsize=12)
    axes[2].grid(True)
    
    plt.suptitle('Nifty 50 Strategy Tester Optimization (2,916 Combinations)', fontsize=18, fontweight='bold', y=1.02, color='#ffffff')
    plt.tight_layout()
    
    chart_png_path = data_dir / "permutation_results_chart.png"
    plt.savefig(chart_png_path, dpi=150, bbox_inches='tight', facecolor='#0d0d0d')
    print(f"Chart saved successfully to: {chart_png_path}")

if __name__ == "__main__":
    main()
