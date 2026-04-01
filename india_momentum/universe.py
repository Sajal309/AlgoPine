from __future__ import annotations

import csv
from dataclasses import replace
from pathlib import Path

from .config import AppConfig
from .dhan_client import DhanClient
from .models import Instrument, UniverseMember


def load_reference_universe(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        return [dict(row) for row in csv.DictReader(handle)]


def resolve_universe_members(
    config: AppConfig,
    client: DhanClient,
    *,
    force_master_refresh: bool = False,
) -> list[UniverseMember]:
    reference_rows = load_reference_universe(config.universe.reference_path)
    instruments = client.load_instrument_master(
        config.paths.instrument_master_path,
        force=force_master_refresh,
    )
    lookup = _build_instrument_lookup(instruments)
    members: list[UniverseMember] = []
    for row in reference_rows:
        symbol = row["Symbol"].strip().upper()
        series = row["Series"].strip().upper()
        instrument = lookup.get((symbol, series))
        if instrument is None:
            instrument = lookup.get((symbol, "EQ"))
        if instrument is None:
            instrument = lookup.get((symbol, "*"))
        if instrument is None:
            continue
        members.append(
            UniverseMember(
                company_name=row["Company Name"].strip(),
                industry=row["Industry"].strip(),
                symbol=symbol,
                series=series,
                isin_code=row["ISIN Code"].strip(),
                security_id=instrument.security_id,
                exchange_segment=instrument.exchange_segment,
                instrument=instrument.instrument,
            )
        )
    return members


def benchmark_member(config: AppConfig) -> UniverseMember:
    return UniverseMember(
        company_name=config.dhan.benchmark_symbol,
        industry="Benchmark",
        symbol=config.dhan.benchmark_symbol,
        series="INDEX",
        isin_code="",
        security_id=config.dhan.benchmark_security_id,
        exchange_segment=config.dhan.benchmark_exchange_segment,
        instrument=config.dhan.benchmark_instrument,
    )


def _build_instrument_lookup(instruments: list[Instrument]) -> dict[tuple[str, str], Instrument]:
    lookup: dict[tuple[str, str], Instrument] = {}
    for instrument in instruments:
        if instrument.exchange_segment not in {"NSE_EQ", "IDX_I"}:
            continue
        symbol = instrument.trading_symbol.strip().upper()
        series = instrument.series.strip().upper() or "*"
        if instrument.exchange_segment == "NSE_EQ":
            lookup[(symbol, series)] = instrument
            lookup.setdefault((symbol, "*"), instrument)
        elif instrument.exchange_segment == "IDX_I" and symbol == "NIFTY":
            lookup[(symbol, "INDEX")] = instrument
    return lookup
