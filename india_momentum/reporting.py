from __future__ import annotations

import csv
import json
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .models import BacktestResult, BacktestTrade, ScanCandidate, SignalEvent


def write_scan_report(
    output_dir: Path,
    *,
    scan_date: str,
    execution_date: str,
    regime: dict[str, Any],
    candidates: list[ScanCandidate],
) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "metadata.json").write_text(
        json.dumps(
            {
                "scan_date": scan_date,
                "execution_date": execution_date,
                "regime": regime,
                "candidate_count": len(candidates),
            },
            indent=2,
            default=str,
        ),
        encoding="utf-8",
    )
    _write_csv(output_dir / "candidates.csv", [asdict(candidate) for candidate in candidates])
    return output_dir


def write_backtest_report(output_dir: Path, result: BacktestResult) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    summary = summarize_backtest_result(result)
    (output_dir / "metadata.json").write_text(
        json.dumps({**result.metadata, "performance_summary": summary["overview"]}, indent=2, default=str),
        encoding="utf-8",
    )
    (output_dir / "performance_summary.json").write_text(
        json.dumps(summary, indent=2, default=str),
        encoding="utf-8",
    )
    _write_csv(output_dir / "trades.csv", [asdict(trade) for trade in result.trades])
    _write_csv(
        output_dir / "signals.csv",
        [
            {
                "signal_type": signal.signal_type,
                "timestamp": signal.timestamp.isoformat(),
                "symbol": signal.symbol,
                "price": signal.price,
                "details": json.dumps(signal.details, default=str),
            }
            for signal in result.signals
        ],
    )
    _write_csv(output_dir / "equity_curve.csv", result.equity_curve)
    _write_csv(output_dir / "daily_pnl.csv", result.daily_pnl)
    _write_csv(output_dir / "candidates.csv", result.candidates)
    _write_csv(output_dir / "setup_stats.csv", summary["setup_stats"])
    _write_setup_reports(output_dir / "setup_reports", result.trades, summary["setup_stats"])
    return output_dir


def write_paper_report(output_dir: Path, payload: dict[str, Any]) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "metadata.json").write_text(
        json.dumps(payload.get("metadata", {}), indent=2, default=str),
        encoding="utf-8",
    )
    for filename in ("candidates.csv", "signals.csv", "trades.csv", "orders.csv", "fills.csv", "positions.csv"):
        rows = payload.get(filename.removesuffix(".csv"), [])
        _write_csv(output_dir / filename, rows)
    return output_dir


def _write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def summarize_backtest_result(result: BacktestResult) -> dict[str, Any]:
    trades = result.trades
    total_trades = len(trades)
    wins = [trade for trade in trades if trade.realized_pnl > 0]
    losses = [trade for trade in trades if trade.realized_pnl < 0]
    gross_pnl = sum(trade.gross_pnl for trade in trades)
    total_transaction_costs = sum(trade.transaction_costs for trade in trades)
    gross_profit = sum(trade.realized_pnl for trade in wins)
    gross_loss = sum(trade.realized_pnl for trade in losses)
    net_pnl = sum(trade.realized_pnl for trade in trades)
    total_r = sum(trade.realized_r for trade in trades)
    total_actual_risk = sum(trade.actual_risk_amount for trade in trades)
    average_risk_utilization = (
        sum(trade.risk_utilization for trade in trades) / total_trades * 100.0 if total_trades else 0.0
    )
    win_rate = len(wins) / total_trades if total_trades else 0.0
    avg_win = gross_profit / len(wins) if wins else 0.0
    avg_loss = abs(gross_loss) / len(losses) if losses else 0.0
    profit_factor: float | None
    if losses:
        profit_factor = round(gross_profit / abs(gross_loss), 4) if gross_loss else None
    elif wins:
        profit_factor = None
    else:
        profit_factor = 0.0
    start_equity = float(result.equity_curve[0]["cash_equity"]) if result.equity_curve else 0.0
    end_equity = float(result.equity_curve[-1]["equity"]) if result.equity_curve else start_equity
    max_drawdown, max_drawdown_pct = _drawdown_stats(result.equity_curve)
    overview = {
        "total_trades": total_trades,
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": round(win_rate, 4),
        "gross_pnl": round(gross_pnl, 4),
        "net_pnl": round(net_pnl, 4),
        "total_transaction_costs": round(total_transaction_costs, 4),
        "gross_profit": round(gross_profit, 4),
        "gross_loss": round(gross_loss, 4),
        "average_trade_pnl": round(net_pnl / total_trades, 4) if total_trades else 0.0,
        "expectancy_r": round(total_r / total_trades, 4) if total_trades else 0.0,
        "weighted_expectancy_r": round(net_pnl / total_actual_risk, 4) if total_actual_risk else 0.0,
        "average_actual_risk": round(total_actual_risk / total_trades, 4) if total_trades else 0.0,
        "average_risk_utilization_pct": round(average_risk_utilization, 4),
        "average_win": round(avg_win, 4),
        "average_loss": round(avg_loss, 4),
        "profit_factor": profit_factor,
        "start_equity": round(start_equity, 4),
        "end_equity": round(end_equity, 4),
        "return_pct": round(((end_equity / start_equity) - 1.0) * 100.0, 4) if start_equity else 0.0,
        "max_drawdown": round(max_drawdown, 4),
        "max_drawdown_pct": round(max_drawdown_pct, 4),
    }
    return {
        "overview": overview,
        "setup_stats": _setup_stats(trades),
    }


