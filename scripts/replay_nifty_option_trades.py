#!/usr/bin/env python3
import os
import sys
import csv
import json
import time
import argparse
import urllib.request
import urllib.error
from datetime import datetime, date, timezone, timedelta
from pathlib import Path
from typing import Dict, List, Tuple, Any

# Add workspace root to sys.path
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

IST = timezone(timedelta(hours=5, minutes=30))

# Default paths
DEFAULT_INDEX_TRADES = ROOT / "Option_Backtest/Liquidity_Sweep_Confirm_Nifty50_Live_NSE_NIFTY_2026-06-09_3dcbf.csv"
CREDENTIALS_PATH = ROOT / ".secrets/dhan_data_api.json"
CACHE_DIR = ROOT / "data/parquet/options_cache"
OUTPUT_DIR = ROOT / "output/nifty_options_backtest"

STRIKE_CONFIGS = {
    "Deep ITM": {"CE": {"offset": -150, "relative": "ATM-3"}, "PE": {"offset": 150, "relative": "ATM+3"}},
    "ITM": {"CE": {"offset": -50, "relative": "ATM-1"}, "PE": {"offset": 50, "relative": "ATM+1"}},
    "ATM": {"CE": {"offset": 0, "relative": "ATM"}, "PE": {"offset": 0, "relative": "ATM"}},
    "OTM": {"CE": {"offset": 50, "relative": "ATM+1"}, "PE": {"offset": -50, "relative": "ATM-1"}},
    "Deep OTM": {"CE": {"offset": 150, "relative": "ATM+3"}, "PE": {"offset": -150, "relative": "ATM-3"}},
}

class DhanAPIClient:
    def __init__(self, credentials_path: Path):
        self.credentials_path = credentials_path
        self.token = self._load_token()
        
    def _load_token(self) -> str:
        if not self.credentials_path.exists():
            raise FileNotFoundError(f"Dhan credentials not found at {self.credentials_path}. Please configure them first.")
        with open(self.credentials_path, "r", encoding="utf-8") as f:
            creds = json.load(f)
        return creds["access_token"]
        
    def fetch_rolling_option_bars(
        self,
        security_id: str,
        strike: str,
        option_type: str,
        from_date: str,
        to_date: str,
        expiry_flag: str = "WEEK",
        expiry_code: int = 1
    ) -> List[Dict[str, Any]]:
        # Map option_type: CE -> CALL, PE -> PUT
        api_option_type = "CALL" if option_type == "CE" else "PUT"
        payload = {
            "exchangeSegment": "NSE_FNO",
            "interval": 1,
            "securityId": int(security_id) if security_id.isdigit() else security_id,
            "instrument": "OPTIDX",
            "expiryFlag": expiry_flag,
            "expiryCode": expiry_code,
            "strike": strike,
            "drvOptionType": api_option_type,
            "requiredData": ["open", "high", "low", "close", "volume"],
            "fromDate": from_date,
            "toDate": to_date
        }
        
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "access-token": self.token
        }
        
        req = urllib.request.Request(
            "https://api.dhan.co/v2/charts/rollingoption",
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST"
        )
        
        # Rate limit safety sleep
        time.sleep(0.15)
        
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                if not isinstance(data, dict) or "data" not in data:
                    return []
                
                leg_key = "ce" if option_type == "CE" else "pe"
                leg_data = data["data"].get(leg_key)
                if not leg_data or "close" not in leg_data:
                    return []
                
                # Reshape from dict-of-lists to list-of-dicts
                closes = leg_data.get("close", [])
                timestamps = leg_data.get("timestamp", [])
                opens = leg_data.get("open", [])
                highs = leg_data.get("high", [])
                lows = leg_data.get("low", [])
                volumes = leg_data.get("volume", [])
                
                bars = []
                for i in range(len(timestamps)):
                    bars.append({
                        "timestamp": int(timestamps[i]),
                        "open": float(opens[i]) if opens else 0.0,
                        "high": float(highs[i]) if highs else 0.0,
                        "low": float(lows[i]) if lows else 0.0,
                        "close": float(closes[i]) if closes else 0.0,
                        "volume": float(volumes[i]) if volumes else 0.0,
                    })
                return bars
        except urllib.error.HTTPError as e:
            err_content = e.read().decode("utf-8", errors="replace")
            print(f"Dhan API HTTP Error {e.code} for {strike} {option_type} on {from_date}: {err_content}")
            return []
        except Exception as e:
            print(f"Dhan API Connection Error for {strike} {option_type} on {from_date}: {e}")
            return []

