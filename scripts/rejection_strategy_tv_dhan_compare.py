#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from dataclasses import asdict, dataclass
from datetime import datetime
from html import escape
from pathlib import Path
from typing import Iterable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from goc_backtest.tradingview import parse_tradingview_csv


INITIAL_CAPITAL = 1_000_000.0
WIDTH = 1200
HEIGHT = 720
MARGIN_LEFT = 90
MARGIN_RIGHT = 40
MARGIN_TOP = 70
MARGIN_BOTTOM = 70
PLOT_W = WIDTH - MARGIN_LEFT - MARGIN_RIGHT
PLOT_H = HEIGHT - MARGIN_TOP - MARGIN_BOTTOM
BG = "#f6f4ee"
PANEL = "#fffdf8"
GRID = "#d9d2c3"
TEXT = "#1f1a14"
MUTED = "#6b6257"
GREEN = "#0f8b6d"
RED = "#d1495b"
GOLD = "#d4a017"
BLUE = "#2e6f95"
SLATE = "#3d405b"


@dataclass(frozen=True)
class TvTradeView:
    trade_no: int
    direction: str
    signal: str
    entry_time: datetime
    exit_time: datetime
    entry_price: float
    exit_price: float
    qty: int
    pnl_inr: float
    cumulative_pnl_inr: float
    cumulative_pnl_pct: float


@dataclass(frozen=True)
class DhanTradeView:
    trade_no: int
    direction: str
    pivot_label: str
    reason: str
    entry_time: datetime
    exit_time: datetime
    entry_price: float
    exit_price: float
    qty: float
    pnl_points: float
    trade_pnl_inr: float
    equity: float
    drawdown_inr: float


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Compare TradingView and Dhan rejection-strategy backtests trade by trade.")
    parser.add_argument(
        "--tv-csv",
        type=Path,
        default=Path("/Users/sajal/Downloads/Rejection_Strategy_Nifty50_NSE_NIFTY_2026-04-01_af2e5.csv"),
    )
    parser.add_argument(
        "--dhan-dir",
        type=Path,
        default=Path(
            "/Users/sajal/Documents/AlgoPine/output/analysis/fresh_dhan_full_refetch_2026-04-01/rejection_strategy_nifty_exact_port_2025-09-08_2026-03-25"
        ),
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("/Users/sajal/Documents/AlgoPine/output/analysis/tv_vs_dhan_nifty_af2e5_2025-09-08_2026-03-25"),
    )
    return parser.parse_args()


def load_tv_trades(path: Path) -> list[TvTradeView]:
    normalized = parse_tradingview_csv(path, underlying="NIFTY")
    return [
        TvTradeView(
            trade_no=trade.trade_no,
            direction=trade.direction,
            signal=trade.entry_row.signal,
            entry_time=trade.entry_time,
            exit_time=trade.exit_time,
            entry_price=trade.entry_spot_price,
            exit_price=trade.exit_spot_price,
            qty=trade.quantity,
            pnl_inr=trade.exit_row.net_pnl_inr,
            cumulative_pnl_inr=trade.exit_row.cumulative_pnl_inr,
            cumulative_pnl_pct=trade.exit_row.cumulative_pnl_pct,
        )
        for trade in normalized
    ]


def load_dhan_trades(analysis_dir: Path) -> tuple[list[DhanTradeView], dict[str, float | int | None]]:
    with (analysis_dir / "trades.csv").open() as handle:
        trade_rows = list(csv.DictReader(handle))
    with (analysis_dir / "capital_10L_compounded_equity_curve.csv").open() as handle:
        capital_rows = list(csv.DictReader(handle))
    capital_summary = json.loads((analysis_dir / "capital_10L_compounded_summary.json").read_text())
    trades: list[DhanTradeView] = []
    for idx, (trade_row, capital_row) in enumerate(zip(trade_rows, capital_rows, strict=True), start=1):
        trades.append(
            DhanTradeView(
                trade_no=idx,
                direction=trade_row["direction"],
                pivot_label=trade_row["pivot_label"],
                reason=trade_row["reason"],
                entry_time=datetime.fromisoformat(trade_row["entry_time"]),
                exit_time=datetime.fromisoformat(trade_row["exit_time"]),
                entry_price=float(trade_row["entry_price"]),
                exit_price=float(trade_row["exit_price"]),
                qty=float(capital_row["qty"]),
                pnl_points=float(trade_row["pnl_points"]),
                trade_pnl_inr=float(capital_row["trade_pnl_inr"]),
                equity=float(capital_row["equity"]),
                drawdown_inr=float(capital_row["drawdown_inr"]),
            )
        )
    return trades, capital_summary


