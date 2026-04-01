#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
import sys
from collections import Counter, defaultdict
from datetime import date, datetime
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from alp.backfill import cached_paths_for_range, load_candles_from_parquet
from alp.backtest import aggregate_candles, parse_tradingview_export_csv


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


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Compare TradingView 5m chart export with Dhan 5m aggregation.")
    parser.add_argument(
        "--tv-csv",
        type=Path,
        default=Path("/Users/sajal/Downloads/NSE_NIFTY, 5_1ed85.csv"),
    )
    parser.add_argument(
        "--dhan-root",
        type=Path,
        default=Path("/Users/sajal/Documents/AlgoPine/data/parquet_fresh_nifty_2026-04-01/spot_1m"),
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("/Users/sajal/Documents/AlgoPine/output/analysis/tv_chart_vs_dhan_nifty_1ed85"),
    )
    return parser.parse_args()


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


def scale_points(values: list[float], min_value: float | None = None, max_value: float | None = None, x_total: int | None = None) -> list[tuple[float, float]]:
    if not values:
        return []
    lo = min_value if min_value is not None else min(values)
    hi = max_value if max_value is not None else max(values)
    if math.isclose(lo, hi):
        lo -= 1.0
        hi += 1.0
    denom = max((x_total if x_total is not None else len(values)) - 1, 1)
    points: list[tuple[float, float]] = []
    for idx, value in enumerate(values):
        x = MARGIN_LEFT + (idx / denom) * PLOT_W
        y_ratio = (value - lo) / (hi - lo)
        y = MARGIN_TOP + (1.0 - y_ratio) * PLOT_H
        points.append((x, y))
    return points


def polyline(points: list[tuple[float, float]], color: str, width: float = 3.0, dashed: bool = False) -> str:
    if not points:
        return ""
    data = " ".join(f"{x:.2f},{y:.2f}" for x, y in points)
    dash = ' stroke-dasharray="8 8"' if dashed else ""
    return f'<polyline fill="none" stroke="{color}" stroke-width="{width}" stroke-linejoin="round" stroke-linecap="round"{dash} points="{data}" />'


def legend(items: list[tuple[str, str]], x: float = WIDTH - 300, y: float = 48) -> str:
    parts: list[str] = []
    for idx, (label, color) in enumerate(items):
        yy = y + idx * 22
        parts.append(f'<line x1="{x}" y1="{yy}" x2="{x+24}" y2="{yy}" stroke="{color}" stroke-width="4" stroke-linecap="round" />')
        parts.append(f'<text x="{x+34}" y="{yy+4}" font-size="13" fill="{TEXT}" font-family="Helvetica, Arial, sans-serif">{escape(label)}</text>')
    return "".join(parts)


def currency(value: float) -> str:
    sign = "-" if value < 0 else ""
    return f"{sign}{abs(value):,.0f}"


def points(value: float) -> str:
    sign = "-" if value < 0 else ""
    return f"{sign}{abs(value):,.2f}"


