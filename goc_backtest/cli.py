from __future__ import annotations

import argparse
import csv
from dataclasses import asdict
from pathlib import Path
from typing import Iterable

from .browser import EdgeLiveBrowser, GoChartingBrowser, build_trade_exception
from .models import ExtractedOptionTrade, RunResult, TradeException
from .resolver import UNDERLYING_SPECS, ResolutionError, resolve_option_contract, strike_for_trade
from .tradingview import infer_underlying, parse_tradingview_csv


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="goc-backtest")
    subparsers = parser.add_subparsers(dest="command", required=True)

    capture = subparsers.add_parser("capture-auth", help="Open GoCharting and save storage state.")
    capture.add_argument("--auth-state", required=True, type=Path)
    capture.add_argument("--session", default="gocharting-auth")
    capture.add_argument("--headful", action="store_true")
    capture.set_defaults(func=command_capture_auth)

    run = subparsers.add_parser("run", help="Resolve option contracts and enrich TradingView CSV.")
    run.add_argument("--input", required=True, type=Path)
    run.add_argument("--underlying", choices=sorted(UNDERLYING_SPECS), help="Override inferred underlying.")
    run.add_argument("--output", required=True, type=Path)
    run.add_argument("--exceptions-output", type=Path)
    run.add_argument("--auth-state", type=Path)
    run.add_argument("--session", default="gocharting-run")
    run.add_argument("--headful", action="store_true")
    run.add_argument("--limit", type=int)
    run.add_argument("--interval", default="5m", choices=["1m", "5m"])
    run.add_argument("--edge-live", action="store_true", help="Use the frontmost live Microsoft Edge GoCharting tab.")
    run.set_defaults(func=command_run)
    return parser


def command_capture_auth(args: argparse.Namespace) -> None:
    browser = GoChartingBrowser(session=args.session, headful=args.headful)
    browser.capture_auth(args.auth_state)
    print(f"Saved GoCharting auth state to {args.auth_state}")


def command_run(args: argparse.Namespace) -> None:
    underlying = args.underlying or infer_underlying(args.input)
    if not underlying:
        raise SystemExit("Unable to infer underlying from input filename; pass --underlying.")

    trades = parse_tradingview_csv(args.input, underlying=underlying)
    if args.limit:
        trades = trades[: args.limit]

    browser = (
        EdgeLiveBrowser()
        if args.edge_live
        else GoChartingBrowser(
            session=args.session,
            headful=args.headful,
            auth_state=args.auth_state,
        )
    )

    results: list[ExtractedOptionTrade] = []
    exceptions: list[TradeException] = []

    for trade in trades:
        requested_strike = strike_for_trade(
            trade.entry_spot_price,
            UNDERLYING_SPECS[trade.underlying].strike_step,
            trade.option_side,
        )
        try:
            contract = resolve_option_contract(trade)
        except Exception as error:  # noqa: BLE001
            exceptions.append(build_trade_exception(trade, requested_strike, "resolve_contract", error))
            continue

        try:
            result = browser.extract_trade(trade, contract, desired_interval=args.interval)
            results.append(result)
        except Exception as error:  # noqa: BLE001
            exceptions.append(build_trade_exception(trade, requested_strike, "extract_chart", error))

    output_path = args.output
    exceptions_path = args.exceptions_output or output_path.with_name(f"{output_path.stem}_exceptions.csv")
    write_output_csv(output_path, results)
    write_exceptions_csv(exceptions_path, exceptions)

    summary = RunResult(
        output_path=output_path,
        exceptions_path=exceptions_path,
        total_trades=len(trades),
        successful_trades=len(results),
        exception_count=len(exceptions),
    )
    print(asdict(summary))


def write_output_csv(path: Path, trades: Iterable[ExtractedOptionTrade]) -> None:
    rows = [build_output_row(trade) for trade in trades]
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = list(rows[0].keys()) if rows else default_output_fieldnames()
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def write_exceptions_csv(path: Path, exceptions: Iterable[TradeException]) -> None:
    rows = [
        {
            "trade_no": item.trade_no,
            "underlying": item.underlying,
            "entry_time": item.entry_time.isoformat(sep=" "),
            "direction": item.direction,
            "option_side": item.option_side,
            "requested_strike": item.requested_strike,
            "stage": item.stage,
            "reason": item.reason,
            "details": item.details,
        }
        for item in exceptions
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = list(rows[0].keys()) if rows else [
        "trade_no",
        "underlying",
        "entry_time",
        "direction",
        "option_side",
        "requested_strike",
        "stage",
        "reason",
        "details",
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def build_output_row(result: ExtractedOptionTrade) -> dict[str, object]:
    trade = result.trade
    contract = result.contract
    spec = UNDERLYING_SPECS[trade.underlying]
    lot_size = spec.lot_size
    requested_strike = strike_for_trade(trade.entry_spot_price, spec.strike_step, trade.option_side)
    option_pnl_inr_1lot = round(result.option_points_captured * lot_size, 4)
    option_mfe_inr_1lot = round(result.option_points_mfe * lot_size, 4)
    option_mae_inr_1lot = round(result.option_points_mae * lot_size, 4)
    return {
        "trade_no": trade.trade_no,
        "underlying": trade.underlying,
        "direction": trade.direction,
        "trade_quantity": trade.quantity,
        "requested_option_strike": requested_strike,
        "option_symbol": contract.symbol,
        "contract_name": contract.name,
        "option_expiry": contract.expiry,
        "option_strike": contract.strike_price,
        "option_side": contract.option_type,
        "resolution_method": contract.resolution_method,
        "source_query": contract.source_query,
        "entry_time": trade.entry_time.isoformat(sep=" "),
        "exit_time": trade.exit_time.isoformat(sep=" "),
        "chart_interval": result.chart_interval,
        "entry_spot_price": trade.entry_spot_price,
        "exit_spot_price": trade.exit_spot_price,
        "option_entry_price": result.option_entry_price,
        "option_exit_price": result.option_exit_price,
        "option_points_captured": result.option_points_captured,
        "option_points_mfe": result.option_points_mfe,
        "option_points_mae": result.option_points_mae,
        "lot_size": lot_size,
        "option_pnl_inr_1lot": option_pnl_inr_1lot,
        "option_mfe_inr_1lot": option_mfe_inr_1lot,
        "option_mae_inr_1lot": option_mae_inr_1lot,
        "option_profitable": result.option_profitable,
        "notes": result.notes,
    }


def default_output_fieldnames() -> list[str]:
    return [
        "trade_no",
        "underlying",
        "direction",
        "trade_quantity",
        "requested_option_strike",
        "option_symbol",
        "contract_name",
        "option_expiry",
        "option_strike",
        "option_side",
        "resolution_method",
        "source_query",
        "entry_time",
        "exit_time",
        "chart_interval",
        "entry_spot_price",
        "exit_spot_price",
        "option_entry_price",
        "option_exit_price",
        "option_points_captured",
        "option_points_mfe",
        "option_points_mae",
        "lot_size",
        "option_pnl_inr_1lot",
        "option_mfe_inr_1lot",
        "option_mae_inr_1lot",
        "option_profitable",
        "notes",
    ]


if __name__ == "__main__":
    main()