def summarize_tv(trades: list[TvTradeView]) -> dict[str, float | int | None]:
    if not trades:
        return {
            "initial_capital_inr": INITIAL_CAPITAL,
            "final_capital_inr": INITIAL_CAPITAL,
            "net_pnl_inr": 0.0,
            "return_pct": 0.0,
            "trades": 0,
            "profit_factor": None,
            "win_rate_pct": 0.0,
            "avg_trade_inr": 0.0,
            "max_drawdown_inr": 0.0,
            "max_drawdown_pct": 0.0,
        }
    pnls = [trade.pnl_inr for trade in trades]
    winners = [value for value in pnls if value > 0]
    losers = [-value for value in pnls if value < 0]
    equity = INITIAL_CAPITAL
    peak = INITIAL_CAPITAL
    max_drawdown = 0.0
    for value in pnls:
        equity += value
        peak = max(peak, equity)
        max_drawdown = max(max_drawdown, peak - equity)
    return {
        "initial_capital_inr": INITIAL_CAPITAL,
        "final_capital_inr": round(INITIAL_CAPITAL + sum(pnls), 2),
        "net_pnl_inr": round(sum(pnls), 2),
        "return_pct": round((sum(pnls) / INITIAL_CAPITAL) * 100.0, 2),
        "trades": len(trades),
        "profit_factor": None if not losers else round(sum(winners) / sum(losers), 3),
        "win_rate_pct": round((len(winners) / len(trades)) * 100.0, 2),
        "avg_trade_inr": round(sum(pnls) / len(trades), 2),
        "max_drawdown_inr": round(max_drawdown, 2),
        "max_drawdown_pct": round((max_drawdown / INITIAL_CAPITAL) * 100.0, 2),
    }


def build_sequence_rows(tv_trades: list[TvTradeView], dhan_trades: list[DhanTradeView]) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    total = max(len(tv_trades), len(dhan_trades))
    for index in range(total):
        tv = tv_trades[index] if index < len(tv_trades) else None
        dhan = dhan_trades[index] if index < len(dhan_trades) else None
        row: dict[str, object] = {"sequence": index + 1}
        if tv:
            row.update(
                {
                    "tv_trade_no": tv.trade_no,
                    "tv_entry_time": tv.entry_time.isoformat(sep=" "),
                    "tv_exit_time": tv.exit_time.isoformat(sep=" "),
                    "tv_direction": tv.direction,
                    "tv_signal": tv.signal,
                    "tv_entry_price": round(tv.entry_price, 4),
                    "tv_exit_price": round(tv.exit_price, 4),
                    "tv_qty": tv.qty,
                    "tv_pnl_inr": round(tv.pnl_inr, 2),
                    "tv_cumulative_pnl_inr": round(tv.cumulative_pnl_inr, 2),
                }
            )
        if dhan:
            row.update(
                {
                    "dhan_trade_no": dhan.trade_no,
                    "dhan_entry_time": dhan.entry_time.isoformat(sep=" "),
                    "dhan_exit_time": dhan.exit_time.isoformat(sep=" "),
                    "dhan_direction": dhan.direction,
                    "dhan_pivot_label": dhan.pivot_label,
                    "dhan_reason": dhan.reason,
                    "dhan_entry_price": round(dhan.entry_price, 4),
                    "dhan_exit_price": round(dhan.exit_price, 4),
                    "dhan_qty": round(dhan.qty, 6),
                    "dhan_pnl_points": round(dhan.pnl_points, 4),
                    "dhan_pnl_inr": round(dhan.trade_pnl_inr, 2),
                    "dhan_equity": round(dhan.equity, 2),
                }
            )
        if tv and dhan:
            tv_pivot = tv.signal.replace("Retest ", "").strip() if tv.signal.startswith("Retest ") else tv.signal.strip()
            entry_delta = int((dhan.entry_time - tv.entry_time).total_seconds() / 60)
            exit_delta = int((dhan.exit_time - tv.exit_time).total_seconds() / 60)
            row.update(
                {
                    "presence": "both",
                    "entry_time_delta_minutes": entry_delta,
                    "exit_time_delta_minutes": exit_delta,
                    "entry_price_diff": round(dhan.entry_price - tv.entry_price, 4),
                    "exit_price_diff": round(dhan.exit_price - tv.exit_price, 4),
                    "pnl_diff_inr": round(dhan.trade_pnl_inr - tv.pnl_inr, 2),
                    "direction_match": tv.direction == dhan.direction,
                    "pivot_match": tv_pivot == dhan.pivot_label,
                }
            )
        elif tv:
            row["presence"] = "tv_only"
        else:
            row["presence"] = "dhan_only"
        rows.append(row)
    return rows