def write_rows(path: Path, rows: list[dict[str, object]]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    args = parse_args()
    output_dir = args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)

    tv = parse_tradingview_export_csv(args.tv_csv)
    tv_start = tv[0].trade_date
    tv_end = tv[-1].trade_date
    dhan_paths = cached_paths_for_range(args.dhan_root, "NIFTY", tv_start, tv_end)
    dhan_1m = load_candles_from_parquet(dhan_paths, "spot_1m")
    dhan_5m = aggregate_candles(dhan_1m, 5, "dhan_5m", 1)

    tv_by = {bar.timestamp: bar for bar in tv}
    dhan_by = {bar.timestamp: bar for bar in dhan_5m}
    common = sorted(set(tv_by) & set(dhan_by))
    tv_only = sorted(set(tv_by) - set(dhan_by))
    dhan_only = sorted(set(dhan_by) - set(tv_by))

    rows: list[dict[str, object]] = []
    for ts in common:
        tv_bar = tv_by[ts]
        dhan_bar = dhan_by[ts]
        rows.append(
            {
                "timestamp": ts.isoformat(sep=" "),
                "tv_open": tv_bar.open,
                "dhan_open": dhan_bar.open,
                "open_diff": round(dhan_bar.open - tv_bar.open, 4),
                "tv_high": tv_bar.high,
                "dhan_high": dhan_bar.high,
                "high_diff": round(dhan_bar.high - tv_bar.high, 4),
                "tv_low": tv_bar.low,
                "dhan_low": dhan_bar.low,
                "low_diff": round(dhan_bar.low - tv_bar.low, 4),
                "tv_close": tv_bar.close,
                "dhan_close": dhan_bar.close,
                "close_diff": round(dhan_bar.close - tv_bar.close, 4),
                "tv_volume": tv_bar.volume,
                "dhan_volume": dhan_bar.volume,
                "volume_diff": round(dhan_bar.volume - tv_bar.volume, 4),
            }
        )

    write_rows(output_dir / "bar_comparison.csv", rows)
    write_rows(
        output_dir / "dhan_only_bars.csv",
        [{"timestamp": ts.isoformat(sep=" ")} for ts in dhan_only],
    )

    def abs_stats(key: str) -> dict[str, float | int]:
        values = [abs(float(row[key])) for row in rows]
        return {
            "mean_abs": round(sum(values) / len(values), 4),
            "median_abs": round(statistics.median(values), 4),
            "p95_abs": round(statistics.quantiles(values, n=100)[94], 4),
            "p99_abs": round(statistics.quantiles(values, n=100)[98], 4),
            "max_abs": round(max(values), 4),
        }

    summary = {
        "tv_bars": len(tv),
        "dhan_bars": len(dhan_5m),
        "common_bars": len(common),
        "tv_only_bars": len(tv_only),
        "dhan_only_bars": len(dhan_only),
        "ohlc_abs_diff": {
            "open": abs_stats("open_diff"),
            "high": abs_stats("high_diff"),
            "low": abs_stats("low_diff"),
            "close": abs_stats("close_diff"),
            "volume": abs_stats("volume_diff"),
        },
        "dhan_only_1530_bars": sum(1 for ts in dhan_only if ts.strftime("%H:%M") == "15:30"),
        "dhan_only_sample": [ts.isoformat(sep=" ") for ts in dhan_only[:10]],
    }

    close_abs = [abs(float(row["close_diff"])) for row in rows]
    open_abs = [abs(float(row["open_diff"])) for row in rows]
    high_abs = [abs(float(row["high_diff"])) for row in rows]
    low_abs = [abs(float(row["low_diff"])) for row in rows]

    close_diff_buckets = Counter()
    for value in close_abs:
        if value == 0:
            close_diff_buckets["0"] += 1
        elif value <= 0.05:
            close_diff_buckets["0-0.05"] += 1
        elif value <= 0.1:
            close_diff_buckets["0.05-0.1"] += 1
        elif value <= 0.25:
            close_diff_buckets["0.1-0.25"] += 1
        elif value <= 0.5:
            close_diff_buckets["0.25-0.5"] += 1
        else:
            close_diff_buckets[">0.5"] += 1
    summary["close_diff_buckets"] = dict(close_diff_buckets)

    daily_tv_volume: dict[str, float] = defaultdict(float)
    daily_dhan_volume: dict[str, float] = defaultdict(float)
    daily_open_915_diff: dict[str, float] = {}
    for ts in common:
        key = ts.strftime("%Y-%m-%d")
        tv_bar = tv_by[ts]
        dhan_bar = dhan_by[ts]
        daily_tv_volume[key] += tv_bar.volume
        daily_dhan_volume[key] += dhan_bar.volume
        if ts.strftime("%H:%M") == "09:15":
            daily_open_915_diff[key] = dhan_bar.open - tv_bar.open

    top_close_outliers = sorted(
        rows,
        key=lambda row: abs(float(row["close_diff"])),
        reverse=True,
    )[:15]
    summary["top_close_outliers"] = top_close_outliers
    (output_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

    timeline_labels = [
        common[0].strftime("%b %Y"),
        common[len(common) // 4].strftime("%b %Y"),
        common[len(common) // 2].strftime("%b %Y"),
        common[(3 * len(common)) // 4].strftime("%b %Y"),
        common[-1].strftime("%b %Y"),
    ]
    x_ticks = [(MARGIN_LEFT + (idx / 4) * PLOT_W, label) for idx, label in enumerate(timeline_labels)]

    tv_close = [float(row["tv_close"]) for row in rows]
    dhan_close = [float(row["dhan_close"]) for row in rows]
    lo = min(tv_close + dhan_close)
    hi = max(tv_close + dhan_close)
    body = [
        grid_lines(y_ticks(lo, hi, lambda v: f"{v:,.0f}"), x_ticks),
        polyline(scale_points(tv_close, min_value=lo, max_value=hi), BLUE, 3.2),
        polyline(scale_points(dhan_close, min_value=lo, max_value=hi), GOLD, 2.5, dashed=True),
        legend([("TradingView close", BLUE), ("Dhan close", GOLD)]),
    ]
    (output_dir / "close_overlay.svg").write_text(svg_shell("Close Overlay", "TradingView 5m close versus Dhan 5m aggregated close.", "".join(body)), encoding="utf-8")

    lo = 0.0
    hi = max(close_abs) if close_abs else 1.0
    body = [
        grid_lines(y_ticks(lo, hi, lambda v: f"{v:.2f}"), x_ticks),
        polyline(scale_points(close_abs, min_value=lo, max_value=hi), RED, 2.8),
    ]
    (output_dir / "close_abs_diff.svg").write_text(svg_shell("Absolute Close Difference", "Per-bar |Dhan close - TradingView close| in index points.", "".join(body)), encoding="utf-8")

    ohlc_labels = ["Open", "High", "Low", "Close"]
    ohlc_values = [sum(open_abs) / len(open_abs), sum(high_abs) / len(high_abs), sum(low_abs) / len(low_abs), sum(close_abs) / len(close_abs)]
    lo = 0.0
    hi = max(ohlc_values) if ohlc_values else 1.0
    body = [
        grid_lines(
            y_ticks(lo, hi, lambda v: f"{v:.2f}"),
            [(MARGIN_LEFT + (idx / max(len(ohlc_labels) - 1, 1)) * PLOT_W, label) for idx, label in enumerate(ohlc_labels)],
        )
    ]
    slot = PLOT_W / max(len(ohlc_values), 1)
    bar_w = max(slot - 40, 28)
    for idx, value in enumerate(ohlc_values):
        x = MARGIN_LEFT + idx * slot + (slot - bar_w) / 2
        y = scale_points([value], min_value=lo, max_value=hi)[0][1]
        body.append(f'<rect x="{x:.2f}" y="{y:.2f}" width="{bar_w:.2f}" height="{HEIGHT-MARGIN_BOTTOM-y:.2f}" rx="8" fill="{GREEN}" opacity="0.88" />')
    (output_dir / "ohlc_mean_abs_diff.svg").write_text(svg_shell("OHLC Mean Absolute Difference", "Average absolute bar difference between Dhan and TradingView.", "".join(body)), encoding="utf-8")

    daily_keys = sorted(set(daily_tv_volume) | set(daily_dhan_volume))
    tv_daily_vol = [daily_tv_volume[key] for key in daily_keys]
    dhan_daily_vol = [daily_dhan_volume[key] for key in daily_keys]
    label_keys = [
        daily_keys[0],
        daily_keys[len(daily_keys) // 4],
        daily_keys[len(daily_keys) // 2],
        daily_keys[(3 * len(daily_keys)) // 4],
        daily_keys[-1],
    ]
    x_ticks_daily = [(MARGIN_LEFT + (idx / 4) * PLOT_W, label) for idx, label in enumerate(label_keys)]
    lo = min(tv_daily_vol + dhan_daily_vol)
    hi = max(tv_daily_vol + dhan_daily_vol)
    body = [
        grid_lines(y_ticks(lo, hi, currency), x_ticks_daily),
        polyline(scale_points(tv_daily_vol, min_value=lo, max_value=hi), BLUE, 3.0),
        polyline(scale_points(dhan_daily_vol, min_value=lo, max_value=hi), GOLD, 2.4, dashed=True),
        legend([("TradingView daily volume", BLUE), ("Dhan daily volume", GOLD)]),
    ]
    (output_dir / "daily_volume_overlay.svg").write_text(svg_shell("Daily Volume Overlay", "Daily summed 5m volume. This is the largest feed-level divergence.", "".join(body)), encoding="utf-8")

    open_915_keys = sorted(daily_open_915_diff)
    open_915_values = [daily_open_915_diff[key] for key in open_915_keys]
    lo = min(min(open_915_values), 0.0)
    hi = max(max(open_915_values), 0.0)
    label_keys = [
        open_915_keys[0],
        open_915_keys[len(open_915_keys) // 4],
        open_915_keys[len(open_915_keys) // 2],
        open_915_keys[(3 * len(open_915_keys)) // 4],
        open_915_keys[-1],
    ]
    x_ticks_open = [(MARGIN_LEFT + (idx / 4) * PLOT_W, label) for idx, label in enumerate(label_keys)]
    body = [
        grid_lines(y_ticks(lo, hi, lambda v: f"{v:.1f}"), x_ticks_open),
    ]
    zero_y = scale_points([0.0], min_value=lo, max_value=hi)[0][1]
    slot = PLOT_W / max(len(open_915_values), 1)
    bar_w = max(slot - 2, 1)
    for idx, value in enumerate(open_915_values):
        x = MARGIN_LEFT + idx * slot
        y = scale_points([value], min_value=lo, max_value=hi)[0][1]
        top = min(y, zero_y)
        height = max(abs(zero_y - y), 1)
        color = GREEN if value >= 0 else RED
        body.append(f'<rect x="{x:.2f}" y="{top:.2f}" width="{bar_w:.2f}" height="{height:.2f}" fill="{color}" opacity="0.85" />')
    (output_dir / "open_915_diff.svg").write_text(svg_shell("09:15 Open Difference", "Dhan open minus TradingView open on the first 5m bar of each day.", "".join(body)), encoding="utf-8")

    extra_counts = Counter(ts.strftime("%Y-%m") for ts in dhan_only if ts.strftime("%H:%M") == "15:30")
    month_labels = sorted(extra_counts)
    month_values = [extra_counts[label] for label in month_labels]
    lo = 0.0
    hi = max(month_values) if month_values else 1.0
    body = [
        grid_lines(
            y_ticks(lo, hi, lambda v: f"{int(round(v))}"),
            [(MARGIN_LEFT + (idx / max(len(month_labels) - 1, 1)) * PLOT_W, label) for idx, label in enumerate(month_labels)],
        )
    ]
    slot = PLOT_W / max(len(month_values), 1)
    bar_w = max(slot - 16, 14)
    for idx, value in enumerate(month_values):
        x = MARGIN_LEFT + idx * slot + (slot - bar_w) / 2
        y = scale_points([float(value)], min_value=lo, max_value=hi)[0][1]
        body.append(f'<rect x="{x:.2f}" y="{y:.2f}" width="{bar_w:.2f}" height="{HEIGHT-MARGIN_BOTTOM-y:.2f}" rx="8" fill="{SLATE}" opacity="0.9" />')
    (output_dir / "extra_1530_bars_by_month.svg").write_text(svg_shell("Extra Dhan 15:30 Bars", "Count of Dhan-only closing-auction style bars by month.", "".join(body)), encoding="utf-8")

    top_rows_html = "".join(
        "<tr>"
        f"<td>{escape(str(row['timestamp']))}</td>"
        f"<td>{float(row['tv_open']):.2f}</td>"
        f"<td>{float(row['dhan_open']):.2f}</td>"
        f"<td>{float(row['tv_close']):.2f}</td>"
        f"<td>{float(row['dhan_close']):.2f}</td>"
        f"<td>{float(row['close_diff']):.2f}</td>"
        f"<td>{float(row['volume_diff']):,.0f}</td>"
        "</tr>"
        for row in top_close_outliers[:12]
    )

    cards = [
        ("Common Bars", str(len(common))),
        ("TV-only Bars", str(len(tv_only))),
        ("Dhan-only Bars", str(len(dhan_only))),
        ("Dhan-only 15:30 Bars", str(summary["dhan_only_1530_bars"])),
        ("Mean Abs Open Diff", f"{summary['ohlc_abs_diff']['open']['mean_abs']:.3f}"),
        ("Mean Abs Close Diff", f"{summary['ohlc_abs_diff']['close']['mean_abs']:.3f}"),
        ("Mean Abs High Diff", f"{summary['ohlc_abs_diff']['high']['mean_abs']:.3f}"),
        ("Mean Abs Low Diff", f"{summary['ohlc_abs_diff']['low']['mean_abs']:.3f}"),
    ]
    card_html = "".join(
        f'<div class="card"><div class="label">{escape(label)}</div><div class="value">{escape(value)}</div></div>'
        for label, value in cards
    )

    html = f"""<!doctype html>
<html>
<head>
  <meta charset="utf-8" />
  <title>TradingView vs Dhan Chart Data</title>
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
    <h1>TradingView vs Dhan Chart Data</h1>
    <p>Comparison of TradingView 5m export and fresh Dhan 1m data aggregated to 5m for the overlapping period.</p>
    <p>Major differences: Dhan has extra 15:30 bars on 24 sessions, TradingView volume differs materially, and the largest OHLC drift is concentrated in the 09:15 opening bar. Highs and lows are otherwise almost identical.</p>
    <div class="grid">{card_html}</div>
    <section class="chart"><h2>Top Close Outliers</h2><table><thead><tr><th>Timestamp</th><th>TV Open</th><th>Dhan Open</th><th>TV Close</th><th>Dhan Close</th><th>Close Diff</th><th>Volume Diff</th></tr></thead><tbody>{top_rows_html}</tbody></table></section>
    <section class="chart"><h2>Close Overlay</h2><img src="close_overlay.svg" alt="close_overlay.svg" /></section>
    <section class="chart"><h2>Absolute Close Difference</h2><img src="close_abs_diff.svg" alt="close_abs_diff.svg" /></section>
    <section class="chart"><h2>OHLC Mean Absolute Difference</h2><img src="ohlc_mean_abs_diff.svg" alt="ohlc_mean_abs_diff.svg" /></section>
    <section class="chart"><h2>Daily Volume Overlay</h2><img src="daily_volume_overlay.svg" alt="daily_volume_overlay.svg" /></section>
    <section class="chart"><h2>09:15 Open Difference</h2><img src="open_915_diff.svg" alt="open_915_diff.svg" /></section>
    <section class="chart"><h2>Extra Dhan 15:30 Bars</h2><img src="extra_1530_bars_by_month.svg" alt="extra_1530_bars_by_month.svg" /></section>
  </div>
</body>
</html>"""
    (output_dir / "comparison_dashboard.html").write_text(html, encoding="utf-8")
    print(json.dumps({"output_dir": str(output_dir), "summary": summary}, indent=2))


if __name__ == "__main__":
    main()
