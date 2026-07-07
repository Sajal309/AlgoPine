from __future__ import annotations

import json
import ssl
import time
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from pydantic import BaseModel, Field

from india_momentum.config import load_config
from india_momentum.dhan_auth import AuthError, DhanAuthenticator


DEFAULT_CONFIG_PATH = Path("/Users/sajal/Documents/AlgoPine/india_momentum/local.toml")
CHARGE_FIELDS = (
    "sebiTax",
    "stt",
    "brokerageCharges",
    "serviceTax",
    "exchangeTransactionCharges",
    "stampDuty",
)


class DhanAccountPayload(BaseModel):
    label: str = ""
    client_id: str = ""
    access_token: str = ""
    use_local_token: bool = False


class DhanTradeFetchPayload(BaseModel):
    accounts: list[DhanAccountPayload] = Field(default_factory=list)
    from_date: date
    to_date: date
    max_pages: int = Field(default=25, ge=1, le=250)


class DhanTradeCollectorError(RuntimeError):
    pass


@dataclass(frozen=True)
class DhanAccount:
    label: str
    client_id: str
    access_token: str
    api_base_url: str
    ca_bundle_path: Path | None
    allow_insecure_ssl: bool


def collect_dhan_trade_performance(payload: DhanTradeFetchPayload) -> dict[str, Any]:
    if payload.from_date > payload.to_date:
        raise DhanTradeCollectorError("from_date cannot be after to_date")
    accounts = _resolve_accounts(payload.accounts)
    if not accounts:
        raise DhanTradeCollectorError("Add at least one Dhan account or enable the saved local token.")

    account_results = []
    all_trades: list[dict[str, Any]] = []
    successful_fetches = 0
    last_error_message = ""

    for account in accounts:
        try:
            trades = _fetch_trade_history(account, payload.from_date, payload.to_date, payload.max_pages)
            normalized = [_normalize_trade(row, account) for row in trades]
            realized = _realized_trades(normalized)
            all_trades.extend(normalized)
            account_results.append(
                {
                    "label": account.label,
                    "client_id": _mask(account.client_id),
                    "trade_count": len(normalized),
                    "summary": _summarize(normalized),
                    "groups": _group_summaries(normalized),
                    "realized_trades": realized,
                }
            )
            successful_fetches += 1
        except Exception as error:
            last_error_message = str(error)
            print(f"Warning: Failed to fetch trades for account {account.label}: {error}")
            continue

    if successful_fetches == 0:
        raise DhanTradeCollectorError(f"Failed to fetch trades for all configured accounts. Last error: {last_error_message}")

    all_trades.sort(key=lambda row: (str(row.get("exchange_time") or ""), row["account_label"], row["order_id"], row["exchange_trade_id"]))
    realized_trades = _realized_trades(all_trades)
    realized_trades.sort(key=lambda row: str(row.get("exit_time") or ""))
    return {
        "from_date": payload.from_date.isoformat(),
        "to_date": payload.to_date.isoformat(),
        "account_count": len(account_results),
        "summary": _summarize(all_trades),
        "accounts": account_results,
        "groups": _group_summaries(all_trades),
        "trades": all_trades,
        "realized_trades": realized_trades,
        "source": "Dhan historical trade history API",
    }


def _resolve_accounts(payload_accounts: list[DhanAccountPayload]) -> list[DhanAccount]:
    config = load_config(DEFAULT_CONFIG_PATH if DEFAULT_CONFIG_PATH.exists() else None)
    accounts: list[DhanAccount] = []
    for index, payload in enumerate(payload_accounts):
        use_local = payload.use_local_token or (not payload.access_token.strip() and not payload.client_id.strip())
        if use_local:
            try:
                token = DhanAuthenticator(config.dhan).get_access_token().token
                client_id = config.dhan.client_id.strip()
                if not client_id:
                    continue
                accounts.append(
                    DhanAccount(
                        label=payload.label.strip() or "Saved local account",
                        client_id=client_id,
                        access_token=token,
                        api_base_url=config.dhan.api_base_url.rstrip("/"),
                        ca_bundle_path=config.dhan.ca_bundle_path,
                        allow_insecure_ssl=config.dhan.allow_insecure_ssl,
                    )
                )
            except Exception as error:
                print(f"Warning: Failed to resolve saved local token: {error}")
                continue
            continue

        client_id = payload.client_id.strip()
        access_token = payload.access_token.strip()
        if not client_id or not access_token:
            continue
        accounts.append(
            DhanAccount(
                label=payload.label.strip() or f"Account {index + 1}",
                client_id=client_id,
                access_token=access_token,
                api_base_url=config.dhan.api_base_url.rstrip("/"),
                ca_bundle_path=config.dhan.ca_bundle_path,
                allow_insecure_ssl=config.dhan.allow_insecure_ssl,
            )
        )
    return accounts


