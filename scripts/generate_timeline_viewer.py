#!/usr/bin/env python3
"""
AlgoPine Backtest Timeline Viewer Generator
Generates an interactive HTML viewer showing a chronological trade timeline for each stock from any backtest CSV file.
Supports embedding multiple strategy runs to switch between them directly on the page.
"""

import os
import sys
import argparse
import pandas as pd
import re
import json
import urllib.request
import warnings
warnings.filterwarnings("ignore", category=UserWarning)

def main():
    parser = argparse.ArgumentParser(description="Generate interactive Trade Timeline HTML Viewer from any backtest CSV.")
    parser.add_argument("--trades", "-t", action="append", required=True, 
                        help="Path to backtest trade log CSV file. Format: 'path/to/file.csv:Strategy Title' or just 'path/to/file.csv'. Can specify multiple times.")
    parser.add_argument("--title", default="AlgoPine Backtest Strategy Dashboard", help="Title for the strategy display.")
    parser.add_argument("--subtitle", default="Linear Trade Timeline by Stock", help="Subtitle/description for the strategy.")
    parser.add_argument("--output", "-o", default=None, help="Target HTML file path.")
    parser.add_argument("--output-json", default=None, help="Path to export the parsed JSON data (optional).")
    parser.add_argument("--scrip-master", default="/Users/sajal/Documents/AlgoPine/data/dhan/api-scrip-master.csv", help="Path to Dhan api-scrip-master.csv.")
    parser.add_argument("--watchlist", default=None, help="Path to watchlist TXT file (e.g. top1000_multi-factor_composite_watchlist.txt) for ranking.")
    parser.add_argument("--index-dir", default="/Users/sajal/Documents/AlgoPine/data/index_constituents", help="Directory where Nifty index lists are cached.")
    
    args = parser.parse_args()

    scrip_file = os.path.abspath(args.scrip_master)
    index_dir = os.path.abspath(args.index_dir)
    
    # Parse trade inputs
    strategies_input = []
    for t_entry in args.trades:
        if ":" in t_entry and not t_entry.startswith("http"):
            parts = t_entry.rsplit(":", 1)
            # handle windows paths (e.g. C:\path.csv:Name)
            if os.path.exists(parts[0]) or len(parts) > 1:
                strategies_input.append((parts[0], parts[1]))
            else:
                strategies_input.append((t_entry, os.path.basename(t_entry)))
        else:
            strategies_input.append((t_entry, os.path.basename(t_entry)))

    # 1. Download/Load NSE Index Lists
    os.makedirs(index_dir, exist_ok=True)
    urls = {
        'ind_nifty50list.csv': 'https://archives.nseindia.com/content/indices/ind_nifty50list.csv',
        'ind_niftynext50list.csv': 'https://archives.nseindia.com/content/indices/ind_niftynext50list.csv',
        'ind_niftymidcap150list.csv': 'https://archives.nseindia.com/content/indices/ind_niftymidcap150list.csv',
        'ind_niftysmallcap250list.csv': 'https://archives.nseindia.com/content/indices/ind_niftysmallcap250list.csv',
        'ind_nifty500list.csv': 'https://archives.nseindia.com/content/indices/ind_nifty500list.csv'
    }
    
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
    }
    
    index_lists = {}
    print("Checking and caching NSE index constituent lists...")
    for filename, url in urls.items():
        file_path = os.path.join(index_dir, filename)
        if not os.path.exists(file_path):
            print(f"Downloading {filename} from NSE...")
            try:
                req = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(req) as response:
                    content = response.read()
                    with open(file_path, 'wb') as f:
                        f.write(content)
            except Exception as e:
                print(f"Warning: Could not download {filename}: {e}")
                
        if os.path.exists(file_path):
            try:
                idf = pd.read_csv(file_path)
                label = filename.replace('ind_', '').replace('list.csv', '').replace('nifty', 'Nifty ')
                label = label.replace('next50', 'Next 50').replace('midcap150', 'Midcap 150').replace('smallcap250', 'Smallcap 250').replace('500', '500')
                symbol_col = next((c for c in idf.columns if 'symbol' in c.lower()), idf.columns[0])
                index_lists[label] = set(idf[symbol_col].str.upper().tolist())
            except Exception as e:
                print(f"Warning: Error reading cached {filename}: {e}")

    # 2. Load Dhan Scrip Master for BSE/NSE symbol mapping
    bse_map = {}
    nse_map = {}
    any_symbol_map = {}
    
    if os.path.exists(scrip_file):
        print(f"Loading Dhan scrip master from {scrip_file}...")
        try:
            scrip = pd.read_csv(scrip_file, low_memory=False)
            
            # Index BSE codes
            bse_df = scrip[scrip['SEM_EXM_EXCH_ID'] == 'BSE']
            for _, r in bse_df.iterrows():
                try:
                    sec_id = int(r['SEM_SMST_SECURITY_ID'])
                    bse_map[sec_id] = {
                        'ticker': str(r['SEM_TRADING_SYMBOL']),
                        'company_name': str(r['SEM_CUSTOM_SYMBOL'])
                    }
                except (ValueError, TypeError):
                    continue
                    
            # Index NSE symbols
            nse_df = scrip[scrip['SEM_EXM_EXCH_ID'] == 'NSE']
            for _, r in nse_df.iterrows():
                nse_map[str(r['SEM_TRADING_SYMBOL']).upper()] = {
                    'ticker': str(r['SEM_TRADING_SYMBOL']),
                    'company_name': str(r['SEM_CUSTOM_SYMBOL'])
                }
                
            # Generic fallback map
            for _, r in scrip.iterrows():
                sym_key = str(r['SEM_TRADING_SYMBOL']).upper()
                if sym_key not in any_symbol_map or r['SEM_EXM_EXCH_ID'] == 'NSE':
                    any_symbol_map[sym_key] = {
                        'ticker': str(r['SEM_TRADING_SYMBOL']),
                        'company_name': str(r['SEM_CUSTOM_SYMBOL'])
                    }
        except Exception as e:
            print(f"Warning: Error loading Dhan scrip master: {e}")
    else:
        print(f"Warning: Dhan scrip master not found at {scrip_file}. Basic symbols mapping will be used.")

    def resolve_symbol(s):
        # numeric BSE code match
        m = re.match(r'^(?:BSE:)?(\d{6})$', s)
        if m:
            code = int(m.group(1))
            if code in bse_map:
                return bse_map[code]['company_name'], bse_map[code]['ticker']
        else:
            ticker = s.upper().replace('NSE:', '').replace('BSE:', '')
            if ticker in nse_map:
                return nse_map[ticker]['company_name'], nse_map[ticker]['ticker']
            if ticker in any_symbol_map:
                return any_symbol_map[ticker]['company_name'], any_symbol_map[ticker]['ticker']
        
        # default fallbacks
        clean_sym = s.replace("BSE:", "").replace("NSE:", "")
        return clean_sym, clean_sym

    # BSE Sensex tickers lists
    SENSEX_TICKERS = {
        'RELIANCE', 'TCS', 'HDFCBANK', 'ICICIBANK', 'INFY', 'LT', 'ITC', 'SBIN', 'BHARTIARTL',
        'KOTAKBANK', 'AXISBANK', 'M&M', 'HCLTECH', 'SUNPHARMA', 'ASIANPAINT', 'TITAN', 'MARUTI',
        'ULTRACEMCO', 'TATASTEEL', 'JSWSTEEL', 'NTPC', 'POWERGRID', 'NESTLEIND', 'TECHM',
        'INDUSINDBK', 'BAJAJFINSV', 'WIPRO', 'TATAMOTORS', 'BAJFINANCE', 'LTIM'
    }

    def get_index_category(s, resolved_ticker):
        ticker = resolved_ticker.upper().replace('BSE:', '').replace('NSE:', '')
        is_bse = s.startswith("BSE:") or re.match(r'^\d{6}$', s)
        
        if is_bse:
            if ticker in SENSEX_TICKERS:
                return "BSE Sensex"
            if ticker in index_lists.get('Nifty 50', set()) or ticker in index_lists.get('Nifty Next 50', set()):
                return "BSE 100"
            if (ticker in index_lists.get('Nifty Midcap 150', set()) or 
                ticker in index_lists.get('Nifty Smallcap 250', set()) or 
                ticker in index_lists.get('Nifty 500', set())):
                return "BSE 500"
            return "BSE SmallCap"
        else:
            if ticker in index_lists.get('Nifty 50', set()):
                return "Nifty 50"
            if ticker in index_lists.get('Nifty Next 50', set()):
                return "Nifty Next 50"
            if ticker in index_lists.get('Nifty Midcap 150', set()):
                return "Nifty Midcap 150"
            if ticker in index_lists.get('Nifty Smallcap 250', set()):
                return "Nifty Smallcap 250"
            if ticker in index_lists.get('Nifty 500', set()):
                return "Nifty 500"
            return "Non-Index"

    # 3. Load Watchlist Rankings if provided
    watchlist_rankings = {}
    if args.watchlist and os.path.exists(args.watchlist):
        print(f"Loading custom watchlist rankings from {args.watchlist}...")
        try:
            with open(args.watchlist, 'r') as f:
                lines = f.read().splitlines()
            for rank, line in enumerate(lines, 1):
                sym = line.strip().upper()
                if sym:
                    watchlist_rankings[sym] = rank
                    clean_sym = sym.replace('NSE:', '').replace('BSE:', '')
                    watchlist_rankings[clean_sym] = rank
        except Exception as e:
            print(f"Warning: Error loading watchlist ranks: {e}")

    # 4. Load and Parse Trades CSV files
    strategies_data = {}
    total_trades_count = 0

    for trades_path, strategy_name in strategies_input:
        trades_file = os.path.abspath(trades_path)
        if not os.path.exists(trades_file):
            print(f"Warning: Trades file not found at {trades_file}. Skipping.")
            continue

        print(f"Processing '{strategy_name}' from {trades_file}...")
        try:
            df = pd.read_csv(trades_file)
        except Exception as e:
            print(f"Warning: Could not read trades CSV {trades_file}: {e}")
            continue
            
        if df.empty:
            print(f"Warning: Trades CSV {trades_file} is empty. Skipping.")
            continue

        # Column Auto-detection
        def find_col(possible_names):
            for name in possible_names:
                for col in df.columns:
                    if col.lower() == name.lower() or col.lower().replace(" ", "_") == name.lower():
                        return col
            return None

        symbol_col = find_col(['symbol', 'sym', 'ticker', 'symbol code'])
        entry_date_col = find_col(['entry_date', 'entry time', 'entry_datetime', 'entry date', 'entry_time', 'Entry Time'])
        exit_date_col = find_col(['exit_date', 'exit time', 'exit_datetime', 'exit date', 'exit_time', 'Exit Time'])
        entry_price_col = find_col(['entry', 'entry_price', 'entry price', 'entryprice'])
        exit_price_col = find_col(['exit', 'exit_price', 'exit price', 'exitprice'])
        pnl_pct_col = find_col(['pnl_pct', 'net profit (%)', 'pnl_percentage', 'pnl %', 'pnl pct'])
        reason_col = find_col(['reason', 'exit_signal', 'exit label', 'exit reason'])
        days_held_col = find_col(['days_held', 'days held', 'duration'])
        side_col = find_col(['side', 'type', 'direction'])

        if not symbol_col or not entry_date_col or not exit_date_col or not entry_price_col or not exit_price_col:
            print(f"Warning: Required columns not detected in {trades_file}. Skipping.")
            continue

        df[entry_date_col] = pd.to_datetime(df[entry_date_col], errors='coerce', dayfirst=True)
        df[exit_date_col] = pd.to_datetime(df[exit_date_col], errors='coerce', dayfirst=True)
        df = df.dropna(subset=[entry_date_col, exit_date_col])
        df = df.sort_values(by=entry_date_col).reset_index(drop=True)

        trades_by_stock = {}
        for name, group in df.groupby(symbol_col):
            group_sorted = group.sort_values(by=entry_date_col)
            trades_list = []
            
            for _, row in group_sorted.iterrows():
                entry_price = float(row[entry_price_col])
                exit_price = float(row[exit_price_col])
                side = str(row[side_col]).strip().lower() if side_col else 'long'
                
                pnl_val = 0.0
                if pnl_pct_col:
                    pnl_val = float(row[pnl_pct_col])
                else:
                    if entry_price > 0:
                        diff = exit_price - entry_price
                        pnl_val = (diff / entry_price) * 100
                        if side in ['short', 'sell']:
                            pnl_val = -pnl_val
                            
                days_held = 0
                if days_held_col:
                    days_held = int(row[days_held_col])
                else:
                    delta = row[exit_date_col] - row[entry_date_col]
                    days_held = max(0, delta.days)

                reason = str(row[reason_col]) if reason_col else 'exit'

                trades_list.append({
                    'entry_date': row[entry_date_col].strftime('%Y-%m-%d'),
                    'exit_date': row[exit_date_col].strftime('%Y-%m-%d'),
                    'entry': entry_price,
                    'exit': exit_price,
                    'pnl_pct': pnl_val,
                    'days_held': days_held,
                    'reason': reason
                })
                
            company_name, ticker = resolve_symbol(name)
            index_category = get_index_category(name, ticker)
            
            # Check if the symbol is in watchlists rank
            clean_name = str(name).upper()
            clean_ticker = str(ticker).upper()
            watchlist_rank = watchlist_rankings.get(clean_name, watchlist_rankings.get(clean_ticker, 9999))
            
            n_trades = len(trades_list)
            wins = [t['pnl_pct'] for t in trades_list if t['pnl_pct'] > 0]
            losses = [t['pnl_pct'] for t in trades_list if t['pnl_pct'] < 0]
            
            n_wins = len(wins)
            win_rate = (n_wins / n_trades) * 100 if n_trades > 0 else 0.0
            total_pnl = sum(t['pnl_pct'] for t in trades_list)
            avg_pnl = total_pnl / n_trades if n_trades > 0 else 0.0
            
            avg_win = sum(wins) / len(wins) if len(wins) > 0 else 0.0
            avg_loss = abs(sum(losses) / len(losses)) if len(losses) > 0 else 0.0
            rr_ratio = round(avg_win / avg_loss, 2) if avg_loss > 0 else (99.9 if avg_win > 0 else 0.0)
            
            trades_by_stock[name] = {
                'symbol': name,
                'company_name': company_name,
                'ticker': ticker,
                'index_category': index_category,
                'watchlist_rank': watchlist_rank,
                'trade_count': n_trades,
                'win_rate': round(win_rate, 2),
                'total_pnl': round(total_pnl, 2),
                'avg_pnl': round(avg_pnl, 2),
                'rr_ratio': rr_ratio,
                'trades': trades_list
            }

        sorted_symbols = sorted(
            trades_by_stock.values(),
            key=lambda x: (x['watchlist_rank'], -x['trade_count'], x['company_name'])
        )
        
        strategies_data[strategy_name] = {
            'title': strategy_name,
            'subtitle': f"Backtest compiled from {os.path.basename(trades_file)}",
            'trades': sorted_symbols
        }
        total_trades_count += len(df)

    if not strategies_data:
        print("Error: No backtest strategies successfully compiled.")
        sys.exit(1)

    json_data = json.dumps(strategies_data)

    if args.output_json:
        json_out_path = os.path.abspath(args.output_json)
        with open(json_out_path, 'w') as f:
            json.dump(strategies_data, f, indent=2)
        print(f"Exported compiled JSON to: {json_out_path}")

    # Determine HTML Output Path
    output_html_path = args.output
    if not output_html_path:
        first_input = strategies_input[0][0]
        base, _ = os.path.splitext(first_input)
        output_html_path = base + "_dashboard.html"
    output_html_path = os.path.abspath(output_html_path)

    # 5. Generate HTML Content
    html_template = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{args.title}</title>
    <link href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@300;400;500;600;700&display=swap" rel="stylesheet">
    <style>
        :root {{
            --bg-main: #0b0f19;
            --bg-surface: #151c2c;
            --bg-surface-hover: #1e293b;
            --text-primary: #f8fafc;
            --text-secondary: #94a3b8;
            --color-win: #10b981;
            --color-win-alpha: rgba(16, 185, 129, 0.12);
            --color-loss: #ef4444;
            --color-loss-alpha: rgba(239, 68, 68, 0.12);
            --color-accent: #3b82f6;
            --border-color: #1e293b;
            --border-color-focus: #3b82f6;
            --scrollbar-color: #334155;
        }}

        * {{
            margin: 0;
            padding: 0;
            box-sizing: border-box;
        }}

        body {{
            font-family: 'Plus Jakarta Sans', sans-serif;
            background-color: var(--bg-main);
            color: var(--text-primary);
            height: 100vh;
            display: flex;
            flex-direction: column;
            overflow: hidden;
        }}

        header {{
            background-color: var(--bg-surface);
            padding: 16px 24px;
            border-bottom: 1px solid var(--border-color);
            display: flex;
            justify-content: space-between;
            align-items: center;
        }}

        header h1 {{
            font-size: 1.25rem;
            font-weight: 700;
            letter-spacing: -0.5px;
            color: var(--text-primary);
        }}

        header .subtitle-container {{
            display: flex;
            align-items: center;
            gap: 12px;
            margin-top: 2px;
        }}

        header .subtitle {{
            font-size: 0.85rem;
            color: var(--text-secondary);
        }}

        header .controls {{
            display: flex;
            align-items: center;
            gap: 16px;
        }}

        .btn-primary {{
            background-color: var(--color-accent);
            color: #fff;
            border: none;
            padding: 8px 16px;
            border-radius: 6px;
            font-family: inherit;
            font-size: 0.8rem;
            font-weight: 600;
            cursor: pointer;
            transition: background-color 0.2s, transform 0.1s;
        }}

        .btn-primary:hover {{
            background-color: #2563eb;
        }}

        .btn-primary:active {{
            transform: scale(0.98);
        }}

        #loaded-file-name {{
            font-size: 0.8rem;
            color: var(--text-secondary);
            background: var(--bg-main);
            padding: 4px 8px;
            border-radius: 4px;
            border: 1px solid var(--border-color);
            max-width: 180px;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
            display: inline-block;
        }}

        input[type="date"]::-webkit-calendar-picker-indicator {{
            filter: invert(1);
            cursor: pointer;
            opacity: 0.6;
        }}

        input[type="date"]::-webkit-calendar-picker-indicator:hover {{
            opacity: 1;
        }}

        .main-container {{
            flex: 1;
            display: flex;
            overflow: hidden;
        }}

        /* Sidebar styling */
        .sidebar {{
            width: 360px;
            background-color: var(--bg-surface);
            border-right: 1px solid var(--border-color);
            display: flex;
            flex-direction: column;
            height: 100%;
        }}

        .search-container {{
            padding: 16px;
            border-bottom: 1px solid var(--border-color);
            background-color: rgba(11, 15, 25, 0.4);
        }}

        .search-input {{
            width: 100%;
            background-color: var(--bg-main);
            border: 1px solid var(--border-color);
            padding: 10px 14px;
            border-radius: 8px;
            color: var(--text-primary);
            font-family: inherit;
            font-size: 0.85rem;
            outline: none;
            transition: border-color 0.2s;
            margin-bottom: 12px;
        }}

        .search-input:focus {{
            border-color: var(--border-color-focus);
        }}

        .filter-group {{
            margin-bottom: 10px;
        }}

        .filter-row {{
            display: flex;
            gap: 10px;
            margin-bottom: 10px;
        }}

        .filter-col {{
            flex: 1;
        }}

        .filter-label {{
            font-size: 0.65rem;
            color: var(--text-secondary);
            text-transform: uppercase;
            letter-spacing: 0.5px;
            margin-bottom: 4px;
            display: block;
            font-weight: 600;
        }}

        .filter-select {{
            width: 100%;
            background-color: var(--bg-main);
            border: 1px solid var(--border-color);
            padding: 6px 10px;
            border-radius: 6px;
            color: var(--text-primary);
            font-family: inherit;
            font-size: 0.8rem;
            outline: none;
            cursor: pointer;
            transition: border-color 0.2s;
        }}

        .filter-select:focus {{
            border-color: var(--border-color-focus);
        }}

        .stock-list-container {{
            flex: 1;
            overflow-y: auto;
        }}

        /* Custom Scrollbars */
        .stock-list-container::-webkit-scrollbar,
        .timeline-container::-webkit-scrollbar {{
            width: 6px;
        }}

        .stock-list-container::-webkit-scrollbar-thumb,
        .timeline-container::-webkit-scrollbar-thumb {{
            background-color: var(--scrollbar-color);
            border-radius: 4px;
        }}

        .stock-item {{
            padding: 12px 18px;
            border-bottom: 1px solid var(--border-color);
            cursor: pointer;
            display: flex;
            flex-direction: column;
            gap: 4px;
            transition: background-color 0.2s;
        }}

        .stock-item:hover {{
            background-color: var(--bg-surface-hover);
        }}

        .stock-item.active {{
            background-color: rgba(59, 130, 246, 0.15);
            border-left: 3px solid var(--color-accent);
        }}

        .stock-item-header {{
            display: flex;
            justify-content: space-between;
            align-items: center;
        }}

        .stock-symbol {{
            font-weight: 700;
            font-size: 0.95rem;
            letter-spacing: -0.2px;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
            max-width: 210px;
        }}

        .stock-trades-count {{
            font-size: 0.75rem;
            background-color: var(--bg-main);
            color: var(--text-secondary);
            padding: 2px 6px;
            border-radius: 4px;
            font-weight: 500;
            border: 1px solid var(--border-color);
            white-space: nowrap;
        }}

        .stock-item-stats {{
            display: flex;
            justify-content: space-between;
            font-size: 0.75rem;
            color: var(--text-secondary);
        }}

        .stock-item-ticker {{
            font-weight: 500;
            opacity: 0.7;
        }}

        .stock-item-stat-val {{
            font-weight: 600;
        }}

        .stock-item-stat-val.win-color {{
            color: var(--color-win);
        }}

        .stock-item-stat-val.loss-color {{
            color: var(--color-loss);
        }}

        .index-badge {{
            font-size: 0.65rem;
            font-weight: 600;
            padding: 2px 5px;
            border-radius: 4px;
            white-space: nowrap;
            display: inline-block;
        }}

        .index-badge.nifty-50 {{
            background-color: rgba(59, 130, 246, 0.12);
            color: #3b82f6;
            border: 1px solid rgba(59, 130, 246, 0.25);
        }}
        .index-badge.nifty-next-50 {{
            background-color: rgba(245, 158, 11, 0.12);
            color: #f59e0b;
            border: 1px solid rgba(245, 158, 11, 0.25);
        }}
        .index-badge.midcap-150 {{
            background-color: rgba(139, 92, 246, 0.12);
            color: #8b5cf6;
            border: 1px solid rgba(139, 92, 246, 0.25);
        }}
        .index-badge.smallcap-250 {{
            background-color: rgba(236, 72, 153, 0.12);
            color: #ec4899;
            border: 1px solid rgba(236, 72, 153, 0.25);
        }}
        .index-badge.nifty-500 {{
            background-color: rgba(16, 185, 129, 0.12);
            color: #10b981;
            border: 1px solid rgba(16, 185, 129, 0.25);
        }}
        .index-badge.bse-sensex {{
            background-color: rgba(220, 38, 38, 0.12);
            color: #dc2626;
            border: 1px solid rgba(220, 38, 38, 0.25);
        }}
        .index-badge.bse-100 {{
            background-color: rgba(249, 115, 22, 0.12);
            color: #f97316;
            border: 1px solid rgba(249, 115, 22, 0.25);
        }}
        .index-badge.bse-500 {{
            background-color: rgba(16, 185, 129, 0.12);
            color: #10b981;
            border: 1px solid rgba(16, 185, 129, 0.25);
        }}
        .index-badge.bse-smallcap {{
            background-color: rgba(107, 114, 128, 0.12);
            color: #9ca3af;
            border: 1px solid rgba(107, 114, 128, 0.25);
        }}
        .index-badge.non-index {{
            background-color: rgba(100, 116, 139, 0.12);
            color: #94a3b8;
            border: 1px solid rgba(100, 116, 139, 0.25);
        }}

        /* Detail panel styling */
        .detail-panel {{
            flex: 1;
            display: flex;
            flex-direction: column;
            background-color: var(--bg-main);
            height: 100%;
        }}

        .placeholder-view {{
            flex: 1;
            display: flex;
            flex-direction: column;
            justify-content: center;
            align-items: center;
            color: var(--text-secondary);
            text-align: center;
            padding: 40px;
        }}

        .placeholder-icon {{
            font-size: 4rem;
            margin-bottom: 16px;
            opacity: 0.3;
        }}

        .stock-stats-header {{
            background-color: var(--bg-surface);
            padding: 24px;
            border-bottom: 1px solid var(--border-color);
            display: none;
        }}

        .stock-title-row {{
            display: flex;
            justify-content: space-between;
            align-items: flex-start;
            margin-bottom: 16px;
        }}

        .selected-symbol-name {{
            font-size: 1.5rem;
            font-weight: 700;
            letter-spacing: -0.5px;
        }}

        .selected-symbol-ticker {{
            font-size: 0.85rem;
            color: var(--text-secondary);
            margin-top: 4px;
            font-weight: 500;
        }}

        .stats-grid {{
            display: grid;
            grid-template-columns: repeat(6, 1fr);
            gap: 12px;
        }}

        .stat-card {{
            background-color: var(--bg-main);
            padding: 12px 14px;
            border-radius: 8px;
            border: 1px solid var(--border-color);
        }}

        .stat-label {{
            font-size: 0.7rem;
            color: var(--text-secondary);
            text-transform: uppercase;
            letter-spacing: 0.5px;
            margin-bottom: 4px;
        }}

        .stat-value {{
            font-size: 1.1rem;
            font-weight: 700;
        }}

        .timeline-container {{
            flex: 1;
            padding: 32px 24px;
            overflow-y: auto;
            display: none;
        }}

        .timeline {{
            position: relative;
            padding-left: 32px;
            margin-left: 16px;
            border-left: 2px solid var(--border-color);
        }}

        .timeline-item {{
            position: relative;
            margin-bottom: 32px;
        }}

        .timeline-item:last-child {{
            margin-bottom: 0;
        }}

        .timeline-marker {{
            position: absolute;
            left: -41px;
            top: 4px;
            width: 16px;
            height: 16px;
            border-radius: 50%;
            background-color: var(--scrollbar-color);
            border: 3px solid var(--bg-main);
            transition: transform 0.2s;
        }}

        .timeline-item.win .timeline-marker {{
            background-color: var(--color-win);
            box-shadow: 0 0 8px var(--color-win);
        }}

        .timeline-item.loss .timeline-marker {{
            background-color: var(--color-loss);
            box-shadow: 0 0 8px var(--color-loss);
        }}

        .timeline-card {{
            background-color: var(--bg-surface);
            border: 1px solid var(--border-color);
            border-radius: 12px;
            padding: 18px 20px;
            display: grid;
            grid-template-columns: repeat(4, 1fr);
            gap: 16px;
            align-items: center;
            transition: transform 0.2s, box-shadow 0.2s;
        }}

        .timeline-card:hover {{
            transform: translateY(-2px);
            box-shadow: 0 4px 20px rgba(0,0,0,0.3);
            border-color: rgba(255,255,255,0.1);
        }}

        .card-col-info {{
            display: flex;
            flex-direction: column;
        }}

        .trade-index {{
            font-size: 0.75rem;
            color: var(--color-accent);
            font-weight: 600;
            margin-bottom: 2px;
            text-transform: uppercase;
        }}

        .trade-dates {{
            font-size: 0.95rem;
            font-weight: 600;
        }}

        .trade-duration {{
            font-size: 0.8rem;
            color: var(--text-secondary);
            margin-top: 4px;
        }}

        .card-col-price {{
            display: flex;
            flex-direction: column;
            gap: 4px;
        }}

        .price-row {{
            display: flex;
            font-size: 0.85rem;
        }}

        .price-label {{
            color: var(--text-secondary);
            width: 45px;
        }}

        .price-value {{
            font-weight: 500;
        }}

        .card-col-pnl {{
            display: flex;
            flex-direction: column;
            justify-content: center;
            align-items: flex-start;
        }}

        .pnl-badge {{
            font-size: 1.1rem;
            font-weight: 700;
            padding: 6px 12px;
            border-radius: 8px;
            display: inline-block;
        }}

        .win .pnl-badge {{
            background-color: var(--color-win-alpha);
            color: var(--color-win);
        }}

        .loss .pnl-badge {{
            background-color: var(--color-loss-alpha);
            color: var(--color-loss);
        }}

        .card-col-reason {{
            display: flex;
            flex-direction: column;
            justify-content: center;
            align-items: flex-end;
        }}

        .reason-badge {{
            font-size: 0.75rem;
            text-transform: uppercase;
            font-weight: 700;
            padding: 4px 8px;
            border-radius: 6px;
            letter-spacing: 0.5px;
            border: 1px solid transparent;
        }}

        .win .reason-badge {{
            border-color: rgba(16, 185, 129, 0.3);
            color: var(--color-win);
            background-color: rgba(16, 185, 129, 0.05);
        }}

        .loss .reason-badge {{
            border-color: rgba(239, 68, 68, 0.3);
            color: var(--color-loss);
            background-color: rgba(239, 68, 68, 0.05);
        }}
    </style>
