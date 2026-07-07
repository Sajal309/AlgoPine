from __future__ import annotations

import csv
from collections import defaultdict
from datetime import date, datetime, timedelta
import json
import os
from pathlib import Path
from typing import Any
from urllib import error as urlerror
from urllib import request as urlrequest

from alp.backfill import cached_paths_for_range
from alp.parquet_store import read_parquet

from .models import DhanDataApiCredentialsStatus, InstrumentSummary, Segment, Timeframe


ROOT = Path("/Users/sajal/Documents/AlgoPine")
INDEX_ROOT = ROOT / "data/parquet/spot_1m"
OPTIONS_ROOT = ROOT / "data/parquet/options_1m_expired"
EQUITY_INTRADAY_ROOT = ROOT / "data/india_momentum/parquet/intraday"
DHAN_DATA_CREDENTIALS_PATH = ROOT / ".secrets/dhan_data_api.json"
DHAN_API_BASE = os.environ.get("DHAN_API_BASE", "https://api.dhan.co/v2").rstrip("/")
DHAN_MASTER_URL = os.environ.get("DHAN_MASTER_URL", "https://images.dhan.co/api-data/api-scrip-master.csv")
DHAN_MASTER_CACHE_PATH = ROOT / "data/dhan/api-scrip-master.csv"
DHAN_MASTER_CACHE_MAX_AGE_SECONDS = int(os.environ.get("DHAN_MASTER_CACHE_MAX_AGE_SECONDS", str(24 * 60 * 60)))

TIMEFRAME_TO_MINUTES: dict[Timeframe, int] = {
    "1m": 1,
    "3m": 3,
    "5m": 5,
    "15m": 15,
    "30m": 30,
    "45m": 45,
    "1h": 60,
    "1d": 60 * 24,
}


def list_instruments(segment: Segment, query: str = "") -> list[InstrumentSummary]:
    query_upper = query.upper()
    instruments: list[InstrumentSummary] = []
    if segment == "INDEX":
        seen = sorted({path.name.split("_")[0] for path in INDEX_ROOT.glob("*.parquet")})
        instruments = [InstrumentSummary(symbol=symbol, segment="INDEX", label=symbol) for symbol in seen]
    elif segment == "EQUITY":
        names = sorted(path.stem for path in EQUITY_INTRADAY_ROOT.glob("*.parquet"))
        instruments = [InstrumentSummary(symbol=symbol, segment="EQUITY", label=symbol) for symbol in names]
    elif segment == "MULTI_FACTOR_500":
        path = Path("/Users/sajal/Documents/AlgoPine/analysis_outputs/top500_multi-factor_composite_watchlist.txt")
        if path.exists():
            with open(path, "r") as f:
                symbols = [line.strip() for line in f if line.strip()]
            instruments = [
                InstrumentSummary(symbol=sym, segment="MULTI_FACTOR_500", label=sym)
                for sym in symbols
            ]
        else:
            instruments = []
    else:
        seen = sorted({path.name.split("_")[0] for path in OPTIONS_ROOT.glob("*.parquet")})
        instruments = [
            InstrumentSummary(
                symbol=symbol,
                segment="OPTION",
                label=f"{symbol} Options",
                metadata={"supported_option_types": ["CE", "PE"]},
            )
            for symbol in seen
        ]
    return [item for item in instruments if query_upper in item.symbol.upper()][:200]


def get_option_chain_snapshot(symbol: str, expiry_selector: str) -> dict[str, Any]:
    symbol = symbol.upper()
    files = sorted(path.name for path in OPTIONS_ROOT.glob(f"{symbol}_*.parquet"))
    return {
        "symbol": symbol,
        "expiry_selector": expiry_selector,
        "available_files": files[:25],
        "option_types": ["CE", "PE"],
        "strike_step": 50 if symbol == "NIFTY" else 100,
        "note": "AlgoPine V1 uses locally cached rolling option series for options simulation.",
    }


def load_bars(segment: Segment, symbol: str, start: date, end: date, timeframe: Timeframe) -> list[dict[str, Any]]:
    base_rows = load_one_minute_rows(segment, symbol, start, end)
    if timeframe == "1m":
        return base_rows
    return resample_rows(base_rows, timeframe)