def _fetch_trade_history(account: DhanAccount, from_date: date, to_date: date, max_pages: int) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    empty_pages = 0
    for page in range(max_pages):
        path = f"/trades/{from_date.isoformat()}/{to_date.isoformat()}/{page}"
        page_rows = _request_json(account, path)
        if isinstance(page_rows, dict):
            page_rows = page_rows.get("data", page_rows.get("trades", []))
        if not isinstance(page_rows, list):
            raise DhanTradeCollectorError(f"Unexpected Dhan trade response on page {page}.")
        if not page_rows:
            empty_pages += 1
            if empty_pages >= 1:
                break
            continue
        empty_pages = 0
        rows.extend(row for row in page_rows if isinstance(row, dict))
    return rows


def _request_json(account: DhanAccount, path: str) -> Any:
    context = _ssl_context(account)
    request = Request(
        f"{account.api_base_url}{path}",
        method="GET",
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            "access-token": account.access_token,
            "client-id": account.client_id,
        },
    )
    last_error: Exception | None = None
    for attempt in range(4):
        try:
            with urlopen(request, timeout=45, context=context) as response:
                raw = response.read().decode("utf-8")
                return json.loads(raw) if raw.strip() else []
        except HTTPError as error:
            message = _http_error_message(error)
            if error.code != 429 and error.code < 500:
                raise DhanTradeCollectorError(f"Dhan request failed with HTTP {error.code}: {message}") from error
            last_error = error
        except OSError as error:
            last_error = error
        time.sleep(min(2**attempt, 8))
    raise DhanTradeCollectorError(f"Dhan request failed after retries: {last_error}") from last_error


def _ssl_context(account: DhanAccount) -> ssl.SSLContext:
    if account.allow_insecure_ssl:
        return ssl._create_unverified_context()  # noqa: S323
    if account.ca_bundle_path:
        return ssl.create_default_context(cafile=str(account.ca_bundle_path))
    return ssl.create_default_context()


def _normalize_trade(row: dict[str, Any], account: DhanAccount) -> dict[str, Any]:
    quantity = _number(row.get("tradedQuantity"))
    price = _number(row.get("tradedPrice"))
    turnover = abs(quantity * price)
    charges = sum(_number(row.get(field)) for field in CHARGE_FIELDS)
    symbol = str(row.get("tradingSymbol") or row.get("customSymbol") or row.get("securityId") or "UNKNOWN").strip()
    option_type = _clean(row.get("drvOptionType"))
    trade_type = _trade_type(row)
    return {
        "account_label": account.label,
        "client_id": _mask(account.client_id),
        "order_id": str(row.get("orderId") or ""),
        "exchange_order_id": str(row.get("exchangeOrderId") or ""),
        "exchange_trade_id": str(row.get("exchangeTradeId") or ""),
        "symbol": symbol,
        "custom_symbol": _clean(row.get("customSymbol")),
        "security_id": str(row.get("securityId") or ""),
        "transaction_type": str(row.get("transactionType") or "").upper(),
        "exchange_segment": str(row.get("exchangeSegment") or ""),
        "product_type": str(row.get("productType") or ""),
        "order_type": str(row.get("orderType") or ""),
        "instrument": _clean(row.get("instrument")),
        "trade_type": trade_type,
        "option_type": option_type,
        "expiry": _clean(row.get("drvExpiryDate")),
        "strike": _number(row.get("drvStrikePrice")),
        "quantity": quantity,
        "price": price,
        "turnover": turnover,
        "charges": charges,
        "exchange_time": _clean(row.get("exchangeTime")),
        "create_time": _clean(row.get("createTime")),
        "update_time": _clean(row.get("updateTime")),
        "raw": row,
    }


