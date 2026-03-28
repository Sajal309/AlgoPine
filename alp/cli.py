from __future__ import annotations

import argparse
import asyncio
import json
from dataclasses import replace
from datetime import date
from pathlib import Path

from .backfill import backfill_option_rolling_atm, backfill_spot_1m
from .backtest import (
    build_dhan_spot_5m_with_tradingview_overlay,
    parse_tradingview_export_csv,
    run_backtest,
)
from .config import load_config
from .dhan_auth import DhanAuthenticator
from .dhan_market_data import DhanHistoricalClient
from .reporting import write_backtest_report
from .runtime import LiveRuntime, doctor


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="alp")
    parser.add_argument("--config", type=Path)
    subparsers = parser.add_subparsers(dest="command", required=True)

    live = subparsers.add_parser("live", help="Run the live engine.")
    live.add_argument("--mode", choices=["paper", "live"])
    live.set_defaults(func=command_live)

    backfill = subparsers.add_parser("backfill", help="Backfill spot and rolling option data.")
    backfill.add_argument("--from", dest="from_date", required=True)
    backfill.add_argument("--to", dest="to_date", required=True)
    backfill.set_defaults(func=command_backfill)

    backtest = subparsers.add_parser("backtest", help="Run minute replay backtest.")
    backtest.add_argument("--from", dest="from_date", required=True)
    backtest.add_argument("--to", dest="to_date", required=True)
    backtest.add_argument("--tv-csv", dest="tv_csv", type=Path, help="Use TradingView-exported 5m CSV as the underlying signal source.")
    backtest.add_argument("--tv-overlay-csv", dest="tv_overlay_csv", type=Path, help="Use Dhan OHLC with TradingView-exported Volume/VWAP overlay.")
    backtest.add_argument("--index-only", action="store_true", help="Run the backtest on the underlying only and skip option pricing.")
    backtest.set_defaults(func=command_backtest)

    replay = subparsers.add_parser("replay-day", help="Replay a single day.")
    replay.add_argument("--date", dest="trade_date", required=True)
    replay.add_argument("--tv-csv", dest="tv_csv", type=Path, help="Use TradingView-exported 5m CSV as the underlying signal source.")
    replay.add_argument("--tv-overlay-csv", dest="tv_overlay_csv", type=Path, help="Use Dhan OHLC with TradingView-exported Volume/VWAP overlay.")
    replay.add_argument("--index-only", action="store_true", help="Run the replay on the underlying only and skip option pricing.")
    replay.set_defaults(func=command_replay_day)

    auth_check = subparsers.add_parser("token-check", help="Validate Dhan auth against profile and option endpoints.")
    auth_check.set_defaults(func=command_token_check)

    doctor_cmd = subparsers.add_parser("doctor", help="Validate local config.")
    doctor_cmd.set_defaults(func=command_doctor)
    return parser


def command_live(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    if args.mode:
        config = replace(config, runtime=replace(config.runtime, mode=args.mode))
    runtime = LiveRuntime(config)
    asyncio.run(runtime.run())


def command_backfill(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    client = build_historical_client(config)
    start = date.fromisoformat(args.from_date)
    end = date.fromisoformat(args.to_date)
    spot_paths = backfill_spot_1m(config, client, start, end)
    ce_paths = backfill_option_rolling_atm(config, client, start, end, "CE")
    pe_paths = backfill_option_rolling_atm(config, client, start, end, "PE")
    print(json.dumps({"spot": [str(path) for path in spot_paths], "ce": [str(path) for path in ce_paths], "pe": [str(path) for path in pe_paths]}, indent=2))


def command_backtest(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    client = build_historical_client(config)
    start = date.fromisoformat(args.from_date)
    end = date.fromisoformat(args.to_date)
    signal_candles, signal_source = resolve_signal_candles(args, config, client, start, end)
    result = run_backtest(
        config,
        client,
        start,
        end,
        signal_candles=signal_candles,
        signal_source=signal_source,
        include_options=not args.index_only,
    )
    output_dir = config.paths.output_root / f"{start}_{end}"
    write_backtest_report(output_dir, result)
    print(json.dumps({"output_dir": str(output_dir), "trades": len(result.trades), "signals": len(result.signals)}, indent=2))


def command_replay_day(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    client = build_historical_client(config)
    trade_date = date.fromisoformat(args.trade_date)
    signal_candles, signal_source = resolve_signal_candles(args, config, client, trade_date, trade_date)
    result = run_backtest(
        config,
        client,
        trade_date,
        trade_date,
        signal_candles=signal_candles,
        signal_source=signal_source,
        include_options=not args.index_only,
    )
    payload = {
        "trade_date": trade_date.isoformat(),
        "signal_source": signal_source,
        "signals": [
            {
                "signal_type": signal.signal_type,
                "timestamp": signal.timestamp.isoformat(),
                "underlying_price": signal.underlying_price,
                "details": signal.details,
            }
            for signal in result.signals
        ],
        "trades": [trade.__dict__ for trade in result.trades],
    }
    print(json.dumps(payload, indent=2, default=str))


def command_doctor(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    print(json.dumps(doctor(config), indent=2))


def command_token_check(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    client = build_historical_client(config)
    payload: dict[str, object] = {
        "client_id": config.dhan.client_id,
        "underlying_security_id": config.dhan.underlying_security_id,
    }
    profile = client.profile()
    payload["profile"] = profile
    expiries = client.option_expiry_list(
        config.dhan.underlying_security_id,
        config.dhan.underlying_exchange_segment,
    )
    payload["expiries_count"] = len(expiries)
    payload["first_expiry"] = expiries[0] if expiries else None
    print(json.dumps(payload, indent=2, default=str))


def build_historical_client(config) -> DhanHistoricalClient:
    auth = DhanAuthenticator(config.dhan)
    access_token = auth.get_access_token().token
    return DhanHistoricalClient(config, access_token)


def resolve_signal_candles(
    args: argparse.Namespace,
    config,
    client: DhanHistoricalClient,
    start: date,
    end: date,
) -> tuple[list | None, str]:
    if args.tv_csv and args.tv_overlay_csv:
        raise SystemExit("Use either --tv-csv or --tv-overlay-csv, not both.")
    if args.tv_csv:
        return parse_tradingview_export_csv(args.tv_csv, timezone=config.strategy.timezone), "tradingview_5m_csv"
    if args.tv_overlay_csv:
        overlay_candles = parse_tradingview_export_csv(args.tv_overlay_csv, timezone=config.strategy.timezone)
        return (
            build_dhan_spot_5m_with_tradingview_overlay(config, client, start, end, overlay_candles),
            "dhan_ohlc_tv_volume_overlay",
        )
    return None, "dhan_spot_1m"


if __name__ == "__main__":
    main()
