from __future__ import annotations

import csv
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from .models import NormalizedTrade, TradingViewRow


DATETIME_FMT = "%Y-%m-%d %H:%M"


def _to_float(value: str) -> float:
    return float(value) if value else 0.0


def _to_int(value: str) -> int:
    return int(float(value)) if value else 0


def parse_tradingview_csv(path: Path, underlying: str) -> list[NormalizedTrade]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        rows = [_parse_row(row) for row in reader]

    by_trade: dict[int, list[TradingViewRow]] = defaultdict(list)
    for row in rows:
        by_trade[row.trade_no].append(row)

    normalized: list[NormalizedTrade] = []
    for trade_no in sorted(by_trade):
        bucket = sorted(by_trade[trade_no], key=lambda row: row.timestamp)
        if len(bucket) != 2:
            raise ValueError(f"Trade #{trade_no} expected 2 rows, found {len(bucket)}")
        entry, exit_ = _split_entry_exit(bucket)
        direction = _infer_direction(entry)
        option_side = "CE" if direction == "LONG" else "PE"
        normalized.append(
            NormalizedTrade(
                trade_no=trade_no,
                underlying=underlying,
                direction=direction,
                option_side=option_side,
                entry_time=entry.timestamp,
                exit_time=exit_.timestamp,
                entry_spot_price=entry.price_inr,
                exit_spot_price=exit_.price_inr,
                quantity=entry.position_size_qty,
                entry_row=entry,
                exit_row=exit_,
            )
        )

    return normalized


def infer_underlying(path: Path) -> str | None:
    stem = path.stem.upper()
    for token in ("BANKNIFTY", "NIFTY", "SENSEX"):
        if token in stem:
            return token
    return None


def _parse_row(row: dict[str, str]) -> TradingViewRow:
    return TradingViewRow(
        trade_no=int(row["Trade #"]),
        type=row["Type"].strip(),
        timestamp=datetime.strptime(row["Date and time"].strip(), DATETIME_FMT),
        signal=row["Signal"].strip(),
        price_inr=_to_float(row["Price INR"]),
        position_size_qty=_to_int(row["Position size (qty)"]),
        position_size_value=_to_float(row["Position size (value)"]),
        net_pnl_inr=_to_float(row["Net P&L INR"]),
        net_pnl_pct=_to_float(row["Net P&L %"]),
        favorable_excursion_inr=_to_float(row["Favorable excursion INR"]),
        favorable_excursion_pct=_to_float(row["Favorable excursion %"]),
        adverse_excursion_inr=_to_float(row["Adverse excursion INR"]),
        adverse_excursion_pct=_to_float(row["Adverse excursion %"]),
        cumulative_pnl_inr=_to_float(row["Cumulative P&L INR"]),
        cumulative_pnl_pct=_to_float(row["Cumulative P&L %"]),
        raw=row,
    )


def _split_entry_exit(rows: list[TradingViewRow]) -> tuple[TradingViewRow, TradingViewRow]:
    entry = next((row for row in rows if row.type.lower().startswith("entry")), None)
    exit_ = next((row for row in rows if row.type.lower().startswith("exit")), None)
    if not entry or not exit_:
        raise ValueError(f"Expected entry and exit rows, found {[row.type for row in rows]}")
    return entry, exit_


def _infer_direction(entry: TradingViewRow) -> str:
    entry_type = entry.type.strip().lower()
    if "long" in entry_type:
        return "LONG"
    if "short" in entry_type:
        return "SHORT"
    signal = entry.signal.strip().upper()
    if signal == "LONG":
        return "LONG"
    if signal == "SHORT":
        return "SHORT"
    raise ValueError(
        f"Unable to infer direction for trade #{entry.trade_no} from type={entry.type!r} signal={entry.signal!r}"
    )
