import pandas as pd
import numpy as np
from datetime import datetime

# Load data
trades_df = pd.read_csv('/Users/sajal/Documents/AlgoPine/data/nifty500_backtests/nifty500_combined_trades.csv')

# Clean dates
def parse_date(date_str):
    if pd.isna(date_str) or not date_str:
        return None
    try:
        return pd.to_datetime(date_str, format="%d/%m/%Y, %H:%M:%S")
    except Exception:
        try:
            return pd.to_datetime(date_str, format="%Y-%m-%d %H:%M:%S")
        except Exception:
            return pd.to_datetime(date_str)

trades_df['parsed_entry_time'] = trades_df['Entry Time'].apply(parse_date)
trades_df['parsed_exit_time'] = trades_df['Exit Time'].apply(parse_date)

# We define the quarter of a trade based on its exit time
trades_df['quarter'] = trades_df['parsed_exit_time'].dt.to_period('Q')

# Get list of unique quarters in the dataset
all_quarters = sorted(trades_df['quarter'].unique())
print(f"Quarters found: {all_quarters}")

# Get all unique symbols in the entire dataset
all_symbols = sorted(trades_df['Symbol'].unique())
print(f"Total unique symbols in dataset: {len(all_symbols)}")

# List of selection quarters and their forward test quarters
# We start selection from 2023Q1 because 2022Q4 has only 4 trades.
selection_quarters = [q for q in all_quarters if q >= pd.Period('2023Q1', freq='Q')][:-1]
print(f"Selection quarters: {selection_quarters}")

def calculate_stock_metrics_for_quarter(quarter_trades, symbol_list):
    # Initialize dictionary for stock metrics
    metrics = []
    
    for symbol in symbol_list:
        symbol_trades = quarter_trades[quarter_trades['Symbol'] == symbol].copy()
        trade_count = len(symbol_trades)
        
        if trade_count == 0:
            metrics.append({
                'Symbol': symbol,
                'trade_count': 0,
                'net_profit': 0.0,
                'profit_factor': 0.0,
                'expectancy': 0.0,
                'max_dd': 100.0,  # Assign max drawdown of 100% for inactive stocks to rank them worst
                'consistency': 0.0,
                'is_active': False
            })
            continue
            
        # 1. Net Profit %
        net_profit = symbol_trades['Net Profit (%)'].sum()
        
        # 2. Profit Factor
        wins = symbol_trades[symbol_trades['Net Profit (Currency)'] > 0]['Net Profit (Currency)'].sum()
        losses = abs(symbol_trades[symbol_trades['Net Profit (Currency)'] < 0]['Net Profit (Currency)'].sum())
        profit_factor = wins / losses if losses > 0 else (wins if wins > 0 else 0.0)
        # If no losses and wins > 0, profit factor is infinite. We'll handle this in ranking.
        
        # 3. Expectancy
        expectancy = symbol_trades['Net Profit (%)'].mean()
        
        # 4. Max DD %
        # Compute equity curve starting from 100,000
        symbol_trades = symbol_trades.sort_values(by='parsed_exit_time')
        equity = 100000.0 + symbol_trades['Net Profit (Currency)'].cumsum()
        peak = equity.cummax()
        peak = np.maximum(peak, 100000.0)
        drawdown_pct = (peak - equity) / peak * 100.0
        max_dd = drawdown_pct.max()
        
        # 5. Consistency (Win Rate %)
        win_count = len(symbol_trades[symbol_trades['Net Profit (Currency)'] > 0])
        consistency = (win_count / trade_count) * 100.0
        
        metrics.append({
            'Symbol': symbol,
            'trade_count': trade_count,
            'net_profit': net_profit,
            'profit_factor': profit_factor,
            'expectancy': expectancy,
            'max_dd': max_dd,
            'consistency': consistency,
            'is_active': True
        })
        
    return pd.DataFrame(metrics)

def score_and_rank_stocks(df_metrics):
    # Separate active and inactive stocks
    active_mask = df_metrics['is_active']
    active_df = df_metrics[active_mask].copy()
    inactive_df = df_metrics[~active_mask].copy()
    
    if len(active_df) == 0:
        df_metrics['score'] = -1.0
        return df_metrics.sort_values(by='score', ascending=False)
        
    # Replace inf in profit_factor with the maximum finite value + 1
    pf_series = active_df['profit_factor']
    finite_pf = pf_series[np.isfinite(pf_series)]
    max_pf = finite_pf.max() if len(finite_pf) > 0 else 1.0
    pf_series = pf_series.replace([np.inf, -np.inf], max_pf + 1.0)
    active_df['profit_factor'] = pf_series.fillna(0.0)
    
    # Calculate ranks for active stocks
    # Higher is better for all except max_dd where lower is better
    active_df['net_profit_rank'] = active_df['net_profit'].rank(pct=True, method='min')
    active_df['pf_rank'] = active_df['profit_factor'].rank(pct=True, method='min')
    active_df['expectancy_rank'] = active_df['expectancy'].rank(pct=True, method='min')
    active_df['dd_rank'] = (-active_df['max_dd']).rank(pct=True, method='min')  # Inverted Max DD
    active_df['consistency_rank'] = active_df['consistency'].rank(pct=True, method='min')
    active_df['liquidity_rank'] = active_df['trade_count'].rank(pct=True, method='min')
    
    # Better Formula V1 scoring
    active_df['score'] = (
        0.20 * active_df['pf_rank'] +
        0.20 * active_df['expectancy_rank'] +
        0.20 * active_df['dd_rank'] +
        0.15 * active_df['net_profit_rank'] +
        0.15 * active_df['consistency_rank'] +
        0.10 * active_df['liquidity_rank']
    )
    
    # For inactive stocks, set score to -1
    inactive_df['score'] = -1.0
    
    # Combine back
    ranked_df = pd.concat([active_df, inactive_df], ignore_index=True)
    
    # Sort descending
    ranked_df = ranked_df.sort_values(by='score', ascending=False).reset_index(drop=True)
    return ranked_df

