from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
import json

try:  # pragma: no cover - exercised indirectly in environments with pyarrow
    import pyarrow as pa
    import pyarrow.parquet as pq
except ModuleNotFoundError:  # pragma: no cover - fallback path is covered in tests
    pa = None
    pq = None

from .config import AppConfig
from .dhan_client import DhanClient
from .models import Candle, UniverseMember
from .scanner import next_trading_date, scan_universe, trading_dates
from .universe import benchmark_member, resolve_universe_members


def daily_file_path(root: Path, symbol: str) -> Path:
    return root / f"{symbol}.parquet"


def intraday_file_path(root: Path, symbol: str) -> Path:
    return root / f"{symbol}.parquet"


def load_parquet_candles(path: Path, symbol: str) -> list[Candle]:
    if not path.exists():
        return []
    if pq is None:
        rows = json.loads(path.read_text(encoding="utf-8"))
    else:
        table = pq.read_table(path)
        rows = table.to_pylist()
    candles = [
        Candle(
            timestamp=datetime.fromisoformat(str(row["timestamp"])),
            open=float(row["open"]),
            high=float(row["high"]),
            low=float(row["low"]),
            close=float(row["close"]),
            volume=float(row["volume"]),
            symbol=str(row.get("symbol") or symbol),
            source=str(row.get("source") or ""),
        )
        for row in rows
    ]
    candles.sort(key=lambda candle: candle.timestamp)
    return candles


