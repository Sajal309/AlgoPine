from __future__ import annotations

import json
import os
import signal
import subprocess
import urllib.parse
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from .models import IndicatorRecord, TradingViewIndicatorSearchResult, TradingViewSessionStatus

DATA_DIR = Path("/Users/sajal/Documents/AlgoPine/data/tradingview")
PROFILE_DIR = DATA_DIR / "profile"
STATE_FILE = DATA_DIR / "session.json"

BUILTIN_INDICATORS = [
    ("ema", "EMA", "tradingview_builtin"),
    ("sma", "SMA", "tradingview_builtin"),
    ("vwap", "VWAP", "tradingview_builtin"),
    ("rsi", "RSI", "tradingview_builtin"),
    ("macd", "MACD", "tradingview_builtin"),
    ("bollinger-bands", "Bollinger Bands", "tradingview_builtin"),
    ("supertrend", "Supertrend", "tradingview_builtin"),
    ("ichimoku-cloud", "Ichimoku Cloud", "tradingview_builtin"),
]


@dataclass
class BrowserTarget:
    name: str
    command: list[str]


def build_tradingview_chart_url(symbol: str, timeframe: str) -> str:
    safe_symbol = urllib.parse.quote(f"NSE:{symbol}", safe="")
    interval = timeframe.replace("m", "")
    if timeframe == "1h":
        interval = "60"
    elif timeframe == "1d":
        interval = "D"
    return f"https://www.tradingview.com/chart/?symbol={safe_symbol}&interval={interval}"


def build_tradingview_widget_url(symbol: str, timeframe: str) -> str:
    interval = timeframe.replace("m", "")
    if timeframe == "1h":
        interval = "60"
    elif timeframe == "1d":
        interval = "D"
    params = urllib.parse.urlencode(
        {
            "symbol": f"NSE:{symbol}",
            "interval": interval,
            "theme": "dark",
            "style": "1",
            "timezone": "Asia/Kolkata",
            "studies": "[]",
            "hide_side_toolbar": "1",
            "withdateranges": "1",
        }
    )
    return f"https://s.tradingview.com/widgetembed/?{params}"


def _candidate_browsers(url: str) -> list[BrowserTarget]:
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    candidates: list[BrowserTarget] = []
    app_candidates = [
        ("Microsoft Edge", "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
        ("Google Chrome", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
        ("Chromium", "/Applications/Chromium.app/Contents/MacOS/Chromium"),
    ]
    for name, path in app_candidates:
        if Path(path).exists():
            candidates.append(
                BrowserTarget(
                    name=name,
                    command=[path, f"--user-data-dir={PROFILE_DIR}", "--new-window", url],
                )
            )
    return candidates


def _read_state() -> dict:
    if not STATE_FILE.exists():
        return {}
    try:
        return json.loads(STATE_FILE.read_text())
    except json.JSONDecodeError:
        return {}


def _write_state(payload: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(payload, indent=2))


def _pid_running(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def get_session_status(symbol: str = "NIFTY", timeframe: str = "5m") -> TradingViewSessionStatus:
    state = _read_state()
    pid = state.get("pid")
    running = _pid_running(pid)
    if not state:
        return TradingViewSessionStatus(
            status="not_started",
            profile_dir=str(PROFILE_DIR),
            chart_url=build_tradingview_chart_url(symbol, timeframe),
            widget_url=build_tradingview_widget_url(symbol, timeframe),
        )
    return TradingViewSessionStatus(
        status="running" if running else "stopped",
        browser_name=state.get("browser_name"),
        profile_dir=str(PROFILE_DIR),
        chart_url=state.get("chart_url") or build_tradingview_chart_url(symbol, timeframe),
        widget_url=build_tradingview_widget_url(symbol, timeframe),
        pid=pid if running else None,
    )


def launch_session(symbol: str = "NIFTY", timeframe: str = "5m") -> TradingViewSessionStatus:
    url = build_tradingview_chart_url(symbol, timeframe)
    candidates = _candidate_browsers(url)
    if not candidates:
        return TradingViewSessionStatus(
            status="unavailable",
            profile_dir=str(PROFILE_DIR),
            chart_url=url,
            widget_url=build_tradingview_widget_url(symbol, timeframe),
        )
    target = candidates[0]
    process = subprocess.Popen(target.command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    payload = {
        "browser_name": target.name,
        "pid": process.pid,
        "chart_url": url,
        "started_at": datetime.now(UTC).isoformat(),
    }
    _write_state(payload)
    return get_session_status(symbol, timeframe)


def stop_session() -> TradingViewSessionStatus:
    state = _read_state()
    pid = state.get("pid")
    if _pid_running(pid):
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    return TradingViewSessionStatus(status="stopped", profile_dir=str(PROFILE_DIR))


def search_indicators(query: str, indicators: list[IndicatorRecord]) -> list[TradingViewIndicatorSearchResult]:
    q = query.strip().lower()
    results: list[TradingViewIndicatorSearchResult] = []

    for indicator in indicators:
        hay = f"{indicator.name} {indicator.description} {indicator.tradingview_name or ''}".lower()
        if q and q not in hay:
            continue
        results.append(
            TradingViewIndicatorSearchResult(
                id=f"indicator:{indicator.id}",
                name=indicator.name,
                display_name=indicator.display_name or indicator.name,
                engine=indicator.engine,
                source_type=indicator.source_type,
                is_local_runnable=indicator.is_local_runnable,
                is_tradingview_runnable=indicator.is_tradingview_runnable,
                tradingview_name=indicator.tradingview_name or indicator.name,
                indicator_id=indicator.id,
            )
        )

    for builtin_id, display_name, source_type in BUILTIN_INDICATORS:
        if q and q not in display_name.lower():
            continue
        results.append(
            TradingViewIndicatorSearchResult(
                id=f"builtin:{builtin_id}",
                name=display_name,
                display_name=display_name,
                engine="tradingview_remote",
                source_type=source_type,  # type: ignore[arg-type]
                is_local_runnable=False,
                is_tradingview_runnable=True,
                tradingview_name=display_name,
            )
        )

    if q and not any(result.display_name.lower() == q for result in results):
        display_name = query.strip()
        results.insert(
            0,
            TradingViewIndicatorSearchResult(
                id=f"query:{display_name.lower()}",
                name=display_name,
                display_name=display_name,
                engine="tradingview_remote",
                source_type="tradingview_protected",
                is_local_runnable=False,
                is_tradingview_runnable=True,
                tradingview_name=display_name,
            )
        )

    unique: dict[str, TradingViewIndicatorSearchResult] = {}
    for result in results:
        unique[result.id] = result
    return list(unique.values())[:25]