def run_rank_bucket_test():
    all_forward_results = []
    
    # Define bucket boundaries
    buckets = [
        ('B1', 1, 25),
        ('B2', 26, 50),
        ('B3', 51, 75),
        ('B4', 76, 100),
        ('B5', 101, 150),
        ('B6', 151, 250),
        ('B7', 251, 500)
    ]
    
    # Group results by bucket for final summary
    bucket_trades_across_time = {b[0]: [] for b in buckets}
    
    print("\n--- Starting Rank Bucket Test ---\n")
    
    for sel_q in selection_quarters:
        fwd_q = sel_q + 1
        print(f"Selection Quarter: {sel_q} | Forward Test Quarter: {fwd_q}")
        
        # Filter trades for selection quarter
        sel_trades = trades_df[trades_df['quarter'] == sel_q]
        
        # Calculate metrics and rank
        stock_metrics = calculate_stock_metrics_for_quarter(sel_trades, all_symbols)
        ranked_stocks = score_and_rank_stocks(stock_metrics)
        
        # Filter trades for forward quarter
        fwd_trades = trades_df[trades_df['quarter'] == fwd_q]
        
        for b_name, start_rank, end_rank in buckets:
            # Select symbols in bucket range (ranks are 1-indexed)
            # Ranks are from ranked_stocks DataFrame rows
            bucket_symbols = ranked_stocks.iloc[start_rank - 1 : end_rank]['Symbol'].tolist()
            
            # Filter forward trades for these symbols
            b_fwd_trades = fwd_trades[fwd_trades['Symbol'].isin(bucket_symbols)].copy()
            
            # Store trades for final summary
            bucket_trades_across_time[b_name].append(b_fwd_trades)
            
            # Calculate forward test metrics
            trades_count = len(b_fwd_trades)
            if trades_count == 0:
                net_pnl = 0.0
                win_rate = 0.0
                pf = 0.0
                rr = 0.0
                expectancy = 0.0
                max_dd_val = 0.0
            else:
                net_pnl = b_fwd_trades['Net Profit (Currency)'].sum()
                wins_trades = b_fwd_trades[b_fwd_trades['Net Profit (Currency)'] > 0]
                losses_trades = b_fwd_trades[b_fwd_trades['Net Profit (Currency)'] < 0]
                
                win_rate = (len(wins_trades) / trades_count) * 100.0
                
                sum_wins = wins_trades['Net Profit (Currency)'].sum()
                sum_losses = abs(losses_trades['Net Profit (Currency)'].sum())
                pf = sum_wins / sum_losses if sum_losses > 0 else (sum_wins if sum_wins > 0 else 0.0)
                
                avg_win = wins_trades['Net Profit (Currency)'].mean() if len(wins_trades) > 0 else 0.0
                avg_loss = abs(losses_trades['Net Profit (Currency)'].mean()) if len(losses_trades) > 0 else 0.0
                rr = avg_win / avg_loss if avg_loss > 0 else 0.0
                
                expectancy = b_fwd_trades['Net Profit (Currency)'].mean()
                
                # Compute chronological Max DD of bucket
                b_fwd_trades = b_fwd_trades.sort_values(by='parsed_exit_time')
                cum_pnl = b_fwd_trades['Net Profit (Currency)'].cumsum()
                peak = cum_pnl.cummax()
                peak = np.maximum(peak, 0.0)
                drawdown = peak - cum_pnl
                max_dd_val = drawdown.max()
                
            all_forward_results.append({
                'Quarter': str(fwd_q),
                'Symbol Source': f"{str(sel_q)} {b_name}",
                'Bucket': b_name,
                'Rank Range': f"{start_rank}–{end_rank}",
                'Trades': trades_count,
                'Net P&L (INR)': net_pnl,
                'Win Rate': f"{win_rate:.2f}%",
                'Profit Factor': f"{pf:.2f}" if pf != np.inf else "inf",
                'Payoff Ratio (R:R)': f"{rr:.2f}",
                'Expectancy (INR)': expectancy,
                'Max Drawdown (INR)': max_dd_val
            })
            
    # Generate summary ratio table
    summary_df = pd.DataFrame(all_forward_results)
    
    # Calculate final summary table
    final_summary_results = []
    for b_name, start_rank, end_rank in buckets:
        # Combine all forward trades for this bucket
        combined_b_trades = pd.concat(bucket_trades_across_time[b_name], ignore_index=True)
        total_trades_count = len(combined_b_trades)
        
        if total_trades_count == 0:
            net_pnl = 0.0
            win_rate = 0.0
            pf = 0.0
            rr = 0.0
            expectancy = 0.0
            max_dd_val = 0.0
            profitable_quarters = 0
        else:
            net_pnl = combined_b_trades['Net Profit (Currency)'].sum()
            wins_trades = combined_b_trades[combined_b_trades['Net Profit (Currency)'] > 0]
            losses_trades = combined_b_trades[combined_b_trades['Net Profit (Currency)'] < 0]
            
            win_rate = (len(wins_trades) / total_trades_count) * 100.0
            
            sum_wins = wins_trades['Net Profit (Currency)'].sum()
            sum_losses = abs(losses_trades['Net Profit (Currency)'].sum())
            pf = sum_wins / sum_losses if sum_losses > 0 else (sum_wins if sum_wins > 0 else 0.0)
            
            avg_win = wins_trades['Net Profit (Currency)'].mean() if len(wins_trades) > 0 else 0.0
            avg_loss = abs(losses_trades['Net Profit (Currency)'].mean()) if len(losses_trades) > 0 else 0.0
            rr = avg_win / avg_loss if avg_loss > 0 else 0.0
            
            expectancy = combined_b_trades['Net Profit (Currency)'].mean()
            
            # Compute lifetime chronological Max DD of bucket
            combined_b_trades = combined_b_trades.sort_values(by='parsed_exit_time')
            cum_pnl = combined_b_trades['Net Profit (Currency)'].cumsum()
            peak = cum_pnl.cummax()
            peak = np.maximum(peak, 0.0)
            drawdown = peak - cum_pnl
            max_dd_val = drawdown.max()
            
            # Calculate profitable quarters
            bucket_q_pnls = []
            for list_df in bucket_trades_across_time[b_name]:
                bucket_q_pnls.append(list_df['Net Profit (Currency)'].sum())
            profitable_quarters = sum(1 for p in bucket_q_pnls if p > 0)
            
        final_summary_results.append({
            'Bucket': b_name,
            'Rank Range': f"{start_rank}–{end_rank}",
            'Total Trades': total_trades_count,
            'Net P&L': net_pnl,
            'Win Rate': f"{win_rate:.2f}%",
            'PF': f"{pf:.2f}" if pf != np.inf else "inf",
            'R:R': f"{rr:.2f}",
            'Expectancy': f"{expectancy:.2f}",
            'Max DD': f"{max_dd_val:.2f}",
            'Profitable Quarters': f"{profitable_quarters}/{len(selection_quarters)}"
        })
        
    final_summary_df = pd.DataFrame(final_summary_results)
    
    # Save the output files
    output_dir = '/Users/sajal/Documents/AlgoPine/data/nifty500_backtests'
    
    # Format and save detail table
    summary_markdown = "### Quarter-Wise Forward Test Summary\n\n"
    summary_markdown += "| " + " | ".join(summary_df.columns) + " |\n"
    summary_markdown += "|" + "|".join(["---"] * len(summary_df.columns)) + "|\n"
    for _, row in summary_df.iterrows():
        pnl_val = f"{row['Net P&L (INR)']:.2f}"
        expectancy_val = f"{row['Expectancy (INR)']:.2f}"
        max_dd_val = f"{row['Max Drawdown (INR)']:.2f}"
        summary_markdown += f"| {row['Quarter']} | {row['Symbol Source']} | {row['Bucket']} | {row['Rank Range']} | {row['Trades']} | {pnl_val} | {row['Win Rate']} | {row['Profit Factor']} | {row['Payoff Ratio (R:R)']} | {expectancy_val} | {max_dd_val} |\n"
        
    summary_markdown += "\n\n### Final Summary Table\n\n"
    summary_markdown += "| " + " | ".join(final_summary_df.columns) + " |\n"
    summary_markdown += "|" + "|".join(["---"] * len(final_summary_df.columns)) + "|\n"
    for _, row in final_summary_df.iterrows():
        pnl_val = f"{row['Net P&L']:.2f}"
        summary_markdown += f"| {row['Bucket']} | {row['Rank Range']} | {row['Total Trades']} | {pnl_val} | {row['Win Rate']} | {row['PF']} | {row['R:R']} | {row['Expectancy']} | {row['Max DD']} | {row['Profitable Quarters']} |\n"
        
    with open(f"{output_dir}/rank_bucket_test_results.md", "w") as f:
        f.write(summary_markdown)
        
    print("Saved rank bucket test results to rank_bucket_test_results.md")
    
    # Print tables for logs
    print("\n### Quarter-Wise Forward Test Summary")
    print(summary_df.to_string(index=False))
    
    print("\n### Final Summary Table")
    print(final_summary_df.to_string(index=False))

if __name__ == "__main__":
    run_rank_bucket_test()
