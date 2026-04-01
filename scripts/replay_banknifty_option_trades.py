#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import sys
from dataclasses import asdict, dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Iterable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from alp.backfill import cached_paths_for_range
from alp.parquet_store import read_parquet


DEFAULT_INDEX_TRADES = Path(
    "/Users/sajal/Documents/AlgoPine/output/analysis/rejection_strategy_dhan_2021-08-04_2026-03-27/trades.csv"
)
DEFAULT_OPTIONS_ROOT = Path("/Users/sajal/Documents/AlgoPine/data/parquet/options_1m_expired")
DEFAULT_OUTPUT_ROOT = Path("/Users/sajal/Documents/AlgoPine/output/analysis")
INITIAL_CAPITAL = 1_000_000.0


@dataclass(frozen=True)
class IndexTrade:
    entry_time: datetime
    exit_time: datetime
    direction: str
    entry_price: float
    exit_price: float
    pnl_points: float
    reason: str
    pivot_label: str
    confirm_time: datetime
    initial_stop: float
    target: float | None


@dataclass(frozen=True)
class OptionTrade:
    entry_time: datetime
    exit_time: datetime
    index_direction: str
    option_type: str
    desired_entry_strike: int
    desired_exit_strike: int
    dhan_entry_strike: float | None
    dhan_exit_strike: float | None
    strike_match_entry: bool
    strike_match_exit: bool
    entry_spot: float | None
    exit_spot: float | None
    index_entry_price: float
    index_exit_price: float
    option_entry_price: float
    option_exit_price: float
    option_pnl_points: float
    option_return_pct: float
    reason: str
    pivot_label: str
    confirm_time: datetime


@dataclass(frozen=True)
class MissingTrade:
    entry_time: datetime
    exit_time: datetime
    index_direction: str
    option_type: str
    missing_on: str


def round_half_up_to_step(price: float, step: int) -> int:
    lower = int(price // step) * step
    upper = lower + step
    return upper if price - lower >= step / 2 else lower


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Replay BANKNIFTY index trades on cached Dhan rolling ATM option data."
    )
    parser.add_argument("--index-trades", type=Path, default=DEFAULT_INDEX_TRADES)
    parser.add_argument("--options-root", type=Path, default=DEFAULT_OPTIONS_ROOT)
    parser.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument("--initial-capital", type=float, default=INITIAL_CAPITAL)
    parser.add_argument("--strike-step", type=int, default=50)
    parser.add_argument("--symbol", default="BANKNIFTY")
    return parser.parse_args()


def read_index_trades(path: Path) -> list[IndexTrade]:
    trades: list[IndexTrade] = []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            trades.append(
                IndexTrade(
                    entry_time=datetime.fromisoformat(row["entry_time"]),
                    exit_time=datetime.fromisoformat(row["exit_time"]),
                    direction=row["direction"],
                    entry_price=float(row["entry_price"]),
                    exit_price=float(row["exit_price"]),
                    pnl_points=float(row["pnl_points"]),
                    reason=row["reason"],
                    pivot_label=row["pivot_label"],
                    confirm_time=datetime.fromisoformat(row["confirm_time"]),
                    initial_stop=float(row["initial_stop"]),
                    target=float(row["target"]) if row["target"] not in {"", "nan", "NaN"} else None,
                )
            )
    return trades


def load_option_lookup(
    options_root: Path,
    symbol: str,
    option_type: str,
    start: date,
    end: date,
) -> dict[datetime, dict]:
    prefix = f"{symbol}_{option_type}"
    paths = cached_paths_for_range(options_root, prefix, start, end)
    lookup: dict[datetime, dict] = {}
    for path in paths:
        for row in read_parquet(path):
            timestamp_text = str(row.get("timestamp", ""))
            if not timestamp_text:
                continue
            timestamp = datetime.fromisoformat(timestamp_text)
            if not (start <= timestamp.date() <= end):
                continue
            lookup[timestamp] = row
    return lookup


