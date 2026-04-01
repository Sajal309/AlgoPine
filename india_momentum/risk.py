from __future__ import annotations

from dataclasses import dataclass

from .config import RiskConfig


@dataclass(frozen=True)
class SizingDecision:
    quantity: int
    reason: str
    per_share_risk: float
    risk_budget: float
    actual_risk_amount: float
    risk_utilization: float


def stop_width_pct(entry_price: float, stop_price: float) -> float:
    if entry_price <= 0:
        return 0.0
    return max(0.0, (entry_price - stop_price) / entry_price * 100.0)


def size_position(
    *,
    entry_price: float,
    stop_price: float,
    industry: str,
    account_equity: float,
    risk_multiplier: float,
    portfolio,
    config: RiskConfig,
) -> SizingDecision:
    per_share_risk = entry_price - stop_price
    risk_budget = account_equity * (config.risk_per_trade_pct / 100.0) * risk_multiplier
    if risk_multiplier <= 0:
        return SizingDecision(0, "risk_multiplier_zero", per_share_risk, risk_budget, 0.0, 0.0)
    if per_share_risk <= 0:
        return SizingDecision(0, "non_positive_stop_distance", per_share_risk, risk_budget, 0.0, 0.0)
    quantity = int(risk_budget // per_share_risk)
    if quantity <= 0:
        return SizingDecision(0, "risk_budget_too_small", per_share_risk, risk_budget, 0.0, 0.0)
    gross_remaining = max(
        0.0,
        account_equity * (config.gross_exposure_cap_pct / 100.0) - portfolio.gross_exposure_value(),
    )
    sector_remaining = max(
        0.0,
        account_equity * (config.sector_exposure_cap_pct / 100.0) - portfolio.sector_exposure_value(industry),
    )
    gross_capped = int(gross_remaining // entry_price) if entry_price > 0 else 0
    sector_capped = int(sector_remaining // entry_price) if entry_price > 0 else 0
    quantity = min(quantity, gross_capped, sector_capped)
    if quantity <= 0:
        return SizingDecision(0, "exposure_cap_reached", per_share_risk, risk_budget, 0.0, 0.0)
    actual_risk_amount = quantity * per_share_risk
    risk_utilization = actual_risk_amount / risk_budget if risk_budget > 0 else 0.0
    if risk_utilization * 100.0 < config.min_risk_utilization_pct:
        return SizingDecision(
            0,
            "risk_utilization_below_minimum",
            per_share_risk,
            risk_budget,
            actual_risk_amount,
            risk_utilization,
        )
    return SizingDecision(quantity, "ok", per_share_risk, risk_budget, actual_risk_amount, risk_utilization)