def build_comparison_summary(rows: list[dict[str, object]], tv_summary: dict[str, float | int | None], dhan_summary: dict[str, float | int | None]) -> dict[str, object]:
    both = [row for row in rows if row.get("presence") == "both"]
    tv_only = sum(1 for row in rows if row.get("presence") == "tv_only")
    dhan_only = sum(1 for row in rows if row.get("presence") == "dhan_only")
    abs_entry = [abs(int(row["entry_time_delta_minutes"])) for row in both if row.get("entry_time_delta_minutes") is not None]
    abs_exit = [abs(int(row["exit_time_delta_minutes"])) for row in both if row.get("exit_time_delta_minutes") is not None]
    abs_pnl = [abs(float(row["pnl_diff_inr"])) for row in both if row.get("pnl_diff_inr") is not None]
    return {
        "tv_trades": tv_summary["trades"],
        "dhan_trades": dhan_summary["trades"],
        "paired_by_sequence": len(both),
        "tv_only_trades": tv_only,
        "dhan_only_trades": dhan_only,
        "direction_match_count": sum(1 for row in both if row.get("direction_match") is True),
        "pivot_match_count": sum(1 for row in both if row.get("pivot_match") is True),
        "entry_within_5m_count": sum(1 for row in both if abs(int(row["entry_time_delta_minutes"])) <= 5),
        "entry_within_15m_count": sum(1 for row in both if abs(int(row["entry_time_delta_minutes"])) <= 15),
        "exit_within_5m_count": sum(1 for row in both if abs(int(row["exit_time_delta_minutes"])) <= 5),
        "exit_within_15m_count": sum(1 for row in both if abs(int(row["exit_time_delta_minutes"])) <= 15),
        "avg_abs_entry_delta_minutes": round(sum(abs_entry) / len(abs_entry), 2) if abs_entry else None,
        "avg_abs_exit_delta_minutes": round(sum(abs_exit) / len(abs_exit), 2) if abs_exit else None,
        "avg_abs_pnl_diff_inr": round(sum(abs_pnl) / len(abs_pnl), 2) if abs_pnl else None,
        "net_pnl_diff_inr": round(float(dhan_summary["net_pnl_inr"]) - float(tv_summary["net_pnl_inr"]), 2),
        "return_pct_diff": round(float(dhan_summary["return_pct"]) - float(tv_summary["return_pct"]), 2),
        "profit_factor_diff": None
        if tv_summary["profit_factor"] is None or dhan_summary["profit_factor"] is None
        else round(float(dhan_summary["profit_factor"]) - float(tv_summary["profit_factor"]), 3),
    }