def _drawdown_stats(equity_curve: list[dict[str, Any]]) -> tuple[float, float]:
    peak = 0.0
    max_drawdown = 0.0
    max_drawdown_pct = 0.0
    for point in equity_curve:
        equity = float(point.get("equity", 0.0))
        peak = max(peak, equity)
        if peak <= 0:
            continue
        drawdown = peak - equity
        drawdown_pct = drawdown / peak * 100.0
        max_drawdown = max(max_drawdown, drawdown)
        max_drawdown_pct = max(max_drawdown_pct, drawdown_pct)
    return max_drawdown, max_drawdown_pct


def _setup_stats(trades: list[BacktestTrade]) -> list[dict[str, Any]]:
    grouped: dict[str, list[BacktestTrade]] = defaultdict(list)
    for trade in trades:
        grouped[trade.setup_type].append(trade)
    rows: list[dict[str, Any]] = []
    for setup_type in sorted(grouped):
        setup_trades = grouped[setup_type]
        wins = [trade for trade in setup_trades if trade.realized_pnl > 0]
        losses = [trade for trade in setup_trades if trade.realized_pnl < 0]
        total_pnl = sum(trade.realized_pnl for trade in setup_trades)
        total_gross_pnl = sum(trade.gross_pnl for trade in setup_trades)
        total_transaction_costs = sum(trade.transaction_costs for trade in setup_trades)
        total_r = sum(trade.realized_r for trade in setup_trades)
        total_actual_risk = sum(trade.actual_risk_amount for trade in setup_trades)
        rows.append(
            {
                "setup_type": setup_type,
                "trades": len(setup_trades),
                "wins": len(wins),
                "losses": len(losses),
                "win_rate": round(len(wins) / len(setup_trades), 4) if setup_trades else 0.0,
                "gross_pnl": round(total_gross_pnl, 4),
                "net_pnl": round(total_pnl, 4),
                "transaction_costs": round(total_transaction_costs, 4),
                "average_pnl": round(total_pnl / len(setup_trades), 4) if setup_trades else 0.0,
                "expectancy_r": round(total_r / len(setup_trades), 4) if setup_trades else 0.0,
                "weighted_expectancy_r": round(total_pnl / total_actual_risk, 4) if total_actual_risk else 0.0,
                "average_risk_utilization_pct": round(
                    sum(trade.risk_utilization for trade in setup_trades) / len(setup_trades) * 100.0,
                    4,
                )
                if setup_trades
                else 0.0,
                "best_trade_pnl": round(max((trade.realized_pnl for trade in setup_trades), default=0.0), 4),
                "worst_trade_pnl": round(min((trade.realized_pnl for trade in setup_trades), default=0.0), 4),
            }
        )
    return rows


def _write_setup_reports(output_dir: Path, trades: list[BacktestTrade], setup_stats: list[dict[str, Any]]) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    stats_by_setup = {row["setup_type"]: row for row in setup_stats}
    grouped: dict[str, list[BacktestTrade]] = defaultdict(list)
    for trade in trades:
        grouped[trade.setup_type].append(trade)
    for setup_type in ("inside_day", "ema_compression", "potent_day"):
        setup_dir = output_dir / setup_type
        setup_dir.mkdir(parents=True, exist_ok=True)
        _write_csv(setup_dir / "trades.csv", [asdict(trade) for trade in grouped.get(setup_type, [])])
        (setup_dir / "summary.json").write_text(
            json.dumps(stats_by_setup.get(setup_type, {"setup_type": setup_type, "trades": 0}), indent=2, default=str),
            encoding="utf-8",
        )
