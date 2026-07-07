from __future__ import annotations

import math
from statistics import mean
from typing import Any

import numpy as np


def compute_headline_metrics(trades: list[dict[str, Any]], initial_capital: float) -> dict[str, Any]:
    net_pnl = sum(float(trade["net_pnl_amount"]) for trade in trades)
    profitable = [trade for trade in trades if float(trade["net_pnl_amount"]) > 0]
    losses = [trade for trade in trades if float(trade["net_pnl_amount"]) < 0]
    gross_profit = sum(float(trade["net_pnl_amount"]) for trade in profitable)
    gross_loss = sum(float(trade["net_pnl_amount"]) for trade in losses)
    drawdown = max((float(point["drawdown_amount"]) for point in build_equity_points(trades, initial_capital)), default=0.0)
    return {
        "total_pnl_amount": round(net_pnl, 2),
        "total_pnl_percent": round((net_pnl / initial_capital) * 100, 2) if initial_capital else 0.0,
        "max_equity_drawdown_amount": round(drawdown, 2),
        "max_equity_drawdown_percent": round((drawdown / initial_capital) * 100, 2) if initial_capital else 0.0,
        "total_trades": len(trades),
        "profitable_trades_count": len(profitable),
        "profitable_trades_percent": round((len(profitable) / len(trades)) * 100, 2) if trades else 0.0,
        "profit_factor": round(gross_profit / abs(gross_loss), 3) if gross_loss else None,
    }


def compute_detailed_metrics(
    trades: list[dict[str, Any]],
    initial_capital: float,
    benchmark_return_amount: float,
) -> dict[str, Any]:
    groups = {
        "all": trades,
        "long": [trade for trade in trades if trade["side"] == "long"],
        "short": [trade for trade in trades if trade["side"] == "short"],
    }
    return {
        group_name: compute_group_metrics(group, initial_capital, benchmark_return_amount if group_name == "all" else 0.0)
        for group_name, group in groups.items()
    }


def compute_group_metrics(trades: list[dict[str, Any]], initial_capital: float, benchmark_return_amount: float) -> dict[str, Any]:
    pnls = [float(trade["net_pnl_amount"]) for trade in trades]
    transaction_costs = [float(trade.get("transaction_cost_amount", 0.0)) for trade in trades]
    profits = [value for value in pnls if value > 0]
    losses = [value for value in pnls if value < 0]
    returns = [float(trade["net_pnl_amount"]) / max(float(trade["position_size"]), 1.0) for trade in trades]
    equity_points = build_equity_points(trades, initial_capital)
    drawdowns = [point["drawdown_amount"] for point in equity_points]
    runups = [point["run_up_amount"] for point in equity_points]
    sharpe = _sharpe(returns)
    sortino = _sortino(returns)
    max_margin_used = max((float(trade["position_size"]) for trade in trades), default=0.0)
    avg_margin_used = mean(float(trade["position_size"]) for trade in trades) if trades else 0.0
    largest_loss = min(losses) if losses else 0.0
    total_pnl = sum(pnls)
    account_size_required = max(initial_capital, max_margin_used) if trades else initial_capital
    return {
        "performance": {
            "initial_capital": round(initial_capital, 2),
            "open_pnl": 0.0,
            "net_pnl": round(total_pnl, 2),
            "gross_profit": round(sum(profits), 2),
            "gross_loss": round(abs(sum(losses)), 2),
            "commission_paid": round(sum(transaction_costs), 2),
            "expected_payoff": round(mean(pnls), 2) if trades else 0.0,
        },
        "benchmarking": {
            "buy_and_hold_return": round(benchmark_return_amount, 2),
            "buy_and_hold_percent_gain": round((benchmark_return_amount / initial_capital) * 100, 2) if initial_capital else 0.0,
            "strategy_outperformance": round(total_pnl - benchmark_return_amount, 2),
        },
        "risk_adjusted": {
            "sharpe": sharpe,
            "sortino": sortino,
        },
        "trade_analysis": {
            "wins": len(profits),
            "losses": len(losses),
            "break_even_count": len([value for value in pnls if value == 0]),
            "avg_pnl": round(mean(pnls), 2) if trades else 0.0,
            "avg_winning_trade": round(mean(profits), 2) if profits else 0.0,
            "avg_losing_trade": round(abs(mean(losses)), 2) if losses else 0.0,
            "avg_win_loss_ratio": round(mean(profits) / abs(mean(losses)), 3) if profits and losses else None,
            "largest_winner": round(max(profits), 2) if profits else 0.0,
            "largest_loser": round(abs(min(losses)), 2) if losses else 0.0,
            "avg_bars_in_trade": round(mean(float(trade["bars_held"]) for trade in trades), 2) if trades else 0.0,
            "avg_bars_in_winning_trade": round(mean(float(trade["bars_held"]) for trade in trades if float(trade["net_pnl_amount"]) > 0), 2) if profits else 0.0,
            "avg_bars_in_losing_trade": round(mean(float(trade["bars_held"]) for trade in trades if float(trade["net_pnl_amount"]) < 0), 2) if losses else 0.0,
        },
        "capital_efficiency": {
            "cagr": round((total_pnl / initial_capital) * 100, 2) if initial_capital else 0.0,
            "return_on_initial_capital": round((total_pnl / initial_capital) * 100, 2) if initial_capital else 0.0,
            "account_size_required": round(account_size_required, 2),
            "return_on_required_account_size": round((total_pnl / account_size_required) * 100, 2) if account_size_required else 0.0,
            "net_profit_as_percent_of_largest_loss": round((total_pnl / abs(largest_loss)) * 100, 2) if largest_loss else None,
        },
        "margin_usage": {
            "avg_margin_used": round(avg_margin_used, 2),
            "max_margin_used": round(max_margin_used, 2),
            "margin_efficiency": round(total_pnl / max_margin_used, 4) if max_margin_used else 0.0,
            "margin_calls": len([trade for trade in trades if float(trade["position_size"]) > initial_capital]),
        },
        "run_up_and_drawdown": {
            "avg_equity_run_up_close_to_close": round(mean(runups), 2) if runups else 0.0,
            "max_equity_run_up_close_to_close": round(max(runups), 2) if runups else 0.0,
            "max_equity_run_up_intrabar": round(max(float(trade["favorable_excursion_amount"]) for trade in trades), 2) if trades else 0.0,
            "avg_equity_drawdown_close_to_close": round(mean(drawdowns), 2) if drawdowns else 0.0,
            "max_equity_drawdown_close_to_close": round(max(drawdowns), 2) if drawdowns else 0.0,
            "max_equity_drawdown_intrabar": round(max(float(trade["adverse_excursion_amount"]) for trade in trades), 2) if trades else 0.0,
            "return_over_max_drawdown": round(total_pnl / max(drawdowns), 3) if drawdowns and max(drawdowns) > 0 else None,
        },
    }