def build_time_aligned_rows(tv_trades: list[TvTradeView], dhan_trades: list[DhanTradeView], max_delta_minutes: int = 60) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    used_dhan: set[int] = set()
    for tv in tv_trades:
        best_index: int | None = None
        best_abs_delta: int | None = None
        for idx, dhan in enumerate(dhan_trades):
            if idx in used_dhan or dhan.direction != tv.direction:
                continue
            delta = int((dhan.entry_time - tv.entry_time).total_seconds() / 60)
            abs_delta = abs(delta)
            if best_abs_delta is None or abs_delta < best_abs_delta:
                best_abs_delta = abs_delta
                best_index = idx
        row: dict[str, object] = {
            "tv_trade_no": tv.trade_no,
            "tv_entry_time": tv.entry_time.isoformat(sep=" "),
            "tv_exit_time": tv.exit_time.isoformat(sep=" "),
            "tv_direction": tv.direction,
            "tv_signal": tv.signal,
            "tv_pnl_inr": round(tv.pnl_inr, 2),
        }
        if best_index is not None and best_abs_delta is not None and best_abs_delta <= max_delta_minutes:
            dhan = dhan_trades[best_index]
            used_dhan.add(best_index)
            row.update(
                {
                    "match_status": "matched",
                    "dhan_trade_no": dhan.trade_no,
                    "dhan_entry_time": dhan.entry_time.isoformat(sep=" "),
                    "dhan_exit_time": dhan.exit_time.isoformat(sep=" "),
                    "dhan_direction": dhan.direction,
                    "dhan_pivot_label": dhan.pivot_label,
                    "dhan_pnl_inr": round(dhan.trade_pnl_inr, 2),
                    "entry_time_delta_minutes": int((dhan.entry_time - tv.entry_time).total_seconds() / 60),
                    "exit_time_delta_minutes": int((dhan.exit_time - tv.exit_time).total_seconds() / 60),
                    "pnl_diff_inr": round(dhan.trade_pnl_inr - tv.pnl_inr, 2),
                    "pivot_match": tv.signal.replace("Retest ", "").strip() == dhan.pivot_label if tv.signal.startswith("Retest ") else tv.signal.strip() == dhan.pivot_label,
                }
            )
        else:
            row["match_status"] = "tv_only"
        rows.append(row)

    for idx, dhan in enumerate(dhan_trades):
        if idx in used_dhan:
            continue
        rows.append(
            {
                "match_status": "dhan_only",
                "dhan_trade_no": dhan.trade_no,
                "dhan_entry_time": dhan.entry_time.isoformat(sep=" "),
                "dhan_exit_time": dhan.exit_time.isoformat(sep=" "),
                "dhan_direction": dhan.direction,
                "dhan_pivot_label": dhan.pivot_label,
                "dhan_pnl_inr": round(dhan.trade_pnl_inr, 2),
            }
        )
    return rows


def summarize_time_aligned(rows: list[dict[str, object]]) -> dict[str, object]:
    matched = [row for row in rows if row.get("match_status") == "matched"]
    entry_abs = [abs(int(row["entry_time_delta_minutes"])) for row in matched]
    exit_abs = [abs(int(row["exit_time_delta_minutes"])) for row in matched]
    pnl_abs = [abs(float(row["pnl_diff_inr"])) for row in matched]
    return {
        "matched": len(matched),
        "tv_only": sum(1 for row in rows if row.get("match_status") == "tv_only"),
        "dhan_only": sum(1 for row in rows if row.get("match_status") == "dhan_only"),
        "pivot_match_count": sum(1 for row in matched if row.get("pivot_match") is True),
        "avg_abs_entry_delta_minutes": round(sum(entry_abs) / len(entry_abs), 2) if entry_abs else None,
        "avg_abs_exit_delta_minutes": round(sum(exit_abs) / len(exit_abs), 2) if exit_abs else None,
        "avg_abs_pnl_diff_inr": round(sum(pnl_abs) / len(pnl_abs), 2) if pnl_abs else None,
    }


