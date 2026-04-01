#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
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
class OptionTrade:
    trade_no: int
    direction: str
    option_side: str
    option_symbol: str
    option_expiry: str
    entry_time: datetime
    exit_time: datetime
    entry_spot_price: float
    exit_spot_price: float
    option_entry_price: float
    option_exit_price: float
    option_points_captured: float
    option_points_mfe: float
    option_points_mae: float
    option_pnl_inr_1lot: float
    option_profitable: bool
    notes: str
    trade_quantity: int
    lot_size: int

    @property
    def holding_minutes(self) -> float:
        return (self.exit_time - self.entry_time).total_seconds() / 60.0

    @property
    def option_return_pct(self) -> float:
        if self.option_entry_price == 0:
            return 0.0
        return (self.option_points_captured / self.option_entry_price) * 100.0

    @property
    def overnight(self) -> bool:
        return self.entry_time.date() != self.exit_time.date()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Analyze enriched option trade CSV outputs.")
    parser.add_argument(
        "--input",
        type=Path,
        required=True,
        help="Enriched option-trade CSV, for example output/nifty_rejection_strategy_options_final.csv",
    )
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--rolling-window", type=int, default=20)
    return parser.parse_args()


def load_trades(path: Path) -> list[OptionTrade]:
    with path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    return [
        OptionTrade(
            trade_no=int(row["trade_no"]),
            direction=row["direction"],
            option_side=row["option_side"],
            option_symbol=row["option_symbol"],
            option_expiry=row["option_expiry"],
            entry_time=datetime.fromisoformat(row["entry_time"]),
            exit_time=datetime.fromisoformat(row["exit_time"]),
            entry_spot_price=float(row["entry_spot_price"]),
            exit_spot_price=float(row["exit_spot_price"]),
            option_entry_price=float(row["option_entry_price"]),
            option_exit_price=float(row["option_exit_price"]),
            option_points_captured=float(row["option_points_captured"]),
            option_points_mfe=float(row["option_points_mfe"]),
            option_points_mae=float(row["option_points_mae"]),
            option_pnl_inr_1lot=float(row["option_pnl_inr_1lot"]),
            option_profitable=row["option_profitable"].strip().lower() == "true",
            notes=row.get("notes", ""),
            trade_quantity=int(float(row.get("trade_quantity", 0) or 0)),
            lot_size=int(float(row.get("lot_size", 0) or 0)),
        )
        for row in rows
    ]


def safe_div(numerator: float, denominator: float) -> float | None:
    if denominator == 0:
        return None
    return numerator / denominator


def iso_week_key(ts: datetime) -> str:
    iso_year, iso_week, _ = ts.isocalendar()
    return f"{iso_year}-W{iso_week:02d}"


def month_key(ts: datetime) -> str:
    return ts.strftime("%Y-%m")


def weekday_key(ts: datetime) -> str:
    return ts.strftime("%A")


def hour_key(ts: datetime) -> str:
    return ts.strftime("%H:00")