</head>
<body>
    <header>
        <div style="display: flex; align-items: center; gap: 32px;">
            <div>
                <h1 id="strategy-title">{args.title}</h1>
                <div class="subtitle-container">
                    <div class="subtitle" id="strategy-subtitle">{args.subtitle}</div>
                    <span id="loaded-file-name" style="display: none;"></span>
                </div>
            </div>
            <div style="display: flex; flex-direction: column; gap: 2px;">
                <label class="filter-label" style="margin-bottom: 0; opacity: 0.8;">Select Backtest</label>
                <select id="strategy-selector" class="filter-select" style="min-width: 280px; background-color: var(--bg-main); border-color: var(--color-accent); font-weight: 600; padding: 6px 12px; height: 34px;">
                    <!-- Options filled dynamically -->
                </select>
            </div>
        </div>
        <div class="controls">
            <div class="subtitle" id="global-stats">Matching Stocks: 0 / 0 | Total Trades: 0</div>
            <button class="btn-primary" onclick="document.getElementById('file-uploader').click()">Load Custom File</button>
            <input type="file" id="file-uploader" style="display: none;" accept=".json,.csv">
        </div>
    </header>

    <div class="main-container">
        <div class="sidebar">
            <div class="search-container">
                <input type="text" id="search-box" class="search-input" placeholder="Search company, ticker, or symbol...">
                
                <div class="filter-row" style="margin-bottom: 8px;">
                    <div class="filter-col">
                        <label class="filter-label">Sort By</label>
                        <select id="sort-select" class="filter-select">
                            <option value="trades-desc">Trades: High to Low</option>
                            <option value="trades-asc">Trades: Low to High</option>
                            <option value="return-desc">Net Return: High to Low</option>
                            <option value="return-asc">Net Return: Low to High</option>
                            <option value="winrate-desc">Win Rate: High to Low</option>
                            <option value="winrate-asc">Win Rate: Low to High</option>
                            <option value="rr-desc">Risk-Reward: High to Low</option>
                            <option value="watchlist-asc">Watchlist Rank: High to Low</option>
                            <option value="symbol-asc">Name: A to Z</option>
                            <option value="symbol-desc">Name: Z to A</option>
                        </select>
                    </div>
                    <div class="filter-col">
                        <label class="filter-label">Min Trades</label>
                        <select id="min-trades-select" class="filter-select">
                            <option value="1">1+</option>
                            <option value="5">5+</option>
                            <option value="10">10+</option>
                            <option value="20">20+</option>
                        </select>
                    </div>
                </div>

                <div class="filter-row" style="margin-bottom: 8px;">
                    <div class="filter-col">
                        <label class="filter-label">Net Return</label>
                        <select id="outcome-select" class="filter-select">
                            <option value="all">All Returns</option>
                            <option value="profitable">Net Positive</option>
                            <option value="unprofitable">Net Negative</option>
                        </select>
                    </div>
                    <div class="filter-col">
                        <label class="filter-label">Index Category</label>
                        <select id="index-select" class="filter-select">
                            <option value="all">All Indices</option>
                            <optgroup label="NSE Indices">
                                <option value="Nifty 50">Nifty 50</option>
                                <option value="Nifty Next 50">Nifty Next 50</option>
                                <option value="Nifty Midcap 150">Nifty Midcap 150</option>
                                <option value="Nifty Smallcap 250">Nifty Smallcap 250</option>
                                <option value="Nifty 500">Nifty 500</option>
                            </optgroup>
                            <optgroup label="BSE Indices">
                                <option value="BSE Sensex">BSE Sensex</option>
                                <option value="BSE 100">BSE 100</option>
                                <option value="BSE 500">BSE 500</option>
                                <option value="BSE SmallCap">BSE SmallCap</option>
                            </optgroup>
                            <option value="Non-Index">Non-Index / Other</option>
                        </select>
                    </div>
                </div>

                <div class="filter-row" style="margin-bottom: 8px;">
                    <div class="filter-col">
                        <label class="filter-label">Start Date</label>
                        <input type="date" id="start-date-input" class="search-input" style="padding: 6px 10px; margin-bottom: 0; font-size: 0.8rem; height: 32px;">
                    </div>
                    <div class="filter-col">
                        <label class="filter-label">End Date</label>
                        <input type="date" id="end-date-input" class="search-input" style="padding: 6px 10px; margin-bottom: 0; font-size: 0.8rem; height: 32px;">
                    </div>
                </div>

                <div class="filter-group" style="margin-top: 10px; border-top: 1px solid var(--border-color); padding-top: 10px;">
                    <label class="filter-label">Capital per Trade (INR)</label>
                    <input type="number" id="capital-input" class="search-input" value="100000" step="10000" min="1000" style="margin-bottom: 0;">
                </div>
            </div>
            
            <div class="stock-list-container" id="stock-list">
                <!-- Stock list populated by JS -->
            </div>
        </div>

        <div class="detail-panel">
            <div class="placeholder-view" id="placeholder">
                <div class="placeholder-icon">📈</div>
                <h2>Select a stock from the sidebar</h2>
                <p style="margin-top: 8px;">View its chronological trading timeline, entry/exit levels, and return statistics.</p>
            </div>

            <div class="stock-stats-header" id="stats-header">
                <div class="stock-title-row">
                    <div>
                        <div class="selected-symbol-name" id="display-symbol">RELIANCE</div>
                        <div class="selected-symbol-ticker" id="display-ticker">BSE:524632 | Ticker: SHUKRAPHAR</div>
                    </div>
                    <div id="display-index-container">
                        <!-- Index badge filled dynamically -->
                    </div>
                </div>
                <div class="stats-grid">
                    <div class="stat-card">
                        <div class="stat-label">Total Trades</div>
                        <div class="stat-value" id="stat-count">0</div>
                    </div>
                    <div class="stat-card">
                        <div class="stat-label">Win Rate</div>
                        <div class="stat-value" id="stat-winrate">0%</div>
                    </div>
                    <div class="stat-card">
                        <div class="stat-label">Realized R:R</div>
                        <div class="stat-value" id="stat-rr">0.0</div>
                    </div>
                    <div class="stat-card">
                        <div class="stat-label">Net Return</div>
                        <div class="stat-value" id="stat-net-return">0%</div>
                    </div>
                    <div class="stat-card">
                        <div class="stat-label">Avg Return/Trade</div>
                        <div class="stat-value" id="stat-avg-return">0%</div>
                    </div>
                    <div class="stat-card">
                        <div class="stat-label">Index</div>
                        <div class="stat-value" id="stat-index" style="font-size: 0.85rem; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;">Non-Index</div>
                    </div>
                </div>
            </div>

            <div class="timeline-container" id="timeline-scroll">
                <div class="timeline" id="timeline-list">
                    <!-- Timeline items populated by JS -->
                </div>
            </div>
        </div>
    </div>

    <script>
        // Injecting Python-processed multi-strategy data
        const strategiesData = {json_data};
        let tradesData = [];
        let computedFilteredData = [];
        let currentSymbol = null;

        // Dom Elements
        const strategySelector = document.getElementById('strategy-selector');
        const searchBox = document.getElementById('search-box');
        const sortSelect = document.getElementById('sort-select');
        const minTradesSelect = document.getElementById('min-trades-select');
        const outcomeSelect = document.getElementById('outcome-select');
        const indexSelect = document.getElementById('index-select');
        const startDateInput = document.getElementById('start-date-input');
        const endDateInput = document.getElementById('end-date-input');
        const stockList = document.getElementById('stock-list');
        const globalStats = document.getElementById('global-stats');
        
        const placeholder = document.getElementById('placeholder');
        const statsHeader = document.getElementById('stats-header');
        const timelineScroll = document.getElementById('timeline-scroll');
        const timelineList = document.getElementById('timeline-list');
        
        const displaySymbol = document.getElementById('display-symbol');
        const displayTicker = document.getElementById('display-ticker');
        const displayIndexContainer = document.getElementById('display-index-container');
        const statCount = document.getElementById('stat-count');
        const statWinrate = document.getElementById('stat-winrate');
        const statRr = document.getElementById('stat-rr');
        const statNetReturn = document.getElementById('stat-net-return');
        const statAvgReturn = document.getElementById('stat-avg-return');
        const statIndex = document.getElementById('stat-index');
        const capitalInput = document.getElementById('capital-input');
        
        const strategyTitle = document.getElementById('strategy-title');
        const strategySubtitle = document.getElementById('strategy-subtitle');
        const fileUploader = document.getElementById('file-uploader');
        const loadedFileName = document.getElementById('loaded-file-name');

        // Setup filter listeners
        searchBox.addEventListener('input', applyFiltersAndSort);
        sortSelect.addEventListener('change', applyFiltersAndSort);
        minTradesSelect.addEventListener('change', applyFiltersAndSort);
        outcomeSelect.addEventListener('change', applyFiltersAndSort);
        indexSelect.addEventListener('change', applyFiltersAndSort);
        
        startDateInput.addEventListener('change', () => {{
            applyFiltersAndSort();
            refreshActiveStock();
        }});
        endDateInput.addEventListener('change', () => {{
            applyFiltersAndSort();
            refreshActiveStock();
        }});
        
        capitalInput.addEventListener('input', () => {{
            applyFiltersAndSort();
            refreshActiveStock();
        }});

        // Strategy Selector Listener
        strategySelector.addEventListener('change', (e) => {{
            selectStrategy(e.target.value);
        }});

        // Initialize Strategy selector
        initializeStrategies();

        function initializeStrategies() {{
            strategySelector.innerHTML = '';
            Object.keys(strategiesData).forEach(name => {{
                const opt = document.createElement('option');
                opt.value = name;
                opt.innerText = name;
                strategySelector.appendChild(opt);
            }});
            
            // Select first by default
            const first = Object.keys(strategiesData)[0];
            if (first) {{
                selectStrategy(first);
            }}
        }}

        function selectStrategy(name) {{
            strategySelector.value = name;
            const data = strategiesData[name];
            tradesData = data.trades;
            strategySubtitle.innerText = data.subtitle || "Backtest timeline by stock";
            
            // Reset date pickers to default empty
            startDateInput.value = '';
            endDateInput.value = '';
            
            // Reset views
            currentSymbol = null;
            placeholder.style.display = 'flex';
            statsHeader.style.display = 'none';
            timelineScroll.style.display = 'none';
            loadedFileName.style.display = 'none';
            
            // Default sort depending on watchlist presence
            const hasRankings = tradesData.some(item => item.watchlist_rank && item.watchlist_rank !== 9999);
            if (hasRankings) {{
                sortSelect.value = 'watchlist-asc';
            }} else {{
                sortSelect.value = 'trades-desc';
            }}

            applyFiltersAndSort();
        }}

        function refreshActiveStock() {{
            if (currentSymbol) {{
                const activeStock = computedFilteredData.find(s => s.symbol === currentSymbol);
                if (activeStock && activeStock.trade_count > 0) {{
                    selectStock(activeStock);
                }} else {{
                    currentSymbol = null;
                    placeholder.style.display = 'flex';
                    statsHeader.style.display = 'none';
                    timelineScroll.style.display = 'none';
                }}
            }}
        }}

        // File Uploader Handler
        fileUploader.addEventListener('change', function(e) {{
            const file = e.target.files[0];
            if (!file) return;

            const reader = new FileReader();
            reader.onload = function(evt) {{
                try {{
                    const fileName = file.name;
                    loadedFileName.innerText = `File: ${{fileName}}`;
                    loadedFileName.style.display = 'inline-block';
                    
                    let parsedTrades = [];
                    let title = "Uploaded Backtest";
                    let subtitle = file.name;
                    
                    if (fileName.endsWith('.json')) {{
                        let data = JSON.parse(evt.target.result);
                        if (!Array.isArray(data) && data.trades) {{
                            title = data.title || title;
                            subtitle = data.subtitle || subtitle;
                            parsedTrades = data.trades;
                        }} else {{
                            parsedTrades = data;
                        }}
                    }} else if (fileName.endsWith('.csv')) {{
                        const processed = processCSVTrades(evt.target.result);
                        if (processed) {{
                            parsedTrades = processed;
                        }} else {{
                            alert("Failed to parse CSV trades. Check console for formatting issues.");
                            return;
                        }}
                    }}
                    
                    const key = `Uploaded: ${{fileName}}`;
                    strategiesData[key] = {{
                        title: title,
                        subtitle: subtitle,
                        trades: parsedTrades
                    }};
                    
                    const opt = document.createElement('option');
                    opt.value = key;
                    opt.innerText = key;
                    strategySelector.appendChild(opt);
                    
                    selectStrategy(key);
                }} catch(err) {{
                    console.error(err);
                    alert("Error loading file: " + err.message);
                }}
            }};
            reader.readAsText(file);
        }});

        function applyFiltersAndSort() {{
            const query = searchBox.value.toLowerCase().trim();
            const sortBy = sortSelect.value;
            const minTrades = parseInt(minTradesSelect.value, 10);
            const outcome = outcomeSelect.value;
            const indexFilter = indexSelect.value;
            
            const startDateVal = startDateInput.value;
            const endDateVal = endDateInput.value;
            const startDate = startDateVal ? new Date(startDateVal) : null;
            const endDate = endDateVal ? new Date(endDateVal) : null;
            
            // 1. Time-Filter and Recalculate stock metrics in memory
            const dateFilteredData = tradesData.map(item => {{
                const filteredTrades = item.trades.filter(t => {{
                    const entryDate = new Date(t.entry_date);
                    if (startDate && entryDate < startDate) return false;
                    if (endDate && entryDate > endDate) return false;
                    return true;
                }});
                
                const nTrades = filteredTrades.length;
                const wins = filteredTrades.filter(t => t.pnl_pct > 0).map(t => t.pnl_pct);
                const losses = filteredTrades.filter(t => t.pnl_pct < 0).map(t => t.pnl_pct);
                
                const nWins = wins.length;
                const winRate = nTrades > 0 ? (nWins / nTrades) * 100 : 0;
                const totalPnl = filteredTrades.reduce((sum, t) => sum + t.pnl_pct, 0);
                const avgPnl = nTrades > 0 ? totalPnl / nTrades : 0;

                const avgWin = wins.length > 0 ? wins.reduce((s, v) => s + v, 0) / wins.length : 0;
                const avgLoss = losses.length > 0 ? Math.abs(losses.reduce((s, v) => s + v, 0) / losses.length) : 0;
                const rrRatio = avgLoss > 0 ? avgWin / avgLoss : (wins.length > 0 ? 99.9 : 0.0);

                return {{
                    ...item,
                    trade_count: nTrades,
                    win_rate: winRate,
                    total_pnl: totalPnl,
                    avg_pnl: avgPnl,
                    rr_ratio: rrRatio,
                    trades: filteredTrades
                }};
            }});

            // 2. Filter remaining criteria
            let filtered = dateFilteredData.filter(item => {{
                // Hide stocks with no trades in selected period
                if (item.trade_count === 0) return false;

                const matchesSearch = item.company_name.toLowerCase().includes(query) || 
                                      item.ticker.toLowerCase().includes(query) || 
                                      item.symbol.toLowerCase().includes(query);
                
                const matchesMinTrades = item.trade_count >= minTrades;
                
                let matchesOutcome = true;
                if (outcome === 'profitable') {{
                    matchesOutcome = item.total_pnl > 0;
                }} else if (outcome === 'unprofitable') {{
                    matchesOutcome = item.total_pnl < 0;
                }}

                let matchesIndex = true;
                if (indexFilter !== 'all') {{
                    if (indexFilter === 'Non-Index') {{
                        matchesIndex = item.index_category === 'Non-Index';
                    }} else if (indexFilter === 'Nifty 500') {{
                        matchesIndex = ['Nifty 50', 'Nifty Next 50', 'Nifty Midcap 150', 'Nifty Smallcap 250', 'Nifty 500'].includes(item.index_category);
                    }} else if (indexFilter === 'BSE 100') {{
                        matchesIndex = ['BSE Sensex', 'BSE 100'].includes(item.index_category);
                    }} else if (indexFilter === 'BSE 500') {{
                        matchesIndex = ['BSE Sensex', 'BSE 100', 'BSE 500'].includes(item.index_category);
                    }} else {{
                        matchesIndex = item.index_category === indexFilter;
                    }}
                }}
                
                return matchesSearch && matchesMinTrades && matchesOutcome && matchesIndex;
            }});
            
            // 3. Sort
            filtered.sort((a, b) => {{
                if (sortBy === 'trades-desc') {{
                    return b.trade_count - a.trade_count;
                }} else if (sortBy === 'trades-asc') {{
                    return a.trade_count - b.trade_count;
                }} else if (sortBy === 'return-desc') {{
                    return b.total_pnl - a.total_pnl;
                }} else if (sortBy === 'return-asc') {{
                    return a.total_pnl - b.total_pnl;
                }} else if (sortBy === 'winrate-desc') {{
                    return b.win_rate - a.win_rate;
                }} else if (sortBy === 'winrate-asc') {{
                    return a.win_rate - b.win_rate;
                }} else if (sortBy === 'rr-desc') {{
                    return b.rr_ratio - a.rr_ratio;
                }} else if (sortBy === 'watchlist-asc') {{
                    return (a.watchlist_rank || 9999) - (b.watchlist_rank || 9999);
                }} else if (sortBy === 'symbol-asc') {{
                    return a.company_name.localeCompare(b.company_name);
                }} else if (sortBy === 'symbol-desc') {{
                    return b.company_name.localeCompare(a.company_name);
                }}
                return 0;
            }});
            
            // Expose globally for active stock refreshes
            computedFilteredData = filtered;

            // 4. Update global stats header
            const totalMatchingTrades = filtered.reduce((sum, item) => sum + item.trade_count, 0);
            globalStats.innerText = `Matching Stocks: ${{filtered.length}} / ${{dateFilteredData.filter(s => s.trade_count > 0).length}} | Total Trades: ${{totalMatchingTrades}}`;

            // 5. Render sidebar
            renderSidebar(filtered);
        }}

        function renderSidebar(data) {{
            stockList.innerHTML = '';
            if (data.length === 0) {{
                stockList.innerHTML = '<div style="padding: 24px; color: var(--text-secondary); text-align: center; font-size: 0.85rem;">No matching stocks found</div>';
                return;
            }}
            data.forEach(item => {{
                const div = document.createElement('div');
                div.className = `stock-item ${{item.symbol === currentSymbol ? 'active' : ''}}`;
                
                const isProfitable = item.total_pnl >= 0;
                const pnlFormatted = (isProfitable ? '+' : '') + item.total_pnl.toFixed(1) + '%';
                const pnlClass = isProfitable ? 'win-color' : 'loss-color';
                const secondaryLabel = item.symbol !== item.company_name ? item.symbol : item.ticker;

                const rrFormatted = item.rr_ratio === 99.9 ? 'All Win' : item.rr_ratio === 0.0 ? '0.0' : `${{item.rr_ratio.toFixed(1)}}x`;
                const rankText = item.watchlist_rank && item.watchlist_rank !== 9999 ? ` <span style="font-weight:700; color:var(--color-accent);">#${{item.watchlist_rank}}</span>` : '';

                div.innerHTML = `
                    <div class="stock-item-header">
                        <span class="stock-symbol" title="${{item.company_name}}">${{item.company_name}}${{rankText}}</span>
                        <span class="stock-trades-count">${{item.trade_count}} ${{item.trade_count === 1 ? 'trade' : 'trades'}}</span>
                    </div>
                    <div class="stock-item-stats" style="margin-bottom: 2px;">
                        <span class="stock-item-ticker">${{secondaryLabel}}</span>
                        <span>Win Rate: <span class="stock-item-stat-val">${{item.win_rate.toFixed(0)}}%</span></span>
                        <span>Net: <span class="stock-item-stat-val ${{pnlClass}}">${{pnlFormatted}}</span></span>
                    </div>
                    <div class="stock-item-stats">
                        <span class="index-badge ${{getIndexBadgeClass(item.index_category)}}">${{item.index_category}}</span>
                        <span>R:R Ratio: <span class="stock-item-stat-val">${{rrFormatted}}</span></span>
                    </div>
                `;
                div.addEventListener('click', () => selectStock(item));
                stockList.appendChild(div);
            }});
        }}

        function getIndexBadgeClass(idxName) {{
            if (idxName === 'Nifty 50') return 'nifty-50';
            if (idxName === 'Nifty Next 50') return 'nifty-next-50';
            if (idxName === 'Nifty Midcap 150') return 'midcap-150';
            if (idxName === 'Nifty Smallcap 250') return 'smallcap-250';
            if (idxName === 'Nifty 500') return 'nifty-500';
            if (idxName === 'BSE Sensex') return 'bse-sensex';
            if (idxName === 'BSE 100') return 'bse-100';
            if (idxName === 'BSE 500') return 'bse-500';
            if (idxName === 'BSE SmallCap') return 'bse-smallcap';
            return 'non-index';
        }}

        function selectStock(stock) {{
            currentSymbol = stock.symbol;
            
            const items = stockList.querySelectorAll('.stock-item');
            items.forEach(el => {{
                const sym = el.querySelector('.stock-symbol').getAttribute('title');
                if (sym === stock.company_name) {{
                    el.classList.add('active');
                }} else {{
                    el.classList.remove('active');
                }}
            }});

            placeholder.style.display = 'none';
            statsHeader.style.display = 'block';
            timelineScroll.style.display = 'block';

            displaySymbol.innerText = stock.company_name;
            if (stock.symbol !== stock.company_name) {{
                displayTicker.innerText = `${{stock.symbol}} | Ticker: ${{stock.ticker}}`;
            }} else {{
                displayTicker.innerText = `Ticker: ${{stock.ticker}}`;
            }}
            
            displayIndexContainer.innerHTML = `<span class="index-badge ${{getIndexBadgeClass(stock.index_category)}}" style="font-size: 0.85rem; padding: 4px 10px; border-radius: 6px;">${{stock.index_category}}</span>`;
            
            statCount.innerText = stock.trade_count;
            statWinrate.innerText = `${{stock.win_rate.toFixed(1)}}%`;
            
            if (stock.rr_ratio === 99.9) {{
                statRr.innerText = "All Win";
            }} else if (stock.rr_ratio === 0.0) {{
                statRr.innerText = "0.00";
            }} else {{
                statRr.innerText = `${{stock.rr_ratio.toFixed(2)}}:1`;
            }}
            
            const capital = parseFloat(capitalInput.value) || 100000;
            const netReturnCash = (stock.total_pnl / 100) * capital;
            const netReturnCashFormatted = (netReturnCash >= 0 ? '+₹' : '-₹') + Math.abs(netReturnCash).toLocaleString('en-IN', {{maximumFractionDigits: 0}});
            const avgReturnCash = (stock.avg_pnl / 100) * capital;
            const avgReturnCashFormatted = (avgReturnCash >= 0 ? '+₹' : '-₹') + Math.abs(avgReturnCash).toLocaleString('en-IN', {{maximumFractionDigits: 0}});

            statNetReturn.innerHTML = formatPnlValue(stock.total_pnl) + '<br><span style="font-size: 0.8rem; font-weight: 600; color: ' + (stock.total_pnl >= 0 ? 'var(--color-win)' : 'var(--color-loss)') + ';">' + netReturnCashFormatted + '</span>';
            statAvgReturn.innerHTML = formatPnlValue(stock.avg_pnl) + '<br><span style="font-size: 0.8rem; font-weight: 600; color: ' + (stock.avg_pnl >= 0 ? 'var(--color-win)' : 'var(--color-loss)') + ';">' + avgReturnCashFormatted + '</span>';
            statIndex.innerText = stock.index_category;

            // Render Timeline
            timelineList.innerHTML = '';
            stock.trades.forEach((trade, idx) => {{
                const isWin = trade.pnl_pct > 0;
                const itemDiv = document.createElement('div');
                itemDiv.className = `timeline-item ${{isWin ? 'win' : 'loss'}}`;
                
                const entryPrice = trade.entry.toFixed(2);
                const exitPrice = trade.exit.toFixed(2);
                const pnlFormatted = (trade.pnl_pct >= 0 ? '+' : '') + trade.pnl_pct.toFixed(2) + '%';
                
                const qty = Math.floor(capital / trade.entry);
                const totalPnl = (trade.pnl_pct / 100) * capital;
                
                const totalPnlFormatted = (totalPnl >= 0 ? '+₹' : '-₹') + Math.abs(totalPnl).toLocaleString('en-IN', {{minimumFractionDigits: 2, maximumFractionDigits: 2}});
                const pnlDiffColor = totalPnl >= 0 ? 'var(--color-win)' : 'var(--color-loss)';
                
                itemDiv.innerHTML = `
                    <div class="timeline-marker"></div>
                    <div class="timeline-card">
                        <div class="card-col-info">
                            <span class="trade-index">Trade #${{idx + 1}}</span>
                            <span class="trade-dates">${{formatDate(trade.entry_date)}} ➔ ${{formatDate(trade.exit_date)}}</span>
                            <span class="trade-duration">Held: ${{trade.days_held}} ${{trade.days_held === 1 ? 'day' : 'days'}}</span>
                        </div>
                        <div class="card-col-price">
                            <div class="price-row">
                                <span class="price-label">Buy:</span>
                                <span class="price-value">₹${{entryPrice}}</span>
                            </div>
                            <div class="price-row">
                                <span class="price-label">Sell:</span>
                                <span class="price-value">₹${{exitPrice}}</span>
                            </div>
                            <div class="price-row" style="margin-top: 2px; font-size: 0.8rem; opacity: 0.9;">
                                <span class="price-label">Qty:</span>
                                <span class="price-value" style="color: var(--color-accent); font-weight: 600;">${{qty.toLocaleString()}} shares</span>
                            </div>
                        </div>
                        <div class="card-col-pnl">
                            <span class="pnl-badge">${{pnlFormatted}}</span>
                            <span style="font-size: 0.85rem; font-weight: 600; color: ${{pnlDiffColor}}; margin-top: 4px; margin-left: 4px;" title="Total P&L based on ${{qty}} shares">${{totalPnlFormatted}}</span>
                        </div>
                        <div class="card-col-reason">
                            <span class="reason-badge">${{trade.reason}}</span>
                        </div>
                    </div>
                `;
                timelineList.appendChild(itemDiv);
            }});
            
            timelineScroll.scrollTop = 0;
        }}

        function formatPnlValue(val) {{
            const sign = val >= 0 ? '+' : '';
            const color = val >= 0 ? 'var(--color-win)' : 'var(--color-loss)';
            return `<span style="color: ${{color}};">${{sign}}${{val.toFixed(2)}}%</span>`;
        }}

        function formatDate(dateStr) {{
            if (!dateStr) return 'N/A';
            const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
            const parts = dateStr.split('-');
            if (parts.length < 3) return dateStr;
            const year = parts[0];
            const month = months[parseInt(parts[1], 10) - 1];
            const day = parseInt(parts[2], 10);
            return `${{day}} ${{month}} ${{year}}`;
        }}

        function parseCSV(text) {{
            const lines = [];
            let row = [""];
            let inQuotes = false;
            for (let i = 0; i < text.length; i++) {{
                const c = text[i];
                if (c === '"') {{
                    inQuotes = !inQuotes;
                }} else if (c === ',' && !inQuotes) {{
                    row.push("");
                }} else if ((c === '\\r' || c === '\\n') && !inQuotes) {{
                    if (c === '\\r' && text[i+1] === '\\n') i++;
                    lines.push(row);
                    row = [""];
                }} else {{
                    row[row.length - 1] += c;
                }}
            }}
            if (row.length > 1 || row[0] !== "") {{
                lines.push(row);
            }}
            return lines;
        }}

        function processCSVTrades(csvText) {{
            const rows = parseCSV(csvText);
            if (rows.length < 2) return null;
            
            const headers = rows[0].map(h => h.trim().replace(/^\\uFEFF/, ""));
            const dataRows = rows.slice(1);

            const getColIndex = (list) => headers.findIndex(h => list.some(l => h.toLowerCase() === l.toLowerCase()));

            const idxSymbol = getColIndex(['symbol', 'sym', 'ticker', 'symbol code']);
            const idxEntryDate = getColIndex(['entry_date', 'entry time', 'entry_datetime', 'entry date', 'entry_time', 'entry time']);
            const idxExitDate = getColIndex(['exit_date', 'exit time', 'exit_datetime', 'exit date', 'exit_time', 'exit time']);
            const idxEntryPrice = getColIndex(['entry', 'entry_price', 'entry price', 'entryprice']);
            const idxExitPrice = getColIndex(['exit', 'exit_price', 'exit price', 'exitprice']);
            const idxPnlPct = getColIndex(['pnl_pct', 'net profit (%)', 'pnl_percentage', 'pnl %', 'pnl pct']);
            const idxReason = getColIndex(['reason', 'exit_signal', 'exit label', 'exit reason']);
            const idxDaysHeld = getColIndex(['days_held', 'days held', 'duration']);
            const idxSide = getColIndex(['side', 'type', 'direction']);

            if (idxSymbol === -1 || idxEntryDate === -1 || idxExitDate === -1 || idxEntryPrice === -1 || idxExitPrice === -1) {{
                alert("Error parsing CSV headers: missing required trade data fields.");
                return null;
            }}

            const tradesByStock = {{}};

            dataRows.forEach((row, rIdx) => {{
                if (row.length < headers.length || !row[idxSymbol]) return;
                
                const sym = row[idxSymbol].trim();
                if (!sym) return;

                const entryDateStr = row[idxEntryDate].trim();
                const exitDateStr = row[idxExitDate].trim();
                
                const entryPrice = parseFloat(row[idxEntryPrice].replace(/[^0-9.-]/g, '')) || 0;
                const exitPrice = parseFloat(row[idxExitPrice].replace(/[^0-9.-]/g, '')) || 0;
                const side = idxSide !== -1 ? row[idxSide].trim().toLowerCase() : 'long';
                
                let pnlPct = 0;
                if (idxPnlPct !== -1 && row[idxPnlPct]) {{
                    pnlPct = parseFloat(row[idxPnlPct].replace(/[^0-9.-]/g, '')) || 0;
                }} else if (entryPrice > 0) {{
                    const diff = exitPrice - entryPrice;
                    pnlPct = (diff / entryPrice) * 100;
                    if (side === 'short' || side === 'sell') {{
                        pnlPct = -pnlPct;
                    }}
                }}

                let daysHeld = 0;
                if (idxDaysHeld !== -1 && row[idxDaysHeld]) {{
                    daysHeld = parseInt(row[idxDaysHeld].replace(/[^0-9.-]/g, ''), 10) || 0;
                }} else {{
                    const d1 = new Date(entryDateStr);
                    const d2 = new Date(exitDateStr);
                    if (!isNaN(d1) && !isNaN(d2)) {{
                        daysHeld = Math.max(0, Math.round((d2 - d1) / (1000 * 60 * 60 * 24)));
                    }}
                }}

                const reason = idxReason !== -1 ? row[idxReason].trim() : 'exit';

                const tradeObj = {{
                    entry_date: entryDateStr,
                    exit_date: exitDateStr,
                    entry: entryPrice,
                    exit: exitPrice,
                    pnl_pct: pnlPct,
                    days_held: daysHeld,
                    reason: reason
                }};

                if (!tradesByStock[sym]) {{
                    tradesByStock[sym] = [];
                }}
                tradesByStock[sym].push(tradeObj);
            }});

            const processed = Object.entries(tradesByStock).map(([sym, trades]) => {{
                trades.sort((a, b) => new Date(a.entry_date) - new Date(b.entry_date));
                const nTrades = trades.length;
                const wins = trades.filter(t => t.pnl_pct > 0).map(t => t.pnl_pct);
                const losses = trades.filter(t => t.pnl_pct < 0).map(t => t.pnl_pct);
                const nWins = wins.length;
                const winRate = nTrades > 0 ? (nWins / nTrades) * 100 : 0;
                const totalPnl = trades.reduce((sum, t) => sum + t.pnl_pct, 0);
                const avgPnl = nTrades > 0 ? totalPnl / nTrades : 0;

                const avgWin = wins.length > 0 ? wins.reduce((s, v) => s + v, 0) / wins.length : 0;
                const avgLoss = losses.length > 0 ? Math.abs(losses.reduce((s, v) => s + v, 0) / losses.length) : 0;
                const rrRatio = avgLoss > 0 ? avgWin / avgLoss : (wins.length > 0 ? 99.9 : 0.0);

                return {{
                    symbol: sym,
                    company_name: sym,
                    ticker: sym.replace('NSE:', '').replace('BSE:', ''),
                    index_category: sym.startsWith('BSE:') ? 'BSE SmallCap' : (sym.startsWith('NSE:') ? 'Non-Index' : 'Non-Index'),
                    trade_count: nTrades,
                    win_rate: winRate,
                    total_pnl: totalPnl,
                    avg_pnl: avgPnl,
                    rr_ratio: rrRatio,
                    trades: trades
                }};
            }});

            processed.sort((a, b) => b.trade_count - a.trade_count);
            return processed;
        }}
    </script>
</body>
</html>
"""

    with open(output_html_path, "w") as f:
        f.write(html_template)

    print("Successfully generated aggregated dashboard HTML file:")
    print("  HTML Dashboard:", output_html_path)

if __name__ == "__main__":
    main()
