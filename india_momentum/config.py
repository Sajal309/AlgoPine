from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from datetime import time
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .models import SessionWindow


def _env_bool(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _path_or_none(value: Any) -> Path | None:
    if not value:
        return None
    return Path(str(value))


def _listify(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, (list, tuple)):
        return tuple(str(item).strip() for item in value if str(item).strip())
    return tuple(item.strip() for item in str(value).split(",") if item.strip())


def parse_session_window(value: str) -> SessionWindow:
    start_raw, end_raw = value.split("-", maxsplit=1)
    return SessionWindow(
        start=time(hour=int(start_raw[:2]), minute=int(start_raw[2:])),
        end=time(hour=int(end_raw[:2]), minute=int(end_raw[2:])),
    )


@dataclass(frozen=True)
class DhanConfig:
    client_id: str = ""
    access_token: str = ""
    access_token_path: Path | None = None
    api_base_url: str = "https://api.dhan.co/v2"
    market_feed_url: str = "wss://api-feed.dhan.co"
    master_csv_url: str = "https://images.dhan.co/api-data/api-scrip-master.csv"
    benchmark_symbol: str = "NIFTY"
    benchmark_security_id: str = "13"
    benchmark_exchange_segment: str = "IDX_I"
    benchmark_instrument: str = "INDEX"
    ca_bundle_path: Path | None = None
    allow_insecure_ssl: bool = False


@dataclass(frozen=True)
class UniverseConfig:
    reference_path: Path
    min_close: float = 100.0
    min_median_traded_value: float = 100_000_000.0
    exclusions: tuple[str, ...] = ()


@dataclass(frozen=True)
class ScannerConfig:
    top_n: int = 30
    rs_short_lookback: int = 20
    rs_long_lookback: int = 60
    relative_volume_window: int = 20
    price_near_high_pct: float = 0.03
    ema_compression_pct: float = 0.0125
    potent_day_return: float = 0.04
    potent_day_close_location: float = 0.75
    potent_day_volume_multiple: float = 1.5


@dataclass(frozen=True)
class RiskConfig:
    account_equity: float = 1_000_000.0
    risk_per_trade_pct: float = 0.5
    max_positions: int = 5
    max_new_positions_per_day: int = 3
    gross_exposure_cap_pct: float = 35.0
    sector_exposure_cap_pct: float = 12.0
    min_risk_utilization_pct: float = 35.0
    stop_width_cap_pct: float = 4.0
    partial_take_profit_r: float = 3.0
    partial_take_profit_fraction: float = 0.25


@dataclass(frozen=True)
class CostConfig:
    brokerage_pct: float = 0.0
    stt_buy_pct: float = 0.1
    stt_sell_pct: float = 0.1
    exchange_txn_pct: float = 0.00297
    sebi_turnover_pct: float = 0.0001
    stamp_duty_buy_pct: float = 0.015
    gst_pct: float = 18.0


@dataclass(frozen=True)
class RuntimeConfig:
    mode: str = "paper"
    scan_time: str = "18:00"
    orb_window: SessionWindow = field(default_factory=lambda: parse_session_window("0915-0930"))
    entry_window: SessionWindow = field(default_factory=lambda: parse_session_window("0930-1030"))
    force_exit_time: str = "15:20"
    paper_force_close_end_of_day: bool = False
    watchlist_symbols: tuple[str, ...] = ()
    persist_signals: bool = True
    timezone: str = "Asia/Kolkata"


@dataclass(frozen=True)
class PathConfig:
    root: Path
    reference_root: Path
    reference_path: Path
    instrument_master_path: Path
    sqlite_path: Path
    daily_parquet_root: Path
    intraday_parquet_root: Path
    scan_output_root: Path
    backtest_output_root: Path
    paper_output_root: Path
    logs_root: Path


@dataclass(frozen=True)
class AppConfig:
    dhan: DhanConfig
    universe: UniverseConfig
    scanner: ScannerConfig
    risk: RiskConfig
    costs: CostConfig
    runtime: RuntimeConfig
    paths: PathConfig

    @property
    def timezone(self) -> ZoneInfo:
        return ZoneInfo(self.runtime.timezone)


def load_config(path: Path | None = None) -> AppConfig:
    file_data: dict[str, Any] = {}
    if path:
        with path.open("rb") as handle:
            file_data = tomllib.load(handle)

    root = Path(
        file_data.get("paths", {}).get(
            "root",
            os.environ.get("INDIA_MOMENTUM_ROOT", "/Users/sajal/Documents/AlgoPine"),
        )
    )
    reference_root = Path(file_data.get("paths", {}).get("reference_root", root / "data/india_momentum/reference"))
    reference_path = Path(
        file_data.get("paths", {}).get("reference_path", reference_root / "nifty500.csv")
    )
    instrument_master_path = Path(
        file_data.get("paths", {}).get("instrument_master_path", reference_root / "dhan_instrument_master.csv")
    )
    sqlite_path = Path(
        file_data.get("paths", {}).get("sqlite_path", root / "data/india_momentum/sqlite/engine.db")
    )
    daily_parquet_root = Path(
        file_data.get("paths", {}).get("daily_parquet_root", root / "data/india_momentum/parquet/daily")
    )
    intraday_parquet_root = Path(
        file_data.get("paths", {}).get("intraday_parquet_root", root / "data/india_momentum/parquet/intraday")
    )
    scan_output_root = Path(
        file_data.get("paths", {}).get("scan_output_root", root / "output/india_momentum/scans")
    )
    backtest_output_root = Path(
        file_data.get("paths", {}).get("backtest_output_root", root / "output/india_momentum/backtests")
    )
    paper_output_root = Path(
        file_data.get("paths", {}).get("paper_output_root", root / "output/india_momentum/paper")
    )
    logs_root = Path(
        file_data.get("paths", {}).get("logs_root", root / "logs/india_momentum")
    )

    dhan_section = file_data.get("dhan", {})
    universe_section = file_data.get("universe", {})
    scanner_section = file_data.get("scanner", {})
    risk_section = file_data.get("risk", {})
    cost_section = file_data.get("costs", {})
    runtime_section = file_data.get("runtime", {})

    dhan = DhanConfig(
        client_id=str(dhan_section.get("client_id", os.environ.get("DHAN_CLIENT_ID", ""))),
        access_token=str(dhan_section.get("access_token", os.environ.get("DHAN_ACCESS_TOKEN", ""))),
        access_token_path=_path_or_none(
            dhan_section.get("access_token_path", os.environ.get("DHAN_ACCESS_TOKEN_PATH"))
        ),
        api_base_url=str(dhan_section.get("api_base_url", "https://api.dhan.co/v2")),
        market_feed_url=str(dhan_section.get("market_feed_url", "wss://api-feed.dhan.co")),
        master_csv_url=str(
            dhan_section.get("master_csv_url", "https://images.dhan.co/api-data/api-scrip-master.csv")
        ),
        benchmark_symbol=str(dhan_section.get("benchmark_symbol", "NIFTY")),
        benchmark_security_id=str(dhan_section.get("benchmark_security_id", "13")),
        benchmark_exchange_segment=str(dhan_section.get("benchmark_exchange_segment", "IDX_I")),
        benchmark_instrument=str(dhan_section.get("benchmark_instrument", "INDEX")),
        ca_bundle_path=_path_or_none(dhan_section.get("ca_bundle_path", os.environ.get("SSL_CERT_FILE"))),
        allow_insecure_ssl=bool(
            dhan_section.get("allow_insecure_ssl", _env_bool("INDIA_MOMENTUM_ALLOW_INSECURE_SSL", False))
        ),
    )
    universe = UniverseConfig(
        reference_path=reference_path,
        min_close=float(universe_section.get("min_close", 100.0)),
        min_median_traded_value=float(
            universe_section.get("min_median_traded_value", 100_000_000.0)
        ),
        exclusions=_listify(universe_section.get("exclusions")),
    )
    scanner = ScannerConfig(
        top_n=int(scanner_section.get("top_n", 30)),
        rs_short_lookback=int(scanner_section.get("rs_short_lookback", 20)),
        rs_long_lookback=int(scanner_section.get("rs_long_lookback", 60)),
        relative_volume_window=int(scanner_section.get("relative_volume_window", 20)),
        price_near_high_pct=float(scanner_section.get("price_near_high_pct", 0.03)),
        ema_compression_pct=float(scanner_section.get("ema_compression_pct", 0.0125)),
        potent_day_return=float(scanner_section.get("potent_day_return", 0.04)),
        potent_day_close_location=float(scanner_section.get("potent_day_close_location", 0.75)),
        potent_day_volume_multiple=float(scanner_section.get("potent_day_volume_multiple", 1.5)),
    )
    risk = RiskConfig(
        account_equity=float(risk_section.get("account_equity", 1_000_000.0)),
        risk_per_trade_pct=float(risk_section.get("risk_per_trade_pct", 0.5)),
        max_positions=int(risk_section.get("max_positions", 5)),
        max_new_positions_per_day=int(risk_section.get("max_new_positions_per_day", 3)),
        gross_exposure_cap_pct=float(risk_section.get("gross_exposure_cap_pct", 35.0)),
        sector_exposure_cap_pct=float(risk_section.get("sector_exposure_cap_pct", 12.0)),
        min_risk_utilization_pct=float(risk_section.get("min_risk_utilization_pct", 35.0)),
        stop_width_cap_pct=float(risk_section.get("stop_width_cap_pct", 4.0)),
        partial_take_profit_r=float(risk_section.get("partial_take_profit_r", 3.0)),
        partial_take_profit_fraction=float(risk_section.get("partial_take_profit_fraction", 0.25)),
    )
    costs = CostConfig(
        brokerage_pct=float(cost_section.get("brokerage_pct", 0.0)),
        stt_buy_pct=float(cost_section.get("stt_buy_pct", 0.1)),
        stt_sell_pct=float(cost_section.get("stt_sell_pct", 0.1)),
        exchange_txn_pct=float(cost_section.get("exchange_txn_pct", 0.00297)),
        sebi_turnover_pct=float(cost_section.get("sebi_turnover_pct", 0.0001)),
        stamp_duty_buy_pct=float(cost_section.get("stamp_duty_buy_pct", 0.015)),
        gst_pct=float(cost_section.get("gst_pct", 18.0)),
    )
    runtime = RuntimeConfig(
        mode=str(runtime_section.get("mode", "paper")).lower(),
        scan_time=str(runtime_section.get("scan_time", "18:00")),
        orb_window=parse_session_window(str(runtime_section.get("orb_window", "0915-0930"))),
        entry_window=parse_session_window(str(runtime_section.get("entry_window", "0930-1030"))),
        force_exit_time=str(runtime_section.get("force_exit_time", "15:20")),
        paper_force_close_end_of_day=bool(runtime_section.get("paper_force_close_end_of_day", False)),
        watchlist_symbols=_listify(runtime_section.get("watchlist_symbols")),
        persist_signals=bool(runtime_section.get("persist_signals", True)),
        timezone=str(runtime_section.get("timezone", "Asia/Kolkata")),
    )
    paths = PathConfig(
        root=root,
        reference_root=reference_root,
        reference_path=reference_path,
        instrument_master_path=instrument_master_path,
        sqlite_path=sqlite_path,
        daily_parquet_root=daily_parquet_root,
        intraday_parquet_root=intraday_parquet_root,
        scan_output_root=scan_output_root,
        backtest_output_root=backtest_output_root,
        paper_output_root=paper_output_root,
        logs_root=logs_root,
    )
    return AppConfig(
        dhan=dhan,
        universe=universe,
        scanner=scanner,
        risk=risk,
        costs=costs,
        runtime=runtime,
        paths=paths,
    )
