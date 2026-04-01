from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


@dataclass(frozen=True)
class TradeComparisonSummary:
    tradingview_trades: int
    local_trades: int
    matched_trades: int
    tradingview_only_trades: int
    local_only_trades: int


def write_trade_comparison_report(
    tradingview_csv: Path,
    local_trades_csv: Path,
    output_csv: Path,
    max_match_delta_minutes: int = 30,
) -> TradeComparisonSummary:
    tradingview_trades = load_tradingview_trades(tradingview_csv)
    local_trades = load_local_trades(local_trades_csv)
    used_local_indexes: set[int] = set()
    rows: list[dict[str, object]] = []
    matched = 0

    for trade in tradingview_trades:
        best_index = None
        best_delta = None
        best_abs = None
        for index, local_trade in enumerate(local_trades):
            if index in used_local_indexes or local_trade["our_direction"] != trade["tv_direction"]:
                continue
            delta = int(
                (
                    datetime.fromisoformat(str(local_trade["our_entry_time"]))
                    - datetime.fromisoformat(str(trade["tv_entry_time"]))
                ).total_seconds()
                / 60
            )
            absolute_delta = abs(delta)
            if best_abs is None or absolute_delta < best_abs:
                best_index = index
                best_delta = delta
                best_abs = absolute_delta

        row = dict(trade)
        if best_index is not None and best_abs is not None and best_abs <= max_match_delta_minutes:
            used_local_indexes.add(best_index)
            row.update(local_trades[best_index])
            row["entry_delta_minutes"] = best_delta
            row["match_status"] = "matched"
            matched += 1
        else:
            row["match_status"] = "tradingview_only"
        rows.append(row)

    for index, local_trade in enumerate(local_trades):
        if index in used_local_indexes:
            continue
        row = dict(local_trade)
        row["match_status"] = "local_only"
        rows.append(row)

    output_csv.parent.mkdir(parents=True, exist_ok=True)
    fieldnames: list[str] = []
    for row in rows:
        for key in row.keys():
            if key not in fieldnames:
                fieldnames.append(key)
    with output_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    return TradeComparisonSummary(
        tradingview_trades=len(tradingview_trades),
        local_trades=len(local_trades),
        matched_trades=matched,
        tradingview_only_trades=len(tradingview_trades) - matched,
        local_only_trades=len(local_trades) - matched,
    )


def load_tradingview_trades(path: Path) -> list[dict[str, object]]:
    rows = list(csv.DictReader(path.open("r", encoding="utf-8-sig", newline="")))
    trades: dict[int, dict[str, object]] = {}
    for row in rows:
        trade_number = int(row["Trade #"])
        trade = trades.setdefault(trade_number, {"tv_trade_no": trade_number})
        trade_type = row["Type"].lower()
        if "entry" in trade_type:
            trade["tv_direction"] = "long" if "long" in trade_type else "short"
            trade["tv_entry_time"] = datetime.fromisoformat(row["Date and time"]).isoformat(sep=" ")
            trade["tv_entry_price"] = row["Price INR"]
        else:
            trade["tv_exit_time"] = datetime.fromisoformat(row["Date and time"]).isoformat(sep=" ")
            trade["tv_exit_price"] = row["Price INR"]
            trade["tv_net_pnl_inr"] = row.get("Net P&L INR")
    return [trades[index] for index in sorted(trades)]


def load_local_trades(path: Path) -> list[dict[str, object]]:
    rows = list(csv.DictReader(path.open("r", encoding="utf-8", newline="")))
    output: list[dict[str, object]] = []
    for index, row in enumerate(rows, start=1):
        output.append(
            {
                "our_trade_no": index,
                "our_direction": row["direction"],
                "our_entry_time": row["entry_time"],
                "our_entry_price": row["underlying_entry"],
                "our_exit_time": row["exit_time"],
                "our_exit_price": row["underlying_exit"],
                "our_underlying_pnl_points": row["underlying_pnl_points"],
                "our_reason": row["reason"],
            }
        )
    return output
