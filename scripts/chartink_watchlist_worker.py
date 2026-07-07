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

# Avoid intermittent importlib.metadata scans in the launchd worker. On this
# machine those scans can fail with EDEADLK and kill the reconciliation loop.
os.environ.setdefault("PYDANTIC_DISABLE_PLUGINS", "1")

def _load_runtime_dependencies() -> tuple[Callable[[], Any], Callable[[], Any], Callable[..., None], Callable[[], bool]]:
    for attempt in range(1, 21):
        try:
            from algopine_platform.chartink_reconcile import (
                reconcile_pending_watchlists,
                worker_lock,
                write_worker_heartbeat,
            )
            from algopine_platform.chartink_watchlists import is_market_hours

            return reconcile_pending_watchlists, worker_lock, write_worker_heartbeat, is_market_hours
        except OSError as error:
            if getattr(error, "errno", None) != 11 or attempt == 20:
                raise
            time.sleep(min(0.25 * attempt, 3.0))
    raise RuntimeError("Failed to load ChartInk watchlist worker dependencies.")


reconcile_pending_watchlists, worker_lock, write_worker_heartbeat, is_market_hours = _load_runtime_dependencies()


SLEEP_SECONDS_MARKET_OPEN = 5
SLEEP_SECONDS_MARKET_CLOSED = 30


def main() -> int:
    with worker_lock():
        while True:
            write_worker_heartbeat(detail="idle")
            if is_market_hours():
                results = reconcile_pending_watchlists()
                write_worker_heartbeat(
                    current_slug=results[-1]["slug"] if results else None,
                    detail=f"market_open reconciled={len(results)}",
                )
                time.sleep(SLEEP_SECONDS_MARKET_OPEN)
            else:
                write_worker_heartbeat(detail="market_closed waiting")
                time.sleep(SLEEP_SECONDS_MARKET_CLOSED)


if __name__ == "__main__":
    raise SystemExit(main())
