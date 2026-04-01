#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from html import escape
from pathlib import Path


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
class TradeRow:
    entry_time: datetime
    exit_time: datetime
    direction: str
    entry_price: float
    exit_price: float
    pnl_points: float
    reason: str


@dataclass(frozen=True)
class EquityRow:
    exit_time: datetime
    equity: float
    trade_pnl_inr: float
    qty: float


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build SVG charts for the rejection strategy outputs.")
    parser.add_argument(
        "--analysis-dir",
        type=Path,
        default=Path("/Users/sajal/Documents/AlgoPine/output/analysis/rejection_strategy_dhan_2021-08-04_2026-03-27"),
    )
    return parser.parse_args()


def load_trades(path: Path) -> list[TradeRow]:
    with path.open() as handle:
        rows = list(csv.DictReader(handle))
    return [
        TradeRow(
            entry_time=datetime.fromisoformat(row["entry_time"]),
            exit_time=datetime.fromisoformat(row["exit_time"]),
            direction=row["direction"],
            entry_price=float(row["entry_price"]),
            exit_price=float(row["exit_price"]),
            pnl_points=float(row["pnl_points"]),
            reason=row["reason"],
        )
        for row in rows
    ]


def load_equity_curve(path: Path) -> list[EquityRow]:
    with path.open() as handle:
        rows = list(csv.DictReader(handle))
    return [
        EquityRow(
            exit_time=datetime.fromisoformat(row["exit_time"]),
            equity=float(row["equity"]),
            trade_pnl_inr=float(row["trade_pnl_inr"]),
            qty=float(row["qty"]),
        )
        for row in rows
    ]


def currency(value: float) -> str:
    sign = "-" if value < 0 else ""
    return f"{sign}Rs {abs(value):,.0f}"


def number(value: float) -> str:
    return f"{value:,.2f}"


def month_key(ts: datetime) -> str:
    return ts.strftime("%Y-%m")


def year_key(ts: datetime) -> str:
    return ts.strftime("%Y")


def rolling_mean(values: list[float], window: int) -> list[float | None]:
    result: list[float | None] = []
    running = 0.0
    for idx, value in enumerate(values):
        running += value
        if idx >= window:
            running -= values[idx - window]
        if idx + 1 < window:
            result.append(None)
        else:
            result.append(running / window)
    return result


def drawdown_series(equity: list[float]) -> list[float]:
    peak = equity[0] if equity else 0.0
    dd: list[float] = []
    for value in equity:
        peak = max(peak, value)
        dd.append(value - peak)
    return dd


def histogram(values: list[float], bins: int) -> tuple[list[float], list[int]]:
    if not values:
        return [], []
    lo = min(values)
    hi = max(values)
    if math.isclose(lo, hi):
        return [lo, hi], [len(values)]
    step = (hi - lo) / bins
    edges = [lo + step * idx for idx in range(bins + 1)]
    counts = [0 for _ in range(bins)]
    for value in values:
        idx = min(int((value - lo) / step), bins - 1)
        counts[idx] += 1
    return edges, counts


