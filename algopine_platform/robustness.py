from __future__ import annotations

import itertools
import random
from statistics import mean, median
from typing import Any, Callable

import numpy as np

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
            folds=settings.walk_forward_folds,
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
    folds: int,
    evaluate: EvaluateFn,
) -> dict[str, Any]:
    if len(candidate_sets) <= 1:
        return {"status": "skipped", "reason": "no_numeric_inputs"}
    if len(bars) < 80:
        return {"status": "skipped", "reason": "not_enough_bars"}
    fold_count = max(2, min(folds, 6))
    segment_size = max(len(bars) // (fold_count + 1), 20)
    folds_out: list[dict[str, Any]] = []
    for fold_index in range(fold_count):
        train_end = segment_size * (fold_index + 1)
        test_end = min(segment_size * (fold_index + 2), len(bars))
        train_slice = bars[:train_end]
        test_slice = bars[train_end:test_end]
        if len(test_slice) < 10:
            continue
        best_candidate: dict[str, Any] | None = None
        best_score: tuple[float, float] | None = None
        for params in candidate_sets[:16]:
            train_result = evaluate(params, train_slice)
            headline = train_result["headline_metrics"]
            score = (float(headline["total_pnl_amount"]), float(headline["profit_factor"] or 0.0))
            if best_score is None or score > best_score:
                best_score = score
                best_candidate = params
        if best_candidate is None:
            continue
        test_result = evaluate(best_candidate, test_slice)
        test_headline = test_result["headline_metrics"]
        folds_out.append(
            {
                "fold": fold_index + 1,
                "train_range": {
                    "start": train_slice[0]["timestamp"],
                    "end": train_slice[-1]["timestamp"],
                },
                "test_range": {
                    "start": test_slice[0]["timestamp"],
                    "end": test_slice[-1]["timestamp"],
                },
                "selected_params": best_candidate,
                "test_total_pnl_amount": test_headline["total_pnl_amount"],
                "test_profit_factor": test_headline["profit_factor"],
                "test_total_trades": test_headline["total_trades"],
            }
        )
    if not folds_out:
        return {"status": "skipped", "reason": "insufficient_fold_output"}
    pnls = [float(fold["test_total_pnl_amount"]) for fold in folds_out]
    return {
        "status": "ok",
        "folds": folds_out,
        "aggregate": {
            "fold_count": len(folds_out),
            "positive_folds": sum(1 for pnl in pnls if pnl > 0),
            "total_test_pnl_amount": round(sum(pnls), 2),
            "average_test_pnl_amount": round(mean(pnls), 2),
        },
    }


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