def load_one_minute_rows(segment: Segment, symbol: str, start: date, end: date) -> list[dict[str, Any]]:
    symbol = symbol.upper()
    if segment == "INDEX":
        paths = cached_paths_for_range(INDEX_ROOT, symbol, start, end)
        rows: list[dict[str, Any]] = []
        for path in paths:
            rows.extend(read_parquet(path))
        filtered = [row for row in rows if start <= datetime.fromisoformat(row["timestamp"]).date() <= end]
        return sorted(filtered, key=lambda row: row["timestamp"])
    if segment == "EQUITY" or segment == "MULTI_FACTOR_500":
        clean_symbol = symbol.replace("NSE:", "").replace("BSE:", "").upper()
        path = EQUITY_INTRADAY_ROOT / f"{clean_symbol}.parquet"
        rows = read_equity_like_file(path)
        return [
            normalize_equity_row(row)
            for row in rows
            if start <= datetime.fromisoformat(str(row["timestamp"])).date() <= end
        ]
    if segment == "OPTION":
        if any(path.name.startswith(f"{symbol}_") for path in INDEX_ROOT.glob("*.parquet")):
            return load_one_minute_rows("INDEX", symbol, start, end)
        if (EQUITY_INTRADAY_ROOT / f"{symbol}.parquet").exists():
            return load_one_minute_rows("EQUITY", symbol, start, end)
    raise ValueError(f"Unsupported segment for direct bars: {segment}")


def load_option_rows(symbol: str, option_type: str, start: date, end: date) -> list[dict[str, Any]]:
    prefix = f"{symbol.upper()}_{option_type.upper()}"
    paths = cached_paths_for_range(OPTIONS_ROOT, prefix, start, end)
    rows: list[dict[str, Any]] = []
    for path in paths:
        rows.extend(read_parquet(path))
    filtered = [row for row in rows if start <= datetime.fromisoformat(row["timestamp"]).date() <= end]
    return sorted(filtered, key=lambda row: row["timestamp"])


def normalize_equity_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "timestamp": str(row["timestamp"]),
        "open": float(row["open"]),
        "high": float(row["high"]),
        "low": float(row["low"]),
        "close": float(row["close"]),
        "volume": float(row.get("volume", 0.0)),
        "source": str(row.get("source", "equity_1m")),
    }


def read_equity_like_file(path: Path) -> list[dict[str, Any]]:
    try:
        return read_parquet(path)
    except Exception:
        return json.loads(path.read_text(encoding="utf-8"))