def write_rows(path: Path, rows: Iterable[dict[str, object]]) -> None:
    rows = list(rows)
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def currency(value: float) -> str:
    sign = "-" if value < 0 else ""
    return f"{sign}Rs {abs(value):,.0f}"


def scale_points(values: list[float], *, min_value: float | None = None, max_value: float | None = None, x_count: int | None = None) -> list[tuple[float, float]]:
    if not values:
        return []
    lo = min_value if min_value is not None else min(values)
    hi = max_value if max_value is not None else max(values)
    if math.isclose(lo, hi):
        lo -= 1.0
        hi += 1.0
    denom = max((x_count if x_count is not None else len(values)) - 1, 1)
    points: list[tuple[float, float]] = []
    for idx, value in enumerate(values):
        x = MARGIN_LEFT + (idx / denom) * PLOT_W
        y_ratio = (value - lo) / (hi - lo)
        y = MARGIN_TOP + (1.0 - y_ratio) * PLOT_H
        points.append((x, y))
    return points


def grid_lines(y_ticks: list[tuple[float, str]], x_ticks: list[tuple[float, str]]) -> str:
    parts: list[str] = []
    for y, label in y_ticks:
        parts.append(f'<line x1="{MARGIN_LEFT}" y1="{y:.2f}" x2="{WIDTH-MARGIN_RIGHT}" y2="{y:.2f}" stroke="{GRID}" stroke-dasharray="4 6" />')
        parts.append(f'<text x="{MARGIN_LEFT-12}" y="{y+5:.2f}" text-anchor="end" font-size="12" fill="{MUTED}" font-family="Helvetica, Arial, sans-serif">{escape(label)}</text>')
    for x, label in x_ticks:
        parts.append(f'<line x1="{x:.2f}" y1="{MARGIN_TOP}" x2="{x:.2f}" y2="{HEIGHT-MARGIN_BOTTOM}" stroke="{GRID}" stroke-dasharray="4 6" />')
        parts.append(f'<text x="{x:.2f}" y="{HEIGHT-MARGIN_BOTTOM+24}" text-anchor="middle" font-size="12" fill="{MUTED}" font-family="Helvetica, Arial, sans-serif">{escape(label)}</text>')
    parts.append(f'<rect x="{MARGIN_LEFT}" y="{MARGIN_TOP}" width="{PLOT_W}" height="{PLOT_H}" fill="none" stroke="{TEXT}" stroke-width="1.2" />')
    return "".join(parts)


def y_ticks(min_value: float, max_value: float, formatter) -> list[tuple[float, str]]:
    if math.isclose(min_value, max_value):
        min_value -= 1.0
        max_value += 1.0
    ticks: list[tuple[float, str]] = []
    for idx in range(5):
        ratio = idx / 4
        value = max_value - ratio * (max_value - min_value)
        y = MARGIN_TOP + ratio * PLOT_H
        ticks.append((y, formatter(value)))
    return ticks


def polyline(points: list[tuple[float, float]], color: str, width: float = 3.0, dashed: bool = False) -> str:
    if not points:
        return ""
    data = " ".join(f"{x:.2f},{y:.2f}" for x, y in points)
    dash = ' stroke-dasharray="8 8"' if dashed else ""
    return f'<polyline fill="none" stroke="{color}" stroke-width="{width}" stroke-linejoin="round" stroke-linecap="round"{dash} points="{data}" />'


def legend(items: list[tuple[str, str]], x: float = WIDTH - 280, y: float = 48) -> str:
    parts: list[str] = []
    for idx, (label, color) in enumerate(items):
        yy = y + idx * 22
        parts.append(f'<line x1="{x}" y1="{yy}" x2="{x+24}" y2="{yy}" stroke="{color}" stroke-width="4" stroke-linecap="round" />')
        parts.append(f'<text x="{x+34}" y="{yy+4}" font-size="13" fill="{TEXT}" font-family="Helvetica, Arial, sans-serif">{escape(label)}</text>')
    return "".join(parts)


