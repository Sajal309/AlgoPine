from __future__ import annotations

from calendar import monthrange
from datetime import datetime
import itertools
import random
from statistics import mean, median
from typing import Any, Callable

import numpy as np

from .metrics import build_equity_points
from .models import InputField, RobustnessSettings


EvaluateFn = Callable[[dict[str, Any], list[dict[str, Any]] | None], dict[str, Any]]


def build_robustness_report(
    *,
    input_schema: list[InputField],
    base_params: dict[str, Any],
    trade_ledger: list[dict[str, Any]],
    bars: list[dict[str, Any]],
    initial_capital: float,
    settings: RobustnessSettings,
    evaluate: EvaluateFn,
) -> dict[str, Any]:
    candidate_sets = build_candidate_sets(input_schema, base_params)
    techniques: dict[str, Any] = {}
    if settings.parameter_sensitivity:
        techniques["parameter_sensitivity"] = parameter_sensitivity(candidate_sets, evaluate)
    if settings.walk_forward:
        techniques["walk_forward"] = walk_forward_analysis(
            bars=bars,
            candidate_sets=candidate_sets,
            initial_capital=initial_capital,
            folds=settings.walk_forward_folds,
            train_months=settings.walk_forward_train_months,
            test_months=settings.walk_forward_test_months,
            evaluate=evaluate,
        )
    if settings.monte_carlo:
        techniques["monte_carlo"] = monte_carlo_analysis(
            trade_ledger=trade_ledger,
            initial_capital=initial_capital,
            iterations=settings.monte_carlo_iterations,
        )
    if settings.return_distribution:
        techniques["return_distribution"] = return_distribution_analysis(trade_ledger)
    return techniques


def build_candidate_sets(input_schema: list[InputField], base_params: dict[str, Any]) -> list[dict[str, Any]]:
    numeric_fields = [field for field in input_schema if field.type in {"int", "float"} and field.name in base_params]
    if not numeric_fields:
        return [base_params]
    axes: list[list[Any]] = []
    field_names: list[str] = []
    for field in numeric_fields[:2]:
        field_names.append(field.name)
        base_value = base_params[field.name]
        axes.append(candidate_axis(field, base_value))
    candidate_sets: list[dict[str, Any]] = []
    for combo in itertools.product(*axes):
        params = dict(base_params)
        for name, value in zip(field_names, combo, strict=False):
            params[name] = value
        candidate_sets.append(params)
    deduped: list[dict[str, Any]] = []
    seen: set[tuple[tuple[str, Any], ...]] = set()
    for params in candidate_sets:
        key = tuple(sorted(params.items()))
        if key in seen:
            continue
        seen.add(key)
        deduped.append(params)
    return deduped


def candidate_axis(field: InputField, base_value: Any) -> list[Any]:
    if field.type == "int":
        base = max(int(base_value), 1)
        if base <= 10:
            axis = [max(base - 2, 1), max(base - 1, 1), base, base + 1, base + 2]
        else:
            axis = [
                max(int(round(base * 0.8)), 1),
                max(int(round(base * 0.9)), 1),
                base,
                max(int(round(base * 1.1)), 1),
                max(int(round(base * 1.2)), 1),
            ]
        return sorted(set(axis))
    base = max(float(base_value), 0.0001)
    axis = [round(base * 0.8, 4), round(base * 0.9, 4), round(base, 4), round(base * 1.1, 4), round(base * 1.2, 4)]
    return sorted(set(axis))


def parameter_sensitivity(candidate_sets: list[dict[str, Any]], evaluate: EvaluateFn) -> dict[str, Any]:
    if len(candidate_sets) <= 1:
        return {"status": "skipped", "reason": "no_numeric_inputs"}
    rows: list[dict[str, Any]] = []
    for params in candidate_sets:
        result = evaluate(params, None)
        headline = result["headline_metrics"]
        rows.append(
            {
                "params": params,
                "total_pnl_amount": headline["total_pnl_amount"],
                "profit_factor": headline["profit_factor"],
                "total_trades": headline["total_trades"],
            }
        )
    sorted_rows = sorted(rows, key=lambda row: (float(row["total_pnl_amount"]), float(row["profit_factor"] or 0.0)), reverse=True)
    pnl_values = [float(row["total_pnl_amount"]) for row in rows]
    positive = sum(1 for value in pnl_values if value > 0)
    return {
        "status": "ok",
        "sample_count": len(rows),
        "positive_samples": positive,
        "positive_ratio": round(positive / len(rows), 3) if rows else 0.0,
        "best": sorted_rows[0] if sorted_rows else None,
        "worst": sorted_rows[-1] if sorted_rows else None,
        "pnl_range": {
            "min": round(min(pnl_values), 2) if pnl_values else 0.0,
            "max": round(max(pnl_values), 2) if pnl_values else 0.0,
        },
        "samples": sorted_rows[:25],
    }


