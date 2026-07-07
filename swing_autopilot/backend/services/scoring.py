from __future__ import annotations

from dataclasses import dataclass

from ..models import Track


@dataclass(slots=True)
class LeaderMetrics:
    high_52w_ratio: float
    relative_strength: float
    sector_strength: float
    liquidity_score: float


@dataclass(slots=True)
class RecentIpoMetrics:
    ipo_age_months: int
    relative_strength: float
    base_quality: float
    continuation_quality: float


def score_leaders(metrics: LeaderMetrics) -> float:
    return round(
        0.35 * metrics.high_52w_ratio
        + 0.30 * metrics.relative_strength
        + 0.20 * metrics.sector_strength
        + 0.15 * metrics.liquidity_score,
        4,
    )


def score_recent_ipo(metrics: RecentIpoMetrics) -> float:
    age_component = max(0.0, 1.0 - (metrics.ipo_age_months / 24.0))
    return round(
        0.30 * age_component
        + 0.25 * metrics.relative_strength
        + 0.25 * metrics.base_quality
        + 0.20 * metrics.continuation_quality,
        4,
    )


def default_watchlist_for(track: Track) -> str:
    return "SWING_LEADERS_LIVE" if track == Track.LEADERS_52WH else "SWING_IPO_LIVE"