def parse_index_trades(path: Path) -> List[Dict[str, Any]]:
    trades = []
    # Index trades are grouped by Trade number
    # Type contains Entry long / Exit long / Entry short / Exit short
    with open(path, "r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        rows = list(reader)
        
    # Group rows by Trade number
    trades_map = {}
    for row in rows:
        t_num = row.get("Trade number") or row.get("trade_number")
        if not t_num:
            continue
        t_num = int(t_num)
        if t_num not in trades_map:
            trades_map[t_num] = []
        trades_map[t_num].append(row)
        
    for t_num, t_rows in sorted(trades_map.items()):
        entry_row = None
        exit_row = None
        for r in t_rows:
            t_type = r.get("Type") or r.get("type") or ""
            if "entry" in t_type.lower():
                entry_row = r
            elif "exit" in t_type.lower():
                exit_row = r
                
        if entry_row and exit_row:
            direction = "LONG" if "long" in entry_row.get("Type", "").lower() else "SHORT"
            trades.append({
                "trade_number": t_num,
                "direction": direction,
                "entry_time": entry_row.get("Date and time") or entry_row.get("date_and_time") or entry_row.get("timestamp"),
                "exit_time": exit_row.get("Date and time") or exit_row.get("date_and_time") or exit_row.get("timestamp"),
                "entry_price": float(entry_row.get("Price") or entry_row.get("price")),
                "exit_price": float(exit_row.get("Price") or exit_row.get("price")),
                "quantity": float(entry_row.get("Size (qty)") or entry_row.get("size_qty") or 25),
            })
    return trades

def get_cached_option_bars(
    client: DhanAPIClient,
    security_id: str,
    strike: str,
    option_type: str,
    from_date: str,
    to_date: str,
) -> List[Dict[str, Any]]:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    
    # Global date range NODATA cache to prevent querying F&O API for historical dates with no data
    nodata_file = CACHE_DIR / f"{security_id}_nodata_{from_date}_{to_date}.json"
    if nodata_file.exists():
        return []
        
    cache_file = CACHE_DIR / f"{security_id}_{strike}_{option_type}_{from_date}_{to_date}.json"
    
    if cache_file.exists():
        try:
            with open(cache_file, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
            
    bars = client.fetch_rolling_option_bars(
        security_id=security_id,
        strike=strike,
        option_type=option_type,
        from_date=from_date,
        to_date=to_date
    )
    
    # Cache all responses (including empty lists) to avoid repeated API requests for unavailable historical dates
    if bars is not None:
        with open(cache_file, "w", encoding="utf-8") as f:
            json.dump(bars, f, indent=2)
        if not bars:
            try:
                nodata_file.touch()
            except Exception:
                pass
            
    return bars

def lookup_bar(bars: List[Dict[str, Any]], timestamp_str: str) -> Dict[str, Any] | None:
    # Convert timestamp_str (e.g. '2026-03-16 14:14') to Unix timestamp in seconds
    try:
        dt = datetime.strptime(timestamp_str, "%Y-%m-%d %H:%M").replace(tzinfo=IST)
        target_ts = int(dt.timestamp())
    except Exception:
        return None
        
    # Look for exact timestamp match
    for bar in bars:
        if bar["timestamp"] == target_ts:
            return bar
            
    # Fallback to nearest bar within 5 minutes
    best_bar = None
    min_diff = 300  # 5 minutes
    for bar in bars:
        diff = abs(bar["timestamp"] - target_ts)
        if diff < min_diff:
            min_diff = diff
            best_bar = bar
    return best_bar

def calculate_stats(replayed_trades: List[Dict[str, Any]]) -> Dict[str, Any]:
    valid_trades = [t for t in replayed_trades if t["option_entry_price"] is not None and t["option_exit_price"] is not None]
    if not valid_trades:
        return {
            "total_trades": 0,
            "win_rate_pct": 0.0,
            "net_pnl_points": 0.0,
            "avg_trade_pnl_pct": 0.0,
            "profit_factor": 0.0,
            "avg_point_conversion_pct": 0.0,
            "max_drawdown_points": 0.0,
            "expectancy_points": 0.0,
            "risk_reward_ratio": 0.0,
        }
        
    pnls = [t["option_pnl_points"] for t in valid_trades]
    returns = [t["option_return_pct"] for t in valid_trades]
    conversions = [t["point_conversion_pct"] for t in valid_trades]
    
    wins = [p for p in pnls if p > 0]
    losses = [-p for p in pnls if p < 0]
    
    gross_profit = sum(wins)
    gross_loss = sum(losses)
    
    # Calculate drawdown curve
    cumulative = 0.0
    peak = 0.0
    max_drawdown = 0.0
    for pnl in pnls:
        cumulative += pnl
        peak = max(peak, cumulative)
        max_drawdown = max(max_drawdown, peak - cumulative)
        
    avg_win = sum(wins) / len(wins) if wins else 0.0
    avg_loss = sum(losses) / len(losses) if losses else 0.0
    
    win_rate = len(wins) / len(valid_trades)
    loss_rate = 1.0 - win_rate
    
    expectancy = (win_rate * avg_win) - (loss_rate * avg_loss)
    
    return {
        "total_trades": len(valid_trades),
        "win_rate_pct": round(win_rate * 100, 2),
        "net_pnl_points": round(sum(pnls), 2),
        "avg_trade_pnl_pct": round(sum(returns) / len(valid_trades), 2),
        "profit_factor": round(gross_profit / gross_loss, 3) if gross_loss > 0 else (round(gross_profit, 3) if gross_profit > 0 else 0.0),
        "avg_point_conversion_pct": round(sum(conversions) / len(valid_trades), 2),
        "max_drawdown_points": round(max_drawdown, 2),
        "expectancy_points": round(expectancy, 2),
        "risk_reward_ratio": round(avg_win / avg_loss, 3) if avg_loss > 0 else 0.0,
    }

def main():
    parser = argparse.ArgumentParser(description="Nifty 50 Options historical strike backtest & comparison.")
    parser.add_argument("--index-trades", type=Path, default=DEFAULT_INDEX_TRADES, help="Path to Nifty spot trades CSV file")
    parser.add_argument("--underlying-id", default="13", help="Dhan underlying security ID (default NIFTY=13)")
    parser.add_argument("--lot-size", type=int, default=25, help="Option lot size (default 25)")
    parser.add_argument("--strike-mode", choices=["default", "round"], default="default", help="Strike selection mode: default uses ATM offsets; round uses nearest lower round hundred (e.g., 200,300).")
    args = parser.parse_args()
    
    index_trades_path = args.index_trades.resolve()
    print(f"Loading Nifty index trades from: {index_trades_path}")
    index_trades = parse_index_trades(index_trades_path)
    print(f"Total parsed index trades: {len(index_trades)}")
    
    output_dir = OUTPUT_DIR / index_trades_path.stem
    client = DhanAPIClient(CREDENTIALS_PATH)
    
    comparison_results = {}
    strike_trade_logs = {}
    
    for strike_name, configs in STRIKE_CONFIGS.items():
        print(f"Replaying Nifty options for strike type: {strike_name}")
        replayed_trades = []
        
        for t in index_trades:
            # Map LONG/SHORT direction to option type CE/PE
            option_type = "CE" if t["direction"] == "LONG" else "PE"
            config = configs[option_type]
            
            # Determine entry trade strike
            entry_spot = t["entry_price"]
            # Determine entry strike based on mode
            if args.strike_mode == "round":
                entry_strike = int(entry_spot // 100) * 100
                trade_strike = entry_strike
                entry_strike_relative = str(entry_strike)
            else:
                entry_ATM = int(round(entry_spot / 50.0) * 50)
                trade_strike = entry_ATM + config["offset"]
                entry_strike_relative = config["relative"]
            
            # Determine exit relative strike string based on exit spot
            exit_spot = t["exit_price"]
            # Determine exit strike based on mode
            if args.strike_mode == "round":
                exit_strike = int(exit_spot // 100) * 100
                exit_strike_relative = str(exit_strike)
            else:
                exit_ATM = int(round(exit_spot / 50.0) * 50)
                exit_offset_points = trade_strike - exit_ATM
                exit_offset_index = int(round(exit_offset_points / 50.0))
                exit_offset_index = max(-10, min(10, exit_offset_index))
                
                if exit_offset_index == 0:
                    exit_strike_relative = "ATM"
                elif exit_offset_index > 0:
                    exit_strike_relative = f"ATM+{exit_offset_index}"
                else:
                    exit_strike_relative = f"ATM{exit_offset_index}"
                
            # Extract date for query (format YYYY-MM-DD)
            entry_date = t["entry_time"].split()[0]
            exit_date = t["exit_time"].split()[0]
            
            # Fetch option 1m bars for entry strike
            entry_bars = get_cached_option_bars(
                client=client,
                security_id=args.underlying_id,
                strike=entry_strike_relative,
                option_type=option_type,
                from_date=entry_date,
                to_date=exit_date
            )
            
            # Fetch option 1m bars for exit strike
            exit_bars = get_cached_option_bars(
                client=client,
                security_id=args.underlying_id,
                strike=exit_strike_relative,
                option_type=option_type,
                from_date=entry_date,
                to_date=exit_date
            )
            
            # Lookup entry/exit bar close prices
            entry_bar = lookup_bar(entry_bars, t["entry_time"])
            exit_bar = lookup_bar(exit_bars, t["exit_time"])
            
            opt_entry = entry_bar["close"] if entry_bar else None
            opt_exit = exit_bar["close"] if exit_bar else None
            
            # Calculations
            nifty_delta = (t["exit_price"] - t["entry_price"]) if t["direction"] == "LONG" else (t["entry_price"] - t["exit_price"])
            pnl_points = (opt_exit - opt_entry) if (opt_entry and opt_exit) else 0.0
            return_pct = (pnl_points / opt_entry * 100) if (opt_entry and opt_entry > 0) else 0.0
            conversion_pct = (pnl_points / nifty_delta * 100) if (nifty_delta != 0) else 0.0
            
            replayed_trades.append({
                "trade_number": t["trade_number"],
                "direction": t["direction"],
                "option_type": option_type,
                "trade_strike": trade_strike,
                "entry_strike_relative": entry_strike_relative,
                "exit_strike_relative": exit_strike_relative,
                "entry_time": t["entry_time"],
                "exit_time": t["exit_time"],
                "index_entry_price": t["entry_price"],
                "index_exit_price": t["exit_price"],
                "index_delta_points": round(nifty_delta, 2),
                "option_entry_price": opt_entry,
                "option_exit_price": opt_exit,
                "option_pnl_points": round(pnl_points, 2),
                "option_return_pct": round(return_pct, 2),
                "point_conversion_pct": round(conversion_pct, 2),
                "quantity": t["quantity"],
                "option_pnl_inr": round(t["quantity"] * pnl_points, 2) if opt_entry and opt_exit else 0.0,
            })
            if len(replayed_trades) % 100 == 0:
                print(f"  Processed {len(replayed_trades)}/{len(index_trades)} trades...")
                
        stats = calculate_stats(replayed_trades)
        comparison_results[strike_name] = stats
        strike_trade_logs[strike_name] = replayed_trades
        
    # Save results to output directory
    output_dir.mkdir(parents=True, exist_ok=True)
    
    # Save individual strike trade files
    for strike_name, logs in strike_trade_logs.items():
        filename = output_dir / f"{strike_name.lower().replace(' ', '_')}_option_trades.csv"
        with open(filename, "w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(logs[0].keys()))
            writer.writeheader()
            writer.writerows(logs)
            
    # Save comparison summary json
    with open(output_dir / "comparison_summary.json", "w", encoding="utf-8") as f:
        json.dump(comparison_results, f, indent=2)
        
    # Save consolidated side-by-side comparison CSV
    consolidated_filename = output_dir / "consolidated_trade_comparison.csv"
    with open(consolidated_filename, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        header = [
            "Trade #", "Direction", "Option Type", "Entry Time", "Exit Time", 
            "Nifty Entry", "Nifty Exit", "Nifty Delta",
            "Deep ITM Strike", "Deep ITM Entry", "Deep ITM Exit", "Deep ITM P&L",
            "ITM Strike", "ITM Entry", "ITM Exit", "ITM P&L",
            "ATM Strike", "ATM Entry", "ATM Exit", "ATM P&L",
            "OTM Strike", "OTM Entry", "OTM Exit", "OTM P&L",
            "Deep OTM Strike", "Deep OTM Entry", "Deep OTM Exit", "Deep OTM P&L"
        ]
        writer.writerow(header)
        
        num_trades = len(index_trades)
        for i in range(num_trades):
            row = [
                i + 1,
                strike_trade_logs["ATM"][i]["direction"],
                strike_trade_logs["ATM"][i]["option_type"],
                strike_trade_logs["ATM"][i]["entry_time"],
                strike_trade_logs["ATM"][i]["exit_time"],
                strike_trade_logs["ATM"][i]["index_entry_price"],
                strike_trade_logs["ATM"][i]["index_exit_price"],
                strike_trade_logs["ATM"][i]["index_delta_points"]
            ]
            for strike_name in ["Deep ITM", "ITM", "ATM", "OTM", "Deep OTM"]:
                trade = strike_trade_logs[strike_name][i]
                row.extend([
                    trade["trade_strike"],
                    trade["option_entry_price"],
                    trade["option_exit_price"],
                    trade["option_pnl_points"]
                ])
            writer.writerow(row)
        
    # Write comparison markdown table to stdout and report file
    headers = [
        "Strike Type", "Trades", "Win Rate %", "Net P&L (Points)",
        "Avg Return %", "Profit Factor", "Avg Delta %", "Drawdown (Pts)", "Expectancy (Pts)", "R:R"
    ]
    
    markdown_lines = []
    markdown_lines.append("# Historical Strike Performance Comparison")
    markdown_lines.append(f"Generated at: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    markdown_lines.append(f"Underlying Index: NIFTY 50 (Security ID: {args.underlying_id})")
    markdown_lines.append(f"Trade source: {args.index_trades.name}")
    markdown_lines.append("")
    
    # MD Table Headers
    markdown_lines.append("| " + " | ".join(headers) + " |")
    markdown_lines.append("| " + " | ".join(["---"] * len(headers)) + " |")
    
    # Rating/Rankings
    # Expectancy is the best metric for rating optimal strike
    sorted_strikes = sorted(comparison_results.items(), key=lambda item: item[1]["expectancy_points"], reverse=True)
    
    for strike_name, stats in comparison_results.items():
        row = [
            strike_name,
            str(stats["total_trades"]),
            f"{stats['win_rate_pct']}%",
            f"{stats['net_pnl_points']}",
            f"{stats['avg_trade_pnl_pct']}%",
            str(stats["profit_factor"]),
            f"{stats['avg_point_conversion_pct']}%",
            str(stats["max_drawdown_points"]),
            str(stats["expectancy_points"]),
            str(stats["risk_reward_ratio"])
        ]
        markdown_lines.append("| " + " | ".join(row) + " |")
        
    markdown_lines.append("")
    markdown_lines.append("## Strike Performance Rankings & Recommendation")
    markdown_lines.append("We rank the strikes based on **Expectancy (Points)** (the net average point win expected per trade):")
    markdown_lines.append("")
    for i, (strike_name, stats) in enumerate(sorted_strikes, 1):
        rec_tag = " (RECOMMENDED FOR MAXIMUM PROFITABILITY)" if i == 1 else ""
        markdown_lines.append(
            f"{i}. **{strike_name}** - Expectancy: {stats['expectancy_points']} points, Win Rate: {stats['win_rate_pct']}%, "
            f"Net P&L: {stats['net_pnl_points']} points, Avg Delta: {stats['avg_point_conversion_pct']}%{rec_tag}"
        )
        
    markdown_content = "\n".join(markdown_lines)
    (output_dir / "comparison_report.md").write_text(markdown_content, encoding="utf-8")
    
    print("\n" + markdown_content)
    print(f"\nAll detailed report logs are successfully saved under: {output_dir}")

if __name__ == "__main__":
    main()
