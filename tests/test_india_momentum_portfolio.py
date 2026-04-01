from __future__ import annotations

import unittest
from datetime import date, datetime

from india_momentum.models import PositionState
from india_momentum.portfolio import PaperPortfolio


class IndiaMomentumPortfolioTests(unittest.TestCase):
    def test_mark_to_market_value_uses_unrealized_pnl_not_notional(self) -> None:
        portfolio = PaperPortfolio(1_000_000.0)
        portfolio.add_position(
            PositionState(
                symbol="TESTCO",
                company_name="Test Co",
                industry="Capital Goods",
                security_id="1234",
                exchange_segment="NSE_EQ",
                instrument="EQUITY",
                setup_type="inside_day",
                correlation_id="TESTCO-1",
                entry_scan_date=date(2026, 3, 10),
                entry_time=datetime(2026, 3, 11, 9, 31),
                entry_price=100.0,
                quantity=10,
                remaining_quantity=10,
                initial_stop=98.0,
                active_stop=98.0,
                target_price=106.0,
                entry_reason="structural",
                planned_risk_amount=20.0,
                actual_risk_amount=20.0,
                risk_utilization=1.0,
            )
        )
        self.assertEqual(portfolio.mark_to_market_value({"TESTCO": 105.0}), 50.0)


if __name__ == "__main__":
    unittest.main()