def svg_shell(title: str, subtitle: str, body: str) -> str:
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" viewBox="0 0 {WIDTH} {HEIGHT}">
<rect width="100%" height="100%" fill="{BG}" />
<rect x="18" y="18" width="{WIDTH-36}" height="{HEIGHT-36}" rx="24" fill="{PANEL}" stroke="{GRID}" />
<text x="{MARGIN_LEFT}" y="42" font-size="28" font-weight="700" fill="{TEXT}" font-family="Helvetica, Arial, sans-serif">{escape(title)}</text>
<text x="{MARGIN_LEFT}" y="66" font-size="14" fill="{MUTED}" font-family="Helvetica, Arial, sans-serif">{escape(subtitle)}</text>
{body}
</svg>"""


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


def scale_points(values: list[float], min_value: float | None = None, max_value: float | None = None) -> list[tuple[float, float]]:
    if not values:
        return []
    lo = min_value if min_value is not None else min(values)
    hi = max_value if max_value is not None else max(values)
    if math.isclose(lo, hi):
        lo -= 1.0
        hi += 1.0
    points: list[tuple[float, float]] = []
    for idx, value in enumerate(values):
        x = MARGIN_LEFT + (idx / max(len(values) - 1, 1)) * PLOT_W
        y_ratio = (value - lo) / (hi - lo)
        y = MARGIN_TOP + (1.0 - y_ratio) * PLOT_H
        points.append((x, y))
    return points


def tick_positions(values: list[float], labels: list[str]) -> list[tuple[float, str]]:
    if not values:
        return []
    result: list[tuple[float, str]] = []
    count = len(values)
    for idx, label in enumerate(labels):
        if count == 1:
            x = MARGIN_LEFT
        else:
            x = MARGIN_LEFT + (idx / max(len(labels) - 1, 1)) * PLOT_W
        result.append((x, label))
    return result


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


def area_under(points: list[tuple[float, float]], baseline_y: float, fill: str, opacity: float = 0.18) -> str:
    if not points:
        return ""
    data = " ".join(f"{x:.2f},{y:.2f}" for x, y in points)
    first_x = points[0][0]
    last_x = points[-1][0]
    return f'<polygon fill="{fill}" opacity="{opacity}" points="{first_x:.2f},{baseline_y:.2f} {data} {last_x:.2f},{baseline_y:.2f}" />'


def legend(items: list[tuple[str, str]], x: float = WIDTH - 290, y: float = 48) -> str:
    parts: list[str] = []
    for idx, (label, color) in enumerate(items):
        yy = y + idx * 22
        parts.append(f'<line x1="{x}" y1="{yy}" x2="{x+24}" y2="{yy}" stroke="{color}" stroke-width="4" stroke-linecap="round" />')
        parts.append(f'<text x="{x+34}" y="{yy+4}" font-size="13" fill="{TEXT}" font-family="Helvetica, Arial, sans-serif">{escape(label)}</text>')
    return "".join(parts)


def make_equity_chart(rows: list[EquityRow], output: Path) -> None:
    equity = [row.equity for row in rows]
    points = scale_points(equity)
    body = [
        grid_lines(
            y_ticks(min(equity), max(equity), currency),
            tick_positions(
                [0, 1, 2, 3, 4],
                [rows[0].exit_time.strftime("%b %Y"), rows[len(rows)//4].exit_time.strftime("%b %Y"), rows[len(rows)//2].exit_time.strftime("%b %Y"), rows[(3*len(rows))//4].exit_time.strftime("%b %Y"), rows[-1].exit_time.strftime("%b %Y")],
            ),
        ),
        area_under(points, HEIGHT - MARGIN_BOTTOM, GREEN),
        polyline(points, GREEN, 3.5),
    ]
    output.write_text(svg_shell("Compounded Equity Curve", "Initial capital Rs 10,00,000, order size 100% of equity.", "".join(body)), encoding="utf-8")


def make_drawdown_chart(rows: list[EquityRow], output: Path) -> None:
    dd = drawdown_series([row.equity for row in rows])
    points = scale_points(dd, min_value=min(dd), max_value=0.0)
    zero_y = scale_points([0.0], min_value=min(dd), max_value=0.0)[0][1]
    body = [
        grid_lines(
            y_ticks(min(dd), 0.0, currency),
            tick_positions(
                [0, 1, 2, 3, 4],
                [rows[0].exit_time.strftime("%b %Y"), rows[len(rows)//4].exit_time.strftime("%b %Y"), rows[len(rows)//2].exit_time.strftime("%b %Y"), rows[(3*len(rows))//4].exit_time.strftime("%b %Y"), rows[-1].exit_time.strftime("%b %Y")],
            ),
        ),
        area_under(points, zero_y, RED, 0.22),
        polyline(points, RED, 3.2),
    ]
    output.write_text(svg_shell("Drawdown Curve", "Under-water equity in rupees relative to running peak.", "".join(body)), encoding="utf-8")


def make_monthly_pnl_chart(rows: list[EquityRow], output: Path) -> None:
    monthly: dict[str, float] = defaultdict(float)
    for row in rows:
        monthly[month_key(row.exit_time)] += row.trade_pnl_inr
    labels = sorted(monthly)
    values = [monthly[label] for label in labels]
    lo = min(0.0, min(values))
    hi = max(0.0, max(values))
    if math.isclose(lo, hi):
        lo -= 1.0
        hi += 1.0
    body = [
        grid_lines(
            y_ticks(lo, hi, currency),
            tick_positions(
                list(range(6)),
                [labels[0], labels[len(labels)//4], labels[len(labels)//2], labels[(3*len(labels))//4], labels[-1]],
            ),
        )
    ]
    zero_y = scale_points([0.0], min_value=lo, max_value=hi)[0][1]
    bar_w = max(PLOT_W / max(len(values), 1) - 2, 1)
    for idx, value in enumerate(values):
        x = MARGIN_LEFT + idx * (PLOT_W / max(len(values), 1))
        y = scale_points([value], min_value=lo, max_value=hi)[0][1]
        top = min(y, zero_y)
        height = abs(zero_y - y)
        color = GREEN if value >= 0 else RED
        body.append(f'<rect x="{x:.2f}" y="{top:.2f}" width="{bar_w:.2f}" height="{max(height,1):.2f}" fill="{color}" opacity="0.9" />')
    output.write_text(svg_shell("Monthly PnL", "Monthly realized PnL from the compounded 10L curve.", "".join(body)), encoding="utf-8")


def make_yearly_return_chart(yearly_rows: list[dict], output: Path) -> None:
    labels = [str(row["year"]) for row in yearly_rows]
    values = [float(row["return_pct"]) for row in yearly_rows]
    lo = min(0.0, min(values))
    hi = max(0.0, max(values))
    if math.isclose(lo, hi):
        lo -= 1.0
        hi += 1.0
    body = [
        grid_lines(
            y_ticks(lo, hi, lambda v: f"{v:.1f}%"),
            tick_positions(list(range(len(labels))), labels),
        )
    ]
    zero_y = scale_points([0.0], min_value=lo, max_value=hi)[0][1]
    slot = PLOT_W / max(len(values), 1)
    bar_w = max(slot - 20, 18)
    for idx, value in enumerate(values):
        x = MARGIN_LEFT + idx * slot + (slot - bar_w) / 2
        y = scale_points([value], min_value=lo, max_value=hi)[0][1]
        top = min(y, zero_y)
        height = max(abs(zero_y - y), 1)
        color = GREEN if value >= 0 else RED
        body.append(f'<rect x="{x:.2f}" y="{top:.2f}" width="{bar_w:.2f}" height="{height:.2f}" rx="8" fill="{color}" opacity="0.9" />')
        body.append(f'<text x="{x + bar_w/2:.2f}" y="{top - 8:.2f}" text-anchor="middle" font-size="12" fill="{TEXT}" font-family="Helvetica, Arial, sans-serif">{value:.1f}%</text>')
    output.write_text(svg_shell("Yearly Returns", "Calendar-year compounded returns from the 10L equity curve.", "".join(body)), encoding="utf-8")


def make_yearly_pnl_chart(yearly_rows: list[dict], output: Path) -> None:
    labels = [str(row["year"]) for row in yearly_rows]
    values = [float(row["net_pnl_inr"]) for row in yearly_rows]
    lo = min(0.0, min(values))
    hi = max(0.0, max(values))
    if math.isclose(lo, hi):
        lo -= 1.0
        hi += 1.0
    body = [
        grid_lines(
            y_ticks(lo, hi, currency),
            tick_positions(list(range(len(labels))), labels),
        )
    ]
    zero_y = scale_points([0.0], min_value=lo, max_value=hi)[0][1]
    slot = PLOT_W / max(len(values), 1)
    bar_w = max(slot - 20, 18)
    for idx, value in enumerate(values):
        x = MARGIN_LEFT + idx * slot + (slot - bar_w) / 2
        y = scale_points([value], min_value=lo, max_value=hi)[0][1]
        top = min(y, zero_y)
        height = max(abs(zero_y - y), 1)
        color = GREEN if value >= 0 else RED
        body.append(f'<rect x="{x:.2f}" y="{top:.2f}" width="{bar_w:.2f}" height="{height:.2f}" rx="8" fill="{color}" opacity="0.9" />')
        body.append(f'<text x="{x + bar_w/2:.2f}" y="{top - 8:.2f}" text-anchor="middle" font-size="12" fill="{TEXT}" font-family="Helvetica, Arial, sans-serif">{number(value/1000)}k</text>')
    output.write_text(svg_shell("Yearly Net PnL", "Calendar-year net profit in rupees under 100% equity sizing.", "".join(body)), encoding="utf-8")


def make_histogram_chart(rows: list[EquityRow], output: Path) -> None:
    values = [row.trade_pnl_inr for row in rows]
    edges, counts = histogram(values, 36)
    body = [
        grid_lines(
            y_ticks(0.0, float(max(counts) if counts else 1), lambda v: f"{int(round(v))}"),
            tick_positions(
                [0, 1, 2, 3, 4],
                [currency(edges[0]), currency(edges[len(edges)//4]), currency(edges[len(edges)//2]), currency(edges[(3*len(edges))//4]), currency(edges[-1])],
            ),
        )
    ]
    bar_w = PLOT_W / max(len(counts), 1) - 2
    max_count = max(counts) if counts else 1
    for idx, count in enumerate(counts):
        x = MARGIN_LEFT + idx * (PLOT_W / max(len(counts), 1))
        y = MARGIN_TOP + (1.0 - (count / max_count if max_count else 0.0)) * PLOT_H
        color = GREEN if edges[idx] >= 0 else RED
        body.append(f'<rect x="{x:.2f}" y="{y:.2f}" width="{max(bar_w,1):.2f}" height="{HEIGHT-MARGIN_BOTTOM-y:.2f}" fill="{color}" opacity="0.85" />')
    output.write_text(svg_shell("Trade PnL Distribution", "Histogram of per-trade PnL in rupees under 100% equity sizing.", "".join(body)), encoding="utf-8")


def make_expectancy_chart(rows: list[EquityRow], output: Path) -> None:
    per_trade = [row.trade_pnl_inr for row in rows]
    cumulative_avg: list[float] = []
    running = 0.0
    for idx, value in enumerate(per_trade, start=1):
        running += value
        cumulative_avg.append(running / idx)
    rolling = rolling_mean(per_trade, 50)
    rolling_values = [value if value is not None else cumulative_avg[idx] for idx, value in enumerate(rolling)]
    lo = min(min(cumulative_avg), min(rolling_values))
    hi = max(max(cumulative_avg), max(rolling_values))
    lo = min(lo, 0.0)
    hi = max(hi, 0.0)
    y0 = scale_points([0.0], min_value=lo, max_value=hi)[0][1]
    body = [
        grid_lines(
            y_ticks(lo, hi, currency),
            tick_positions(
                [0, 1, 2, 3, 4],
                ["Trade 1", f"Trade {len(rows)//4}", f"Trade {len(rows)//2}", f"Trade {(3*len(rows))//4}", f"Trade {len(rows)}"],
            ),
        ),
        f'<line x1="{MARGIN_LEFT}" y1="{y0:.2f}" x2="{WIDTH-MARGIN_RIGHT}" y2="{y0:.2f}" stroke="{SLATE}" stroke-width="1.5" stroke-dasharray="10 8" />',
        polyline(scale_points(cumulative_avg, min_value=lo, max_value=hi), BLUE, 3.4),
        polyline(scale_points(rolling_values, min_value=lo, max_value=hi), GOLD, 2.4, dashed=True),
        legend([("Cumulative expectancy per trade", BLUE), ("Rolling 50-trade expectancy", GOLD)], x=WIDTH - 350, y=48),
    ]
    output.write_text(svg_shell("Expectancy Curve", "Average rupee PnL per trade over time, plus rolling 50-trade expectancy.", "".join(body)), encoding="utf-8")


def build_monthly_summary(rows: list[EquityRow]) -> list[dict]:
    monthly: dict[str, dict] = {}
    for row in rows:
        key = month_key(row.exit_time)
        year = row.exit_time.year
        if key not in monthly:
            monthly[key] = {
                "month": key,
                "year": year,
                "trades": 0,
                "net_pnl_inr": 0.0,
                "wins": 0,
                "gross_profit_inr": 0.0,
                "gross_loss_inr": 0.0,
            }
        item = monthly[key]
        item["trades"] += 1
        item["net_pnl_inr"] += row.trade_pnl_inr
        if row.trade_pnl_inr > 0:
            item["wins"] += 1
            item["gross_profit_inr"] += row.trade_pnl_inr
        elif row.trade_pnl_inr < 0:
            item["gross_loss_inr"] += -row.trade_pnl_inr
    out: list[dict] = []
    for key in sorted(monthly):
        item = monthly[key]
        out.append(
            {
                "month": item["month"],
                "year": item["year"],
                "trades": item["trades"],
                "net_pnl_inr": round(item["net_pnl_inr"], 2),
                "win_rate_pct": round((item["wins"] / item["trades"]) * 100.0, 2) if item["trades"] else 0.0,
                "profit_factor": None if item["gross_loss_inr"] == 0 else round(item["gross_profit_inr"] / item["gross_loss_inr"], 3),
            }
        )
    return out


def build_yearly_extremes(monthly_rows: list[dict]) -> list[dict]:
    by_year: dict[int, list[dict]] = defaultdict(list)
    for row in monthly_rows:
        by_year[int(row["year"])].append(row)
    out: list[dict] = []
    for year in sorted(by_year):
        rows = by_year[year]
        best = max(rows, key=lambda row: float(row["net_pnl_inr"]))
        worst = min(rows, key=lambda row: float(row["net_pnl_inr"]))
        out.append(
            {
                "year": year,
                "best_month": best["month"],
                "best_month_pnl_inr": best["net_pnl_inr"],
                "best_month_trades": best["trades"],
                "worst_month": worst["month"],
                "worst_month_pnl_inr": worst["net_pnl_inr"],
                "worst_month_trades": worst["trades"],
            }
        )
    return out


def write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def build_dashboard(summary: dict, yearly_rows: list[dict], yearly_extremes: list[dict], output_dir: Path) -> None:
    cards = [
        ("Net Profit", currency(summary["net_pnl_inr"])),
        ("Return", f'{summary["net_return_pct"]:.2f}%'),
        ("Profit Factor", f'{summary["profit_factor"]:.3f}'),
        ("Win Rate", f'{summary["win_rate_pct"]:.2f}%'),
        ("Max Drawdown", currency(summary["max_drawdown_inr"])),
        ("Trades", str(summary["total_trades"])),
    ]
    card_html = "".join(
        f'<div class="card"><div class="label">{escape(label)}</div><div class="value">{escape(value)}</div></div>'
        for label, value in cards
    )
    chart_files = [
        "compounded_equity_curve.svg",
        "drawdown_curve.svg",
        "monthly_pnl.svg",
        "yearly_returns.svg",
        "yearly_net_pnl.svg",
        "trade_pnl_distribution.svg",
        "expectancy_curve.svg",
    ]
    charts_html = "".join(
        f'<section class="chart"><h2>{escape(path.replace("_", " ").replace(".svg", "").title())}</h2><img src="{escape(path)}" alt="{escape(path)}" /></section>'
        for path in chart_files
    )
    yearly_table_rows = "".join(
        "<tr>"
        f"<td>{row['year']}</td>"
        f"<td>{currency(float(row['start_capital']))}</td>"
        f"<td>{currency(float(row['end_capital']))}</td>"
        f"<td>{currency(float(row['net_pnl_inr']))}</td>"
        f"<td>{float(row['return_pct']):.2f}%</td>"
        f"<td>{row['trades']}</td>"
        f"<td>{float(row['win_rate_pct']):.2f}%</td>"
        f"<td>{float(row['profit_factor']):.3f}</td>"
        f"<td>{float(row['risk_reward_ratio_inr']):.3f}</td>"
        f"<td>{currency(float(row['expectancy_inr']))}</td>"
        f"<td>{currency(float(row['max_drawdown_inr']))}</td>"
        "</tr>"
        for row in yearly_rows
    )
    extremes_rows = "".join(
        "<tr>"
        f"<td>{row['year']}</td>"
        f"<td>{row['best_month']}</td>"
        f"<td>{currency(float(row['best_month_pnl_inr']))}</td>"
        f"<td>{row['best_month_trades']}</td>"
        f"<td>{row['worst_month']}</td>"
        f"<td>{currency(float(row['worst_month_pnl_inr']))}</td>"
        f"<td>{row['worst_month_trades']}</td>"
        "</tr>"
        for row in yearly_extremes
    )
    html = f"""<!doctype html>