def write_parquet_candles(path: Path, candles: list[Candle]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    unique = {candle.timestamp: candle for candle in candles}
    ordered = [unique[key] for key in sorted(unique)]
    payload = [
        {
            "timestamp": candle.timestamp.isoformat(),
            "open": candle.open,
            "high": candle.high,
            "low": candle.low,
            "close": candle.close,
            "volume": candle.volume,
            "symbol": candle.symbol,
            "source": candle.source,
        }
        for candle in ordered
    ]
    if pa is None or pq is None:
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    else:
        table = pa.Table.from_pylist(payload)
        pq.write_table(table, path)
    return path


def backfill_daily(
    config: AppConfig,
    client: DhanClient,
    start: date,
    end: date,
    *,
    force_master_refresh: bool = False,
) -> list[Path]:
    members = resolve_universe_members(config, client, force_master_refresh=force_master_refresh)
    benchmark = benchmark_member(config)
    paths: list[Path] = []
    for member in [*members, benchmark]:
        candles = client.daily_history(
            member.security_id,
            member.exchange_segment,
            member.instrument,
            start.isoformat(),
            end.isoformat(),
        )
        normalized = [_relabel(candle, member.symbol) for candle in candles]
        path = daily_file_path(config.paths.daily_parquet_root, member.symbol)
        existing = load_parquet_candles(path, member.symbol)
        write_parquet_candles(path, [*existing, *normalized])
        paths.append(path)
    return paths


def backfill_intraday(
    config: AppConfig,
    client: DhanClient,
    start: date,
    end: date,
) -> list[Path]:
    members = resolve_universe_members(config, client)
    benchmark = benchmark_member(config)
    daily_bars_by_symbol, benchmark_bars = load_daily_dataset(
        config,
        client,
        members,
        benchmark,
        end,
    )
    symbols_to_fetch = set(config.runtime.watchlist_symbols)
    benchmark_trade_dates = trading_dates(benchmark_bars)
    for scan_date in benchmark_trade_dates:
        execution_date = next_trading_date(benchmark_bars, scan_date)
        if execution_date is None or not (start <= execution_date <= end):
            continue
        _, candidates = scan_universe(config, members, daily_bars_by_symbol, benchmark_bars, scan_date, execution_date)
        symbols_to_fetch.update(candidate.symbol for candidate in candidates)
    lookup = {member.symbol: member for member in members}
    paths: list[Path] = []
    for symbol in sorted(symbols_to_fetch):
        member = lookup.get(symbol)
        if member is None:
            continue
        candles = client.intraday_history(
            member.security_id,
            member.exchange_segment,
            member.instrument,
            start.isoformat(),
            end.isoformat(),
        )
        normalized = [_relabel(candle, member.symbol) for candle in candles]
        path = intraday_file_path(config.paths.intraday_parquet_root, member.symbol)
        existing = load_parquet_candles(path, member.symbol)
        write_parquet_candles(path, [*existing, *normalized])
        paths.append(path)
    return paths


def load_daily_dataset(
    config: AppConfig,
    client: DhanClient | None,
    members: list[UniverseMember],
    benchmark: UniverseMember,
    through_date: date,
) -> tuple[dict[str, list[Candle]], list[Candle]]:
    lookback_start = through_date - timedelta(days=220)
    daily_bars_by_symbol: dict[str, list[Candle]] = {}
    for member in members:
        path = daily_file_path(config.paths.daily_parquet_root, member.symbol)
        candles = load_parquet_candles(path, member.symbol)
        candles = [bar for bar in candles if bar.trade_date <= through_date]
        if _daily_history_insufficient(candles, through_date) and client is not None:
            fetched = client.daily_history(
                member.security_id,
                member.exchange_segment,
                member.instrument,
                lookback_start.isoformat(),
                through_date.isoformat(),
            )
            candles = [*candles, *[_relabel(candle, member.symbol) for candle in fetched]]
            write_parquet_candles(path, candles)
            candles = load_parquet_candles(path, member.symbol)
        daily_bars_by_symbol[member.symbol] = [bar for bar in candles if bar.trade_date <= through_date]
    benchmark_path = daily_file_path(config.paths.daily_parquet_root, benchmark.symbol)
    benchmark_bars = load_parquet_candles(benchmark_path, benchmark.symbol)
    benchmark_bars = [bar for bar in benchmark_bars if bar.trade_date <= through_date]
    if _daily_history_insufficient(benchmark_bars, through_date, minimum_bars=60) and client is not None:
        fetched = client.daily_history(
            benchmark.security_id,
            benchmark.exchange_segment,
            benchmark.instrument,
            lookback_start.isoformat(),
            through_date.isoformat(),
        )
        benchmark_bars = [*benchmark_bars, *[_relabel(candle, benchmark.symbol) for candle in fetched]]
        write_parquet_candles(benchmark_path, benchmark_bars)
        benchmark_bars = load_parquet_candles(benchmark_path, benchmark.symbol)
        benchmark_bars = [bar for bar in benchmark_bars if bar.trade_date <= through_date]
    return daily_bars_by_symbol, benchmark_bars


def load_intraday_dataset(
    config: AppConfig,
    client: DhanClient | None,
    members_by_symbol: dict[str, UniverseMember],
    symbols: list[str],
    start: date,
    end: date,
) -> dict[str, dict[date, list[Candle]]]:
    dataset: dict[str, dict[date, list[Candle]]] = {}
    for symbol in symbols:
        path = intraday_file_path(config.paths.intraday_parquet_root, symbol)
        candles = load_parquet_candles(path, symbol)
        filtered = [bar for bar in candles if start <= bar.trade_date <= end]
        member = members_by_symbol.get(symbol)
        available_dates = {bar.trade_date for bar in filtered}
        needed_dates = set(_date_range(start, end))
        if member is not None and available_dates != needed_dates and client is not None:
            fetched = client.intraday_history(
                member.security_id,
                member.exchange_segment,
                member.instrument,
                start.isoformat(),
                end.isoformat(),
            )
            filtered = [*filtered, *[_relabel(candle, symbol) for candle in fetched]]
            write_parquet_candles(path, [*candles, *[_relabel(candle, symbol) for candle in fetched]])
        grouped: dict[date, list[Candle]] = defaultdict(list)
        for candle in filtered:
            grouped[candle.trade_date].append(candle)
        for items in grouped.values():
            items.sort(key=lambda candle: candle.timestamp)
        dataset[symbol] = grouped
    return dataset


def _daily_history_insufficient(candles: list[Candle], through_date: date, minimum_bars: int = 70) -> bool:
    return len([bar for bar in candles if bar.trade_date <= through_date]) < minimum_bars


def _relabel(candle: Candle, symbol: str) -> Candle:
    return Candle(
        timestamp=candle.timestamp,
        open=candle.open,
        high=candle.high,
        low=candle.low,
        close=candle.close,
        volume=candle.volume,
        symbol=symbol,
        source=candle.source,
    )


def _date_range(start: date, end: date) -> list[date]:
    values: list[date] = []
    cursor = start
    while cursor <= end:
        values.append(cursor)
        cursor += timedelta(days=1)
    return values
