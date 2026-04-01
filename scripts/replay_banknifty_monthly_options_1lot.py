#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Iterable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from alp.backfill import cached_paths_for_range, chunk_dates
from alp.config import load_config
from alp.dhan_auth import DhanAuthenticator
from alp.dhan_market_data import DhanHistoricalClient
from alp.parquet_store import read_parquet, write_parquet


DEFAULT_INDEX_TRADES = Path(
    "/Users/sajal/Documents/AlgoPine/output/analysis/rejection_strategy_dhan_2021-08-04_2026-03-27/trades.csv"
)
DEFAULT_OUTPUT_ROOT = Path("/Users/sajal/Documents/AlgoPine/output/analysis")
DEFAULT_CACHE_ROOT = Path("/Users/sajal/Documents/AlgoPine/data/parquet/options_1m_expired_monthly")
DEFAULT_CONFIG = Path("/Users/sajal/Documents/AlgoPine/alp/local.toml")
LOT_SIZE = 30
STRIKE_STEP = 100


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
class MonthlyOptionTrade:
    entry_time: datetime
    exit_time: datetime
    index_direction: str
    option_type: str
    requested_entry_strike: int
    dhan_entry_strike: float | None
    dhan_exit_strike: float | None
    strike_match_entry: bool
    entry_spot: float | None
    exit_spot: float | None
    option_entry_price: float
    option_exit_price: float
    option_pnl_points: float
    option_pnl_inr_1lot: float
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


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Replay BANKNIFTY index trades on Dhan monthly rolling ATM options using 1 lot."
    )
    parser.add_argument("--index-trades", type=Path, default=DEFAULT_INDEX_TRADES)
    parser.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument("--cache-root", type=Path, default=DEFAULT_CACHE_ROOT)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--symbol", default="BANKNIFTY")
    parser.add_argument("--lot-size", type=int, default=LOT_SIZE)
    parser.add_argument("--strike-step", type=int, default=STRIKE_STEP)
    parser.add_argument("--sleep-seconds", type=float, default=0.15)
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