def build_analytics_series(
    trades: list[dict[str, Any]],
    initial_capital: float,
    benchmark_points: list[dict[str, Any]],
) -> dict[str, Any]:
    equity_curve = build_equity_points(trades, initial_capital)
    pnl_values = [float(trade["net_pnl_amount"]) for trade in trades]
    counts, bins = np.histogram(pnl_values, bins=min(max(len(pnl_values), 1), 12))
    distribution = [
        {"start": round(float(bins[index]), 2), "end": round(float(bins[index + 1]), 2), "count": int(counts[index])}
        for index in range(len(counts))
    ]
    return {
        "equity_curve": equity_curve,
        "benchmark_buy_hold_curve": benchmark_points,
        "cumulative_pnl": [
            {"timestamp": point["timestamp"], "pnl_amount": point["cumulative_pnl_amount"], "pnl_percent": point["equity_percent"]}
            for point in equity_curve
        ],
        "run_up_series": [
            {"timestamp": point["timestamp"], "amount": point["run_up_amount"]} for point in equity_curve
        ],
        "drawdown_series": [
            {"timestamp": point["timestamp"], "amount": point["drawdown_amount"]} for point in equity_curve
        ],
        "pnl_distribution_bins": distribution,
        "profit_loss_structure": {
            "total_profit": round(sum(value for value in pnl_values if value > 0), 2),
            "total_loss": round(abs(sum(value for value in pnl_values if value < 0)), 2),
            "commission": round(sum(float(trade.get("transaction_cost_amount", 0.0)) for trade in trades), 2),
            "total_pnl": round(sum(pnl_values), 2),
        },
        "capital_usage_series": [
            {"timestamp": trade["exit_timestamp"], "position_size": trade["position_size"]} for trade in trades
        ],
    }


def build_equity_points(trades: list[dict[str, Any]], initial_capital: float) -> list[dict[str, Any]]:
    points: list[dict[str, Any]] = []
    equity = initial_capital
    peak = initial_capital
    trough = initial_capital
    for trade in trades:
        equity += float(trade["net_pnl_amount"])
        peak = max(peak, equity)
        trough = min(trough, equity)
        points.append(
            {
                "timestamp": trade["exit_timestamp"],
                "equity": round(equity, 2),
                "equity_percent": round(((equity - initial_capital) / initial_capital) * 100, 2) if initial_capital else 0.0,
                "cumulative_pnl_amount": round(equity - initial_capital, 2),
                "drawdown_amount": round(peak - equity, 2),
                "run_up_amount": round(equity - trough, 2),
            }
        )
        trough = min(trough, equity)
    return points


def build_benchmark_points(bars: list[dict[str, Any]], initial_capital: float) -> list[dict[str, Any]]:
    if not bars:
        return []
    first_price = float(bars[0]["open"])
    qty = max(math.floor(initial_capital / first_price), 1)
    points: list[dict[str, Any]] = []
    for bar in bars:
        equity = qty * float(bar["close"])
        points.append(
            {
                "timestamp": bar["timestamp"],
                "equity": round(equity, 2),
                "equity_percent": round(((equity - initial_capital) / initial_capital) * 100, 2) if initial_capital else 0.0,
            }
        )
    return points


def _sharpe(returns: list[float]) -> float | None:
    if len(returns) < 2:
        return None
    arr = np.asarray(returns, dtype=float)
    stdev = float(arr.std(ddof=1))
    if stdev == 0:
        return None
    return round(float(arr.mean() / stdev * np.sqrt(len(arr))), 3)


def _sortino(returns: list[float]) -> float | None:
    if len(returns) < 2:
        return None
    arr = np.asarray(returns, dtype=float)
    downside = arr[arr < 0]
    if downside.size == 0:
        return None
    stdev = float(downside.std(ddof=1)) if downside.size > 1 else float(abs(downside[0]))
    if stdev == 0:
        return None
    return round(float(arr.mean() / stdev * np.sqrt(len(arr))), 3)
