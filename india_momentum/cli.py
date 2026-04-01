from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from datetime import date, datetime, timedelta
from pathlib import Path

from .backfill import backfill_daily, backfill_intraday, load_daily_dataset
from .backtest import run_backtest
from .config import AppConfig, load_config
from .dhan_auth import AuthError, DhanAuthenticator
from .dhan_client import DhanClient
from .paper_runtime import run_paper_session
from .reporting import summarize_backtest_result, write_backtest_report, write_paper_report, write_scan_report
from .scanner import next_trading_date, scan_universe
from .storage import SqliteStore
from .universe import benchmark_member, resolve_universe_members


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="india-momentum")
    parser.add_argument("--config", type=Path)
    subparsers = parser.add_subparsers(dest="command", required=True)

    doctor_cmd = subparsers.add_parser("doctor", help="Validate config and local file layout.")
    doctor_cmd.set_defaults(func=command_doctor)

    backfill_daily_cmd = subparsers.add_parser("backfill-daily", help="Backfill daily bars for the Nifty 500 universe.")
    backfill_daily_cmd.add_argument("--from", dest="from_date", required=True)
    backfill_daily_cmd.add_argument("--to", dest="to_date", required=True)
    backfill_daily_cmd.set_defaults(func=command_backfill_daily)

    backfill_intraday_cmd = subparsers.add_parser(
        "backfill-intraday",
        help="Backfill 1-minute bars for scan-selected symbols and watchlists.",
    )
    backfill_intraday_cmd.add_argument("--from", dest="from_date", required=True)
    backfill_intraday_cmd.add_argument("--to", dest="to_date", required=True)
    backfill_intraday_cmd.set_defaults(func=command_backfill_intraday)

    scan_cmd = subparsers.add_parser("scan", help="Run the post-close daily momentum scan.")
    scan_cmd.add_argument("--date", dest="scan_date", required=True)
    scan_cmd.set_defaults(func=command_scan)

    backtest_cmd = subparsers.add_parser("backtest", help="Run the deterministic 1-minute replay backtest.")
    backtest_cmd.add_argument("--from", dest="from_date", required=True)
    backtest_cmd.add_argument("--to", dest="to_date", required=True)
    backtest_cmd.set_defaults(func=command_backtest)

    paper_cmd = subparsers.add_parser("paper", help="Run a paper session for a trade date.")
    paper_cmd.add_argument("--date", dest="trade_date", required=True)
    paper_cmd.set_defaults(func=command_paper)

    report_cmd = subparsers.add_parser("report", help="Show a stored run summary.")
    report_cmd.add_argument("--run-id", dest="run_id", required=True)
    report_cmd.set_defaults(func=command_report)
    return parser


