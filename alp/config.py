from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from datetime import time
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .models import RuntimeMode, SessionWindow


def _env_bool(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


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
    pin: str = ""
    totp: str = ""
    api_key: str = ""
    api_secret: str = ""
    api_base_url: str = "https://api.dhan.co/v2"
    auth_base_url: str = "https://auth.dhan.co"
    market_feed_url: str = "wss://api-feed.dhan.co"
    ca_bundle_path: Path | None = None
    allow_insecure_ssl: bool = False
    underlying_security_id: str = ""
    underlying_exchange_segment: str = "IDX_I"
    option_exchange_segment: str = "NSE_FNO"
    option_instrument: str = "OPTIDX"
    market_feed_request_code: int = 15


@dataclass(frozen=True)
class StrategyConfig:
    enable_long: bool = True
    enable_short: bool = True
    enable_fib_s1: bool = False
    enable_fib_s2: bool = False
    enable_fib_s3: bool = False
    enable_fib_center: bool = True
    enable_fib_r1: bool = True
    enable_fib_r2: bool = False
    enable_fib_r3: bool = False
    session_morning: SessionWindow = field(default_factory=lambda: parse_session_window("1100-1200"))
    session_afternoon: SessionWindow = field(default_factory=lambda: parse_session_window("1300-1430"))
    eod_hour: int = 15
    eod_minute: int = 15
    max_pivot_vwap_gap_pct: float = 0.25
    atr_length: int = 10
    initial_atr_mult: float = 1.0
    trail_atr_mult: float = 1.0
    max_trades_per_session: int = 1
    enable_fib_gap_filter: bool = True
    min_fib_gap_points: float = 100.0
    max_fib_gap_points: float = 275.0
    underlying_symbol: str = "BANKNIFTY"
    order_quantity: int = 1
    atm_strike_step: int = 100
    expiry_flag: str = "WEEK"
    expiry_code: int = 1
    timezone: str = "Asia/Kolkata"


@dataclass(frozen=True)
class RuntimeConfig:
    mode: RuntimeMode = "paper"
    capture_live_ticks: bool = False
    persist_signals: bool = True
    poll_interval_seconds: float = 1.0


@dataclass(frozen=True)
class PathConfig:
    root: Path = Path("/Users/sajal/Documents/AlgoPine")
    sqlite_path: Path = Path("/Users/sajal/Documents/AlgoPine/data/sqlite/engine.db")
    parquet_root: Path = Path("/Users/sajal/Documents/AlgoPine/data/parquet")
    output_root: Path = Path("/Users/sajal/Documents/AlgoPine/output/backtests")
    logs_root: Path = Path("/Users/sajal/Documents/AlgoPine/logs")


@dataclass(frozen=True)
class AppConfig:
    dhan: DhanConfig = field(default_factory=DhanConfig)
    strategy: StrategyConfig = field(default_factory=StrategyConfig)
    runtime: RuntimeConfig = field(default_factory=RuntimeConfig)
    paths: PathConfig = field(default_factory=PathConfig)

    @property
    def timezone(self) -> ZoneInfo:
        return ZoneInfo(self.strategy.timezone)


def load_config(path: Path | None = None) -> AppConfig:
    file_data: dict[str, Any] = {}
    if path:
        with path.open("rb") as handle:
            file_data = tomllib.load(handle)

    dhan_section = file_data.get("dhan", {})
    strategy_section = file_data.get("strategy", {})
    runtime_section = file_data.get("runtime", {})
    path_section = file_data.get("paths", {})

    dhan = DhanConfig(
        client_id=str(dhan_section.get("client_id", os.environ.get("DHAN_CLIENT_ID", ""))),
        access_token=str(dhan_section.get("access_token", os.environ.get("DHAN_ACCESS_TOKEN", ""))),
        access_token_path=_path_or_none(
            dhan_section.get("access_token_path", os.environ.get("DHAN_ACCESS_TOKEN_PATH"))
        ),
        pin=str(dhan_section.get("pin", os.environ.get("DHAN_PIN", ""))),
        totp=str(dhan_section.get("totp", os.environ.get("DHAN_TOTP", ""))),
        api_key=str(dhan_section.get("api_key", os.environ.get("DHAN_API_KEY", ""))),
        api_secret=str(dhan_section.get("api_secret", os.environ.get("DHAN_API_SECRET", ""))),
        api_base_url=str(dhan_section.get("api_base_url", "https://api.dhan.co/v2")),
        auth_base_url=str(dhan_section.get("auth_base_url", "https://auth.dhan.co")),
        market_feed_url=str(dhan_section.get("market_feed_url", "wss://api-feed.dhan.co")),
        ca_bundle_path=_path_or_none(dhan_section.get("ca_bundle_path", os.environ.get("SSL_CERT_FILE"))),
        allow_insecure_ssl=bool(dhan_section.get("allow_insecure_ssl", _env_bool("ALP_ALLOW_INSECURE_SSL", False))),
        underlying_security_id=str(
            dhan_section.get("underlying_security_id", os.environ.get("DHAN_UNDERLYING_SECURITY_ID", ""))
        ),
        underlying_exchange_segment=str(dhan_section.get("underlying_exchange_segment", "IDX_I")),
        option_exchange_segment=str(dhan_section.get("option_exchange_segment", "NSE_FNO")),
        option_instrument=str(dhan_section.get("option_instrument", "OPTIDX")),
        market_feed_request_code=int(dhan_section.get("market_feed_request_code", 15)),
    )
    strategy = StrategyConfig(
        enable_long=bool(strategy_section.get("enable_long", True)),
        enable_short=bool(strategy_section.get("enable_short", True)),
        enable_fib_s1=bool(strategy_section.get("enable_fib_s1", False)),
        enable_fib_s2=bool(strategy_section.get("enable_fib_s2", False)),
        enable_fib_s3=bool(strategy_section.get("enable_fib_s3", False)),
        enable_fib_center=bool(strategy_section.get("enable_fib_center", True)),
        enable_fib_r1=bool(strategy_section.get("enable_fib_r1", True)),
        enable_fib_r2=bool(strategy_section.get("enable_fib_r2", False)),
        enable_fib_r3=bool(strategy_section.get("enable_fib_r3", False)),
        session_morning=parse_session_window(str(strategy_section.get("session_morning", "1100-1200"))),
        session_afternoon=parse_session_window(str(strategy_section.get("session_afternoon", "1300-1430"))),
        eod_hour=int(strategy_section.get("eod_hour", 15)),
        eod_minute=int(strategy_section.get("eod_minute", 15)),
        max_pivot_vwap_gap_pct=float(strategy_section.get("max_pivot_vwap_gap_pct", 0.25)),
        atr_length=int(strategy_section.get("atr_length", 10)),
        initial_atr_mult=float(strategy_section.get("initial_atr_mult", 1.0)),
        trail_atr_mult=float(strategy_section.get("trail_atr_mult", 1.0)),
        max_trades_per_session=int(strategy_section.get("max_trades_per_session", 1)),
        enable_fib_gap_filter=bool(strategy_section.get("enable_fib_gap_filter", True)),
        min_fib_gap_points=float(strategy_section.get("min_fib_gap_points", 100.0)),
        max_fib_gap_points=float(strategy_section.get("max_fib_gap_points", 275.0)),
        underlying_symbol=str(strategy_section.get("underlying_symbol", "BANKNIFTY")),
        order_quantity=int(strategy_section.get("order_quantity", 1)),
        atm_strike_step=int(strategy_section.get("atm_strike_step", 100)),
        expiry_flag=str(strategy_section.get("expiry_flag", "WEEK")),
        expiry_code=int(strategy_section.get("expiry_code", 1)),
        timezone=str(strategy_section.get("timezone", "Asia/Kolkata")),
    )
    runtime = RuntimeConfig(
        mode=str(runtime_section.get("mode", os.environ.get("ALP_MODE", "paper"))).lower(),  # type: ignore[arg-type]
        capture_live_ticks=bool(runtime_section.get("capture_live_ticks", _env_bool("ALP_CAPTURE_TICKS", False))),
        persist_signals=bool(runtime_section.get("persist_signals", True)),
        poll_interval_seconds=float(runtime_section.get("poll_interval_seconds", 1.0)),
    )
    root = Path(path_section.get("root", "/Users/sajal/Documents/AlgoPine"))
    paths = PathConfig(
        root=root,
        sqlite_path=Path(path_section.get("sqlite_path", root / "data/sqlite/engine.db")),
        parquet_root=Path(path_section.get("parquet_root", root / "data/parquet")),
        output_root=Path(path_section.get("output_root", root / "output/backtests")),
        logs_root=Path(path_section.get("logs_root", root / "logs")),
    )
    return AppConfig(dhan=dhan, strategy=strategy, runtime=runtime, paths=paths)


def _path_or_none(value: Any) -> Path | None:
    if not value:
        return None
    return Path(str(value))