def resample_rows(rows: list[dict[str, Any]], timeframe: Timeframe) -> list[dict[str, Any]]:
    if not rows:
        return []
    minutes = TIMEFRAME_TO_MINUTES[timeframe]
    if timeframe == "1d":
        buckets: dict[date, list[dict[str, Any]]] = defaultdict(list)
        for row in rows:
            buckets[datetime.fromisoformat(row["timestamp"]).date()].append(row)
        ordered = [aggregate_bucket(bucket) for _, bucket in sorted(buckets.items())]
        return ordered
    buckets: dict[datetime, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        ts = datetime.fromisoformat(row["timestamp"])
        minute_bucket = ts.replace(minute=(ts.minute // minutes) * minutes, second=0, microsecond=0)
        buckets[minute_bucket].append(row)
    return [aggregate_bucket(bucket) for _, bucket in sorted(buckets.items())]


def aggregate_bucket(bucket: list[dict[str, Any]]) -> dict[str, Any]:
    first = bucket[0]
    last = bucket[-1]
    return {
        "timestamp": first["timestamp"],
        "open": float(first["open"]),
        "high": max(float(item["high"]) for item in bucket),
        "low": min(float(item["low"]) for item in bucket),
        "close": float(last["close"]),
        "volume": sum(float(item.get("volume", 0.0)) for item in bucket),
        "source": str(first.get("source", "")),
    }


def lookup_row_by_timestamp(rows: list[dict[str, Any]], timestamp: str) -> dict[str, Any] | None:
    if not rows:
        return None
    targets = {row["timestamp"]: row for row in rows}
    if timestamp in targets:
        return targets[timestamp]
    target_dt = datetime.fromisoformat(timestamp)
    for delta in (1, -1, 2, -2, 3, -3):
        probe = (target_dt + timedelta(minutes=delta)).isoformat()
        if probe in targets:
            return targets[probe]
    return None


DATASETS_ROOT = ROOT / "data/datasets"


def parse_tradingview_csv(file_stream) -> list[dict[str, Any]]:
    text = file_stream.read().decode("utf-8")
    lines = text.strip().splitlines()
    if not lines:
        return []
    reader = csv.DictReader(lines)
    bars: list[dict[str, Any]] = []
    for row in reader:
        time_raw = row.get("time") or row.get("Time") or row.get("timestamp") or row.get("Timestamp") or ""
        open_raw = row.get("open") or row.get("Open") or ""
        high_raw = row.get("high") or row.get("High") or ""
        low_raw = row.get("low") or row.get("Low") or ""
        close_raw = row.get("close") or row.get("Close") or ""
        volume_raw = row.get("Volume") or row.get("volume") or "0"
        if not time_raw or not open_raw:
            continue
        ts = _parse_tv_timestamp(time_raw.strip())
        bars.append({
            "timestamp": ts,
            "open": float(open_raw),
            "high": float(high_raw),
            "low": float(low_raw),
            "close": float(close_raw),
            "volume": float(volume_raw) if volume_raw else 0.0,
            "source": "tradingview_import",
        })
    return sorted(bars, key=lambda b: b["timestamp"])


def download_yahoo_finance_bars(
    symbol: str,
    period: str = "max",
    interval: str = "1d",
    start: date | str | None = None,
    end: date | str | None = None,
) -> list[dict[str, Any]]:
    symbol = symbol.strip().upper()
    if not symbol:
        raise ValueError("Yahoo Finance symbol is required.")
    try:
        import yfinance as yf
    except ModuleNotFoundError as error:
        raise RuntimeError("yfinance is not installed. Run `python3 -m pip install yfinance`.") from error

    download_kwargs: dict[str, Any] = {
        "interval": interval,
        "progress": False,
        "auto_adjust": False,
        "threads": False,
    }
    if start and end:
        parsed_end = datetime.fromisoformat(str(end)).date() if isinstance(end, str) else end
        download_kwargs["start"] = start
        download_kwargs["end"] = (parsed_end + timedelta(days=1)).isoformat()
    else:
        download_kwargs["period"] = period

    frame = yf.download(symbol, **download_kwargs)
    if frame is None or frame.empty:
        window = f" start={start} end={end}" if start and end else f" period={period}"
        raise ValueError(f"Yahoo Finance returned no bars for {symbol}{window} interval={interval}.")

    if hasattr(frame.columns, "nlevels") and frame.columns.nlevels > 1:
        frame.columns = [
            str(column[0] if column[0] else column[-1])
            for column in frame.columns.to_flat_index()
        ]

    bars: list[dict[str, Any]] = []
    for timestamp, row in frame.iterrows():
        open_value = row.get("Open")
        high_value = row.get("High")
        low_value = row.get("Low")
        close_value = row.get("Close")
        if any(_is_missing(value) for value in (open_value, high_value, low_value, close_value)):
            continue
        if hasattr(timestamp, "to_pydatetime"):
            parsed_ts = timestamp.to_pydatetime()
        else:
            parsed_ts = datetime.fromisoformat(str(timestamp))
        if getattr(parsed_ts, "tzinfo", None):
            parsed_ts = parsed_ts.replace(tzinfo=None)
        bars.append(
            {
                "timestamp": parsed_ts.isoformat(),
                "open": float(open_value),
                "high": float(high_value),
                "low": float(low_value),
                "close": float(close_value),
                "volume": float(row.get("Volume") or 0.0),
                "source": f"yahoo_finance:{symbol}:{period}:{interval}",
            }
        )
    if not bars:
        raise ValueError(f"Yahoo Finance returned no usable OHLC rows for {symbol}.")
    return sorted(bars, key=lambda b: b["timestamp"])


def save_dhan_data_credentials(*, access_token: str, client_id: str | None = None) -> DhanDataApiCredentialsStatus:
    token = access_token.strip()
    if not token:
        raise ValueError("Dhan Data API access token is required.")
    DHAN_DATA_CREDENTIALS_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "client_id": (client_id or "").strip() or None,
        "access_token": token,
        "updated_at": datetime.now().isoformat(),
    }
    tmp_path = DHAN_DATA_CREDENTIALS_PATH.with_name(f".{DHAN_DATA_CREDENTIALS_PATH.name}.{os.getpid()}.tmp")
    tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tmp_path.replace(DHAN_DATA_CREDENTIALS_PATH)
    try:
        DHAN_DATA_CREDENTIALS_PATH.chmod(0o600)
    except OSError:
        pass
    return get_dhan_data_credentials_status()


def clear_dhan_data_credentials() -> DhanDataApiCredentialsStatus:
    try:
        DHAN_DATA_CREDENTIALS_PATH.unlink()
    except FileNotFoundError:
        pass
    return get_dhan_data_credentials_status()


def get_dhan_data_credentials_status() -> DhanDataApiCredentialsStatus:
    credentials = _read_dhan_data_credentials(allow_missing=True)
    if not credentials:
        return DhanDataApiCredentialsStatus(configured=False)
    updated_at = None
    raw_updated = credentials.get("updated_at")
    if raw_updated:
        try:
            updated_at = datetime.fromisoformat(str(raw_updated))
        except ValueError:
            updated_at = None
    return DhanDataApiCredentialsStatus(
        configured=True,
        client_id=credentials.get("client_id"),
        updated_at=updated_at,
    )


def download_dhan_data_api_bars(
    *,
    security_id: str,
    exchange_segment: str,
    instrument: str,
    interval: str,
    from_date: date,
    to_date: date,
    oi: bool = False,
    access_token: str | None = None,
    client_id: str | None = None,
    use_saved_credentials: bool = True,
) -> list[dict[str, Any]]:
    security = resolve_dhan_security_id(
        security_id,
        exchange_segment=exchange_segment,
        instrument=instrument,
    )
    token, resolved_client_id = _resolve_dhan_credentials(
        access_token=access_token,
        client_id=client_id,
        use_saved_credentials=use_saved_credentials,
    )
    normalized_interval = _normalize_dhan_interval(interval)
    if normalized_interval == "1d":
        chunks = [(from_date, to_date)]
    else:
        chunks = list(_date_chunks(from_date, to_date, days=90))
    bars: list[dict[str, Any]] = []
    for chunk_start, chunk_end in chunks:
        payload = _dhan_payload(
            security_id=security,
            exchange_segment=exchange_segment,
            instrument=instrument,
            interval=normalized_interval,
            from_date=chunk_start,
            to_date=chunk_end,
            oi=oi,
        )
        response = _post_dhan_chart_request(payload, token=token, client_id=resolved_client_id, daily=normalized_interval == "1d")
        bars.extend(_parse_dhan_chart_response(response, interval=normalized_interval, security_id=security))
    if not bars:
        raise ValueError(f"Dhan Data API returned no usable OHLC rows for security {security}.")
    deduped = {bar["timestamp"]: bar for bar in bars}
    return [deduped[key] for key in sorted(deduped)]


def resolve_dhan_security_id(symbol_or_security_id: str, *, exchange_segment: str, instrument: str) -> str:
    raw = symbol_or_security_id.strip()
    if not raw:
        raise ValueError("Dhan security symbol or ID is required.")
    if raw.isdigit():
        return raw
    query = _normalize_dhan_lookup(raw)
    exchange, segment_code = _dhan_master_filters(exchange_segment, instrument)
    rows = _load_dhan_master_rows()
    candidates: list[dict[str, str]] = []
    for row in rows:
        if row.get("SEM_EXM_EXCH_ID", "").upper() != exchange:
            continue
        if row.get("SEM_SEGMENT", "").upper() != segment_code:
            continue
        values = {
            _normalize_dhan_lookup(row.get("SEM_TRADING_SYMBOL", "")),
            _normalize_dhan_lookup(row.get("SM_SYMBOL_NAME", "")),
            _normalize_dhan_lookup(row.get("SEM_CUSTOM_SYMBOL", "")),
        }
        if query in values:
            candidates.append(row)
    if not candidates:
        raise ValueError(f"Dhan instrument master could not resolve '{raw}' for {exchange_segment}/{instrument}. Try the exact NSE trading symbol or Dhan security ID.")
    preferred = _prefer_dhan_master_row(candidates, instrument)
    security_id = str(preferred.get("SEM_SMST_SECURITY_ID") or "").strip()
    if not security_id:
        raise ValueError(f"Dhan instrument master matched '{raw}' but did not include a security ID.")
    return security_id


def find_matching_dhan_options(
    underlying: str,
    *,
    exchange_segment: str,
    instrument: str,
    expiry_date: date | str | None = None,
    strike_prices: list[float] | None = None,
    option_types: list[str] | None = None,
) -> list[dict[str, str]]:
    raw = underlying.strip()
    if not raw:
        raise ValueError("Dhan security symbol or ID is required.")
    query = _normalize_dhan_lookup(raw)
    exchange, segment_code = _dhan_master_filters(exchange_segment, instrument)
    rows = _load_dhan_master_rows()

    expiry_str = ""
    if expiry_date:
        if isinstance(expiry_date, (date, datetime)):
            expiry_str = expiry_date.strftime("%Y-%m-%d")
        else:
            expiry_str = str(expiry_date).strip()[:10]

    candidates: list[dict[str, str]] = []
    for row in rows:
        if row.get("SEM_EXM_EXCH_ID", "").upper() != exchange:
            continue
        if row.get("SEM_SEGMENT", "").upper() != segment_code:
            continue
        if row.get("SEM_INSTRUMENT_NAME", "").upper() != instrument.upper():
            continue

        trading_symbol = row.get("SEM_TRADING_SYMBOL", "")
        parts = trading_symbol.split("-")
        if not parts:
            continue
        row_underlying = _normalize_dhan_lookup(parts[0])
        if row_underlying != query:
            continue

        if expiry_str:
            row_expiry_full = row.get("SEM_EXPIRY_DATE", "").strip()
            row_expiry_date = row_expiry_full.split()[0] if row_expiry_full else ""
            if row_expiry_date != expiry_str:
                continue

        if strike_prices is not None:
            try:
                row_strike = float(row.get("SEM_STRIKE_PRICE", 0))
            except ValueError:
                continue
            if not any(abs(row_strike - sp) < 0.01 for sp in strike_prices):
                continue

        if option_types is not None:
            row_opt_type = row.get("SEM_OPTION_TYPE", "").strip().upper()
            if row_opt_type not in option_types:
                continue

        candidates.append(row)
    return candidates



def _load_dhan_master_rows() -> list[dict[str, str]]:
    if _dhan_master_cache_stale():
        DHAN_MASTER_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        try:
            with urlrequest.urlopen(DHAN_MASTER_URL, timeout=45) as response:
                raw = response.read()
        except urlerror.URLError as error:
            if not DHAN_MASTER_CACHE_PATH.exists():
                raise RuntimeError(f"Dhan instrument master download failed: {error.reason}") from error
        else:
            tmp_path = DHAN_MASTER_CACHE_PATH.with_name(f".{DHAN_MASTER_CACHE_PATH.name}.{os.getpid()}.tmp")
            tmp_path.write_bytes(raw)
            tmp_path.replace(DHAN_MASTER_CACHE_PATH)
    text = DHAN_MASTER_CACHE_PATH.read_text(encoding="utf-8", errors="replace")
    return list(csv.DictReader(text.splitlines()))


def _dhan_master_cache_stale() -> bool:
    if not DHAN_MASTER_CACHE_PATH.exists():
        return True
    try:
        age = datetime.now().timestamp() - DHAN_MASTER_CACHE_PATH.stat().st_mtime
    except OSError:
        return True
    return age > DHAN_MASTER_CACHE_MAX_AGE_SECONDS


def _dhan_master_filters(exchange_segment: str, instrument: str) -> tuple[str, str]:
    segment = exchange_segment.strip().upper()
    instrument_upper = instrument.strip().upper()
    if segment == "IDX_I" or instrument_upper == "INDEX":
        return "NSE", "I"
    if segment == "BSE_EQ":
        return "BSE", "E"
    if segment == "MCX_COMM":
        return "MCX", "M"
    if segment == "NSE_FNO" or instrument_upper in {"FUTSTK", "FUTIDX", "OPTSTK", "OPTIDX"}:
        return "NSE", "D"
    return "NSE", "E"


def _prefer_dhan_master_row(rows: list[dict[str, str]], instrument: str) -> dict[str, str]:
    instrument_upper = instrument.strip().upper()
    series_rank = {"EQ": 0, "X": 0, "A": 1}
    return sorted(
        rows,
        key=lambda row: (
            0 if row.get("SEM_INSTRUMENT_NAME", "").upper() == instrument_upper else 1,
            series_rank.get(row.get("SEM_SERIES", "").upper(), 9),
            row.get("SEM_EXPIRY_DATE") or "",
            row.get("SEM_TRADING_SYMBOL") or "",
        ),
    )[0]


def _normalize_dhan_lookup(value: str) -> str:
    normalized = value.strip().upper()
    if ":" in normalized:
        normalized = normalized.split(":", 1)[1].strip()
    if normalized.endswith(".NS") or normalized.endswith(".BO"):
        normalized = normalized[:-3]
    return " ".join(normalized.split())


def _resolve_dhan_credentials(*, access_token: str | None, client_id: str | None, use_saved_credentials: bool) -> tuple[str, str | None]:
    token = (access_token or "").strip()
    resolved_client_id = (client_id or "").strip() or None
    if token:
        return token, resolved_client_id
    if use_saved_credentials:
        credentials = _read_dhan_data_credentials(allow_missing=False)
        return str(credentials["access_token"]), (str(credentials.get("client_id")) if credentials.get("client_id") else None)
    raise ValueError("Dhan Data API access token is required. Save credentials or provide a token for this request.")


def _read_dhan_data_credentials(*, allow_missing: bool) -> dict[str, Any] | None:
    if not DHAN_DATA_CREDENTIALS_PATH.exists():
        if allow_missing:
            return None
        raise ValueError("Dhan Data API credentials are not saved yet.")
    try:
        payload = json.loads(DHAN_DATA_CREDENTIALS_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError("Saved Dhan Data API credentials are unreadable.") from error
    token = str(payload.get("access_token") or "").strip()
    if not token:
        if allow_missing:
            return None
        raise ValueError("Saved Dhan Data API access token is empty.")
    return {
        "client_id": str(payload.get("client_id") or "").strip() or None,
        "access_token": token,
        "updated_at": payload.get("updated_at"),
    }


def _normalize_dhan_interval(interval: str) -> str:
    value = str(interval).strip().lower()
    if value in {"1d", "d", "day", "daily"}:
        return "1d"
    if value in {"1m", "1"}:
        return "1"
    if value in {"5m", "5"}:
        return "5"
    if value in {"15m", "15"}:
        return "15"
    if value in {"25m", "25"}:
        return "25"
    if value in {"60m", "1h", "60"}:
        return "60"
    raise ValueError("Dhan Data API supports 1m, 5m, 15m, 25m, 60m/1h, and 1d.")


def _dhan_payload(
    *,
    security_id: str,
    exchange_segment: str,
    instrument: str,
    interval: str,
    from_date: date,
    to_date: date,
    oi: bool,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "securityId": security_id,
        "exchangeSegment": exchange_segment.strip().upper(),
        "instrument": instrument.strip().upper(),
        "oi": bool(oi),
    }
    if interval == "1d":
        payload.update(
            {
                "expiryCode": 0,
                "fromDate": from_date.isoformat(),
                "toDate": to_date.isoformat(),
            }
        )
    else:
        payload.update(
            {
                "interval": interval,
                "fromDate": f"{from_date.isoformat()} 09:15:00",
                "toDate": f"{to_date.isoformat()} 15:30:00",
            }
        )
    return payload


def _post_dhan_chart_request(payload: dict[str, Any], *, token: str, client_id: str | None, daily: bool) -> dict[str, Any]:
    endpoint = "/charts/historical" if daily else "/charts/intraday"
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "access-token": token,
    }
    if client_id:
        headers["client-id"] = client_id
    request = urlrequest.Request(
        f"{DHAN_API_BASE}{endpoint}",
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urlrequest.urlopen(request, timeout=45) as response:
            raw = response.read().decode("utf-8")
    except urlerror.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Dhan Data API failed with HTTP {error.code}: {detail}") from error
    except urlerror.URLError as error:
        raise RuntimeError(f"Dhan Data API request failed: {error.reason}") from error
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as error:
        raise RuntimeError(f"Dhan Data API returned non-JSON response: {raw[:200]}") from error
    if isinstance(payload, dict) and payload.get("status") == "failure":
        raise RuntimeError(f"Dhan Data API returned failure: {payload}")
    if not isinstance(payload, dict):
        raise RuntimeError("Dhan Data API returned an unexpected response shape.")
    return payload


def _parse_dhan_chart_response(payload: dict[str, Any], *, interval: str, security_id: str) -> list[dict[str, Any]]:
    opens = payload.get("open") or []
    highs = payload.get("high") or []
    lows = payload.get("low") or []
    closes = payload.get("close") or []
    volumes = payload.get("volume") or []
    timestamps = payload.get("timestamp") or payload.get("time") or []
    count = min(len(opens), len(highs), len(lows), len(closes), len(timestamps))
    bars: list[dict[str, Any]] = []
    for index in range(count):
        ts = _parse_dhan_timestamp(timestamps[index])
        bars.append(
            {
                "timestamp": ts.isoformat(),
                "open": float(opens[index]),
                "high": float(highs[index]),
                "low": float(lows[index]),
                "close": float(closes[index]),
                "volume": float(volumes[index]) if index < len(volumes) and volumes[index] is not None else 0.0,
                "source": f"dhan_data_api:{security_id}:{interval}",
            }
        )
    return bars


def _parse_dhan_timestamp(value: Any) -> datetime:
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value))
    raw = str(value).strip()
    if raw.isdigit():
        return datetime.fromtimestamp(float(raw))
    return datetime.fromisoformat(raw.replace("Z", "+00:00")).replace(tzinfo=None)


def _date_chunks(start: date, end: date, *, days: int):
    cursor = start
    while cursor <= end:
        chunk_end = min(end, cursor + timedelta(days=days - 1))
        yield cursor, chunk_end
        cursor = chunk_end + timedelta(days=1)


def _is_missing(value: Any) -> bool:
    try:
        return value is None or value != value
    except Exception:
        return value is None


def _parse_tv_timestamp(value: str) -> str:
    value = value.strip()
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, fmt).isoformat()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(value).isoformat()
    except ValueError:
        pass
    raise ValueError(f"Unsupported timestamp format: {value}")


