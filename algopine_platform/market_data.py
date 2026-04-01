from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
import json
from pathlib import Path
from typing import Any

from alp.backfill import cached_paths_for_range
from alp.parquet_store import read_parquet

from .models import InstrumentSummary, Segment, Timeframe


ROOT = Path("/Users/sajal/Documents/AlgoPine")
INDEX_ROOT = ROOT / "data/parquet/spot_1m"
OPTIONS_ROOT = ROOT / "data/parquet/options_1m_expired"
EQUITY_INTRADAY_ROOT = ROOT / "data/india_momentum/parquet/intraday"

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
    if segment == "EQUITY":
        path = EQUITY_INTRADAY_ROOT / f"{symbol}.parquet"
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