def svg_shell(title: str, subtitle: str, body: str) -> str:
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" viewBox="0 0 {WIDTH} {HEIGHT}">
<rect width="100%" height="100%" fill="{BG}" />
<rect x="18" y="18" width="{WIDTH-36}" height="{HEIGHT-36}" rx="24" fill="{PANEL}" stroke="{GRID}" />
<text x="{MARGIN_LEFT}" y="42" font-size="28" font-weight="700" fill="{TEXT}" font-family="Helvetica, Arial, sans-serif">{escape(title)}</text>
<text x="{MARGIN_LEFT}" y="66" font-size="14" fill="{MUTED}" font-family="Helvetica, Arial, sans-serif">{escape(subtitle)}</text>
{body}
</svg>"""


def write_overlay_chart(title: str, subtitle: str, tv_values: list[float], dhan_values: list[float], labels: list[str], output: Path, formatter) -> None:
    max_len = max(len(tv_values), len(dhan_values), 1)
    all_values = (tv_values + dhan_values) or [0.0]
    lo = min(all_values)
    hi = max(all_values)
    body = [
        grid_lines(
            y_ticks(lo, hi, formatter),
            [(MARGIN_LEFT + (idx / max(len(labels) - 1, 1)) * PLOT_W, label) for idx, label in enumerate(labels)],
        ),
        polyline(scale_points(tv_values, min_value=lo, max_value=hi, x_count=max_len), BLUE, 3.4),
        polyline(scale_points(dhan_values, min_value=lo, max_value=hi, x_count=max_len), GOLD, 2.8, dashed=True),
        legend([("TradingView", BLUE), ("Dhan", GOLD)]),
    ]
    output.write_text(svg_shell(title, subtitle, "".join(body)), encoding="utf-8")


def write_entry_delta_chart(rows: list[dict[str, object]], output: Path) -> None:
    paired = [row for row in rows if row.get("match_status") == "matched"]
    values = [int(row["entry_time_delta_minutes"]) for row in paired]
    if not values:
        output.write_text(svg_shell("Entry Delta", "No paired trades available.", ""), encoding="utf-8")
        return
    lo = min(min(values), 0)
    hi = max(max(values), 0)
    body = [
        grid_lines(
            y_ticks(lo, hi, lambda v: f"{int(round(v))} min"),
            [
                (MARGIN_LEFT, "T1"),
                (MARGIN_LEFT + 0.25 * PLOT_W, f"T{max(len(values)//4,1)}"),
                (MARGIN_LEFT + 0.5 * PLOT_W, f"T{max(len(values)//2,1)}"),
                (MARGIN_LEFT + 0.75 * PLOT_W, f"T{max((3*len(values))//4,1)}"),
                (WIDTH - MARGIN_RIGHT, f"T{len(values)}"),
            ],
        )
    ]
    zero_y = scale_points([0.0], min_value=lo, max_value=hi)[0][1]
    slot = PLOT_W / max(len(values), 1)
    bar_w = max(slot - 2, 1)
    for idx, value in enumerate(values):
        x = MARGIN_LEFT + idx * slot
        y = scale_points([float(value)], min_value=lo, max_value=hi)[0][1]
        top = min(y, zero_y)
        height = max(abs(zero_y - y), 1)
        color = GREEN if value >= 0 else RED
        body.append(f'<rect x="{x:.2f}" y="{top:.2f}" width="{bar_w:.2f}" height="{height:.2f}" fill="{color}" opacity="0.85" />')
    output.write_text(svg_shell("Entry Time Delta", "Dhan entry time minus TradingView entry time by trade sequence.", "".join(body)), encoding="utf-8")


def build_dashboard(
    output_dir: Path,
    tv_summary: dict[str, float | int | None],
    dhan_summary: dict[str, float | int | None],
    comparison_summary: dict[str, object],
    time_aligned_summary: dict[str, object],
    rows: list[dict[str, object]],
) -> None:
    cards = [
        ("TV Net PnL", currency(float(tv_summary["net_pnl_inr"]))),
        ("Dhan Net PnL", currency(float(dhan_summary["net_pnl_inr"]))),
        ("PnL Gap", currency(float(comparison_summary["net_pnl_diff_inr"]))),
        ("TV Trades", str(tv_summary["trades"])),
        ("Dhan Trades", str(dhan_summary["trades"])),
        ("Direction Matches", f"{comparison_summary['direction_match_count']}/{comparison_summary['paired_by_sequence']}"),
        ("Pivot Matches", f"{comparison_summary['pivot_match_count']}/{comparison_summary['paired_by_sequence']}"),
        ("Time-Matched", f"{time_aligned_summary['matched']}"),
        ("Time Avg Entry Delta", f"{time_aligned_summary['avg_abs_entry_delta_minutes']} min" if time_aligned_summary["avg_abs_entry_delta_minutes"] is not None else "NA"),
    ]
    card_html = "".join(
        f'<div class="card"><div class="label">{escape(label)}</div><div class="value">{escape(value)}</div></div>'
        for label, value in cards
    )
    table_rows = "".join(
        "<tr>"
        f"<td>{row['sequence']}</td>"
        f"<td>{escape(str(row.get('presence', '')))}</td>"
        f"<td>{escape(str(row.get('tv_entry_time', ''))[:16])}</td>"
        f"<td>{escape(str(row.get('dhan_entry_time', ''))[:16])}</td>"
        f"<td>{escape(str(row.get('tv_direction', '')))}</td>"
        f"<td>{escape(str(row.get('dhan_direction', '')))}</td>"
        f"<td>{escape(str(row.get('tv_signal', '')))}</td>"
        f"<td>{escape(str(row.get('dhan_pivot_label', '')))}</td>"
        f"<td>{escape(str(row.get('entry_time_delta_minutes', '')))}</td>"
        f"<td>{escape(str(row.get('pnl_diff_inr', '')))}</td>"
        "</tr>"
        for row in rows
    )
    html = f"""<!doctype html>