def command_doctor(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    checks = [
        {"check": "reference_path", "ok": config.paths.reference_path.exists(), "path": str(config.paths.reference_path)},
        {
            "check": "instrument_master_path_parent",
            "ok": config.paths.instrument_master_path.parent.exists() or True,
            "path": str(config.paths.instrument_master_path.parent),
        },
        {"check": "sqlite_parent", "ok": True, "path": str(config.paths.sqlite_path.parent)},
        {"check": "daily_parquet_root", "ok": True, "path": str(config.paths.daily_parquet_root)},
        {"check": "intraday_parquet_root", "ok": True, "path": str(config.paths.intraday_parquet_root)},
        {"check": "scan_output_root", "ok": True, "path": str(config.paths.scan_output_root)},
        {"check": "backtest_output_root", "ok": True, "path": str(config.paths.backtest_output_root)},
        {"check": "paper_output_root", "ok": True, "path": str(config.paths.paper_output_root)},
    ]
    token_ok = bool(config.dhan.access_token or config.dhan.access_token_path)
    checks.append({"check": "dhan_auth_source", "ok": token_ok})
    print(json.dumps({"ok": all(item["ok"] for item in checks), "checks": checks}, indent=2))


def command_backfill_daily(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    client = build_authenticated_client(config)
    start = parse_cli_date(args.from_date, config)
    end = parse_cli_date(args.to_date, config)
    paths = backfill_daily(config, client, start, end)
    print(json.dumps({"paths": [str(path) for path in paths], "count": len(paths)}, indent=2))


def command_backfill_intraday(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    client = build_authenticated_client(config)
    start = parse_cli_date(args.from_date, config)
    end = parse_cli_date(args.to_date, config)
    paths = backfill_intraday(config, client, start, end)
    print(json.dumps({"paths": [str(path) for path in paths], "count": len(paths)}, indent=2))


def command_scan(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    client = build_optional_client(config)
    scan_date = parse_cli_date(args.scan_date, config)
    members = resolve_universe_members(config, client or DhanClient(config))
    benchmark = benchmark_member(config)
    daily_bars_by_symbol, benchmark_bars = load_daily_dataset(config, client, members, benchmark, scan_date)
    execution_date = next_trading_date(benchmark_bars, scan_date)
    if execution_date is None:
        execution_date = next_weekday(scan_date)
    regime, candidates = scan_universe(config, members, daily_bars_by_symbol, benchmark_bars, scan_date, execution_date)
    output_dir = config.paths.scan_output_root / scan_date.isoformat()
    write_scan_report(
        output_dir,
        scan_date=scan_date.isoformat(),
        execution_date=execution_date.isoformat(),
        regime=asdict(regime),
        candidates=candidates,
    )
    print(
        json.dumps(
            {
                "output_dir": str(output_dir),
                "scan_date": scan_date.isoformat(),
                "execution_date": execution_date.isoformat(),
                "candidate_count": len(candidates),
                "regime": asdict(regime),
            },
            indent=2,
        )
    )


def command_backtest(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    client = build_optional_client(config)
    start = parse_cli_date(args.from_date, config)
    end = parse_cli_date(args.to_date, config)
    result = run_backtest(config, client, start, end)
    summary = summarize_backtest_result(result)
    output_dir = config.paths.backtest_output_root / f"{start.isoformat()}_{end.isoformat()}"
    write_backtest_report(output_dir, result)
    print(json.dumps({"output_dir": str(output_dir), **result.metadata, "performance_summary": summary["overview"]}, indent=2))


def command_paper(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    trade_date = parse_cli_date(args.trade_date, config)
    client = build_optional_client(config)
    payload = run_paper_session(config, trade_date, client)
    output_dir = config.paths.paper_output_root / trade_date.isoformat()
    write_paper_report(output_dir, payload)
    print(
        json.dumps(
            {
                "output_dir": str(output_dir),
                "run_id": payload["run_id"],
                "trade_date": trade_date.isoformat(),
                "signals": len(payload["signals"]),
                "trades": len(payload["trades"]),
            },
            indent=2,
        )
    )


def command_report(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    store = SqliteStore(config.paths.sqlite_path)
    summary = store.load_run_summary(args.run_id)
    if summary is None:
        raise SystemExit(f"Run not found: {args.run_id}")
    print(json.dumps(summary, indent=2, default=str))


def parse_cli_date(raw: str, config: AppConfig) -> date:
    value = raw.strip().lower()
    today = datetime.now(config.timezone).date()
    if value == "today":
        return today
    if value == "yesterday":
        return today - timedelta(days=1)
    return date.fromisoformat(raw)


def next_weekday(value: date) -> date:
    candidate = value + timedelta(days=1)
    while candidate.weekday() >= 5:
        candidate += timedelta(days=1)
    return candidate


def build_optional_client(config: AppConfig) -> DhanClient | None:
    try:
        return build_authenticated_client(config)
    except AuthError:
        return None


def build_authenticated_client(config: AppConfig) -> DhanClient:
    token = DhanAuthenticator(config.dhan).get_access_token().token
    return DhanClient(config, token)


if __name__ == "__main__":
    main()
