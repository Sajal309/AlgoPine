from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any
import os


ROOT_DIR = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT_DIR / ".env"


def _read_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        raw = line.strip()
        if not raw or raw.startswith("#") or "=" not in raw:
            continue
        key, value = raw.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def _env(name: str, default: str, env_map: dict[str, str]) -> str:
    return os.getenv(name, env_map.get(name, default))


def _as_bool(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True, slots=True)
class Settings:
    root_dir: Path
    runtime_dir: Path
    logs_dir: Path
    exports_dir: Path
    screenshots_dir: Path
    artifacts_dir: Path
    browser_profiles_dir: Path
    app_host: str
    app_port: int
    frontend_origin: str
    database_url: str
    chartink_webhook_secret: str
    tradingview_webhook_secret: str
    dhan_webhook_url: str
    dhan_webhook_secret: str
    cloudflare_tunnel_token: str
    paper_trading: bool
    enforce_market_hours: bool
    max_open_positions: int
    max_positions_per_track: int
    max_risk_per_trade_pct: float
    reentry_cooldown_minutes: int
    market_open_time: str
    market_close_time: str

    @property
    def market_open_hhmm(self) -> tuple[int, int]:
        hour, minute = self.market_open_time.split(":", 1)
        return int(hour), int(minute)

    @property
    def market_close_hhmm(self) -> tuple[int, int]:
        hour, minute = self.market_close_time.split(":", 1)
        return int(hour), int(minute)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    env_map = _read_env_file(ENV_FILE)
    runtime_dir = ROOT_DIR / "runtime"
    return Settings(
        root_dir=ROOT_DIR,
        runtime_dir=runtime_dir,
        logs_dir=runtime_dir / "logs",
        exports_dir=runtime_dir / "exports",
        screenshots_dir=runtime_dir / "screenshots",
        artifacts_dir=runtime_dir / "artifacts",
        browser_profiles_dir=runtime_dir / "browser_profiles",
        app_host=_env("APP_HOST", "127.0.0.1", env_map),
        app_port=int(_env("APP_PORT", "8010", env_map)),
        frontend_origin=_env("FRONTEND_ORIGIN", "http://127.0.0.1:5179", env_map),
        database_url=_env("DATABASE_URL", f"sqlite:///{runtime_dir / 'app.db'}", env_map),
        chartink_webhook_secret=_env("CHARTINK_WEBHOOK_SECRET", "", env_map),
        tradingview_webhook_secret=_env("TRADINGVIEW_WEBHOOK_SECRET", "", env_map),
        dhan_webhook_url=_env("DHAN_WEBHOOK_URL", "", env_map),
        dhan_webhook_secret=_env("DHAN_WEBHOOK_SECRET", "", env_map),
        cloudflare_tunnel_token=_env("CLOUDFLARE_TUNNEL_TOKEN", "", env_map),
        paper_trading=_as_bool(_env("PAPER_TRADING", "true", env_map)),
        enforce_market_hours=_as_bool(_env("ENFORCE_MARKET_HOURS", "true", env_map)),
        max_open_positions=int(_env("MAX_OPEN_POSITIONS", "8", env_map)),
        max_positions_per_track=int(_env("MAX_POSITIONS_PER_TRACK", "4", env_map)),
        max_risk_per_trade_pct=float(_env("MAX_RISK_PER_TRADE_PCT", "1.0", env_map)),
        reentry_cooldown_minutes=int(_env("REENTRY_COOLDOWN_MINUTES", "120", env_map)),
        market_open_time=_env("MARKET_OPEN_TIME", "09:15", env_map),
        market_close_time=_env("MARKET_CLOSE_TIME", "15:30", env_map),
    )


def reset_settings_cache() -> None:
    get_settings.cache_clear()


def settings_dict(settings: Settings) -> dict[str, Any]:
    return {
        "app_host": settings.app_host,
        "app_port": settings.app_port,
        "frontend_origin": settings.frontend_origin,
        "database_url": settings.database_url,
        "paper_trading": settings.paper_trading,
        "enforce_market_hours": settings.enforce_market_hours,
        "max_open_positions": settings.max_open_positions,
        "max_positions_per_track": settings.max_positions_per_track,
        "max_risk_per_trade_pct": settings.max_risk_per_trade_pct,
        "reentry_cooldown_minutes": settings.reentry_cooldown_minutes,
    }