def summary_stats(trades: list[OptionTrade]) -> dict[str, float | int | None]:
    pnls_points = [trade.option_points_captured for trade in trades]
    pnls_inr = [trade.option_pnl_inr_1lot for trade in trades]
    returns = [trade.option_return_pct for trade in trades]
    winners_points = [value for value in pnls_points if value > 0]
    losers_points_abs = [-value for value in pnls_points if value < 0]
    winners_inr = [value for value in pnls_inr if value > 0]
    losers_inr_abs = [-value for value in pnls_inr if value < 0]
    mae_abs = [abs(trade.option_points_mae) for trade in trades]
    mfe = [trade.option_points_mfe for trade in trades]
    holding = [trade.holding_minutes for trade in trades]
    profitable = sum(1 for trade in trades if trade.option_points_captured > 0)
    losing = sum(1 for trade in trades if trade.option_points_captured < 0)
    flat = len(trades) - profitable - losing
    avg_winner_points = statistics.mean(winners_points) if winners_points else 0.0
    avg_loser_points = statistics.mean(losers_points_abs) if losers_points_abs else 0.0
    avg_winner_inr = statistics.mean(winners_inr) if winners_inr else 0.0
    avg_loser_inr = statistics.mean(losers_inr_abs) if losers_inr_abs else 0.0
    gross_profit_points = sum(winners_points)
    gross_loss_points = sum(losers_points_abs)
    gross_profit_inr = sum(winners_inr)
    gross_loss_inr = sum(losers_inr_abs)
    equity_points = 0.0
    peak_points = 0.0
    max_dd_points = 0.0
    equity_inr = 0.0
    peak_inr = 0.0
    max_dd_inr = 0.0
    max_win_streak = 0
    max_loss_streak = 0
    current_win_streak = 0
    current_loss_streak = 0
    for points, inr in zip(pnls_points, pnls_inr, strict=True):
        equity_points += points
        peak_points = max(peak_points, equity_points)
        max_dd_points = max(max_dd_points, peak_points - equity_points)
        equity_inr += inr
        peak_inr = max(peak_inr, equity_inr)
        max_dd_inr = max(max_dd_inr, peak_inr - equity_inr)
        if points > 0:
            current_win_streak += 1
            current_loss_streak = 0
        elif points < 0:
            current_loss_streak += 1
            current_win_streak = 0
        else:
            current_win_streak = 0
            current_loss_streak = 0
        max_win_streak = max(max_win_streak, current_win_streak)
        max_loss_streak = max(max_loss_streak, current_loss_streak)

    point_std = statistics.stdev(pnls_points) if len(pnls_points) > 1 else 0.0
    return_std = statistics.stdev(returns) if len(returns) > 1 else 0.0
    payoff_ratio_points = safe_div(avg_winner_points, avg_loser_points)
    payoff_ratio_inr = safe_div(avg_winner_inr, avg_loser_inr)
    win_rate = safe_div(profitable, len(trades)) or 0.0
    loss_rate = safe_div(losing, len(trades)) or 0.0
    kelly = None
    if payoff_ratio_points and payoff_ratio_points > 0:
        kelly = win_rate - (loss_rate / payoff_ratio_points)
    efficiency = [
        safe_div(trade.option_points_captured, trade.option_points_mfe)
        for trade in trades
        if trade.option_points_mfe > 0 and trade.option_points_captured > 0
    ]
    efficiency = [item for item in efficiency if item is not None]
    return {
        "total_trades": len(trades),
        "winning_trades": profitable,
        "losing_trades": losing,
        "flat_trades": flat,
        "win_rate_pct": round(win_rate * 100.0, 2),
        "loss_rate_pct": round(loss_rate * 100.0, 2),
        "long_trades": sum(1 for trade in trades if trade.direction == "LONG"),
        "short_trades": sum(1 for trade in trades if trade.direction == "SHORT"),
        "call_trades": sum(1 for trade in trades if trade.option_side == "CE"),
        "put_trades": sum(1 for trade in trades if trade.option_side == "PE"),
        "overnight_trades": sum(1 for trade in trades if trade.overnight),
        "net_points": round(sum(pnls_points), 2),
        "gross_profit_points": round(gross_profit_points, 2),
        "gross_loss_points": round(gross_loss_points, 2),
        "profit_factor_points": None if gross_loss_points == 0 else round(gross_profit_points / gross_loss_points, 3),
        "avg_trade_points": round(statistics.mean(pnls_points), 2),
        "median_trade_points": round(statistics.median(pnls_points), 2),
        "avg_winner_points": round(avg_winner_points, 2),
        "avg_loser_points_abs": round(avg_loser_points, 2),
        "risk_reward_ratio_points": None if payoff_ratio_points is None else round(payoff_ratio_points, 3),
        "expectancy_points": round(statistics.mean(pnls_points), 2),
        "expectancy_ratio_points": None if avg_loser_points == 0 else round(statistics.mean(pnls_points) / avg_loser_points, 3),
        "net_pnl_inr_1lot": round(sum(pnls_inr), 2),
        "gross_profit_inr_1lot": round(gross_profit_inr, 2),
        "gross_loss_inr_1lot": round(gross_loss_inr, 2),
        "profit_factor_inr_1lot": None if gross_loss_inr == 0 else round(gross_profit_inr / gross_loss_inr, 3),
        "avg_trade_inr_1lot": round(statistics.mean(pnls_inr), 2),
        "median_trade_inr_1lot": round(statistics.median(pnls_inr), 2),
        "avg_winner_inr_1lot": round(avg_winner_inr, 2),
        "avg_loser_inr_1lot_abs": round(avg_loser_inr, 2),
        "risk_reward_ratio_inr": None if payoff_ratio_inr is None else round(payoff_ratio_inr, 3),
        "expectancy_inr_1lot": round(statistics.mean(pnls_inr), 2),
        "avg_option_return_pct": round(statistics.mean(returns), 3),
        "median_option_return_pct": round(statistics.median(returns), 3),
        "trade_return_std_pct": round(return_std, 3),
        "sqn_points": None if point_std == 0 else round((math.sqrt(len(trades)) * statistics.mean(pnls_points)) / point_std, 3),
        "sharpe_like_trade_returns": None if return_std == 0 else round(statistics.mean(returns) / return_std, 3),
        "kelly_fraction": None if kelly is None else round(kelly, 4),
        "kelly_pct": None if kelly is None else round(kelly * 100.0, 2),
        "avg_mfe_points": round(statistics.mean(mfe), 2),
        "median_mfe_points": round(statistics.median(mfe), 2),
        "avg_mae_points_abs": round(statistics.mean(mae_abs), 2),
        "median_mae_points_abs": round(statistics.median(mae_abs), 2),
        "avg_positive_capture_vs_mfe_pct": None if not efficiency else round(statistics.mean(efficiency) * 100.0, 2),
        "max_drawdown_points": round(max_dd_points, 2),
        "max_drawdown_inr_1lot": round(max_dd_inr, 2),
        "recovery_factor_points": None if max_dd_points == 0 else round(sum(pnls_points) / max_dd_points, 3),
        "recovery_factor_inr_1lot": None if max_dd_inr == 0 else round(sum(pnls_inr) / max_dd_inr, 3),
        "avg_holding_minutes": round(statistics.mean(holding), 2),
        "median_holding_minutes": round(statistics.median(holding), 2),
        "max_holding_minutes": round(max(holding), 2),
        "min_holding_minutes": round(min(holding), 2),
        "max_win_streak": max_win_streak,
        "max_loss_streak": max_loss_streak,
        "best_trade_points": round(max(pnls_points), 2),
        "worst_trade_points": round(min(pnls_points), 2),
        "best_trade_inr_1lot": round(max(pnls_inr), 2),
        "worst_trade_inr_1lot": round(min(pnls_inr), 2),
    }