def _trade_type(row: dict[str, Any]) -> str:
    instrument = str(row.get("instrument") or "").upper()
    segment = str(row.get("exchangeSegment") or "").upper()
    option_type = str(row.get("drvOptionType") or "").upper()
    product = str(row.get("productType") or "").upper()
    if option_type in {"CALL", "PUT"}:
        return f"option_{option_type.lower()}"
    if "FNO" in segment or instrument == "DERIVATIVES":
        return "derivatives"
    if product == "CNC":
        return "equity_delivery"
    if product == "INTRADAY":
        return "equity_intraday"
    return (instrument or product or segment or "other").lower()


def _summarize(trades: list[dict[str, Any]]) -> dict[str, Any]:
    realized = _realized_trades(trades)
    gross_pnl = sum(row["gross_pnl"] for row in realized)
    matched_charges = sum(row["charges"] for row in realized)
    total_charges = sum(_number(row.get("charges")) for row in trades)
    net_pnl = gross_pnl - matched_charges
    wins = [row for row in realized if row["net_pnl"] > 0]
    losses = [row for row in realized if row["net_pnl"] < 0]
    total_turnover = sum(_number(row.get("turnover")) for row in trades)
    open_quantity = sum(abs(row["net_quantity"]) for row in _positions_from_trades(trades).values())
    return {
        "fills": len(trades),
        "matched_trades": len(realized),
        "gross_pnl": round(gross_pnl, 2),
        "charges_on_matched": round(matched_charges, 2),
        "total_charges": round(total_charges, 2),
        "net_pnl": round(net_pnl, 2),
        "turnover": round(total_turnover, 2),
        "win_rate": round((len(wins) / len(realized)) * 100, 2) if realized else 0.0,
        "profit_factor": round(
            sum(row["net_pnl"] for row in wins) / abs(sum(row["net_pnl"] for row in losses)),
            4,
        ) if losses else (round(sum(row["net_pnl"] for row in wins), 4) if wins else 0.0),
        "average_net_pnl": round(net_pnl / len(realized), 2) if realized else 0.0,
        "open_quantity": round(open_quantity, 4),
    }