def replay_trades(
    index_trades: list[IndexTrade],
    ce_lookup: dict[datetime, dict],
    pe_lookup: dict[datetime, dict],
    strike_step: int,
) -> tuple[list[OptionTrade], list[MissingTrade]]:
    option_trades: list[OptionTrade] = []
    missing: list[MissingTrade] = []
    for trade in index_trades:
        option_type = "CE" if trade.direction == "LONG" else "PE"
        option_lookup = ce_lookup if option_type == "CE" else pe_lookup
        entry_row = option_lookup.get(trade.entry_time)
        exit_row = option_lookup.get(trade.exit_time)
        missing_parts: list[str] = []
        if entry_row is None:
            missing_parts.append("entry")
        if exit_row is None:
            missing_parts.append("exit")
        if missing_parts:
            missing.append(
                MissingTrade(
                    entry_time=trade.entry_time,
                    exit_time=trade.exit_time,
                    index_direction=trade.direction,
                    option_type=option_type,
                    missing_on="+".join(missing_parts),
                )
            )
            continue

        option_entry_price = float(entry_row["close"])
        option_exit_price = float(exit_row["close"])
        desired_entry_strike = round_half_up_to_step(trade.entry_price, strike_step)
        desired_exit_strike = round_half_up_to_step(trade.exit_price, strike_step)
        dhan_entry_strike = float(entry_row["strike"]) if entry_row.get("strike") is not None else None
        dhan_exit_strike = float(exit_row["strike"]) if exit_row.get("strike") is not None else None
        option_pnl_points = round(option_exit_price - option_entry_price, 4)
        option_return_pct = 0.0 if option_entry_price == 0 else round((option_pnl_points / option_entry_price) * 100.0, 4)
        option_trades.append(
            OptionTrade(
                entry_time=trade.entry_time,
                exit_time=trade.exit_time,
                index_direction=trade.direction,
                option_type=option_type,
                desired_entry_strike=desired_entry_strike,
                desired_exit_strike=desired_exit_strike,
                dhan_entry_strike=dhan_entry_strike,
                dhan_exit_strike=dhan_exit_strike,
                strike_match_entry=dhan_entry_strike == float(desired_entry_strike) if dhan_entry_strike is not None else False,
                strike_match_exit=dhan_exit_strike == float(desired_exit_strike) if dhan_exit_strike is not None else False,
                entry_spot=float(entry_row["spot"]) if entry_row.get("spot") is not None else None,
                exit_spot=float(exit_row["spot"]) if exit_row.get("spot") is not None else None,
                index_entry_price=trade.entry_price,
                index_exit_price=trade.exit_price,
                option_entry_price=option_entry_price,
                option_exit_price=option_exit_price,
                option_pnl_points=option_pnl_points,
                option_return_pct=option_return_pct,
                reason=trade.reason,
                pivot_label=trade.pivot_label,
                confirm_time=trade.confirm_time,
            )
        )
    return option_trades, missing


