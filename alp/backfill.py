from __future__ import annotations

from dataclasses import asdict
from datetime import date, datetime, timedelta
from pathlib import Path
import re

from .config import AppConfig
from .dhan_market_data import DhanHistoricalClient
from .models import Candle
from .parquet_store import read_parquet, write_parquet


def chunk_dates(start: date, end: date, days_per_chunk: int) -> list[tuple[date, date]]:
    chunks: list[tuple[date, date]] = []
    cursor = start
    while cursor <= end:
        chunk_end = min(cursor + timedelta(days=days_per_chunk - 1), end)
        chunks.append((cursor, chunk_end))
        cursor = chunk_end + timedelta(days=1)
    return chunks


def backfill_spot_1m(
    config: AppConfig,
    client: DhanHistoricalClient,
    start: date,
    end: date,
) -> list[Path]:
    output_paths: list[Path] = []
    for chunk_start, chunk_end in chunk_dates(start, end, 90):
        series = client.intraday_history(
            security_id=config.dhan.underlying_security_id,
            exchange_segment=config.dhan.underlying_exchange_segment,
            instrument="INDEX",
            interval="1",
            from_date=f"{chunk_start.isoformat()} 09:15:00",
            to_date=f"{(chunk_end + timedelta(days=1)).isoformat()} 15:30:00",
        )
        rows = [
            {
                "timestamp": candle.timestamp.isoformat(),
                "open": candle.open,
                "high": candle.high,
                "low": candle.low,
                "close": candle.close,
                "volume": candle.volume,
                "source": candle.source,
            }
            for candle in series.to_candles(source="spot_1m")
        ]
        path = config.paths.parquet_root / "spot_1m" / f"{config.strategy.underlying_symbol}_{chunk_start}_{chunk_end}.parquet"
        write_parquet(path, rows)
        output_paths.append(path)
    return output_paths


def backfill_option_rolling_atm(
    config: AppConfig,
    client: DhanHistoricalClient,
    start: date,
    end: date,
    option_type: str,
) -> list[Path]:
    output_paths: list[Path] = []
    for chunk_start, chunk_end in chunk_dates(start, end, 30):
        series = client.rolling_option_history(
            security_id=config.dhan.underlying_security_id,
            interval="1",
            expiry_flag=config.strategy.expiry_flag,
            expiry_code=config.strategy.expiry_code,
            strike="ATM",
            option_type="CALL" if option_type == "CE" else "PUT",
            from_date=chunk_start.isoformat(),
            to_date=(chunk_end + timedelta(days=1)).isoformat(),
        )
        rows = []
        for index, candle in enumerate(series.to_candles(source=f"rolling_{option_type.lower()}")):
            row = {
                "timestamp": candle.timestamp.isoformat(),
                "open": candle.open,
                "high": candle.high,
                "low": candle.low,
                "close": candle.close,
                "volume": candle.volume,
            }
            for key, values in series.extra.items():
                row[key] = values[index] if index < len(values) else None
            rows.append(row)
        path = config.paths.parquet_root / "options_1m_expired" / f"{config.strategy.underlying_symbol}_{option_type}_{chunk_start}_{chunk_end}.parquet"
        write_parquet(path, rows)
        output_paths.append(path)
    return output_paths


def load_candles_from_parquet(paths: list[Path], source: str) -> list[Candle]:
    rows: list[dict] = []
    for path in paths:
        if path.exists():
            rows.extend(read_parquet(path))
    deduped_rows: dict[str, dict] = {}
    for row in rows:
        deduped_rows[str(row["timestamp"])] = row
    rows = sorted(deduped_rows.values(), key=lambda row: row["timestamp"])
    return [
        Candle(
            timestamp=datetime.fromisoformat(row["timestamp"]),
            open=float(row["open"]),
            high=float(row["high"]),
            low=float(row["low"]),
            close=float(row["close"]),
            volume=float(row.get("volume", 0.0)),
            source=source,
        )
        for row in rows
    ]


DATE_RANGE_PATTERN = re.compile(r".*_(\d{4}-\d{2}-\d{2})_(\d{4}-\d{2}-\d{2})\.parquet$")


def cached_paths_for_range(root: Path, prefix: str, start: date, end: date) -> list[Path]:
    matches: list[Path] = []
    for path in sorted(root.glob(f"{prefix}_*.parquet")):
        matched = DATE_RANGE_PATTERN.match(path.name)
        if not matched:
            continue
        file_start = date.fromisoformat(matched.group(1))
        file_end = date.fromisoformat(matched.group(2))
        if file_end < start or file_start > end:
            continue
        matches.append(path)
    return matches
