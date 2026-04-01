from __future__ import annotations

import unittest

from india_momentum.config import CostConfig, RiskConfig
from india_momentum.costs import estimate_transaction_costs
from india_momentum.portfolio import PaperPortfolio
from india_momentum.risk import size_position


class IndiaMomentumRiskTests(unittest.TestCase):
    def test_size_position_skips_when_deployed_risk_is_below_minimum_utilization(self) -> None:
        portfolio = PaperPortfolio(1_000_000.0)
        decision = size_position(
            entry_price=1_000.0,
            stop_price=990.0,
            industry="Capital Goods",
            account_equity=1_000_000.0,
            risk_multiplier=1.0,
            portfolio=portfolio,
            config=RiskConfig(
                risk_per_trade_pct=0.5,
                gross_exposure_cap_pct=1.0,
                sector_exposure_cap_pct=1.0,
                min_risk_utilization_pct=35.0,
            ),
        )
        self.assertEqual(decision.quantity, 0)
        self.assertEqual(decision.reason, "risk_utilization_below_minimum")

    def test_estimate_transaction_costs_returns_positive_buy_and_sell_costs(self) -> None:
        config = CostConfig()
        buy = estimate_transaction_costs(
            config,
            price=100.0,
            quantity=10,
            side="BUY",
        )
        sell = estimate_transaction_costs(
            config,
            price=105.0,
            quantity=10,
            side="SELL",
        )
        self.assertGreater(buy.total, 0.0)
        self.assertGreater(sell.total, 0.0)
        self.assertGreater(buy.stamp_duty, 0.0)
        self.assertEqual(sell.stamp_duty, 0.0)


if __name__ == "__main__":
    unittest.main()