def build_point_summary(trades: list[OptionTrade]) -> dict[str, float | int | None]:
    if not trades:
        return {
            "total_trades": 0,
            "net_pnl_points": 0.0,
            "gross_profit_points": 0.0,
            "gross_loss_points": 0.0,
            "profit_factor_points": None,
            "win_rate_pct": 0.0,
            "avg_trade_points": 0.0,
            "avg_trade_return_pct": 0.0,
            "avg_winner_points": 0.0,
            "avg_loser_points": 0.0,
            "risk_reward_ratio_points": None,
            "max_drawdown_points": 0.0,
            "long_call_trades": 0,
            "long_put_trades": 0,
        }
    pnls = [trade.option_pnl_points for trade in trades]
    returns = [trade.option_return_pct for trade in trades]
    winners = [pnl for pnl in pnls if pnl > 0]
    losers = [-pnl for pnl in pnls if pnl < 0]
    gross_profit = sum(winners)
    gross_loss = sum(losers)
    cumulative = 0.0
    peak = 0.0
    max_drawdown = 0.0
    for pnl in pnls:
        cumulative += pnl
        peak = max(peak, cumulative)
        max_drawdown = max(max_drawdown, peak - cumulative)
    avg_winner = gross_profit / len(winners) if winners else 0.0
    avg_loser = gross_loss / len(losers) if losers else 0.0
    return {
        "total_trades": len(trades),
        "net_pnl_points": round(sum(pnls), 2),
        "gross_profit_points": round(gross_profit, 2),
        "gross_loss_points": round(gross_loss, 2),
        "profit_factor_points": None if gross_loss == 0 else round(gross_profit / gross_loss, 3),
        "win_rate_pct": round((len(winners) / len(trades)) * 100.0, 2),
        "avg_trade_points": round(sum(pnls) / len(trades), 2),
        "avg_trade_return_pct": round(sum(returns) / len(trades), 2),
        "avg_winner_points": round(avg_winner, 2),
        "avg_loser_points": round(avg_loser, 2),
        "risk_reward_ratio_points": None if avg_loser == 0 else round(avg_winner / avg_loser, 3),
        "max_drawdown_points": round(max_drawdown, 2),
        "long_call_trades": sum(1 for trade in trades if trade.option_type == "CE"),
        "long_put_trades": sum(1 for trade in trades if trade.option_type == "PE"),
    }


def build_capital_curve(
    trades: list[OptionTrade],
    initial_capital: float,
) -> tuple[list[dict[str, str | float]], dict[str, float | int | None]]:
    capital = initial_capital
    peak_capital = initial_capital
    max_drawdown = 0.0
    winners = 0
    gross_profit = 0.0
    gross_loss = 0.0
    winner_sum = 0.0
    loser_sum = 0.0
    rows: list[dict[str, str | float]] = []

    for trade in trades:
        units = 0.0 if trade.option_entry_price <= 0 else capital / trade.option_entry_price
        trade_pnl = units * trade.option_pnl_points
        capital_before = capital
        capital += trade_pnl
        peak_capital = max(peak_capital, capital)
        drawdown = peak_capital - capital
        max_drawdown = max(max_drawdown, drawdown)
        if trade_pnl > 0:
            winners += 1
            gross_profit += trade_pnl
            winner_sum += trade_pnl
        elif trade_pnl < 0:
            gross_loss += -trade_pnl
            loser_sum += -trade_pnl
        rows.append(
            {
                "exit_time": trade.exit_time.isoformat(sep=" "),
                "entry_time": trade.entry_time.isoformat(sep=" "),
                "option_type": trade.option_type,
                "capital_before": round(capital_before, 2),
                "notional_units": round(units, 6),
                "trade_pnl_inr": round(trade_pnl, 2),
                "capital_after": round(capital, 2),
                "drawdown_inr": round(drawdown, 2),
                "drawdown_pct": round((drawdown / peak_capital) * 100.0, 4) if peak_capital else 0.0,
            }
        )

    total_trades = len(trades)
    avg_winner = winner_sum / winners if winners else 0.0
    loser_count = total_trades - winners
    avg_loser = loser_sum / loser_count if loser_count else 0.0
    summary = {
        "initial_capital": round(initial_capital, 2),
        "final_capital": round(capital, 2),
        "net_pnl_inr": round(capital - initial_capital, 2),
        "return_pct": round(((capital / initial_capital) - 1.0) * 100.0, 2) if initial_capital else 0.0,
        "total_trades": total_trades,
        "profit_factor_inr": None if gross_loss == 0 else round(gross_profit / gross_loss, 3),
        "win_rate_pct": round((winners / total_trades) * 100.0, 2) if total_trades else 0.0,
        "avg_trade_pnl_inr": round((capital - initial_capital) / total_trades, 2) if total_trades else 0.0,
        "avg_winner_inr": round(avg_winner, 2),
        "avg_loser_inr": round(avg_loser, 2),
        "risk_reward_ratio_inr": None if avg_loser == 0 else round(avg_winner / avg_loser, 3),
        "max_drawdown_inr": round(max_drawdown, 2),
        "max_drawdown_pct": round((max_drawdown / initial_capital) * 100.0, 2) if initial_capital else 0.0,
    }
    return rows, summary


