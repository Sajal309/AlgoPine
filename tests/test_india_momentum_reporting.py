from __future__ import annotations

import unittest
from datetime import datetime

from india_momentum.models import BacktestResult, BacktestTrade
from india_momentum.reporting import summarize_backtest_result


class IndiaMomentumReportingTests(unittest.TestCase):
    def test_summarize_backtest_result_includes_overview_and_setup_stats(self) -> None:
        result = BacktestResult(
            trades=[
                BacktestTrade(
                    symbol="AAA",
                    company_name="AAA Ltd",
                    industry="Capital Goods",
                    setup_type="inside_day",
                    entry_time=datetime(2026, 3, 1, 9, 31),
                    exit_time=datetime(2026, 3, 2, 15, 20),
                    entry_price=100.0,
                    exit_price=104.0,
                    quantity=10,
                    partial_exit_price=None,
                    partial_exit_quantity=0,
                    gross_pnl=45.0,
                    transaction_costs=5.0,
                    realized_pnl=40.0,
                    realized_r=2.0,
                    actual_risk_amount=20.0,
                    risk_utilization=1.0,
                    reason="force_close",
                ),
                BacktestTrade(
                    symbol="BBB",
                    company_name="BBB Ltd",
                    industry="Healthcare",
                    setup_type="ema_compression",
                    entry_time=datetime(2026, 3, 3, 9, 31),
                    exit_time=datetime(2026, 3, 3, 15, 20),
                    entry_price=200.0,
                    exit_price=196.0,
                    quantity=10,
                    partial_exit_price=None,
                    partial_exit_quantity=0,
                    gross_pnl=-36.0,
                    transaction_costs=4.0,
                    realized_pnl=-40.0,
                    realized_r=-1.0,
                    actual_risk_amount=40.0,
                    risk_utilization=0.5,
                    reason="hard_stop",
                ),
            ],
            signals=[],
            equity_curve=[
                {"date": "2026-03-01", "cash_equity": 1000000.0, "equity": 1000000.0, "open_positions": 0},
                {"date": "2026-03-02", "cash_equity": 1000040.0, "equity": 1000040.0, "open_positions": 0},
                {"date": "2026-03-03", "cash_equity": 1000000.0, "equity": 1000000.0, "open_positions": 0},
            ],
            daily_pnl=[],
            candidates=[],
            metadata={"from": "2026-03-01", "to": "2026-03-03"},
        )

        summary = summarize_backtest_result(result)

        self.assertEqual(summary["overview"]["total_trades"], 2)
        self.assertEqual(summary["overview"]["wins"], 1)
        self.assertEqual(summary["overview"]["losses"], 1)
        self.assertEqual(summary["overview"]["expectancy_r"], 0.5)
        self.assertEqual(summary["overview"]["weighted_expectancy_r"], 0.0)
        self.assertEqual(summary["overview"]["max_drawdown"], 40.0)
        self.assertEqual(len(summary["setup_stats"]), 2)
        self.assertEqual(summary["setup_stats"][0]["setup_type"], "ema_compression")


if __name__ == "__main__":
    unittest.main()
