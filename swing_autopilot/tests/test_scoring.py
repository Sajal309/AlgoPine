from __future__ import annotations

import unittest

from backend.services.scoring import LeaderMetrics, RecentIpoMetrics, score_leaders, score_recent_ipo


class ScoringTests(unittest.TestCase):
    def test_leaders_score_rewards_relative_strength(self) -> None:
        weaker = score_leaders(LeaderMetrics(high_52w_ratio=0.88, relative_strength=0.55, sector_strength=0.6, liquidity_score=0.7))
        stronger = score_leaders(LeaderMetrics(high_52w_ratio=0.97, relative_strength=0.91, sector_strength=0.8, liquidity_score=0.8))
        self.assertGreater(stronger, weaker)

    def test_recent_ipo_score_penalizes_age(self) -> None:
        young = score_recent_ipo(RecentIpoMetrics(ipo_age_months=4, relative_strength=0.8, base_quality=0.7, continuation_quality=0.75))
        old = score_recent_ipo(RecentIpoMetrics(ipo_age_months=22, relative_strength=0.8, base_quality=0.7, continuation_quality=0.75))
        self.assertGreater(young, old)


if __name__ == "__main__":
    unittest.main()