def walk_forward_analysis(
    *,
    bars: list[dict[str, Any]],
    candidate_sets: list[dict[str, Any]],
    initial_capital: float,
    folds: int,
    train_months: int,
    test_months: int,
    evaluate: EvaluateFn,
) -> dict[str, Any]:
    if len(candidate_sets) <= 1:
        return {"status": "skipped", "reason": "no_numeric_inputs"}
    if len(bars) < 80:
        return {"status": "skipped", "reason": "not_enough_bars"}
    if train_months < 1 or test_months < 1:
        return {"status": "skipped", "reason": "invalid_window_sizes"}
    planned_windows = build_walk_forward_windows(
        bars=bars,
        train_months=train_months,
        test_months=test_months,
        max_folds=max(2, min(folds, 12)),
    )
    if not planned_windows:
        return {"status": "skipped", "reason": "insufficient_window_coverage"}
    candidate_pool = candidate_sets[:25]
    retail_rankings = rank_candidates(candidate_pool, bars, evaluate)
    if not retail_rankings:
        return {"status": "skipped", "reason": "candidate_scoring_failed"}
    retail_best = retail_rankings[0]
    retail_result = retail_best["result"]
    retail_headline = retail_result["headline_metrics"]
    retail_equity_curve = build_equity_points(retail_result["trade_ledger"], initial_capital)
    folds_out: list[dict[str, Any]] = []
    stitched_ledgers: list[list[dict[str, Any]]] = []
    for fold_index, window in enumerate(planned_windows):
        train_slice = window["train_slice"]
        test_slice = window["test_slice"]
        if len(train_slice) < 20 or len(test_slice) < 10:
            continue
        ranked = rank_candidates(candidate_pool, train_slice, evaluate)
        if not ranked:
            continue
        best_candidate = ranked[0]
        test_result = evaluate(best_candidate["params"], test_slice)
        test_headline = test_result["headline_metrics"]
        test_sharpe = extract_sharpe(test_result)
        train_headline = best_candidate["headline_metrics"]
        stitched_ledgers.append(test_result["trade_ledger"])
        folds_out.append(
            {
                "fold": fold_index + 1,
                "status": "completed",
                "train_range": {
                    "start": train_slice[0]["timestamp"],
                    "end": train_slice[-1]["timestamp"],
                },
                "test_range": {
                    "start": test_slice[0]["timestamp"],
                    "end": test_slice[-1]["timestamp"],
                },
                "selected_params": best_candidate["params"],
                "train_sharpe": best_candidate["sharpe"],
                "train_total_pnl_amount": train_headline["total_pnl_amount"],
                "train_profit_factor": train_headline["profit_factor"],
                "train_total_trades": train_headline["total_trades"],
                "test_total_pnl_amount": test_headline["total_pnl_amount"],
                "test_profit_factor": test_headline["profit_factor"],
                "test_total_trades": test_headline["total_trades"],
                "test_sharpe": test_sharpe,
            }
        )
    if not folds_out:
        return {"status": "skipped", "reason": "insufficient_fold_output"}
    stitched_trades = stitch_trade_ledgers(stitched_ledgers, initial_capital)
    stitched_equity_curve = build_equity_points(stitched_trades, initial_capital)
    pnls = [float(fold["test_total_pnl_amount"]) for fold in folds_out]
    stitched_total = sum(float(trade["net_pnl_amount"]) for trade in stitched_trades)
    retail_total = float(retail_headline["total_pnl_amount"])
    degradation_percent = None
    if retail_total != 0:
        degradation_percent = round(((retail_total - stitched_total) / abs(retail_total)) * 100, 2)
    return {
        "status": "ok",
        "selection_metric": "Sharpe ratio",
        "window_settings": {
            "train_months": train_months,
            "test_months": test_months,
            "requested_folds": max(2, min(folds, 12)),
            "completed_folds": len(folds_out),
        },
        "retail_optimized": {
            "params": retail_best["params"],
            "sharpe": retail_best["sharpe"],
            "total_pnl_amount": retail_headline["total_pnl_amount"],
            "profit_factor": retail_headline["profit_factor"],
            "total_trades": retail_headline["total_trades"],
            "max_equity_drawdown_amount": retail_headline["max_equity_drawdown_amount"],
        },
        "folds": folds_out,
        "aggregate": {
            "fold_count": len(folds_out),
            "positive_folds": sum(1 for pnl in pnls if pnl > 0),
            "total_test_pnl_amount": round(sum(pnls), 2),
            "average_test_pnl_amount": round(mean(pnls), 2),
            "stitched_total_pnl_amount": round(stitched_total, 2),
            "stitched_total_trades": len(stitched_trades),
            "retail_total_pnl_amount": round(retail_total, 2),
            "return_degradation_amount": round(stitched_total - retail_total, 2),
            "return_degradation_percent": degradation_percent,
        },
        "charts": {
            "retail_equity_curve": retail_equity_curve,
            "walk_forward_equity_curve": stitched_equity_curve,
        },
    }