def load_dataset_bars(dataset_id: str, store) -> list[dict[str, Any]]:
    dataset = store.get_dataset(dataset_id)
    if not dataset:
        raise FileNotFoundError(f"Dataset not found: {dataset_id}")
    path = Path(dataset.file_path)
    if not path.exists():
        raise FileNotFoundError(f"Dataset file not found: {path}")
    rows = json.loads(path.read_text(encoding="utf-8"))
    return sorted(rows, key=lambda b: b["timestamp"])


MINUTE_TO_TIMEFRAME = {
    1: "1m",
    3: "3m",
    5: "5m",
    15: "15m",
    30: "30m",
    45: "45m",
    60: "1h",
    120: "1h",
    180: "1h",
    240: "1h",
}


def detect_timeframe(bars: list[dict[str, Any]]) -> Timeframe:
    if len(bars) < 2:
        return "5m"
    deltas: list[int] = []
    for index in range(1, len(bars)):
        prev = datetime.fromisoformat(bars[index - 1]["timestamp"])
        curr = datetime.fromisoformat(bars[index]["timestamp"])
        delta = int((curr - prev).total_seconds() // 60)
        if delta > 0:
            deltas.append(delta)
    if not deltas:
        return "5m"
    median = sorted(deltas)[len(deltas) // 2]
    if median >= 720:
        return "1d"
    closest = min(MINUTE_TO_TIMEFRAME.keys(), key=lambda m: abs(m - median))
    return MINUTE_TO_TIMEFRAME[closest]


def fetch_quotes(symbols: list[str]) -> list[dict[str, Any]]:
    """Fetch latest price quotes for a list of symbols using the current data provider (yfinance).

    Returns a list of dicts with keys: symbol, last, change, change_percent, error.
    Source-agnostic interface: swap the internals when changing data providers.
    """
    if not symbols:
        return []
    try:
        import yfinance as yf
    except ModuleNotFoundError:
        return [{"symbol": s, "last": None, "change": None, "change_percent": None, "error": "yfinance not installed"} for s in symbols]

    results: list[dict[str, Any]] = []
    try:
        tickers = yf.Tickers(" ".join(symbols))
        for sym in symbols:
            try:
                ticker = tickers.tickers.get(sym)
                if not ticker:
                    results.append({"symbol": sym, "last": None, "change": None, "change_percent": None, "error": "Ticker not found"})
                    continue
                info = ticker.fast_info
                last_price = float(info.last_price) if hasattr(info, "last_price") and info.last_price else None
                prev_close = float(info.previous_close) if hasattr(info, "previous_close") and info.previous_close else None
                change = None
                change_pct = None
                if last_price is not None and prev_close is not None and prev_close != 0:
                    change = round(last_price - prev_close, 2)
                    change_pct = round((change / prev_close) * 100, 2)
                results.append({
                    "symbol": sym,
                    "last": last_price,
                    "change": change,
                    "change_percent": change_pct,
                    "error": None,
                })
            except Exception as e:
                results.append({"symbol": sym, "last": None, "change": None, "change_percent": None, "error": str(e)})
    except Exception as e:
        return [{"symbol": s, "last": None, "change": None, "change_percent": None, "error": str(e)} for s in symbols]
    return results


def download_dhan_rolling_option_bars(
    *,
    underlying_id: str,
    interval: str,
    strike: str,
    option_type: str,  # CE or PE
    from_date: date,
    to_date: date,
    expiry_flag: str = "WEEK",
    expiry_code: int = 1,
    access_token: str | None = None,
    client_id: str | None = None,
    use_saved_credentials: bool = True,
) -> list[dict[str, Any]]:
    token, resolved_client_id = _resolve_dhan_credentials(
        access_token=access_token,
        client_id=client_id,
        use_saved_credentials=use_saved_credentials,
    )
    
    api_option_type = "CALL" if option_type == "CE" else "PUT"
    normalized_interval = _normalize_dhan_interval(interval)
    
    chunks = list(_date_chunks(from_date, to_date, days=30))
    bars: list[dict[str, Any]] = []
    
    for chunk_start, chunk_end in chunks:
        try:
            api_interval = int(normalized_interval)
        except ValueError:
            api_interval = normalized_interval
            
        payload = {
            "exchangeSegment": "NSE_FNO",
            "interval": api_interval,
            "securityId": int(underlying_id),
            "instrument": "OPTIDX",
            "expiryFlag": expiry_flag,
            "expiryCode": expiry_code,
            "strike": strike,
            "drvOptionType": api_option_type,
            "requiredData": ["open", "high", "low", "close", "volume"],
            "fromDate": chunk_start.isoformat(),
            "toDate": chunk_end.isoformat(),
        }
        
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "access-token": token,
        }
        if resolved_client_id:
            headers["client-id"] = resolved_client_id
            
        request = urlrequest.Request(
            f"{DHAN_API_BASE}/charts/rollingoption",
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        
        import time
        time.sleep(0.15)
        
        try:
            with urlrequest.urlopen(request, timeout=45) as response:
                raw = response.read().decode("utf-8")
        except urlerror.HTTPError as error:
            detail = error.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Dhan Rolling Option API failed with HTTP {error.code}: {detail}") from error
        except urlerror.URLError as error:
            raise RuntimeError(f"Dhan Rolling Option API request failed: {error.reason}") from error
            
        try:
            res_json = json.loads(raw)
        except json.JSONDecodeError as error:
            raise RuntimeError(f"Dhan Rolling Option API returned non-JSON response: {raw[:200]}") from error
            
        if isinstance(res_json, dict) and res_json.get("status") == "failure":
            raise RuntimeError(f"Dhan Rolling Option API returned failure: {res_json}")
            
        leg_key = "ce" if option_type == "CE" else "pe"
        data_part = res_json.get("data", {}).get(leg_key, {})
        if not data_part:
            continue
            
        opens = data_part.get("open") or []
        highs = data_part.get("high") or []
        lows = data_part.get("low") or []
        closes = data_part.get("close") or []
        volumes = data_part.get("volume") or []
        timestamps = data_part.get("timestamp") or data_part.get("time") or []
        
        count = min(len(opens), len(highs), len(lows), len(closes), len(timestamps))
        for index in range(count):
            ts = _parse_dhan_timestamp(timestamps[index])
            bars.append(
                {
                    "timestamp": ts.isoformat(),
                    "open": float(opens[index]),
                    "high": float(highs[index]),
                    "low": float(lows[index]),
                    "close": float(closes[index]),
                    "volume": float(volumes[index]) if index < len(volumes) and volumes[index] is not None else 0.0,
                    "source": f"dhan_rolling_option:{underlying_id}:{strike}:{option_type}:{interval}",
                }
            )
            
    if not bars:
        raise ValueError(f"Dhan Rolling Option API returned no usable OHLC rows for strike {strike} ({option_type}).")
        
    deduped = {bar["timestamp"]: bar for bar in bars}
    return [deduped[key] for key in sorted(deduped)]