def build_equity_curve(trades: list[OptionTrade]) -> list[dict[str, float | str | int]]:
    rows: list[dict[str, float | str | int]] = []
    cumulative_points = 0.0
    cumulative_inr = 0.0
    peak_points = 0.0
    peak_inr = 0.0
    cumulative_expectancy_points = 0.0
    cumulative_expectancy_inr = 0.0
    for idx, trade in enumerate(trades, start=1):
        cumulative_points += trade.option_points_captured
        cumulative_inr += trade.option_pnl_inr_1lot
        peak_points = max(peak_points, cumulative_points)
        peak_inr = max(peak_inr, cumulative_inr)
        cumulative_expectancy_points = cumulative_points / idx
        cumulative_expectancy_inr = cumulative_inr / idx
        rows.append(
            {
                "trade_no": trade.trade_no,
                "entry_time": trade.entry_time.isoformat(sep=" "),
                "exit_time": trade.exit_time.isoformat(sep=" "),
                "direction": trade.direction,
                "option_side": trade.option_side,
                "option_symbol": trade.option_symbol,
                "trade_points": round(trade.option_points_captured, 4),
                "trade_pnl_inr_1lot": round(trade.option_pnl_inr_1lot, 4),
                "cumulative_points": round(cumulative_points, 4),
                "cumulative_pnl_inr_1lot": round(cumulative_inr, 4),
                "drawdown_points": round(peak_points - cumulative_points, 4),
                "drawdown_inr_1lot": round(peak_inr - cumulative_inr, 4),
                "cumulative_expectancy_points": round(cumulative_expectancy_points, 4),
                "cumulative_expectancy_inr_1lot": round(cumulative_expectancy_inr, 4),
            }
        )
    return rows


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