def build_walk_forward_windows(
    *,
    bars: list[dict[str, Any]],
    train_months: int,
    test_months: int,
    max_folds: int,
) -> list[dict[str, Any]]:
    if not bars:
        return []
    datetimes = [datetime.fromisoformat(bar["timestamp"]) for bar in bars]
    start = datetimes[0]
    data_end = datetimes[-1]
    windows: list[dict[str, Any]] = []
    current_train_start = start
    for _ in range(max_folds):
        train_end = add_months(current_train_start, train_months)
        test_end = add_months(train_end, test_months)
        if test_end > data_end:
            break
        train_slice = slice_bars_between(bars, current_train_start, train_end)
        test_slice = slice_bars_between(bars, train_end, test_end)
        if train_slice and test_slice:
            windows.append(
                {
                    "train_start": current_train_start,
                    "train_end": train_end,
                    "test_end": test_end,
                    "train_slice": train_slice,
                    "test_slice": test_slice,
                }
            )
        current_train_start = add_months(current_train_start, test_months)
    return windows


def add_months(value: datetime, months: int) -> datetime:
    month_index = value.month - 1 + months
    year = value.year + (month_index // 12)
    month = (month_index % 12) + 1
    day = min(value.day, monthrange(year, month)[1])
    return value.replace(year=year, month=month, day=day)


def slice_bars_between(bars: list[dict[str, Any]], start: datetime, end: datetime) -> list[dict[str, Any]]:
    return [bar for bar in bars if start <= datetime.fromisoformat(bar["timestamp"]) < end]


def rank_candidates(
    candidate_sets: list[dict[str, Any]],
    bars: list[dict[str, Any]],
    evaluate: EvaluateFn,
) -> list[dict[str, Any]]:
    ranked: list[dict[str, Any]] = []
    for params in candidate_sets:
        result = evaluate(params, bars)
        headline = result["headline_metrics"]
        ranked.append(
            {
                "params": params,
                "result": result,
                "headline_metrics": headline,
                "sharpe": extract_sharpe(result),
                "score": candidate_score(result),
            }
        )
    ranked.sort(key=lambda row: row["score"], reverse=True)
    return ranked


def candidate_score(result: dict[str, Any]) -> tuple[float, float, float, float, float]:
    headline = result["headline_metrics"]
    sharpe = extract_sharpe(result)
    total_pnl = float(headline.get("total_pnl_amount", 0.0))
    profit_factor = float(headline.get("profit_factor") or 0.0)
    drawdown = float(headline.get("max_equity_drawdown_amount", 0.0))
    trade_count = float(headline.get("total_trades", 0))
    return (sharpe, total_pnl, profit_factor, -drawdown, trade_count)


def extract_sharpe(result: dict[str, Any]) -> float:
    detailed = result.get("detailed_metrics", {})
    if not isinstance(detailed, dict):
        return -999.0
    all_metrics = detailed.get("all", {})
    if not isinstance(all_metrics, dict):
        return -999.0
    risk_adjusted = all_metrics.get("risk_adjusted", {})
    if not isinstance(risk_adjusted, dict):
        return -999.0
    sharpe = risk_adjusted.get("sharpe")
    if sharpe is None:
        return -999.0
    return float(sharpe)


def stitch_trade_ledgers(trade_ledgers: list[list[dict[str, Any]]], initial_capital: float) -> list[dict[str, Any]]:
    stitched: list[dict[str, Any]] = []
    cumulative = 0.0
    trade_no = 1
    for ledger in trade_ledgers:
        for trade in ledger:
            copy = dict(trade)
            net_pnl = float(copy.get("net_pnl_amount", 0.0))
            cumulative += net_pnl
            copy["trade_no"] = trade_no
            copy["cumulative_pnl_amount"] = round(cumulative, 2)
            copy["cumulative_pnl_percent"] = round((cumulative / initial_capital) * 100, 2) if initial_capital else 0.0
            stitched.append(copy)
            trade_no += 1
    return stitched


def monte_carlo_analysis(*, trade_ledger: list[dict[str, Any]], initial_capital: float, iterations: int) -> dict[str, Any]:
    pnls = [float(trade["net_pnl_amount"]) for trade in trade_ledger]
    if len(pnls) < 2:
        return {"status": "skipped", "reason": "not_enough_trades"}
    rng = random.Random(7)
    ending_pnls: list[float] = []
    max_drawdowns: list[float] = []
    path_matrix: list[list[float]] = []
    for _ in range(max(iterations, 50)):
        sample = [rng.choice(pnls) for _ in pnls]
        cumulative = 0.0
        peak = 0.0
        max_drawdown = 0.0
        path: list[float] = []
        for pnl in sample:
            cumulative += pnl
            peak = max(peak, cumulative)
            max_drawdown = max(max_drawdown, peak - cumulative)
            path.append(cumulative)
        ending_pnls.append(cumulative)
        max_drawdowns.append(max_drawdown)
        path_matrix.append(path)
    path_percentiles = monte_carlo_path_percentiles(path_matrix)
    return {
        "status": "ok",
        "iterations": len(ending_pnls),
        "probability_of_profit": round(sum(1 for pnl in ending_pnls if pnl > 0) / len(ending_pnls), 3),
        "probability_of_loss": round(sum(1 for pnl in ending_pnls if pnl <= 0) / len(ending_pnls), 3),
        "ending_pnl_percentiles": percentile_summary(ending_pnls),
        "max_drawdown_percentiles": percentile_summary(max_drawdowns),
        "capital_at_risk_95": round(initial_capital + np.percentile(ending_pnls, 5), 2),
        "ending_pnl_histogram": histogram_bins(ending_pnls, 14),
        "path_percentiles": path_percentiles,
    }


def return_distribution_analysis(trade_ledger: list[dict[str, Any]]) -> dict[str, Any]:
    pnls = [float(trade["net_pnl_amount"]) for trade in trade_ledger]
    returns = [
        (float(trade["net_pnl_amount"]) / max(float(trade["position_size"]), 1.0)) * 100
        for trade in trade_ledger
    ]
    if len(pnls) < 2:
        return {"status": "skipped", "reason": "not_enough_trades"}
    arr = np.asarray(returns, dtype=float)
    centered = arr - arr.mean()
    variance = float(np.mean(centered ** 2))
    stdev = float(np.sqrt(variance))
    skew = float(np.mean((centered / stdev) ** 3)) if stdev else 0.0
    kurtosis = float(np.mean((centered / stdev) ** 4) - 3) if stdev else 0.0
    return {
        "status": "ok",
        "trade_count": len(pnls),
        "mean_return_percent": round(float(arr.mean()), 3),
        "median_return_percent": round(float(np.median(arr)), 3),
        "stdev_return_percent": round(stdev, 3),
        "skewness": round(skew, 3),
        "excess_kurtosis": round(kurtosis, 3),
        "percentiles": {
            "p5": round(float(np.percentile(arr, 5)), 3),
            "p25": round(float(np.percentile(arr, 25)), 3),
            "p75": round(float(np.percentile(arr, 75)), 3),
            "p95": round(float(np.percentile(arr, 95)), 3),
        },
        "streaks": {
            "max_consecutive_wins": consecutive_streak(pnls, positive=True),
            "max_consecutive_losses": consecutive_streak(pnls, positive=False),
        },
        "pnl_summary": {
            "mean_amount": round(mean(pnls), 2),
            "median_amount": round(median(pnls), 2),
            "largest_winner": round(max(pnls), 2),
            "largest_loser": round(min(pnls), 2),
        },
    }


def percentile_summary(values: list[float]) -> dict[str, float]:
    return {
        "p5": round(float(np.percentile(values, 5)), 2),
        "p50": round(float(np.percentile(values, 50)), 2),
        "p95": round(float(np.percentile(values, 95)), 2),
    }


def histogram_bins(values: list[float], bins: int) -> list[dict[str, float | int]]:
    if not values:
        return []
    counts, edges = np.histogram(values, bins=max(bins, 5))
    return [
        {
            "start": round(float(edges[index]), 2),
            "end": round(float(edges[index + 1]), 2),
            "count": int(counts[index]),
        }
        for index in range(len(counts))
    ]


def monte_carlo_path_percentiles(path_matrix: list[list[float]]) -> list[dict[str, float | int]]:
    if not path_matrix:
        return []
    width = len(path_matrix[0])
    summary: list[dict[str, float | int]] = []
    for step in range(width):
        values = [path[step] for path in path_matrix if len(path) > step]
        if not values:
            continue
        summary.append(
            {
                "step": step + 1,
                "p10": round(float(np.percentile(values, 10)), 2),
                "p50": round(float(np.percentile(values, 50)), 2),
                "p90": round(float(np.percentile(values, 90)), 2),
            }
        )
    return summary


def consecutive_streak(values: list[float], *, positive: bool) -> int:
    current = 0
    best = 0
    for value in values:
        condition = value > 0 if positive else value < 0
        if condition:
            current += 1
            best = max(best, current)
        else:
            current = 0
    return best
