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

os.environ.setdefault("PYDANTIC_DISABLE_PLUGINS", "1")


def _load_runtime_dependencies() -> tuple[Callable[..., dict[str, Any]], Callable[..., None], Callable[[], None]]:
    for attempt in range(1, 21):
        try:
            from algopine_platform.chartink_tv_orchestrator.runtime import (
                reconcile_orchestrator_cycle,
                stop_runtime_after_market_close,
                write_orchestrator_heartbeat,
            )

            return reconcile_orchestrator_cycle, write_orchestrator_heartbeat, stop_runtime_after_market_close
        except OSError as error:
            if getattr(error, "errno", None) != 11 or attempt == 20:
                raise
            time.sleep(min(0.25 * attempt, 3.0))
    raise RuntimeError("Failed to load ChartInk TradingView orchestrator dependencies.")


reconcile_orchestrator_cycle, write_orchestrator_heartbeat, stop_runtime_after_market_close = _load_runtime_dependencies()


SLEEP_SECONDS = int(os.environ.get("ALGOPINE_CHARTINK_TV_ORCHESTRATOR_INTERVAL_SECONDS", "5"))


def main() -> int:
    while True:
        try:
            result = reconcile_orchestrator_cycle()
            write_orchestrator_heartbeat(
                stage=str(result.get("status") or "idle"),
                active_regime=(result.get("vwap_regime") or {}).get("status") if isinstance(result.get("vwap_regime"), dict) else None,
                detail=f"cycle status={result.get('status')}",
            )
            if result.get("stop_after_cycle"):
                stop_runtime_after_market_close()
                return 0
        except RuntimeError as error:
            write_orchestrator_heartbeat(stage="locked", detail=str(error))
        except Exception as error:  # pragma: no cover - launchd guard around external desktop automation.
            write_orchestrator_heartbeat(stage="failed", last_error=str(error), detail=f"{type(error).__name__}: {error}")
        time.sleep(SLEEP_SECONDS)


if __name__ == "__main__":
    raise SystemExit(main())