def build_expectancy_curve(trades: list[OptionTrade], window: int) -> list[dict[str, float | int | None]]:
    points = [trade.option_points_captured for trade in trades]
    inr = [trade.option_pnl_inr_1lot for trade in trades]
    cumulative_points: list[float] = []
    cumulative_inr: list[float] = []
    running_points = 0.0
    running_inr = 0.0
    for idx, trade in enumerate(trades, start=1):
        running_points += trade.option_points_captured
        running_inr += trade.option_pnl_inr_1lot
        cumulative_points.append(running_points / idx)
        cumulative_inr.append(running_inr / idx)
    rolling_points = rolling_mean(points, window)
    rolling_inr = rolling_mean(inr, window)
    rows: list[dict[str, float | int | None]] = []
    for idx, trade in enumerate(trades):
        rows.append(
            {
                "trade_no": trade.trade_no,
                "entry_time": trade.entry_time.isoformat(sep=" "),
                "exit_time": trade.exit_time.isoformat(sep=" "),
                "cumulative_expectancy_points": round(cumulative_points[idx], 4),
                "rolling_expectancy_points": None if rolling_points[idx] is None else round(rolling_points[idx], 4),
                "cumulative_expectancy_inr_1lot": round(cumulative_inr[idx], 4),
                "rolling_expectancy_inr_1lot": None if rolling_inr[idx] is None else round(rolling_inr[idx], 4),
            }
        )
    return rows


def aggregate_bucket(trades: list[OptionTrade], key_func) -> list[dict[str, float | int | str | None]]:
    buckets: dict[str, list[OptionTrade]] = defaultdict(list)
    for trade in trades:
        buckets[key_func(trade.exit_time)].append(trade)

    rows: list[dict[str, float | int | str | None]] = []
    for key in sorted(buckets):
        items = buckets[key]
        points = [trade.option_points_captured for trade in items]
        inr = [trade.option_pnl_inr_1lot for trade in items]
        winners = [value for value in points if value > 0]
        losers_abs = [-value for value in points if value < 0]
        gross_profit = sum(winners)
        gross_loss = sum(losers_abs)
        avg_winner = statistics.mean(winners) if winners else 0.0
        avg_loser = statistics.mean(losers_abs) if losers_abs else 0.0
        equity = 0.0
        peak = 0.0
        max_dd = 0.0
        for value in inr:
            equity += value
            peak = max(peak, equity)
            max_dd = max(max_dd, peak - equity)
        rows.append(
            {
                "bucket": key,
                "trades": len(items),
                "wins": sum(1 for value in points if value > 0),
                "losses": sum(1 for value in points if value < 0),
                "win_rate_pct": round((sum(1 for value in points if value > 0) / len(items)) * 100.0, 2),
                "net_points": round(sum(points), 2),
                "avg_points": round(statistics.mean(points), 2),
                "gross_profit_points": round(gross_profit, 2),
                "gross_loss_points": round(gross_loss, 2),
                "profit_factor_points": None if gross_loss == 0 else round(gross_profit / gross_loss, 3),
                "avg_winner_points": round(avg_winner, 2),
                "avg_loser_points_abs": round(avg_loser, 2),
                "risk_reward_ratio_points": None if avg_loser == 0 else round(avg_winner / avg_loser, 3),
                "expectancy_points": round(statistics.mean(points), 2),
                "net_pnl_inr_1lot": round(sum(inr), 2),
                "avg_pnl_inr_1lot": round(statistics.mean(inr), 2),
                "max_drawdown_inr_1lot": round(max_dd, 2),
                "avg_holding_minutes": round(statistics.mean([trade.holding_minutes for trade in items]), 2),
                "overnight_trades": sum(1 for trade in items if trade.overnight),
            }
        )
    return rows


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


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