def _group_summaries(trades: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    return {
        "by_trade_type": _summaries_for_key(trades, "trade_type"),
        "by_product": _summaries_for_key(trades, "product_type"),
        "by_segment": _summaries_for_key(trades, "exchange_segment"),
        "by_side": _summaries_for_key(trades, "transaction_type"),
        "by_symbol": _summaries_for_key(trades, "symbol", limit=20),
    }


def _summaries_for_key(trades: list[dict[str, Any]], key: str, limit: int | None = None) -> list[dict[str, Any]]:
    buckets: dict[str, list[dict[str, Any]]] = {}
    for trade in trades:
        value = str(trade.get(key) or "Unknown")
        buckets.setdefault(value, []).append(trade)
    rows = [
        {"key": value, **_summarize(bucket)}
        for value, bucket in buckets.items()
    ]
    rows.sort(key=lambda row: (abs(float(row["net_pnl"])), int(row["fills"])), reverse=True)
    return rows[:limit] if limit else rows


def _realized_trades(trades: list[dict[str, Any]]) -> list[dict[str, Any]]:
    positions: dict[tuple[str, str, str, str], list[dict[str, float]]] = {}
    realized: list[dict[str, Any]] = []
    sorted_trades = sorted(trades, key=lambda row: str(row.get("exchange_time") or ""))
    for trade in sorted_trades:
        key = (
            str(trade.get("account_label") or ""),
            str(trade.get("security_id") or trade.get("symbol") or ""),
            str(trade.get("product_type") or ""),
            str(trade.get("trade_type") or ""),
        )
        lots = positions.setdefault(key, [])
        side = 1 if str(trade.get("transaction_type")).upper() == "BUY" else -1
        remaining = abs(_number(trade.get("quantity")))
        price = _number(trade.get("price"))
        fill_charges = _number(trade.get("charges"))
        fill_charge_left = fill_charges

        while remaining > 0 and lots and lots[0]["side"] != side:
            lot = lots[0]
            matched_qty = min(remaining, lot["quantity"])
            entry_price = lot["price"]
            gross_pnl = (price - entry_price) * matched_qty * lot["side"]
            entry_charge = lot["charges"] * (matched_qty / lot["quantity"]) if lot["quantity"] else 0.0
            exit_charge = fill_charge_left * (matched_qty / remaining) if remaining else 0.0
            charges = entry_charge + exit_charge
            realized.append(
                {
                    "account_label": trade.get("account_label"),
                    "symbol": trade.get("symbol"),
                    "trade_type": trade.get("trade_type"),
                    "product_type": trade.get("product_type"),
                    "exchange_segment": trade.get("exchange_segment"),
                    "quantity": matched_qty,
                    "entry_price": entry_price,
                    "exit_price": price,
                    "side": "LONG" if lot["side"] == 1 else "SHORT",
                    "gross_pnl": gross_pnl,
                    "charges": charges,
                    "net_pnl": gross_pnl - charges,
                    "entry_time": lot.get("entry_time"),
                    "exit_time": trade.get("exchange_time"),
                }
            )
            lot["quantity"] -= matched_qty
            lot["charges"] -= entry_charge
            remaining -= matched_qty
            fill_charge_left -= exit_charge
            if lot["quantity"] <= 0:
                lots.pop(0)

        if remaining > 0:
            lots.append(
                {
                    "side": side,
                    "quantity": remaining,
                    "price": price,
                    "charges": fill_charge_left,
                    "entry_time": trade.get("exchange_time"),
                }
            )
    return realized


def _positions_from_trades(trades: list[dict[str, Any]]) -> dict[tuple[str, str, str], dict[str, float]]:
    positions: dict[tuple[str, str, str], dict[str, float]] = {}
    for trade in trades:
        key = (str(trade.get("account_label") or ""), str(trade.get("security_id") or trade.get("symbol") or ""), str(trade.get("product_type") or ""))
        current = positions.setdefault(key, {"net_quantity": 0.0})
        side = 1 if str(trade.get("transaction_type")).upper() == "BUY" else -1
        current["net_quantity"] += side * _number(trade.get("quantity"))
    return positions


def _number(value: Any) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if value is None:
        return 0.0
    text = str(value).replace(",", "").strip()
    if not text or text.upper() == "NA":
        return 0.0
    try:
        return float(text)
    except ValueError:
        return 0.0


def _clean(value: Any) -> str:
    text = str(value or "").strip()
    return "" if text.upper() == "NA" else text


def _mask(value: str) -> str:
    text = str(value)
    if len(text) <= 4:
        return text
    return f"{text[:2]}***{text[-2:]}"


def _http_error_message(error: HTTPError) -> str:
    try:
        raw = error.read().decode("utf-8").strip()
    except Exception:
        raw = ""
    return raw or (error.reason if isinstance(error.reason, str) else "HTTP request failed")


# --- TradingView vs Dhan Benchmarking and Comparison ---
import io
import os
import pandas as pd
from .market_data import _load_dhan_master_rows, _normalize_dhan_lookup

_dhan_master_cache = None

def _resolve_to_trading_symbol(symbol_or_name: str) -> str:
    global _dhan_master_cache
    if not isinstance(symbol_or_name, str) or not symbol_or_name.strip():
        return ""
    
    query = symbol_or_name.strip().upper()
    if query.startswith("NSE:") or query.startswith("BSE:"):
        query = query.split(":")[1]
        
    for suffix in ["-EQ", "-BE", ".NS", ".BO"]:
        if query.endswith(suffix):
            query = query[:-len(suffix)]
            
    norm_query = _normalize_dhan_lookup(query)
    
    if _dhan_master_cache is None:
        try:
            _dhan_master_cache = _load_dhan_master_rows()
        except Exception:
            _dhan_master_cache = []
            
    # Try custom/trading symbol exact match
    for row in _dhan_master_cache:
        if row.get("SEM_EXM_EXCH_ID") != "NSE" or row.get("SEM_SEGMENT") != "E":
            continue
        custom = _normalize_dhan_lookup(row.get("SEM_CUSTOM_SYMBOL", ""))
        trading = _normalize_dhan_lookup(row.get("SEM_TRADING_SYMBOL", ""))
        if norm_query in (custom, trading):
            return row.get("SEM_TRADING_SYMBOL", "").strip().upper()
            
    # Try company symbol name mapping
    for row in _dhan_master_cache:
        if row.get("SEM_EXM_EXCH_ID") != "NSE" or row.get("SEM_SEGMENT") != "E":
            continue
        company_name = _normalize_dhan_lookup(row.get("SM_SYMBOL_NAME", ""))
        if norm_query in company_name or company_name in norm_query:
            return row.get("SEM_TRADING_SYMBOL", "").strip().upper()
            
    return query

def _clean_symbol(sym: str) -> str:
    return _resolve_to_trading_symbol(sym)

def _parse_compare_date(date_str: str):
    if not date_str:
        return None
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%d/%m/%Y, %H:%M:%S', '%d/%m/%Y, %H:%M', '%Y-%m-%d'):
        try:
            return pd.to_datetime(date_str, format=fmt)
        except Exception:
            continue
    try:
        return pd.to_datetime(date_str)
    except Exception:
        return None

def parse_tv_strategy_csv_contents(contents: str, filename: str, start_date, end_date=None) -> list[dict]:
    sym = filename
    if 'NSE_' in filename:
        parts = filename.split('NSE_')
        if len(parts) > 1:
            sym = parts[1].split('_202')[0]
    sym = _clean_symbol(sym)
    
    try:
        f = io.StringIO(contents)
        df = pd.read_csv(f)
        df.columns = [c.strip() for c in df.columns]
        if 'Type' not in df.columns or 'Date and time' not in df.columns or 'Trade number' not in df.columns:
            return []
            
        for col in ['Price INR', 'Size (qty)', 'Size (value)', 'Net PnL INR', 'Return %']:
            if col in df.columns:
                df[col] = pd.to_numeric(df[col].astype(str).str.replace(',', '').str.strip(), errors='coerce')
        
        df['parsed_date'] = df['Date and time'].apply(_parse_compare_date)
        
        exits = df[df['Type'].str.contains('Exit', case=False, na=False)].copy()
        entries = df[df['Type'].str.contains('Entry', case=False, na=False)].copy()
        
        merged = pd.merge(exits, entries, on='Trade number', suffixes=('_exit', '_entry'))
        
        tv_trades = []
        for _, row in merged.iterrows():
            exit_time = row['parsed_date_exit']
            entry_time = row['parsed_date_entry']
            
            if exit_time is None or exit_time < start_date or (end_date is not None and exit_time > end_date):
                continue
                
            direction = 'LONG' if 'long' in str(row['Type_entry']).lower() else 'SHORT'
            
            tv_trades.append({
                'symbol': sym,
                'trade_no': int(row['Trade_number'] if 'Trade_number' in row else row['Trade number']),
                'direction': direction,
                'entry_time': entry_time,
                'exit_time': exit_time,
                'entry_price': float(row['Price INR_entry']),
                'exit_price': float(row['Price INR_exit']),
                'quantity': float(row['Size (qty)_entry']),
                'net_pnl_inr': float(row['Net PnL INR_exit']),
                'return_pct': float(row['Return %_exit']),
                'signal': str(row['Signal_exit']),
                'source_file': filename
            })
        return tv_trades
    except Exception as e:
        print(f"Error parsing TV contents for {filename}: {e}")
        return []

def compare_dhan_with_tv_data(dhan_trades: list[dict], tv_files: list[dict], start_date_str: str = "2026-06-01", end_date_str: str = None, date_tolerance: int = 0, capital_limit: float = 25000.0) -> dict:
    start_date = _parse_compare_date(start_date_str)
    end_date = _parse_compare_date(end_date_str) if end_date_str else None
    
    # 1. Load Whitelist from BB_ADX_LIVE.txt
    whitelist_symbols = set()
    watchlist_path = "/Users/sajal/Documents/AlgoPine/ADXBB/BB_ADX_LIVE.txt"
    if os.path.exists(watchlist_path):
        try:
            with open(watchlist_path, "r") as f:
                content = f.read()
            whitelist_symbols = set(_clean_symbol(s) for s in content.split(",") if s.strip())
        except Exception:
            pass
            
    # 2. Parse TV CSV contents
    all_tv_trades = []
    for f in tv_files:
        filename = f.get("filename", "unknown.csv")
        contents = f.get("contents", "")
        parsed = parse_tv_strategy_csv_contents(contents, filename, start_date, end_date)
        if whitelist_symbols:
            parsed = [t for t in parsed if t["symbol"] in whitelist_symbols]
        all_tv_trades.extend(parsed)
        
    df_tv = pd.DataFrame(all_tv_trades)
    if not df_tv.empty:
        df_tv = df_tv.sort_values(by='exit_time').reset_index(drop=True)
        
    # 3. Clean and filter Dhan realized trades
    cleaned_dhan = []
    for t in dhan_trades:
        sym = _clean_symbol(t.get("symbol"))
        if whitelist_symbols and sym not in whitelist_symbols:
            continue
            
        entry_price = float(t.get("entry_price") or 0)
        qty = float(t.get("quantity") or 0)
        capital = (entry_price * qty) / 5.0
        
        if capital >= capital_limit:
            continue
            
        exit_time = _parse_compare_date(t.get("exit_time"))
        if exit_time is None or exit_time < start_date or (end_date is not None and exit_time > end_date):
            continue
            
        entry_time = _parse_compare_date(t.get("entry_time"))
        
        cleaned_dhan.append({
            'account_label': t.get("account_label", ""),
            'symbol': sym,
            'side': str(t.get("side", "")).upper(),
            'quantity': qty,
            'entry_price': entry_price,
            'exit_price': float(t.get("exit_price") or 0),
            'gross_pnl': float(t.get("gross_pnl") or 0),
            'charges': float(t.get("charges") or 0),
            'net_pnl': float(t.get("net_pnl") or 0),
            'entry_time': entry_time,
            'exit_time': exit_time,
            'capital': capital
        })
        
    df_dhan = pd.DataFrame(cleaned_dhan)
    if not df_dhan.empty:
        df_dhan = df_dhan.sort_values(by='exit_time').reset_index(drop=True)
        
    # 4. Chronological Matching
    matched_records = []
    tv_only_records = []
    dhan_only_records = list(df_dhan.to_dict('records')) if not df_dhan.empty else []
    
    if not df_tv.empty:
        for idx, tv_row in df_tv.iterrows():
            tv_sym = tv_row['symbol']
            tv_side = tv_row['direction']
            tv_entry_date = tv_row['entry_time'].date()
            
            match_idx = -1
            for i, d_row in enumerate(dhan_only_records):
                d_sym = d_row['symbol']
                d_side = d_row['side']
                d_entry_date = d_row['entry_time'].date()
                
                if tv_sym == d_sym and tv_side == d_side:
                    days_diff = abs((tv_entry_date - d_entry_date).days)
                    if days_diff <= date_tolerance:
                        match_idx = i
                        break
                        
            if match_idx != -1:
                d_row = dhan_only_records.pop(match_idx)
                
                # Calculate price scale factor to align unit pricing (e.g. if TV is split-adjusted or leverages differ)
                price_scale = d_row['entry_price'] / tv_row['entry_price'] if tv_row['entry_price'] else 1.0
                
                tv_entry_price_scaled = tv_row['entry_price'] * price_scale
                tv_exit_price_scaled = tv_row['exit_price'] * price_scale
                
                if tv_side == 'LONG':
                    entry_slippage_price = d_row['entry_price'] - tv_entry_price_scaled
                    exit_slippage_price = tv_exit_price_scaled - d_row['exit_price']
                    tv_single_pnl = tv_exit_price_scaled - tv_entry_price_scaled
                else:
                    entry_slippage_price = tv_entry_price_scaled - d_row['entry_price']
                    exit_slippage_price = d_row['exit_price'] - tv_exit_price_scaled
                    tv_single_pnl = tv_entry_price_scaled - tv_exit_price_scaled
                    
                entry_slippage_pct = (entry_slippage_price / tv_entry_price_scaled) * 100 if tv_entry_price_scaled else 0.0
                exit_slippage_pct = (exit_slippage_price / tv_exit_price_scaled) * 100 if tv_exit_price_scaled else 0.0
                total_slippage_pct = entry_slippage_pct + exit_slippage_pct
                
                entry_drift_mins = (d_row['entry_time'] - tv_row['entry_time']).total_seconds() / 60.0
                exit_drift_mins = (d_row['exit_time'] - tv_row['exit_time']).total_seconds() / 60.0
                
                # Scale TV net P&L directly based on Dhan quantity, subtracting the 81 rupees strategy charge
                tv_net_pnl_scaled = (tv_single_pnl * d_row['quantity']) - 81.0
                pnl_diff_inr = d_row['net_pnl'] - tv_net_pnl_scaled
                
                matched_records.append({
                    'symbol': tv_sym,
                    'direction': tv_side,
                    'tv_entry_time': tv_row['entry_time'].strftime('%Y-%m-%d %H:%M:%S'),
                    'dhan_entry_time': d_row['entry_time'].strftime('%Y-%m-%d %H:%M:%S'),
                    'tv_exit_time': tv_row['exit_time'].strftime('%Y-%m-%d %H:%M:%S'),
                    'dhan_exit_time': d_row['exit_time'].strftime('%Y-%m-%d %H:%M:%S'),
                    'tv_entry_price': tv_entry_price_scaled,
                    'dhan_entry_price': d_row['entry_price'],
                    'tv_exit_price': tv_exit_price_scaled,
                    'dhan_exit_price': d_row['exit_price'],
                    'tv_quantity': d_row['quantity'], # Ignore TV backtest quantity and set to Dhan quantity
                    'dhan_quantity': d_row['quantity'],
                    'tv_net_pnl': tv_net_pnl_scaled,
                    'dhan_net_pnl': d_row['net_pnl'],
                    'tv_return_pct': tv_row['return_pct'],
                    'dhan_charges': d_row['charges'],
                    'entry_slippage_price': entry_slippage_price,
                    'entry_slippage_pct': entry_slippage_pct,
                    'exit_slippage_price': exit_slippage_price,
                    'exit_slippage_pct': exit_slippage_pct,
                    'total_slippage_pct': total_slippage_pct,
                    'entry_drift_mins': entry_drift_mins,
                    'exit_drift_mins': exit_drift_mins,
                    'pnl_diff_inr': pnl_diff_inr,
                    'signal': tv_row['signal']
                })
            else:
                tv_only_records.append({
                    'symbol': tv_sym,
                    'direction': tv_side,
                    'entry_time': tv_row['entry_time'].strftime('%Y-%m-%d %H:%M:%S'),
                    'exit_time': tv_row['exit_time'].strftime('%Y-%m-%d %H:%M:%S'),
                    'entry_price': tv_row['entry_price'],
                    'exit_price': tv_row['exit_price'],
                    'quantity': tv_row['quantity'],
                    'net_pnl': tv_row['net_pnl_inr'],
                    'return_pct': tv_row['return_pct'],
                    'signal': tv_row['signal']
                })
                
    unplanned_formatted = []
    for d in dhan_only_records:
        unplanned_formatted.append({
            'symbol': d['symbol'],
            'side': d['side'],
            'entry_time': d['entry_time'].strftime('%Y-%m-%d %H:%M:%S') if d['entry_time'] else "",
            'exit_time': d['exit_time'].strftime('%Y-%m-%d %H:%M:%S') if d['exit_time'] else "",
            'entry_price': d['entry_price'],
            'exit_price': d['exit_price'],
            'quantity': d['quantity'],
            'net_pnl': d['net_pnl'],
            'charges': d['charges']
        })
        
    total_tv = len(tv_only_records) + len(matched_records)
    total_dhan = len(unplanned_formatted) + len(matched_records)
    match_rate = (len(matched_records) / total_tv) * 100 if total_tv > 0 else 0.0
    
    df_m = pd.DataFrame(matched_records)
    
    avg_entry_slip = df_m['entry_slippage_pct'].mean() if not df_m.empty else 0
    avg_exit_slip = df_m['exit_slippage_pct'].mean() if not df_m.empty else 0
    avg_total_slip = df_m['total_slippage_pct'].mean() if not df_m.empty else 0
    avg_entry_drift = df_m['entry_drift_mins'].mean() if not df_m.empty else 0
    avg_exit_drift = df_m['exit_drift_mins'].mean() if not df_m.empty else 0
    
    net_pnl_tv = df_m['tv_net_pnl'].sum() if not df_m.empty else 0
    net_pnl_dhan = df_m['dhan_net_pnl'].sum() if not df_m.empty else 0
    total_charges = df_m['dhan_charges'].sum() if not df_m.empty else 0
    
    tv_wins = df_m[df_m['tv_net_pnl'] > 0] if not df_m.empty else pd.DataFrame()
    dhan_wins = df_m[df_m['dhan_net_pnl'] > 0] if not df_m.empty else pd.DataFrame()
    tv_losses = df_m[df_m['tv_net_pnl'] < 0] if not df_m.empty else pd.DataFrame()
    dhan_losses = df_m[df_m['dhan_net_pnl'] < 0] if not df_m.empty else pd.DataFrame()
    
    tv_win_rate = (len(tv_wins) / len(df_m)) * 100 if not df_m.empty else 0.0
    dhan_win_rate = (len(dhan_wins) / len(df_m)) * 100 if not df_m.empty else 0.0
    
    tv_pf = tv_wins['tv_net_pnl'].sum() / abs(tv_losses['tv_net_pnl'].sum()) if not tv_losses.empty else 0.0
    dhan_pf = dhan_wins['dhan_net_pnl'].sum() / abs(dhan_losses['dhan_net_pnl'].sum()) if not dhan_losses.empty else 0.0
    if pd.isna(tv_pf) or tv_pf == float('inf'): tv_pf = 0.0
    if pd.isna(dhan_pf) or dhan_pf == float('inf'): dhan_pf = 0.0
    
    signal_slips = {}
    if not df_m.empty:
        signal_grp = df_m.groupby('signal')['total_slippage_pct'].mean().to_dict()
        signal_slips = {k: float(v) for k, v in signal_grp.items()}
        
    return {
        'matched_trades': matched_records,
        'tv_only': tv_only_records,
        'dhan_only': unplanned_formatted,
        'metrics': {
            'total_tv': total_tv,
            'total_dhan': total_dhan,
            'match_rate': float(match_rate),
            'avg_entry_slip_pct': float(avg_entry_slip),
            'avg_exit_slip_pct': float(avg_exit_slip),
            'avg_total_slip_pct': float(avg_total_slip),
            'avg_entry_drift_mins': float(avg_entry_drift),
            'avg_exit_drift_mins': float(avg_exit_drift),
            'net_pnl_tv': float(net_pnl_tv),
            'net_pnl_dhan': float(net_pnl_dhan),
            'pnl_discrepancy': float(net_pnl_dhan - net_pnl_tv),
            'total_charges_dhan': float(total_charges),
            'tv_win_rate': float(tv_win_rate),
            'dhan_win_rate': float(dhan_win_rate),
            'tv_profit_factor': float(tv_pf),
            'dhan_profit_factor': float(dhan_pf),
            'signal_slips': signal_slips
        }
    }


def compare_dhan_with_tv_internal(dhan_trades: list[dict], start_date_str: str = "2026-06-01", end_date_str: str = None, date_tolerance: int = 0, capital_limit: float = 25000.0) -> dict:
    import glob
    tv_dir = "/Users/sajal/Documents/AlgoPine/ADXBB/BB_ADX_2021_To_JUNE26"
    csv_files = glob.glob(os.path.join(tv_dir, "*.csv"))
    
    tv_files = []
    for f in csv_files:
        filename = os.path.basename(f)
        try:
            with open(f, "r", encoding="utf-8", errors="ignore") as file:
                contents = file.read()
            tv_files.append({
                "filename": filename,
                "contents": contents
            })
        except Exception:
            continue
            
    return compare_dhan_with_tv_data(
        dhan_trades=dhan_trades,
        tv_files=tv_files,
        start_date_str=start_date_str,
        end_date_str=end_date_str,
        date_tolerance=date_tolerance,
        capital_limit=capital_limit
    )