<html>
<head>
  <meta charset="utf-8" />
  <title>Rejection Strategy Chart Pack</title>
  <style>
    body {{ font-family: Helvetica, Arial, sans-serif; margin: 0; background: {BG}; color: {TEXT}; }}
    .wrap {{ max-width: 1320px; margin: 0 auto; padding: 28px; }}
    h1 {{ margin: 0 0 10px; }}
    .sub {{ color: {MUTED}; margin-bottom: 24px; }}
    .grid {{ display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 14px; margin-bottom: 22px; }}
    .card {{ background: {PANEL}; border: 1px solid {GRID}; border-radius: 16px; padding: 16px 18px; }}
    .label {{ color: {MUTED}; font-size: 13px; margin-bottom: 6px; }}
    .value {{ font-size: 28px; font-weight: 700; }}
    .chart {{ background: {PANEL}; border: 1px solid {GRID}; border-radius: 18px; padding: 16px; margin-bottom: 20px; }}
    .chart img {{ width: 100%; height: auto; display: block; border-radius: 12px; }}
    h2 {{ margin: 0 0 12px; font-size: 18px; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 14px; }}
    th, td {{ padding: 10px 12px; border-bottom: 1px solid {GRID}; text-align: left; }}
    th {{ color: {MUTED}; font-weight: 600; }}
  </style>
