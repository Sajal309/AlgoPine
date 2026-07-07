from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import UTC, datetime
import json
import time

from backend.db import init_db
from worker.jobs import run_async_job, run_chartink_ingestion, run_daily_pipeline, run_evening_enrichment, run_watchlist_sync


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="swing-autopilot-worker")
    subparsers = parser.add_subparsers(dest="command", required=True)

    once = subparsers.add_parser("run-once", help="Run a single worker job.")
    once.add_argument("job", choices=["chartink", "enrich", "watchlists", "daily"])
    once.add_argument("--headed", action="store_true", help="Run browser automation with a visible browser.")

    serve = subparsers.add_parser("serve", help="Run the long-lived scheduler loop.")
    serve.add_argument("--headed", action="store_true", help="Run browser automation with a visible browser.")
    return parser


def main() -> None:
    init_db()
    parser = build_parser()
    args = parser.parse_args()
    if args.command == "run-once":
        result = _run_named_job(args.job, headless=not args.headed)
        print(json.dumps(_serialize(result), indent=2))
        return
    _serve(headless=not args.headed)


def _run_named_job(name: str, *, headless: bool):
    if name == "chartink":
        return run_async_job(run_chartink_ingestion(headless=headless))
    if name == "enrich":
        return run_async_job(run_evening_enrichment(headless=headless))
    if name == "watchlists":
        return run_async_job(run_watchlist_sync(headless=headless))
    return run_async_job(run_daily_pipeline(headless=headless))


def _serve(*, headless: bool) -> None:
    last_run_by_key: dict[str, str] = {}
    while True:
        now = datetime.now(UTC).astimezone()
        hhmm = now.strftime("%H:%M")
        day_key = now.strftime("%Y-%m-%d")
        if hhmm == "18:10" and last_run_by_key.get("18:10") != day_key:
            _run_named_job("chartink", headless=headless)
            last_run_by_key["18:10"] = day_key
        elif hhmm == "18:20" and last_run_by_key.get("18:20") != day_key:
            _run_named_job("enrich", headless=headless)
            last_run_by_key["18:20"] = day_key
        elif hhmm == "09:00" and last_run_by_key.get("09:00") != day_key:
            _run_named_job("watchlists", headless=headless)
            last_run_by_key["09:00"] = day_key
        time.sleep(30)


def _serialize(result):
    if isinstance(result, list):
        return [asdict(item) for item in result]
    return asdict(result)


if __name__ == "__main__":
    main()
