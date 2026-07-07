#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("PYDANTIC_DISABLE_PLUGINS", "1")

from algopine_platform.daily_reports import TradingViewPostMarketInspector, generate_daily_strategy_report  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate the post-market AlgoPine daily strategy report.")
    parser.add_argument("--date", required=True, help="Trading date in YYYY-MM-DD format.")
    parser.add_argument(
        "--skip-tradingview",
        action="store_true",
        help="Generate report from persisted state only; mark TradingView inspection unavailable.",
    )
    parser.add_argument(
        "--skip-trades",
        action="store_true",
        help="Collect TradingView alert audit but skip per-symbol chart trade inspection.",
    )
    parser.add_argument(
        "--tradingview-layout",
        default=os.environ.get("ALGOPINE_DAILY_REPORT_TV_LAYOUT", "Stock Live"),
        help="Saved TradingView layout to load before chart trade inspection.",
    )
    args = parser.parse_args()

    inspector = None if args.skip_tradingview else TradingViewPostMarketInspector(layout_name=args.tradingview_layout)
    summary = generate_daily_strategy_report(
        date.fromisoformat(args.date),
        inspector=inspector,
        inspect_tradingview=not args.skip_tradingview,
        inspect_trades=not args.skip_trades,
    )
    print(json.dumps(summary.model_dump(mode="json"), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