def summarize_strike_matches(trades: list[OptionTrade]) -> dict[str, float | int]:
    total = len(trades)
    if total == 0:
        return {
            "requested_strike_step": 0,
            "entry_strike_match_count": 0,
            "entry_strike_match_pct": 0.0,
            "exit_strike_match_count": 0,
            "exit_strike_match_pct": 0.0,
        }
    entry_matches = sum(1 for trade in trades if trade.strike_match_entry)
    exit_matches = sum(1 for trade in trades if trade.strike_match_exit)
    return {
        "entry_strike_match_count": entry_matches,
        "entry_strike_match_pct": round((entry_matches / total) * 100.0, 2),
        "exit_strike_match_count": exit_matches,
        "exit_strike_match_pct": round((exit_matches / total) * 100.0, 2),
    }


def write_rows(path: Path, rows: Iterable[dict]) -> None:
    rows = list(rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    args = parse_args()
    index_trades = read_index_trades(args.index_trades)
    if not index_trades:
        raise SystemExit("No index trades found.")

    start = min(trade.entry_time.date() for trade in index_trades)
    end = max(trade.exit_time.date() for trade in index_trades)
    ce_lookup = load_option_lookup(args.options_root, args.symbol, "CE", start, end)
    pe_lookup = load_option_lookup(args.options_root, args.symbol, "PE", start, end)
    option_trades, missing = replay_trades(index_trades, ce_lookup, pe_lookup, args.strike_step)

    output_dir = args.output_root / f"rejection_strategy_{args.symbol.lower()}_options_rolling_atm_{start}_{end}"
    output_dir.mkdir(parents=True, exist_ok=True)

    point_summary = build_point_summary(option_trades)
    equity_curve_rows, capital_summary = build_capital_curve(option_trades, args.initial_capital)
    strike_match_summary = summarize_strike_matches(option_trades)
    strike_match_summary["requested_strike_step"] = args.strike_step

    write_rows(output_dir / "option_trades.csv", [asdict(trade) for trade in option_trades])
    write_rows(output_dir / "missing_option_trades.csv", [asdict(row) for row in missing])
    write_rows(output_dir / "capital_10L_compounded_equity_curve.csv", equity_curve_rows)

    summary_payload = {
        "strategy": "Rejection Strategy",
        "underlying": args.symbol,
        "execution_instrument": "BANKNIFTY options",
        "data_range": {"from": start.isoformat(), "to": end.isoformat()},
        "index_trade_source": str(args.index_trades),
        "option_data_source": "Cached Dhan rolling ATM expired options minute data",
        "requested_atm_logic": {
            "strike_step": args.strike_step,
            "rule": "round half up to nearest strike step from index price",
        },
        "pricing_model": {
            "entry_exit_alignment": "Exact timestamp match to index trade entry/exit times",
            "option_side": {"LONG": "CE buy", "SHORT": "PE buy"},
            "capital_model": "Rs 10,00,000 initial capital, 100% of equity per trade, no lot rounding",
            "important_note": (
                "Dhan historical minute options available here are rolling ATM series. "
                "The output records the requested rounded strike and the actual Dhan rolling strike used at entry and exit."
            ),
        },
        "trade_counts": {
            "index_trades": len(index_trades),
            "matched_option_trades": len(option_trades),
            "missing_option_trades": len(missing),
        },
        "strike_match_summary": strike_match_summary,
        "option_points_summary": point_summary,
        "capital_summary": capital_summary,
        "output_dir": str(output_dir),
    }
    (output_dir / "summary.json").write_text(json.dumps(summary_payload, indent=2, default=str), encoding="utf-8")
    print(json.dumps(summary_payload, indent=2, default=str))


if __name__ == "__main__":
    main()