def ceil_to_step(price: float, step: int) -> int:
    return int(((int(price) + step - 1) // step) * step if price == int(price) else ((int(price) // step) + 1) * step)


def floor_to_step(price: float, step: int) -> int:
    return int((int(price) // step) * step)


def requested_entry_strike(direction: str, entry_price: float, strike_step: int) -> int:
    if direction == "LONG":
        return ceil_to_step(entry_price, strike_step)
    return floor_to_step(entry_price, strike_step)


def ensure_monthly_cache(
    config_path: Path,
    cache_root: Path,
    symbol: str,
    start: date,
    end: date,
    sleep_seconds: float,
) -> tuple[list[Path], list[Path]]:
    config = load_config(config_path)
    token = DhanAuthenticator(config.dhan).get_access_token().token
    client = DhanHistoricalClient(config, token)
    cache_root.mkdir(parents=True, exist_ok=True)

    ce_paths: list[Path] = []
    pe_paths: list[Path] = []
    for chunk_start, chunk_end in chunk_dates(start, end, 30):
        for option_type in ("CE", "PE"):
            path = cache_root / f"{symbol}_{option_type}_{chunk_start}_{chunk_end}.parquet"
            if not path.exists():
                series = client.rolling_option_history(
                    security_id=config.dhan.underlying_security_id,
                    interval="1",
                    expiry_flag="MONTH",
                    expiry_code=1,
                    strike="ATM",
                    option_type="CALL" if option_type == "CE" else "PUT",
                    from_date=chunk_start.isoformat(),
                    to_date=(chunk_end + timedelta(days=1)).isoformat(),
                )
                rows: list[dict] = []
                candles = series.to_candles(source=f"monthly_{option_type.lower()}")
                for index, candle in enumerate(candles):
                    row = {
                        "timestamp": candle.timestamp.isoformat(),
                        "open": candle.open,
                        "high": candle.high,
                        "low": candle.low,
                        "close": candle.close,
                        "volume": candle.volume,
                    }
                    for key, values in series.extra.items():
                        row[key] = values[index] if index < len(values) else None
                    rows.append(row)
                write_parquet(path, rows)
                time.sleep(sleep_seconds)
            if option_type == "CE":
                ce_paths.append(path)
            else:
                pe_paths.append(path)
    return ce_paths, pe_paths


def load_option_lookup(cache_root: Path, symbol: str, option_type: str, start: date, end: date) -> dict[datetime, dict]:
    prefix = f"{symbol}_{option_type}"
    lookup: dict[datetime, dict] = {}
    for path in cached_paths_for_range(cache_root, prefix, start, end):
        for row in read_parquet(path):
            timestamp_text = str(row.get("timestamp", ""))
            if not timestamp_text:
                continue
            timestamp = datetime.fromisoformat(timestamp_text)
            if not (start <= timestamp.date() <= end):
                continue
            lookup[timestamp] = row
    return lookup


def replay_monthly_option_trades(
    index_trades: list[IndexTrade],
    ce_lookup: dict[datetime, dict],
    pe_lookup: dict[datetime, dict],
    lot_size: int,
    strike_step: int,
) -> tuple[list[MonthlyOptionTrade], list[MissingTrade]]:
    option_trades: list[MonthlyOptionTrade] = []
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
        pnl_points = round(option_exit_price - option_entry_price, 4)
        pnl_inr_1lot = round(pnl_points * lot_size, 2)
        req_strike = requested_entry_strike(trade.direction, trade.entry_price, strike_step)
        entry_strike = float(entry_row["strike"]) if entry_row.get("strike") is not None else None
        exit_strike = float(exit_row["strike"]) if exit_row.get("strike") is not None else None
        option_trades.append(
            MonthlyOptionTrade(
                entry_time=trade.entry_time,
                exit_time=trade.exit_time,
                index_direction=trade.direction,
                option_type=option_type,
                requested_entry_strike=req_strike,
                dhan_entry_strike=entry_strike,
                dhan_exit_strike=exit_strike,
                strike_match_entry=entry_strike == float(req_strike) if entry_strike is not None else False,
                entry_spot=float(entry_row["spot"]) if entry_row.get("spot") is not None else None,
                exit_spot=float(exit_row["spot"]) if exit_row.get("spot") is not None else None,
                option_entry_price=option_entry_price,
                option_exit_price=option_exit_price,
                option_pnl_points=pnl_points,
                option_pnl_inr_1lot=pnl_inr_1lot,
                option_return_pct=round((pnl_points / option_entry_price) * 100.0, 4) if option_entry_price else 0.0,
                reason=trade.reason,
                pivot_label=trade.pivot_label,
                confirm_time=trade.confirm_time,
            )
        )
    return option_trades, missing


def build_summary(
    trades: list[MonthlyOptionTrade],
    missing: list[MissingTrade],
    lot_size: int,
    strike_step: int,
) -> tuple[dict, list[dict[str, str | float]]]:
    pnls_points = [trade.option_pnl_points for trade in trades]
    pnls_inr = [trade.option_pnl_inr_1lot for trade in trades]
    gross_profit = sum(value for value in pnls_inr if value > 0)
    gross_loss = -sum(value for value in pnls_inr if value < 0)
    winners = [value for value in pnls_inr if value > 0]
    losers = [-value for value in pnls_inr if value < 0]
    cumulative = 0.0
    peak = 0.0
    max_drawdown = 0.0
    equity_rows: list[dict[str, str | float]] = []
    for trade in trades:
        cumulative += trade.option_pnl_inr_1lot
        peak = max(peak, cumulative)
        drawdown = peak - cumulative
        max_drawdown = max(max_drawdown, drawdown)
        equity_rows.append(
            {
                "exit_time": trade.exit_time.isoformat(sep=" "),
                "entry_time": trade.entry_time.isoformat(sep=" "),
                "option_type": trade.option_type,
                "trade_pnl_inr_1lot": trade.option_pnl_inr_1lot,
                "cumulative_pnl_inr_1lot": round(cumulative, 2),
                "drawdown_inr_1lot": round(drawdown, 2),
            }
        )
    avg_winner = gross_profit / len(winners) if winners else 0.0
    avg_loser = gross_loss / len(losers) if losers else 0.0
    entry_match_count = sum(1 for trade in trades if trade.strike_match_entry)
    summary = {
        "trade_counts": {
            "matched_option_trades": len(trades),
            "missing_option_trades": len(missing),
        },
        "contract_model": {
            "expiry_rule": "Dhan rolling MONTH option history, front monthly contract until expiry, then next monthly contract",
            "entry_strike_rule": {
                "LONG": f"buy CE at ceil(index_price / {strike_step}) * {strike_step}",
                "SHORT": f"buy PE at floor(index_price / {strike_step}) * {strike_step}",
            },
            "lot_size": lot_size,
            "important_note": (
                "Dhan MONTH history is still a rolling ATM series. "
                "Requested entry strike is recorded, but pricing uses Dhan's monthly rolling strike at each timestamp."
            ),
        },
        "summary_1lot": {
            "net_pnl_points": round(sum(pnls_points), 2),
            "net_pnl_inr_1lot": round(sum(pnls_inr), 2),
            "gross_profit_inr_1lot": round(gross_profit, 2),
            "gross_loss_inr_1lot": round(gross_loss, 2),
            "profit_factor": None if gross_loss == 0 else round(gross_profit / gross_loss, 3),
            "win_rate_pct": round((len(winners) / len(trades)) * 100.0, 2) if trades else 0.0,
            "avg_trade_inr_1lot": round(sum(pnls_inr) / len(trades), 2) if trades else 0.0,
            "avg_winner_inr_1lot": round(avg_winner, 2),
            "avg_loser_inr_1lot": round(avg_loser, 2),
            "risk_reward_ratio": None if avg_loser == 0 else round(avg_winner / avg_loser, 3),
            "max_drawdown_inr_1lot": round(max_drawdown, 2),
        },
        "strike_audit": {
            "requested_strike_step": strike_step,
            "entry_strike_match_count": entry_match_count,
            "entry_strike_match_pct": round((entry_match_count / len(trades)) * 100.0, 2) if trades else 0.0,
        },
    }
    return summary, equity_rows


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
    ensure_monthly_cache(args.config, args.cache_root, args.symbol, start, end, args.sleep_seconds)
    ce_lookup = load_option_lookup(args.cache_root, args.symbol, "CE", start, end)
    pe_lookup = load_option_lookup(args.cache_root, args.symbol, "PE", start, end)
    option_trades, missing = replay_monthly_option_trades(index_trades, ce_lookup, pe_lookup, args.lot_size, args.strike_step)
    summary, equity_rows = build_summary(option_trades, missing, args.lot_size, args.strike_step)

    output_dir = args.output_root / f"rejection_strategy_{args.symbol.lower()}_monthly_options_1lot_{start}_{end}"
    output_dir.mkdir(parents=True, exist_ok=True)
    write_rows(output_dir / "option_trades.csv", [asdict(trade) for trade in option_trades])
    write_rows(output_dir / "missing_option_trades.csv", [asdict(item) for item in missing])
    write_rows(output_dir / "equity_curve_1lot.csv", equity_rows)

    payload = {
        "strategy": "Rejection Strategy",
        "underlying": args.symbol,
        "index_trade_source": str(args.index_trades),
        "option_data_source": "Dhan monthly rolling ATM option history",
        "data_range": {"from": start.isoformat(), "to": end.isoformat()},
        **summary,
        "output_dir": str(output_dir),
    }
    (output_dir / "summary.json").write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    print(json.dumps(payload, indent=2, default=str))


if __name__ == "__main__":
    main()
