from __future__ import annotations

import json
import ssl
import tomllib
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

from pydantic import BaseModel, Field

from .dhan_trades import (
    _clean,
    _group_summaries,
    _mask,
    _number,
    _realized_trades,
    _summarize,
)


class KotakAccountPayload(BaseModel):
    label: str = ""
    client_id: str = ""  # UCC
    access_token: str = ""  # Auth / Trading token
    session_id: str = ""  # Sid
    consumer_key: str = ""  # Consumer key / Authorization header
    api_base_url: str = "https://napi.kotaksecurities.com/"
    server_id: str = "1"  # hsServerId
    use_local_token: bool = False


class KotakTradeFetchPayload(BaseModel):
    accounts: list[KotakAccountPayload] = Field(default_factory=list)
    from_date: date
    to_date: date
    max_pages: int = Field(default=25, ge=1, le=250)


class KotakTradeCollectorError(RuntimeError):
    pass


@dataclass(frozen=True)
class KotakAccount:
    label: str
    client_id: str
    access_token: str
    session_id: str
    consumer_key: str
    api_base_url: str
    server_id: str
    allow_insecure_ssl: bool = True


def _load_imported_kotak_trades(client_id: str) -> list[dict[str, Any]]:
    import json
    data_dir = Path("/Users/sajal/Documents/AlgoPine/data/imported_trades")
    file_path = data_dir / f"kotak_{client_id.strip()}.json"
    if not file_path.exists():
        return []
    try:
        with file_path.open("r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        import sys
        print(f"Warning: Failed to load imported trades for {client_id}: {e}", file=sys.stderr)
        return []


def collect_kotak_trade_performance(payload: KotakTradeFetchPayload) -> dict[str, Any]:
    if payload.from_date > payload.to_date:
        raise KotakTradeCollectorError("from_date cannot be after to_date")

    accounts = _resolve_kotak_accounts(payload)
    if not accounts:
        raise KotakTradeCollectorError("No authenticated Kotak Neo accounts available.")

    all_normalized_trades: list[dict[str, Any]] = []
    success_count = 0
    last_error: Exception | None = None

    for account in accounts:
        account_trades = []
        try:
            raw_trades = _fetch_kotak_trades(account)
            for row in raw_trades:
                normalized = _normalize_kotak_trade(row, account)
                
                # Date-range filtering
                ex_tm = normalized.get("exchange_time") or ""
                try:
                    trade_date = datetime.strptime(ex_tm.split()[0], "%Y-%m-%d").date()
                except Exception:
                    trade_date = date.today()
                    
                if payload.from_date <= trade_date <= payload.to_date:
                    account_trades.append(normalized)
            success_count += 1
        except Exception as error:
            last_error = error
            import sys
            print(f"Warning: Failed to fetch trades for Kotak account {account.label}: {error}", file=sys.stderr)
            
        # Merge with imported historical trades
        imported = _load_imported_kotak_trades(account.client_id)
        
        seen_keys = set()
        for trade in account_trades:
            key = (trade.get("exchange_time"), trade.get("symbol"), trade.get("transaction_type"), trade.get("quantity"), trade.get("price"))
            seen_keys.add(key)
            all_normalized_trades.append(trade)
            
        for trade in imported:
            # Set correct account label
            trade["account_label"] = account.label
            
            ex_tm = trade.get("exchange_time") or ""
            try:
                trade_date = datetime.strptime(ex_tm.split()[0], "%Y-%m-%d").date()
            except Exception:
                continue
                
            if payload.from_date <= trade_date <= payload.to_date:
                key = (trade.get("exchange_time"), trade.get("symbol"), trade.get("transaction_type"), trade.get("quantity"), trade.get("price"))
                if key not in seen_keys:
                    seen_keys.add(key)
                    all_normalized_trades.append(trade)

    if success_count == 0 and not all_normalized_trades and last_error is not None:
        raise KotakTradeCollectorError(f"Kotak Neo fetch failed: {last_error}")

    realized = _realized_trades(all_normalized_trades)
    
    # Sort realized trades descending by exit time
    realized.sort(key=lambda row: row.get("exit_time") or "", reverse=True)
    # Sort fills descending by exchange time
    all_normalized_trades.sort(key=lambda row: row.get("exchange_time") or "", reverse=True)

    return {
        "summary": _summarize(all_normalized_trades),
        "groups": _group_summaries(all_normalized_trades),
        "trades": all_normalized_trades,
        "realized_trades": realized,
    }


def _load_kotak_config() -> dict[str, Any]:
    config_path = Path("/Users/sajal/Documents/AlgoPine/india_momentum/local.toml")
    if not config_path.exists():
        return {}
    try:
        with config_path.open("rb") as handle:
            data = tomllib.load(handle)
            return data.get("kotak", {})
    except Exception as e:
        import sys
        print(f"Warning: Failed to load local.toml for Kotak Neo: {e}", file=sys.stderr)
        return {}


def _generate_totp(secret: str) -> str:
    import hmac
    import hashlib
    import time
    import base64
    import struct
    
    secret = secret.replace(" ", "").upper()
    padding = len(secret) % 8
    if padding != 0:
        secret += "=" * (8 - padding)
    key = base64.b32decode(secret)
    time_step = int(time.time() / 30)
    msg = struct.pack(">Q", time_step)
    hmac_hash = hmac.new(key, msg, hashlib.sha1).digest()
    offset = hmac_hash[-1] & 0x0F
    code_bytes = hmac_hash[offset:offset + 4]
    code_int = struct.unpack(">I", code_bytes)[0] & 0x7FFFFFFF
    code = code_int % 1000000
    return f"{code:06d}"


def _login_kotak_dynamically(consumer_key: str, client_id: str, mobile_number: str, mpin: str, totp_secret: str) -> tuple[str, str, str, str]:
    from neo_api_client import NeoAPI
    
    totp = _generate_totp(totp_secret)
    client = NeoAPI(
        environment="prod",
        consumer_key=consumer_key,
        access_token=None
    )
    
    # TOTP Login
    login_res = client.totp_login(
        mobile_number=mobile_number,
        ucc=client_id,
        totp=totp
    )
    if "error" in login_res:
        errors = login_res.get("error", [])
        msg = errors[0].get("message") if errors else str(login_res)
        raise Exception(f"TOTP login failed: {msg}")
        
    # Validate MPIN
    val_res = client.totp_validate(mpin=mpin)
    if "error" in val_res or val_res.get("status") == "error":
        errors = val_res.get("error", [])
        msg = errors[0].get("message") if errors else str(val_res)
        raise Exception(f"MPIN validation failed: {msg}")
        
    data = val_res.get("data", {})
    trading_token = data.get("token")
    session_id = data.get("sid")
    server_id = str(data.get("hsServerId") or "1")
    base_url = data.get("baseUrl") or "https://napi.kotaksecurities.com/"
    
    if not session_id or not trading_token:
        raise Exception("Failed to retrieve sid or token from validation response")
        
    return session_id, trading_token, base_url, server_id


def _resolve_kotak_accounts(payload: KotakTradeFetchPayload) -> list[KotakAccount]:
    config = _load_kotak_config()
    accounts: list[KotakAccount] = []
    for index, acc in enumerate(payload.accounts):
        use_local = acc.use_local_token or (not acc.access_token.strip() and not acc.session_id.strip())
        if use_local:
            client_id = str(config.get("client_id") or "").strip()
            consumer_key = str(config.get("consumer_key") or "").strip()
            
            mobile = str(config.get("mobile_number") or "").strip()
            mpin = str(config.get("mpin") or "").strip()
            totp_secret = str(config.get("totp_secret") or "").strip()
            
            if mobile and mpin and totp_secret:
                try:
                    session_id, access_token, base_url, server_id = _login_kotak_dynamically(
                        consumer_key=consumer_key,
                        client_id=client_id,
                        mobile_number=mobile,
                        mpin=mpin,
                        totp_secret=totp_secret
                    )
                    accounts.append(
                        KotakAccount(
                            label=acc.label.strip() or "Saved local Kotak account",
                            client_id=client_id,
                            access_token=access_token,
                            session_id=session_id,
                            consumer_key=consumer_key,
                            api_base_url=base_url,
                            server_id=server_id,
                            allow_insecure_ssl=True,
                        )
                    )
                    continue
                except Exception as error:
                    import sys
                    print(f"Warning: Failed dynamic Kotak Neo login: {error}", file=sys.stderr)
                    # Fallback to config file token & session ID
            
            access_token = str(config.get("access_token") or "").strip()
            session_id = str(config.get("session_id") or "").strip()
            api_base_url = str(config.get("api_base_url") or "https://napi.kotaksecurities.com/").strip()
            server_id = str(config.get("server_id") or "1").strip()

            if not access_token or not session_id:
                continue

            accounts.append(
                KotakAccount(
                    label=acc.label.strip() or "Saved local Kotak account",
                    client_id=client_id,
                    access_token=access_token,
                    session_id=session_id,
                    consumer_key=consumer_key,
                    api_base_url=api_base_url,
                    server_id=server_id,
                    allow_insecure_ssl=True,
                )
            )
            continue

        if not acc.access_token.strip() or not acc.session_id.strip():
            continue
        accounts.append(
            KotakAccount(
                label=acc.label.strip() or f"Kotak Account {index + 1}",
                client_id=acc.client_id.strip(),
                access_token=acc.access_token.strip(),
                session_id=acc.session_id.strip(),
                consumer_key=acc.consumer_key.strip(),
                api_base_url=acc.api_base_url.strip(),
                server_id=acc.server_id.strip(),
                allow_insecure_ssl=True,
            )
        )
    return accounts


def _fetch_kotak_trades(account: KotakAccount) -> list[dict[str, Any]]:
    headers = {
        "Sid": account.session_id,
        "Auth": account.access_token,
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    if account.consumer_key:
        headers["Authorization"] = account.consumer_key

    query_params = f"sId={account.server_id}"
    base_url = account.api_base_url.rstrip("/")
    errors: list[str] = []

    for path in ["quick/user/trades", "Orders/2.0/quick/user/trades"]:
        url = f"{base_url}/{path}?{query_params}"
        request = Request(url, method="GET", headers=headers)
        context = ssl._create_unverified_context() if account.allow_insecure_ssl else ssl.create_default_context()

        try:
            with urlopen(request, timeout=30, context=context) as response:
                raw = response.read().decode("utf-8")
                data = json.loads(raw)
                if isinstance(data, dict):
                    st_code = data.get("stCode")
                    stat = str(data.get("stat")).lower()
                    err_msg = str(data.get("errMsg") or "").lower()
                    desc = str(data.get("desc") or "").lower()
                    
                    if st_code == 200 or stat == "ok":
                        return data.get("data", [])
                    elif st_code == 5203 or "no data" in err_msg or "data not found" in desc:
                        return []
                    errors.append(f"{path}: status {st_code}, error: {data.get('Error') or data.get('msg') or data.get('desc') or data.get('errMsg')}")
                else:
                    errors.append(f"{path}: unexpected response format")
        except Exception as e:
            errors.append(f"{path} failed: {e}")

    raise KotakTradeCollectorError(f"Failed to fetch Kotak trades: {'; '.join(errors)}")


def _normalize_kotak_trade(row: dict[str, Any], account: KotakAccount) -> dict[str, Any]:
    quantity = _number(row.get("fldQty") or row.get("qty"))
    price = _number(row.get("avgPrc") or row.get("price"))
    turnover = abs(quantity * price)
    
    symbol = str(row.get("trdSym") or row.get("sym") or "UNKNOWN").strip()
    
    trans_type_raw = str(row.get("trnsTp") or "").upper()
    transaction_type = "BUY" if trans_type_raw == "B" or "BUY" in trans_type_raw else "SELL"
    
    ex_seg = str(row.get("exSeg") or "").upper()
    product = str(row.get("prod") or "").upper()
    
    trade_type = "other"
    if "FO" in ex_seg or "DERIVATIVE" in ex_seg:
        trade_type = "derivatives"
        if "CE" in symbol:
            trade_type = "option_call"
        elif "PE" in symbol:
            trade_type = "option_put"
    elif product == "CNC" or product == "DELIVERY":
        trade_type = "equity_delivery"
    elif product == "MIS" or product == "INTRADAY":
        trade_type = "equity_intraday"
        
    # Expiry and Strike parsing
    expiry = _clean(row.get("expDt") or row.get("exp"))
    strike = _number(row.get("strkPrc") or row.get("strike"))
    
    # Format exTm to match Dhan format ("YYYY-MM-DD HH:MM:SS") if possible for dateKey formatting
    # Kotak: "22-Jan-2025 14:28:01"
    ex_tm_raw = _clean(row.get("exTm"))
    ex_tm_formatted = ex_tm_raw
    if ex_tm_raw:
        try:
            dt = datetime.strptime(ex_tm_raw, "%d-%b-%Y %H:%M:%S")
            ex_tm_formatted = dt.strftime("%Y-%m-%d %H:%M:%S")
        except Exception:
            pass

    return {
        "account_label": account.label,
        "client_id": _mask(account.client_id),
        "order_id": str(row.get("nOrdNo") or ""),
        "exchange_order_id": str(row.get("exOrdId") or ""),
        "exchange_trade_id": str(row.get("flId") or ""),
        "symbol": symbol,
        "custom_symbol": _clean(row.get("sym")),
        "security_id": str(row.get("tok") or ""),
        "transaction_type": transaction_type,
        "exchange_segment": ex_seg,
        "product_type": product,
        "order_type": str(row.get("prcTp") or ""),
        "instrument": None,
        "trade_type": trade_type,
        "option_type": "CALL" if "option_call" in trade_type else ("PUT" if "option_put" in trade_type else None),
        "expiry": expiry,
        "strike": strike,
        "quantity": quantity,
        "price": price,
        "turnover": turnover,
        "charges": 0.0,
        "exchange_time": ex_tm_formatted,
        "create_time": None,
        "update_time": None,
        "raw": row,
    }


def save_imported_kotak_trades(client_id: str, new_trades: list[dict[str, Any]]) -> int:
    import json
    data_dir = Path("/Users/sajal/Documents/AlgoPine/data/imported_trades")
    data_dir.mkdir(parents=True, exist_ok=True)
    file_path = data_dir / f"kotak_{client_id.strip()}.json"
    
    existing = _load_imported_kotak_trades(client_id)
    
    # Merge and deduplicate by key
    seen = set()
    combined = []
    
    # We prioritize existing ones first, then add new ones
    for trade in existing:
        key = (trade.get("exchange_time"), trade.get("symbol"), trade.get("transaction_type"), trade.get("quantity"), trade.get("price"))
        if key not in seen:
            seen.add(key)
            combined.append(trade)
            
    added_count = 0
    for trade in new_trades:
        key = (trade.get("exchange_time"), trade.get("symbol"), trade.get("transaction_type"), trade.get("quantity"), trade.get("price"))
        if key not in seen:
            seen.add(key)
            combined.append(trade)
            added_count += 1
            
    # Sort combined descending by exchange_time
    combined.sort(key=lambda x: x.get("exchange_time") or "", reverse=True)
    
    with file_path.open("w", encoding="utf-8") as f:
        json.dump(combined, f, indent=4, default=str)
        
    return added_count


def _parse_csv_datetime(val: str) -> str:
    val = val.strip()
    for fmt in [
        "%d-%b-%Y %H:%M:%S",   # 03-Jul-2026 10:08:57
        "%d-%m-%Y %H:%M:%S",   # 03-07-2026 10:08:57
        "%Y-%m-%d %H:%M:%S",   # 2026-07-03 10:08:57
        "%d/%m/%Y %H:%M:%S",   # 03/07/2026 10:08:57
        "%d/%m/%Y %I:%M:%S %p",# 03/07/2026 10:08:57 AM/PM
        "%d-%b-%Y",            # 03-Jul-2026
        "%d-%m-%Y",            # 03-07-2026
        "%Y-%m-%d",            # 2026-07-03
        "%d/%m/%Y",            # 03/07/2026
    ]:
        try:
            dt = datetime.strptime(val, fmt)
            return dt.strftime("%Y-%m-%d %H:%M:%S")
        except Exception:
            continue
    return val


def _normalize_company_name(name: str) -> str:
    name = name.lower()
    for suffix in ["limited", "ltd", "corp", "corporation", "co", "company"]:
        if name.endswith(" " + suffix):
            name = name[:-len(" " + suffix)]
        elif name.endswith("." + suffix):
            name = name[:-len("." + suffix)]
        elif name.endswith(suffix):
            name = name[:-len(suffix)]
    return "".join(c for c in name if c.isalnum()).strip()


def _parse_kotak_gain_loss_csv(rows: list[list[str]], client_id: str) -> list[dict[str, Any]]:
    import re
    from datetime import timedelta
    
    # 1. Look for the period to/from dates
    from_date_str = ""
    to_date_str = ""
    for row in rows[:10]:
        for cell in row:
            match_from = re.search(r"From\s*:\s*(\d{4}-\d{2}-\d{2})", cell, re.IGNORECASE)
            if match_from:
                from_date_str = match_from.group(1)
            match_to = re.search(r"To\s*:\s*(\d{4}-\d{2}-\d{2})", cell, re.IGNORECASE)
            if match_to:
                to_date_str = match_to.group(1)

    if not to_date_str:
        to_date_str = datetime.now().strftime("%Y-%m-%d")
    if not from_date_str:
        from_date_str = to_date_str

    # 2. Find the header row index
    header_idx = -1
    for idx, row in enumerate(rows):
        row_str = [cell.strip().lower() for cell in row]
        if "script name" in row_str and "isin" in row_str:
            header_idx = idx
            break
            
    if header_idx == -1:
        raise Exception("Failed to locate header row starting with Script Name in Gain/Loss report.")
        
    headers = [cell.strip() for cell in rows[header_idx]]
    data_rows = rows[header_idx + 1:]
    
    col_map = {}
    for idx, h in enumerate(headers):
        hl = h.lower()
        if "script name" in hl:
            col_map["name"] = idx
        elif "security type" in hl:
            col_map["security_type"] = idx
        elif "isin" in hl:
            col_map["isin"] = idx
        elif "quantity" in hl:
            col_map["quantity"] = idx
        elif "buy amt" in hl:
            col_map["buy_amt"] = idx
        elif "sell amt" in hl:
            col_map["sell_amt"] = idx
        elif "intraday" in hl:
            col_map["intraday"] = idx
        elif "total (c+d+e+s)" in hl or "total(c+d+e+s)" in hl or "total (c + d + e + s)" in hl:
            col_map["charges"] = idx
            
    required = ["name", "isin", "quantity", "buy_amt", "sell_amt"]
    missing = [r for r in required if r not in col_map]
    if missing:
        raise Exception(f"Missing required columns in Kotak Gain/Loss CSV: {', '.join(missing)}")
        
    isin_map = {}
    name_map = {}
    
    try:
        ref_paths = [
            Path("/Users/sajal/Documents/AlgoPine/data/india_momentum/reference/nifty500.csv")
        ]
        const_dir = Path("/Users/sajal/Documents/AlgoPine/data/index_constituents")
        if const_dir.exists():
            ref_paths.extend(const_dir.glob("*.csv"))
            
        for path in ref_paths:
            if not path.exists():
                continue
            with path.open("r", encoding="utf-8") as f:
                import csv as csv_lib
                reader = csv_lib.reader(f)
                try:
                    file_headers = [h.strip().lower() for h in next(reader)]
                except StopIteration:
                    continue
                isin_col = -1
                sym_col = -1
                name_col = -1
                for i, h in enumerate(file_headers):
                    if "isin" in h:
                        isin_col = i
                    elif "symbol" in h:
                        sym_col = i
                    elif "company name" in h or "company_name" in h:
                        name_col = i
                
                for r in reader:
                    if len(r) > max(isin_col, sym_col):
                        symbol = r[sym_col].strip().upper()
                        if isin_col != -1:
                            isin = r[isin_col].strip().upper()
                            if isin and symbol:
                                isin_map[isin] = symbol
                        if name_col != -1 and name_col < len(r):
                            cname = r[name_col].strip()
                            if cname and symbol:
                                name_map[_normalize_company_name(cname)] = symbol
    except Exception as e:
        import sys
        print(f"Warning: Failed to load ISIN reference maps: {e}", file=sys.stderr)

    # Pre-filter valid rows to count them
    valid_rows = []
    for row_data in data_rows:
        if not row_data or len(row_data) <= max(col_map.values()):
            continue
            
        script_name = row_data[col_map["name"]].strip()
        if not script_name or script_name.lower() in ["equity", "disclaimer", "total", "grand total", "options", "futures"]:
            continue
            
        isin = row_data[col_map["isin"]].strip().upper().replace(" ", "")
        if not isin or isin.lower() == "isin":
            continue
            
        try:
            qty = float(row_data[col_map["quantity"]].replace(",", "").strip())
            buy_amt = float(row_data[col_map["buy_amt"]].replace(",", "").strip())
            sell_amt = float(row_data[col_map["sell_amt"]].replace(",", "").strip())
            if qty <= 0:
                continue
            valid_rows.append(row_data)
        except Exception:
            continue

    parsed_trades = []
    N = len(valid_rows)
    
    start_dt = datetime.strptime(from_date_str, "%Y-%m-%d")
    end_dt = datetime.strptime(to_date_str, "%Y-%m-%d")
    delta_days = (end_dt - start_dt).days
    
    for idx, row_data in enumerate(valid_rows):
        script_name = row_data[col_map["name"]].strip()
        isin = row_data[col_map["isin"]].strip().upper().replace(" ", "")
        
        qty = float(row_data[col_map["quantity"]].replace(",", "").strip())
        buy_amt = float(row_data[col_map["buy_amt"]].replace(",", "").strip())
        sell_amt = float(row_data[col_map["sell_amt"]].replace(",", "").strip())
            
        charges = 0.0
        if "charges" in col_map:
            try:
                charges = float(row_data[col_map["charges"]].replace(",", "").strip())
            except Exception:
                pass
                
        symbol = isin_map.get(isin)
        if not symbol:
            norm_name = _normalize_company_name(script_name)
            symbol = name_map.get(norm_name)
            
        if not symbol:
            words = [w for w in script_name.replace(".", "").split() if w.lower() not in ["ltd", "limited", "corp", "co", "company", "india"]]
            if words:
                symbol = words[0].upper()
            else:
                symbol = script_name.upper()
                
        sec_type = row_data[col_map["security_type"]].strip().upper() if "security_type" in col_map else "EQUITY"
        
        is_intraday = False
        if "intraday" in col_map:
            try:
                val = float(row_data[col_map["intraday"]].replace(",", "").strip())
                if abs(val) > 0.01:
                    is_intraday = True
            except Exception:
                pass
                
        if is_intraday:
            trade_type = "equity_intraday"
            product_type = "MIS"
        else:
            trade_type = "equity_delivery"
            product_type = "CNC"
            
        if "STOCK" in sec_type or "EQUITY" in sec_type:
            if not symbol.endswith("-EQ"):
                symbol = f"{symbol}-EQ"
                
        # Distribute the dates evenly across the period
        if N > 1:
            target_dt = start_dt + timedelta(days=int(idx * delta_days / (N - 1)))
        else:
            target_dt = start_dt
        target_date_str = target_dt.strftime("%Y-%m-%d")
        
        buy_time = f"{target_date_str} 15:29:59"
        sell_time = f"{target_date_str} 15:30:00"
        
        buy_price = buy_amt / qty
        sell_price = sell_amt / qty
        
        buy_trade_id = f"IMP_GL_B_{isin}_{qty}"
        sell_trade_id = f"IMP_GL_S_{isin}_{qty}"
        
        parsed_trades.append({
            "account_label": "Imported CSV",
            "client_id": client_id,
            "order_id": buy_trade_id,
            "exchange_order_id": buy_trade_id,
            "exchange_trade_id": buy_trade_id,
            "symbol": symbol,
            "custom_symbol": symbol,
            "security_id": "",
            "transaction_type": "BUY",
            "exchange_segment": "NSE_CM",
            "product_type": product_type,
            "order_type": "MKT",
            "instrument": "EQUITY",
            "trade_type": trade_type,
            "option_type": "",
            "expiry": "",
            "strike": 0.0,
            "quantity": qty,
            "price": buy_price,
            "turnover": buy_amt,
            "charges": charges / 2,
            "exchange_time": buy_time,
            "create_time": buy_time,
            "update_time": buy_time,
            "raw": {"imported_gain_loss": True, "csv_row": row_data}
        })
        
        parsed_trades.append({
            "account_label": "Imported CSV",
            "client_id": client_id,
            "order_id": sell_trade_id,
            "exchange_order_id": sell_trade_id,
            "exchange_trade_id": sell_trade_id,
            "symbol": symbol,
            "custom_symbol": symbol,
            "security_id": "",
            "transaction_type": "SELL",
            "exchange_segment": "NSE_CM",
            "product_type": product_type,
            "order_type": "MKT",
            "instrument": "EQUITY",
            "trade_type": trade_type,
            "option_type": "",
            "expiry": "",
            "strike": 0.0,
            "quantity": qty,
            "price": sell_price,
            "turnover": sell_amt,
            "charges": charges / 2,
            "exchange_time": sell_time,
            "create_time": sell_time,
            "update_time": sell_time,
            "raw": {"imported_gain_loss": True, "csv_row": row_data}
        })
        
    return parsed_trades


def parse_kotak_csv(file_content: str, client_id: str) -> list[dict[str, Any]]:
    import csv
    import io
    
    reader = csv.reader(io.StringIO(file_content))
    rows = list(reader)
    if not rows:
        return []
        
    # Check if it is a Kotak Gain/Loss statement
    is_gain_loss = False
    for row in rows[:15]:
        row_str = [cell.strip().lower() for cell in row]
        if "script name" in row_str and any("total(t = b - a)" in cell or "total (t=b-a)" in cell or "total(t=b-a)" in cell or "total(t = b-a)" in cell for cell in row_str):
            is_gain_loss = True
            break
            
    if is_gain_loss:
        return _parse_kotak_gain_loss_csv(rows, client_id)
        
    header_idx = -1
    for idx, row in enumerate(rows):
        row_str = [cell.lower() for cell in row]
        has_symbol = any("symbol" in cell or "scrip" in cell or "tradingsymbol" in cell or "instrument" in cell for cell in row_str)
        has_qty = any("qty" in cell or "quantity" in cell or "vol" in cell or "filled" in cell for cell in row_str)
        has_price = any("price" in cell or "rate" in cell or "avg" in cell for cell in row_str)
        if has_symbol and has_qty and has_price:
            header_idx = idx
            break
            
    if header_idx == -1:
        for idx, row in enumerate(rows):
            if any(cell.strip() for cell in row):
                header_idx = idx
                break
                
    if header_idx == -1 or header_idx >= len(rows) - 1:
        raise Exception("Could not find a valid CSV header row with Symbol, Quantity, and Price columns.")
        
    headers = [cell.strip() for cell in rows[header_idx]]
    data_rows = rows[header_idx + 1:]
    
    field_map = {}
    for idx, h in enumerate(headers):
        hl = h.lower()
        if any(k in hl for k in ["date", "time", "timestamp"]):
            field_map["time"] = idx
        elif any(k in hl for k in ["symbol", "scrip", "instrument"]):
            field_map["symbol"] = idx
        elif any(k in hl for k in ["action", "buy/sell", "type", "side", "trnstp"]):
            field_map["side"] = idx
        elif any(k in hl for k in ["qty", "quantity", "filled"]):
            field_map["qty"] = idx
        elif any(k in hl for k in ["price", "rate", "avg"]):
            field_map["price"] = idx
        elif any(k in hl for k in ["order id", "orderno", "order_id"]):
            field_map["order_id"] = idx
        elif any(k in hl for k in ["trade id", "trade_id", "fill id"]):
            field_map["trade_id"] = idx
        elif any(k in hl for k in ["segment", "exchange"]):
            field_map["segment"] = idx
            
    required = ["symbol", "qty", "price"]
    missing = [r for r in required if r not in field_map]
    if missing:
        raise Exception(f"Missing required columns in CSV: {', '.join(missing)}")
        
    parsed_trades = []
    for row_data in data_rows:
        if not row_data or len(row_data) <= max(field_map.values(), default=0):
            continue
            
        symbol = row_data[field_map["symbol"]].strip()
        if not symbol:
            continue
            
        try:
            qty_val = row_data[field_map["qty"]].replace(",", "").strip()
            price_val = row_data[field_map["price"]].replace(",", "").strip()
            if not qty_val or not price_val:
                continue
            qty = float(qty_val)
            price = float(price_val)
        except Exception:
            continue
            
        side_val = row_data[field_map["side"]].strip().upper() if "side" in field_map else "BUY"
        side = "BUY" if any(k in side_val for k in ["B", "BUY", "LONG"]) else "SELL"
        
        raw_time = row_data[field_map["time"]].strip() if "time" in field_map else ""
        formatted_time = _parse_csv_datetime(raw_time) if raw_time else datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        
        order_id = row_data[field_map["order_id"]].strip() if "order_id" in field_map else ""
        trade_id = row_data[field_map["trade_id"]].strip() if "trade_id" in field_map else ""
        segment = row_data[field_map["segment"]].strip() if "segment" in field_map else "nse_cm"
        
        parsed_trades.append({
            "account_label": "Imported CSV",
            "client_id": client_id,
            "order_id": order_id,
            "exchange_order_id": order_id,
            "exchange_trade_id": trade_id,
            "symbol": symbol,
            "custom_symbol": symbol,
            "security_id": "",
            "transaction_type": side,
            "exchange_segment": segment,
            "product_type": "CNC",
            "order_type": "MKT",
            "instrument": "EQUITY",
            "trade_type": "equity_delivery",
            "option_type": "",
            "expiry": "",
            "strike": 0.0,
            "quantity": qty,
            "price": price,
            "turnover": qty * price,
            "charges": 0.0,
            "exchange_time": formatted_time,
            "create_time": formatted_time,
            "update_time": formatted_time,
            "raw": {"imported": True, "csv_row": row_data}
        })
        
    return parsed_trades