</head>
<body>
  <div class="wrap">
    <h1>Rejection Strategy Chart Pack</h1>
    <div class="sub">BANKNIFTY, full available Dhan intraday history from 2021-08-04 to 2026-03-27, compounded from Rs 10,00,000 at 100% equity.</div>
    <div class="grid">{card_html}</div>
    <section class="chart">
      <h2>Year Comparison</h2>
      <table>
        <thead>
          <tr>
            <th>Year</th>
            <th>Start</th>
            <th>End</th>
            <th>Net PnL</th>
            <th>Return</th>
            <th>Trades</th>
            <th>Win Rate</th>
            <th>PF</th>
            <th>RR</th>
            <th>Expectancy</th>
            <th>Max DD</th>
          </tr>
        </thead>
        <tbody>{yearly_table_rows}</tbody>
      </table>
    </section>
    <section class="chart">
      <h2>Best And Worst Months By Year</h2>
      <table>
        <thead>
          <tr>
            <th>Year</th>
            <th>Best Month</th>
            <th>Best PnL</th>
            <th>Trades</th>
            <th>Worst Month</th>
            <th>Worst PnL</th>
            <th>Trades</th>
          </tr>
        </thead>
        <tbody>{extremes_rows}</tbody>
      </table>
    </section>
    {charts_html}
  </div>