def tick_positions(labels: list[str]) -> list[tuple[float, str]]:
    result: list[tuple[float, str]] = []
    for idx, label in enumerate(labels):
        x = MARGIN_LEFT + (idx / max(len(labels) - 1, 1)) * PLOT_W if labels else MARGIN_LEFT
        result.append((x, label))
    return result


def grid_lines(y_tick_rows: list[tuple[float, str]], x_tick_rows: list[tuple[float, str]]) -> str:
    parts: list[str] = []
    for y, label in y_tick_rows:
        parts.append(f'<line x1="{MARGIN_LEFT}" y1="{y:.2f}" x2="{WIDTH-MARGIN_RIGHT}" y2="{y:.2f}" stroke="{GRID}" stroke-dasharray="4 6" />')
        parts.append(f'<text x="{MARGIN_LEFT-12}" y="{y+5:.2f}" text-anchor="end" font-size="12" fill="{MUTED}" font-family="Helvetica, Arial, sans-serif">{label}</text>')
    for x, label in x_tick_rows:
        parts.append(f'<line x1="{x:.2f}" y1="{MARGIN_TOP}" x2="{x:.2f}" y2="{HEIGHT-MARGIN_BOTTOM}" stroke="{GRID}" stroke-dasharray="4 6" />')
        parts.append(f'<text x="{x:.2f}" y="{HEIGHT-MARGIN_BOTTOM+24}" text-anchor="middle" font-size="12" fill="{MUTED}" font-family="Helvetica, Arial, sans-serif">{label}</text>')
    parts.append(f'<rect x="{MARGIN_LEFT}" y="{MARGIN_TOP}" width="{PLOT_W}" height="{PLOT_H}" fill="none" stroke="{TEXT}" stroke-width="1.2" />')
    return "".join(parts)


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


def legend(items: list[tuple[str, str]], x: float, y: float) -> str:
    parts: list[str] = []
    for idx, (label, color) in enumerate(items):
        yy = y + idx * 22
        parts.append(f'<line x1="{x}" y1="{yy}" x2="{x+24}" y2="{yy}" stroke="{color}" stroke-width="4" stroke-linecap="round" />')
        parts.append(f'<text x="{x+34}" y="{yy+4}" font-size="13" fill="{TEXT}" font-family="Helvetica, Arial, sans-serif">{label}</text>')
    return "".join(parts)


