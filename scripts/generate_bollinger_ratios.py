#!/usr/bin/env python3
import os
import sys
import json
import argparse
import pandas as pd
import numpy as np
from datetime import datetime

def parse_args():
    parser = argparse.ArgumentParser(description="Generate ratios.md for Bollinger backtest runs")
    parser.add_argument("--run-dir", required=True, help="Path to the backtest run directory")
    return parser.parse_args()

def safe_format_money(val):
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return "N/A"
    return f"{val:,.2f}".rstrip('0').rstrip('.')

def main():
    args = parse_args()
    run_dir = os.path.abspath(args.run_dir)
    
    if not os.path.exists(run_dir):
        print(f"Error: run directory {run_dir} does not exist.")
        sys.exit(1)
        
    trades_path = os.path.join(run_dir, "trades.csv")
    verification_path = os.path.join(run_dir, "verification_status.csv")
    status_path = os.path.join(run_dir, "symbol_quadrant_status.csv")
    manifest_path = os.path.join(run_dir, "run_manifest.json")
    certification_path = os.path.join(run_dir, "run_certification.json")
    health_path = os.path.join(run_dir, "scan_health.json")
    events_path = os.path.join(run_dir, "raw_chart_events.jsonl")
    reports_path = os.path.join(run_dir, "raw_strategy_reports.jsonl")
    
    # 1. Load run_manifest.json
    manifest = {}
    if os.path.exists(manifest_path):
        with open(manifest_path, 'r') as f:
            manifest = json.load(f)
            
    manifest_args = manifest.get("args", {})
    watchlist = manifest_args.get("watchlist", "Bollinger_Good")
    strategy_target = manifest_args.get("strategyName", "Bollinger Band Live 5")
    scan_label = manifest_args.get("scanLabel", "Bollinger_Live")
    start_date_str = manifest_args.get("startDate", "2023-02-01")
    end_date_str = manifest_args.get("endDate", "2026-05-27")
    date_range = f"{start_date_str} to {end_date_str}"
    
    # 2. Load run_certification.json
    certification = {}
    if os.path.exists(certification_path):
        with open(certification_path, 'r') as f:
            certification = json.load(f)
            
    final_pass = certification.get("final_pass", "FAIL")
    final_pass_str = "PASS" if final_pass == "certified_complete" else "FAIL"
    certified_results = certification.get("certified_count", 0)
    failed_results = certification.get("failed_count", 0)
    skipped_symbols = manifest.get("skippedCount", 0)
    
    # 3. Load verification_status.csv / symbol_quadrant_status.csv for mixes
    cert_mix = {}
    status_mix = {}
    
    if os.path.exists(verification_path):
        ver_df = pd.read_csv(verification_path)
        if len(ver_df) > 0 and 'certification_status' in ver_df.columns:
            cert_mix = ver_df['certification_status'].value_counts().to_dict()
            
    if os.path.exists(status_path):
        status_df = pd.read_csv(status_path)
        if len(status_df) > 0 and 'status' in status_df.columns:
            status_mix = status_df['status'].value_counts().to_dict()
            
    # 4. Load raw events and strategy reports stats
    raw_events_count = 0
    event_min_date = None
    event_max_date = None
    
    if os.path.exists(events_path):
        times = []
        with open(events_path, 'r') as f:
            for line in f:
                if line.strip():
                    try:
                        obj = json.loads(line)
                        raw_events_count += 1
                        if 'time' in obj:
                            times.append(obj['time'])
                    except Exception:
                        pass
        if times:
            t_min = min(times)
            t_max = max(times)
            event_min_date = datetime.fromtimestamp(t_min / 1000).strftime('%Y-%m-%d')
            event_max_date = datetime.fromtimestamp(t_max / 1000).strftime('%Y-%m-%d')
            
    raw_reports_count = 0
    report_strategy_mix = {}
    
    if os.path.exists(reports_path):
        with open(reports_path, 'r') as f:
            for line in f:
                if line.strip():
                    try:
                        obj = json.loads(line)
                        raw_reports_count += 1
                        s_name = obj.get("studyName") or obj.get("strategyName")
                        if not s_name and "raw_event" in obj:
                            raw_evt = json.loads(obj["raw_event"])
                            s_name = raw_evt.get("studyName") or raw_evt.get("_tradeContext", {}).get("strategyName")
                        if s_name:
                            report_strategy_mix[s_name] = report_strategy_mix.get(s_name, 0) + 1
                    except Exception:
                        pass
                        
    # Normalize report source mix
    # In Bollinger_Live_3 ratios, it looks like {"Bollinger Band Live 3": 89} which is count of unique symbols having that strategy.
    # Since each symbol has 1 strategy report in raw_strategy_reports.jsonl:
    strategy_report_source_mix = {}
    if os.path.exists(reports_path):
        # We can group by symbol and find the studyName
        symbol_strategies = {}
        with open(reports_path, 'r') as f:
            for line in f:
                if line.strip():
                    try:
                        obj = json.loads(line)
                        sym = obj.get("symbol")
                        s_name = obj.get("studyName") or obj.get("strategyName")
                        if not s_name and "raw_event" in obj:
                            raw_evt = json.loads(obj["raw_event"])
                            s_name = raw_evt.get("studyName") or raw_evt.get("_tradeContext", {}).get("strategyName")
                        if sym and s_name:
                            symbol_strategies[sym] = s_name
                    except Exception:
                        pass
        for sym, s_name in symbol_strategies.items():
            strategy_report_source_mix[s_name] = strategy_report_source_mix.get(s_name, 0) + 1

    # 5. Load trades.csv and calculate metrics
    trades_df = pd.read_csv(trades_path)
    total_trades = len(trades_df)
    
    if total_trades == 0:
        # Generate fail empty report
        ratios_md = f"""# Ratios

- Watchlist: {watchlist}
- Strategy target: {strategy_target}
- Scan label: {scan_label}
- Range: {date_range}
- Run directory: {run_dir}
- Certification: {final_pass_str}
- Certified results: {certified_results}
- Failed results: {failed_results}
- Skipped symbols: {skipped_symbols}
- Total trades: 0
- Net P&L: 0
- Win rate: none
- Profit factor: none
- Expectancy per trade: none
- Max drawdown: 0
- Missing INR P&L rows: 0

## Status Mix
"""
        for k, v in status_mix.items():
            ratios_md += f"- {k}: {v}\n"
        ratios_md += "\n## Certification Mix\n"
        for k, v in cert_mix.items():
            ratios_md += f"- {k}: {v}\n"
        ratios_md += "\n## Exit Label Mix\n- none: 0\n"
        ratios_md += "\n## Generated Files\n- ratios.md\n- analytics/summary.md\n- analytics/report.json\n- analytics/daily_metrics.csv\n- analytics/symbol_metrics.csv\n- analytics/side_metrics.csv\n- analytics/trade_enriched.csv\n"
        
        with open(os.path.join(run_dir, "ratios.md"), "w") as f:
            f.write(ratios_md)
        print("Empty ratios.md written successfully.")
        return

    # Clean and check numeric values
    for col in ["net_pnl_inr", "net_pnl_pct", "entry_price", "exit_price"]:
        if col in trades_df.columns:
            trades_df[col] = pd.to_numeric(trades_df[col], errors='coerce')
            
    # Counts
    wins = trades_df[trades_df['net_pnl_inr'] > 0]
    losses = trades_df[trades_df['net_pnl_inr'] < 0]
    breakevens = trades_df[trades_df['net_pnl_inr'] == 0]
    
    win_rate = (len(wins) / total_trades) * 100
    loss_rate = (len(losses) / total_trades) * 100
    be_rate = (len(breakevens) / total_trades) * 100
    
    total_net = trades_df['net_pnl_inr'].sum()
    average_win = wins['net_pnl_inr'].mean() if len(wins) > 0 else 0
    average_loss = losses['net_pnl_inr'].mean() if len(losses) > 0 else 0
    
    realized_rr = average_win / abs(average_loss) if average_loss != 0 else 0
    profit_factor = wins['net_pnl_inr'].sum() / abs(losses['net_pnl_inr'].sum()) if losses['net_pnl_inr'].sum() != 0 else float('inf')
    
    expectancy = trades_df['net_pnl_inr'].mean()
    breakeven_win_rate = (1 / (1 + realized_rr)) * 100 if (1 + realized_rr) > 0 else 0
    
    pnl_series = trades_df['net_pnl_inr']
    sqn = (pnl_series.mean() / pnl_series.std()) * np.sqrt(total_trades) if pnl_series.std() > 0 else 0
    kelly = win_rate/100.0 - (loss_rate/100.0) / realized_rr if realized_rr > 0 else 0
    
    # Chronological max drawdown (sort by exit_time)
    trades_sorted = trades_df.copy()
    trades_sorted['parsed_exit_time'] = pd.to_datetime(trades_sorted['exit_time'], errors='coerce')
    trades_sorted = trades_sorted.sort_values(by='parsed_exit_time').reset_index(drop=True)
    
    trades_sorted['cum_pnl'] = trades_sorted['net_pnl_inr'].cumsum()
    trades_sorted['peak'] = trades_sorted['cum_pnl'].cummax()
    trades_sorted['peak'] = np.maximum(trades_sorted['peak'], 0)
    trades_sorted['drawdown'] = trades_sorted['peak'] - trades_sorted['cum_pnl']
    chrono_max_dd = trades_sorted['drawdown'].max()
    
    # Analyzer file-order max drawdown (raw trades_df order)
    trades_raw = trades_df.copy()
    trades_raw['cum_pnl'] = trades_raw['net_pnl_inr'].cumsum()
    trades_raw['peak'] = trades_raw['cum_pnl'].cummax()
    trades_raw['peak'] = np.maximum(trades_raw['peak'], 0)
    trades_raw['drawdown'] = trades_raw['peak'] - trades_raw['cum_pnl']
    file_max_dd = trades_raw['drawdown'].max()
    
    missing_inr_rows = trades_df['net_pnl_inr'].isna().sum()
    if 'has_net_pnl_inr' in trades_df.columns:
         missing_inr_rows += (trades_df['has_net_pnl_inr'] == False).sum()
         
    # Long/Short breakdown
    long_trades = trades_df[trades_df['side'].str.lower() == 'long']
    short_trades = trades_df[trades_df['side'].str.lower() == 'short']
    
    long_count = len(long_trades)
    long_net = long_trades['net_pnl_inr'].sum()
    long_win_rate = (len(long_trades[long_trades['net_pnl_inr'] > 0]) / long_count * 100) if long_count > 0 else 0
    
    short_count = len(short_trades)
    short_net = short_trades['net_pnl_inr'].sum()
    short_win_rate = (len(short_trades[short_trades['net_pnl_inr'] > 0]) / short_count * 100) if short_count > 0 else 0
    
    # Exit Label Mix
    exit_label_counts = trades_df['exit_label'].fillna('Unknown').value_counts()
    exit_label_mix = []
    for label, count in exit_label_counts.items():
        pct = (count / total_trades) * 100
        exit_label_mix.append(f"- {label}: {count:,} ({pct:.2f}%)")
        
    # Exit Type Mix
    # trailing_sl = Initial SL, Trailing SL
    # eod = EOD Exit
    # unknown = Margin call, others
    trailing_sl_count = len(trades_df[trades_df['exit_label'].isin(['Initial SL', 'Trailing SL'])])
    eod_count = len(trades_df[trades_df['exit_label'] == 'EOD Exit'])
    unknown_count = total_trades - trailing_sl_count - eod_count
    
    exit_type_mix = [
        f"- trailing_sl: {trailing_sl_count:,} ({trailing_sl_count/total_trades*100:.2f}%)",
        f"- eod: {eod_count:,} ({eod_count/total_trades*100:.2f}%)",
        f"- unknown: {unknown_count:,} ({unknown_count/total_trades*100:.2f}%)"
    ]
    
    # Margin call trades list
    margin_trades = trades_df[trades_df['exit_label'] == 'Margin call']
    margin_table = ""
    if len(margin_trades) > 0:
        margin_table += "\n## Margin Call Trades\n"
        margin_table += "| Symbol | Side | Entry | Exit | Entry Price | Exit Price | Size | P&L | Move % |\n"
        margin_table += "|---|---|---|---|---:|---:|---:|---:|---:|\n"
        for _, t in margin_trades.iterrows():
            move_pct_val = t.get('move_pct', t.get('net_pnl_pct', 0)) * 100
            pnl_val = t.get('net_pnl_inr', 0)
            margin_table += f"| {t['symbol']} | {t['side']} | {t['entry_time']} | {t['exit_time']} | {t['entry_price']} | {t['exit_price']} | {t['size']} | {pnl_val:.2f} | {move_pct_val:+.2f}% |\n"
            
    # Symbol summary metrics for Top/Bottom
    symbol_groups = trades_df.groupby('symbol')
    symbol_metrics = []
    for sym, group in symbol_groups:
        s_wins = group[group['net_pnl_inr'] > 0]
        s_losses = group[group['net_pnl_inr'] < 0]
        s_net = group['net_pnl_inr'].sum()
        s_trades = len(group)
        s_win_rate = (len(s_wins) / s_trades) * 100
        
        s_avg_win = s_wins['net_pnl_inr'].mean() if len(s_wins) > 0 else 0
        s_avg_loss = s_losses['net_pnl_inr'].mean() if len(s_losses) > 0 else 0
        s_rr = s_avg_win / abs(s_avg_loss) if s_avg_loss != 0 else 0
        s_pf = s_wins['net_pnl_inr'].sum() / abs(s_losses['net_pnl_inr'].sum()) if s_losses['net_pnl_inr'].sum() != 0 else float('inf')
        s_expectancy = s_net / s_trades
        
        symbol_metrics.append({
            'symbol': sym,
            'net_pnl': s_net,
            'trades': s_trades,
            'win_rate': s_win_rate,
            'pf': s_pf,
            'rr': s_rr,
            'expectancy': s_expectancy
        })
        
    symbol_metrics_df = pd.DataFrame(symbol_metrics)
    
    top_pnl = symbol_metrics_df.sort_values(by='net_pnl', ascending=False).head(15)
    bottom_pnl = symbol_metrics_df.sort_values(by='net_pnl', ascending=True).head(15)
    top_exp = symbol_metrics_df.sort_values(by='expectancy', ascending=False).head(10)
    bottom_exp = symbol_metrics_df.sort_values(by='expectancy', ascending=True).head(10)
    
    top_pnl_list = []
    for i, (_, row) in enumerate(top_pnl.iterrows(), 1):
        pf_str = f"{row['pf']:.2f}" if row['pf'] != float('inf') else "inf"
        top_pnl_list.append(f"{i}. {row['symbol']}: net {safe_format_money(row['net_pnl'])}, trades {row['trades']}, win {row['win_rate']:.2f}%, PF {pf_str}, R:R {row['rr']:.2f}")
        
    bottom_pnl_list = []
    for i, (_, row) in enumerate(bottom_pnl.iterrows(), 1):
        pf_str = f"{row['pf']:.2f}" if row['pf'] != float('inf') else "inf"
        bottom_pnl_list.append(f"{i}. {row['symbol']}: net {safe_format_money(row['net_pnl'])}, trades {row['trades']}, win {row['win_rate']:.2f}%, PF {pf_str}, R:R {row['rr']:.2f}")
        
    top_exp_list = []
    for i, (_, row) in enumerate(top_exp.iterrows(), 1):
        top_exp_list.append(f"{i}. {row['symbol']}: expectancy {row['expectancy']:.2f}, net {safe_format_money(row['net_pnl'])}, trades {row['trades']}")
        
    bottom_exp_list = []
    for i, (_, row) in enumerate(bottom_exp.iterrows(), 1):
        bottom_exp_list.append(f"{i}. {row['symbol']}: expectancy {row['expectancy']:.2f}, net {safe_format_money(row['net_pnl'])}, trades {row['trades']}")
        
    # Top 10 Losing Trades
    top_losses = trades_df.sort_values(by='net_pnl_inr', ascending=True).head(10)
    loss_table = "| Rank | Symbol | Side | Entry | Exit | Exit Label | P&L |\n|---:|---|---|---|---|---|---:|\n"
    for i, (_, t) in enumerate(top_losses.iterrows(), 1):
        pnl_val = t.get('net_pnl_inr', 0)
        loss_table += f"| {i} | {t['symbol']} | {t['side']} | {t['entry_time']} | {t['exit_time']} | {t['exit_label']} | {pnl_val:,.2f} |\n"
        
    # Format report
    raw_span_str = "N/A"
    if event_min_date and event_max_date:
        raw_span_str = f"{event_min_date} to {event_max_date} ({raw_events_count} events)"
        
    ratios_md = f"""# Ratios

- Watchlist: {watchlist}
- Strategy target: {strategy_target}
- Scan label: {scan_label}
- Range: {date_range}
- Run directory: {run_dir}
- Certification: {final_pass_str}
- Certified results: {certified_results}
- Failed results: {failed_results}
- Skipped symbols: {skipped_symbols}
- Strategy report source mix: {dict(sorted(strategy_report_source_mix.items()))}
- Raw strategy reports: {raw_reports_count}
- Raw event date span: {raw_span_str}
- Total trades: {total_trades:,}
- Net P&L: {total_net:,.2f}
- Win rate: {win_rate:.2f}%
- Loss rate: {loss_rate:.2f}%
- Breakeven rate: {be_rate:.2f}%
- Average win: {average_win:,.2f}
- Average loss: {average_loss:,.2f}
- Realized R:R / payoff ratio: {realized_rr:.2f}
- Profit factor: {profit_factor:.4f}
- Expectancy per trade: {expectancy:.2f}
- Breakeven win rate: {breakeven_win_rate:.2f}%
- SQN: {sqn:.2f}
- Kelly estimate: {kelly*100:.2f}%
- Chronological max drawdown: {chrono_max_dd:,.2f}
- Analyzer file-order max drawdown: {file_max_dd:,.2f}
- Missing INR P&L rows: {missing_inr_rows}
- Long trades: {long_count:,}, net {long_net:,.2f}, win rate {long_win_rate:.2f}%
- Short trades: {short_count:,}, net {short_net:,.2f}, win rate {short_win_rate:.2f}%
"""

    # Add caveat or warnings if FAIL
    if final_pass_str == "FAIL" and len(certification.get("failures", [])) > 0:
        ratios_md += "\n## Certification Caveat\n"
        for fail in certification.get("failures", []):
            ratios_md += f"- {fail.get('symbol', 'Unknown')}: {fail.get('reason', '')}\n"
            
    ratios_md += "\n## Status Mix\n"
    for k, v in sorted(status_mix.items()):
        ratios_md += f"- {k}: {v}\n"
        
    ratios_md += "\n## Certification Mix\n"
    for k, v in sorted(cert_mix.items()):
        ratios_md += f"- {k}: {v}\n"
        
    ratios_md += "\n## Exit Label Mix\n"
    ratios_md += "\n".join(exit_label_mix) + "\n"
    
    ratios_md += "\n## Exit Type Mix\n"
    ratios_md += "\n".join(exit_type_mix) + "\n"
    
    ratios_md += margin_table
    
    ratios_md += "\n## Top Net P&L\n"
    ratios_md += "\n".join(top_pnl_list) + "\n"
    
    ratios_md += "\n## Bottom Net P&L\n"
    ratios_md += "\n".join(bottom_pnl_list) + "\n"
    
    ratios_md += "\n## Top Symbol Expectancy\n"
    ratios_md += "\n".join(top_exp_list) + "\n"
    
    ratios_md += "\n## Bottom Symbol Expectancy\n"
    ratios_md += "\n".join(bottom_exp_list) + "\n"
    
    ratios_md += "\n## Top 10 Losing Trades\n"
    ratios_md += loss_table
    
    ratios_md += "\n## Generated Files\n"
    ratios_md += "- ratios.md\n- analytics/summary.md\n- analytics/report.json\n- analytics/daily_metrics.csv\n- analytics/symbol_metrics.csv\n- analytics/side_metrics.csv\n- analytics/trade_enriched.csv\n"

    ratios_out_path = os.path.join(run_dir, "ratios.md")
    with open(ratios_out_path, "w") as f:
        f.write(ratios_md)
        
    print(f"ratios.md generated successfully at {ratios_out_path}")

if __name__ == "__main__":
    main()