<html>
<head>
  <meta charset="utf-8" />
  <title>TV vs Dhan Comparison</title>
  <style>
    body {{ font-family: Helvetica, Arial, sans-serif; margin: 0; background: {BG}; color: {TEXT}; }}
    .wrap {{ max-width: 1320px; margin: 0 auto; padding: 28px; }}
    .grid {{ display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 14px; margin-bottom: 22px; }}
    .card {{ background: {PANEL}; border: 1px solid {GRID}; border-radius: 16px; padding: 16px 18px; }}
    .label {{ color: {MUTED}; font-size: 13px; margin-bottom: 6px; }}
    .value {{ font-size: 28px; font-weight: 700; }}
    .chart {{ background: {PANEL}; border: 1px solid {GRID}; border-radius: 18px; padding: 16px; margin-bottom: 20px; }}
    .chart img {{ width: 100%; height: auto; display: block; border-radius: 12px; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
    th, td {{ padding: 8px 10px; border-bottom: 1px solid {GRID}; text-align: left; }}
    th {{ color: {MUTED}; font-weight: 600; }}
  </style>
</head>
<body>
  <div class="wrap">
    <h1>TradingView vs Dhan Comparison</h1>
    <p>TradingView export versus fresh Dhan exact-port backtest on the overlapping window 2025-09-08 to 2026-03-25.</p>
    <div class="grid">{card_html}</div>
    <section class="chart"><h2>Trade-by-Trade Table</h2><table><thead><tr><th>#</th><th>Presence</th><th>TV Entry</th><th>Dhan Entry</th><th>TV Dir</th><th>Dhan Dir</th><th>TV Signal</th><th>Dhan Pivot</th><th>Entry Delta (min)</th><th>PnL Diff (Rs)</th></tr></thead><tbody>{table_rows}</tbody></table></section>
    <section class="chart"><h2>Equity Overlay</h2><img src="equity_overlay.svg" alt="equity_overlay.svg" /></section>
    <section class="chart"><h2>Cumulative PnL Overlay</h2><img src="cumulative_pnl_overlay.svg" alt="cumulative_pnl_overlay.svg" /></section>
    <section class="chart"><h2>Per-Trade PnL Overlay</h2><img src="per_trade_pnl_overlay.svg" alt="per_trade_pnl_overlay.svg" /></section>
    <section class="chart"><h2>Time-Aligned Entry Delta</h2><img src="entry_time_delta.svg" alt="entry_time_delta.svg" /></section>
  </div>
</body>
</html>"""
    (output_dir / "comparison_dashboard.html").write_text(html, encoding="utf-8")


def main() -> None:
    args = parse_args()
    output_dir = args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)

    tv_trades = load_tv_trades(args.tv_csv)
    dhan_trades, dhan_summary = load_dhan_trades(args.dhan_dir)
    tv_summary = summarize_tv(tv_trades)
    sequence_rows = build_sequence_rows(tv_trades, dhan_trades)
    comparison_summary = build_comparison_summary(sequence_rows, tv_summary, dhan_summary)
    time_aligned_rows = build_time_aligned_rows(tv_trades, dhan_trades)
    time_aligned_summary = summarize_time_aligned(time_aligned_rows)

    tv_equity = [INITIAL_CAPITAL + trade.cumulative_pnl_inr for trade in tv_trades]
    dhan_equity = [trade.equity for trade in dhan_trades]
    tv_cum = [trade.cumulative_pnl_inr for trade in tv_trades]
    dhan_cum = [trade.equity - INITIAL_CAPITAL for trade in dhan_trades]
    tv_per_trade = [trade.pnl_inr for trade in tv_trades]
    dhan_per_trade = [trade.trade_pnl_inr for trade in dhan_trades]
    labels = ["T1", f"T{max(max(len(tv_trades), len(dhan_trades))//4,1)}", f"T{max(max(len(tv_trades), len(dhan_trades))//2,1)}", f"T{max((3*max(len(tv_trades), len(dhan_trades)))//4,1)}", f"T{max(len(tv_trades), len(dhan_trades))}"]

    write_rows(output_dir / "trade_by_trade_comparison.csv", sequence_rows)
    write_rows(output_dir / "time_aligned_trade_matches.csv", time_aligned_rows)
    write_overlay_chart(
        "Equity Overlay",
        "Base capital Rs 10,00,000. TradingView uses exported strategy PnL; Dhan uses fresh exact-port 10L-compounded curve.",
        tv_equity,
        dhan_equity,
        labels,
        output_dir / "equity_overlay.svg",
        currency,
    )
    write_overlay_chart(
        "Cumulative PnL Overlay",
        "Cumulative rupee PnL by trade sequence.",
        tv_cum,
        dhan_cum,
        labels,
        output_dir / "cumulative_pnl_overlay.svg",
        currency,
    )
    write_overlay_chart(
        "Per-Trade PnL Overlay",
        "Rupee PnL per trade by sequence.",
        tv_per_trade,
        dhan_per_trade,
        labels,
        output_dir / "per_trade_pnl_overlay.svg",
        currency,
    )
    write_entry_delta_chart(time_aligned_rows, output_dir / "entry_time_delta.svg")

    payload = {
        "tv_summary": tv_summary,
        "dhan_summary": dhan_summary,
        "comparison_summary": comparison_summary,
        "time_aligned_summary": time_aligned_summary,
        "tv_csv": str(args.tv_csv),
        "dhan_dir": str(args.dhan_dir),
        "output_dir": str(output_dir),
    }
    (output_dir / "comparison_summary.json").write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    build_dashboard(output_dir, tv_summary, dhan_summary, comparison_summary, time_aligned_summary, sequence_rows)
    print(json.dumps(payload, indent=2, default=str))


if __name__ == "__main__":
    main()