def svg_shell(title: str, subtitle: str, body: str) -> str:
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" viewBox="0 0 {WIDTH} {HEIGHT}">
<rect width="100%" height="100%" fill="{BG}" />
<rect x="18" y="18" width="{WIDTH-36}" height="{HEIGHT-36}" rx="24" fill="{PANEL}" stroke="{GRID}" />
<text x="{MARGIN_LEFT}" y="42" font-size="28" font-weight="700" fill="{TEXT}" font-family="Helvetica, Arial, sans-serif">{title}</text>
<text x="{MARGIN_LEFT}" y="66" font-size="14" fill="{MUTED}" font-family="Helvetica, Arial, sans-serif">{subtitle}</text>
{body}
</svg>"""


def write_equity_chart(equity_rows: list[dict], output: Path) -> None:
    values = [float(row["cumulative_pnl_inr_1lot"]) for row in equity_rows]
    labels = [
        equity_rows[0]["exit_time"][:7],
        equity_rows[len(equity_rows) // 4]["exit_time"][:7],
        equity_rows[len(equity_rows) // 2]["exit_time"][:7],
        equity_rows[(3 * len(equity_rows)) // 4]["exit_time"][:7],
        equity_rows[-1]["exit_time"][:7],
    ]
    points = scale_points(values)
    body = [
        grid_lines(y_ticks(min(values), max(values), lambda v: f"{v:,.0f}"), tick_positions(labels)),
        area_under(points, HEIGHT - MARGIN_BOTTOM, GREEN),
        polyline(points, GREEN, 3.4),
    ]
    output.write_text(svg_shell("Equity Curve", "Cumulative one-lot rupee PnL by exit order.", "".join(body)), encoding="utf-8")


def write_drawdown_chart(equity_rows: list[dict], output: Path) -> None:
    values = [float(row["drawdown_inr_1lot"]) * -1.0 for row in equity_rows]
    min_value = min(values)
    max_value = max(values)
    points = scale_points(values, min_value=min_value, max_value=max_value if max_value > min_value else min_value + 1.0)
    labels = [
        equity_rows[0]["exit_time"][:7],
        equity_rows[len(equity_rows) // 4]["exit_time"][:7],
        equity_rows[len(equity_rows) // 2]["exit_time"][:7],
        equity_rows[(3 * len(equity_rows)) // 4]["exit_time"][:7],
        equity_rows[-1]["exit_time"][:7],
    ]
    baseline = scale_points([0.0], min_value=min_value, max_value=max_value if max_value > min_value else min_value + 1.0)[0][1]
    body = [
        grid_lines(y_ticks(min_value, max_value if max_value > min_value else min_value + 1.0, lambda v: f"{v:,.0f}"), tick_positions(labels)),
        area_under(points, baseline, RED, 0.22),
        polyline(points, RED, 3.2),
    ]
    output.write_text(svg_shell("Drawdown Curve", "Under-water one-lot rupee PnL from running peak.", "".join(body)), encoding="utf-8")


def write_expectancy_chart(expectancy_rows: list[dict], output: Path, window: int) -> None:
    cumulative = [float(row["cumulative_expectancy_inr_1lot"]) for row in expectancy_rows]
    rolling = [
        float(row["rolling_expectancy_inr_1lot"]) if row["rolling_expectancy_inr_1lot"] is not None else cumulative[idx]
        for idx, row in enumerate(expectancy_rows)
    ]
    lo = min(min(cumulative), min(rolling), 0.0)
    hi = max(max(cumulative), max(rolling), 0.0)
    y0 = scale_points([0.0], min_value=lo, max_value=hi if hi > lo else lo + 1.0)[0][1]
    labels = ["Trade 1", f"Trade {len(expectancy_rows)//4}", f"Trade {len(expectancy_rows)//2}", f"Trade {(3*len(expectancy_rows))//4}", f"Trade {len(expectancy_rows)}"]
    body = [
        grid_lines(y_ticks(lo, hi if hi > lo else lo + 1.0, lambda v: f"{v:,.0f}"), tick_positions(labels)),
        f'<line x1="{MARGIN_LEFT}" y1="{y0:.2f}" x2="{WIDTH-MARGIN_RIGHT}" y2="{y0:.2f}" stroke="{SLATE}" stroke-width="1.5" stroke-dasharray="10 8" />',
        polyline(scale_points(cumulative, min_value=lo, max_value=hi if hi > lo else lo + 1.0), BLUE, 3.4),
        polyline(scale_points(rolling, min_value=lo, max_value=hi if hi > lo else lo + 1.0), GOLD, 2.5, dashed=True),
        legend([("Cumulative expectancy", BLUE), (f"Rolling {window}-trade expectancy", GOLD)], x=WIDTH - 320, y=48),
    ]
    output.write_text(svg_shell("Expectancy Curve", "Average one-lot rupee PnL per trade over time.", "".join(body)), encoding="utf-8")


def build_report(summary: dict[str, float | int | None]) -> str:
    lines = [
        "# Option Trade Analysis",
        "",
        "## Core",
        f"- Total trades: {summary['total_trades']}",
        f"- Wins / losses / flat: {summary['winning_trades']} / {summary['losing_trades']} / {summary['flat_trades']}",
        f"- Win rate: {summary['win_rate_pct']}%",
        f"- Net points: {summary['net_points']}",
        f"- Net one-lot PnL: Rs {summary['net_pnl_inr_1lot']:,}",
        f"- Profit factor: {summary['profit_factor_points']}",
        f"- Risk-reward ratio: {summary['risk_reward_ratio_points']}",
        f"- Expectancy: {summary['expectancy_points']} points, Rs {summary['expectancy_inr_1lot']:,} per one-lot trade",
        "",
        "## Risk",
        f"- Max drawdown: {summary['max_drawdown_points']} points, Rs {summary['max_drawdown_inr_1lot']:,}",
        f"- Recovery factor: {summary['recovery_factor_points']} points basis, {summary['recovery_factor_inr_1lot']} INR basis",
        f"- SQN: {summary['sqn_points']}",
        f"- Kelly %: {summary['kelly_pct']}",
        f"- Sharpe-like trade return ratio: {summary['sharpe_like_trade_returns']}",
        "",
        "## Trade Shape",
        f"- Avg winner / loser: {summary['avg_winner_points']} / {summary['avg_loser_points_abs']} points",
        f"- Avg MFE / MAE: {summary['avg_mfe_points']} / {summary['avg_mae_points_abs']} points",
        f"- Positive capture vs MFE: {summary['avg_positive_capture_vs_mfe_pct']}%",
        f"- Avg / median holding time: {summary['avg_holding_minutes']} / {summary['median_holding_minutes']} minutes",
        f"- Max win streak / loss streak: {summary['max_win_streak']} / {summary['max_loss_streak']}",
        f"- Overnight trades: {summary['overnight_trades']}",
    ]
    return "\n".join(lines) + "\n"


def main() -> None:
    args = parse_args()
    trades = load_trades(args.input)
    output_dir = args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)

    summary = summary_stats(trades)
    equity_rows = build_equity_curve(trades)
    expectancy_rows = build_expectancy_curve(trades, args.rolling_window)
    monthly_rows = aggregate_bucket(trades, month_key)
    weekly_rows = aggregate_bucket(trades, iso_week_key)
    weekday_rows = aggregate_bucket(trades, weekday_key)
    hourly_rows = aggregate_bucket(trades, hour_key)

    (output_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    (output_dir / "report.md").write_text(build_report(summary), encoding="utf-8")
    write_csv(output_dir / "equity_curve.csv", equity_rows)
    write_csv(output_dir / "expectancy_curve.csv", expectancy_rows)
    write_csv(output_dir / "monthly_summary.csv", monthly_rows)
    write_csv(output_dir / "weekly_summary.csv", weekly_rows)
    write_csv(output_dir / "weekday_summary.csv", weekday_rows)
    write_csv(output_dir / "hourly_summary.csv", hourly_rows)

    write_equity_chart(equity_rows, output_dir / "equity_curve.svg")
    write_drawdown_chart(equity_rows, output_dir / "drawdown_curve.svg")
    write_expectancy_chart(expectancy_rows, output_dir / "expectancy_curve.svg", args.rolling_window)

    print(
        json.dumps(
            {
                "input": str(args.input),
                "output_dir": str(output_dir),
                "total_trades": len(trades),
                "rolling_window": args.rolling_window,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