</body>
</html>"""
    (output_dir / "chart_pack.html").write_text(html, encoding="utf-8")


def main() -> None:
    args = parse_args()
    analysis_dir = args.analysis_dir
    trades = load_trades(analysis_dir / "trades.csv")
    equity_rows = load_equity_curve(analysis_dir / "capital_10L_compounded_equity_curve.csv")
    summary = json.loads((analysis_dir / "capital_10L_compounded_summary.json").read_text())
    yearly_rows = json.loads((analysis_dir / "yearly_summary_10L_compounded.json").read_text())
    monthly_rows = build_monthly_summary(equity_rows)
    yearly_extremes = build_yearly_extremes(monthly_rows)

    write_csv(analysis_dir / "monthly_summary_10L_compounded.csv", monthly_rows)
    (analysis_dir / "monthly_summary_10L_compounded.json").write_text(json.dumps(monthly_rows, indent=2), encoding="utf-8")
    write_csv(analysis_dir / "yearly_best_worst_months_10L_compounded.csv", yearly_extremes)
    (analysis_dir / "yearly_best_worst_months_10L_compounded.json").write_text(json.dumps(yearly_extremes, indent=2), encoding="utf-8")

    make_equity_chart(equity_rows, analysis_dir / "compounded_equity_curve.svg")
    make_drawdown_chart(equity_rows, analysis_dir / "drawdown_curve.svg")
    make_monthly_pnl_chart(equity_rows, analysis_dir / "monthly_pnl.svg")
    make_yearly_return_chart(yearly_rows, analysis_dir / "yearly_returns.svg")
    make_yearly_pnl_chart(yearly_rows, analysis_dir / "yearly_net_pnl.svg")
    make_histogram_chart(equity_rows, analysis_dir / "trade_pnl_distribution.svg")
    make_expectancy_chart(equity_rows, analysis_dir / "expectancy_curve.svg")
    build_dashboard(summary, yearly_rows, yearly_extremes, analysis_dir)

    print(
        json.dumps(
            {
                "analysis_dir": str(analysis_dir),
                "charts": [
                    "compounded_equity_curve.svg",
                    "drawdown_curve.svg",
                    "monthly_pnl.svg",
                    "yearly_returns.svg",
                    "yearly_net_pnl.svg",
                    "trade_pnl_distribution.svg",
                    "expectancy_curve.svg",
                    "chart_pack.html",
                ],
                "trades": len(trades),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
