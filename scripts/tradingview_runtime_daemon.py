from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Avoid intermittent importlib.metadata scans in the launchd runtime. On this
# machine those scans can fail with EDEADLK and kill the heartbeat loop.
os.environ.setdefault("PYDANTIC_DISABLE_PLUGINS", "1")

def _load_runtime_dependencies() -> tuple[Callable[..., None], Callable[[], bool], Callable[[], Any], type[Any]]:
    for attempt in range(1, 21):
        try:
            from algopine_platform.chartink_reconcile import write_runtime_heartbeat
            from algopine_platform.chartink_watchlists import is_market_hours
            from algopine_platform.models import TradingViewRuntimeStatus
            from algopine_platform.tradingview_ax_sync import ensure_tradingview_runtime

            return write_runtime_heartbeat, is_market_hours, ensure_tradingview_runtime, TradingViewRuntimeStatus
        except OSError as error:
            if getattr(error, "errno", None) != 11 or attempt == 20:
                raise
            time.sleep(min(0.25 * attempt, 3.0))
    raise RuntimeError("Failed to load TradingView runtime daemon dependencies.")


write_runtime_heartbeat, is_market_hours, ensure_tradingview_runtime, TradingViewRuntimeStatus = _load_runtime_dependencies()


SLEEP_SECONDS_MARKET_OPEN = 30
SLEEP_SECONDS_MARKET_CLOSED = 60
AUTOSTART_ENABLED = os.environ.get("ALGOPINE_TRADINGVIEW_RUNTIME_AUTOSTART", "1").strip().lower() not in {
    "0",
    "false",
    "no",
    "off",
}


def main() -> int:
    while True:
        if not AUTOSTART_ENABLED:
            status = TradingViewRuntimeStatus(
                status="stopped",
                accessibility_ready=False,
                detail=(
                    "TradingView runtime automation is disabled. Set "
                    "ALGOPINE_TRADINGVIEW_RUNTIME_AUTOSTART=1 to let AlgoPine launch or activate TradingView."
                ),
            )
            write_runtime_heartbeat(
                status=status,
                detail=status.detail,
            )
            time.sleep(SLEEP_SECONDS_MARKET_CLOSED)
            continue

        try:
            status = ensure_tradingview_runtime()
        except Exception as error:
            status = TradingViewRuntimeStatus(
                status="degraded",
                accessibility_ready=False,
                detail=f"TradingView runtime repair failed: {type(error).__name__}: {error}",
            )
        market_open = is_market_hours()
        market_detail = "market_open" if market_open else "market_closed_keepalive"
        status_detail = status.detail or status.window_title or "ready"
        write_runtime_heartbeat(
            status=status,
            detail=f"{status.status}: {status_detail}; {market_detail}",
        )
        sleep_seconds = SLEEP_SECONDS_MARKET_OPEN if market_open else SLEEP_SECONDS_MARKET_CLOSED
        time.sleep(sleep_seconds)


if __name__ == "__main__":
    raise SystemExit(main())
