from __future__ import annotations

import tempfile
import unittest
from datetime import UTC, date, datetime
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from algopine_platform.api import create_app
from algopine_platform.daily_reports import (
    DailyReportStore,
    build_trade_row,
    calculate_daily_metrics,
    generate_daily_strategy_report,
    read_csv,
    upsert_master_csv,
)
from algopine_platform.models import ChartinkWatchlistState, ManagedAlertRecord
from algopine_platform.models import DailyReportSummary
from algopine_platform.tradingview_strategy_alerts import StrategyAlert


class FakeRegistry:
    def __init__(self, records: list[ManagedAlertRecord]) -> None:
        self.records = records

    def list_records(self) -> list[ManagedAlertRecord]:
        return self.records


class FakeInspector:
    def __init__(self) -> None:
        self.alerts = [
            StrategyAlert(alert_id="a1", name="AlgoPine|intra-day-long|NSE:SBIN|long", symbol="NSE:SBIN"),
        ]

    def list_alerts(self) -> list[StrategyAlert]:
        return self.alerts

    def read_strategy_trades(self, *, symbol: str, slug: str, target_date: date) -> list[dict]:
        if symbol != "NSE:SBIN":
            return []
        return [
            {
                "trade_number": "1",
                "side": "long",
                "entry_time": f"{target_date.isoformat()}T09:31:00+05:30",
                "exit_time": f"{target_date.isoformat()}T09:44:00+05:30",
                "entry_price": 100,
                "exit_price": 102,
                "net_pnl_pct": 2,
                "risk_inr": 500,
                "exit_label": "target",
            }
        ]

    def read_alert_trigger_status(self, *, alert: StrategyAlert | None, alert_name: str, target_date: date) -> tuple[str, str | None]:
        return ("unavailable", "test alert log unavailable")


class DailyReportsTests(unittest.TestCase):
    def test_trade_metrics_use_10k_margin_and_5x_exposure(self) -> None:
        trade = build_trade_row(
            date(2026, 5, 7),
            {"slug": "intra-day-long", "symbol": "NSE:SBIN", "side": "long"},
            {"trade_number": "1", "entry_price": 100, "exit_price": 102, "net_pnl_pct": 2, "risk_inr": 500},
            StrategyAlert(alert_id="a1", name="AlgoPine|intra-day-long|NSE:SBIN|long"),
        )
        self.assertEqual(trade["notional_inr"], 50000)
        self.assertEqual(trade["net_pnl_inr"], 1000)
        self.assertEqual(trade["quantity"], 500)

        metrics = calculate_daily_metrics(trades=[trade], candidates=[], alert_rows=[{"actual_alert_present": 1}])
        self.assertEqual(metrics["capital_per_trade_inr"], 10000)
        self.assertEqual(metrics["intraday_leverage"], 5)
        self.assertEqual(metrics["net_pnl_pct_on_margin"], 10)
        self.assertEqual(metrics["net_pnl_pct_on_exposure"], 2)

    def test_master_csv_upsert_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "master_trades.csv"
            row = {"date": "2026-05-07", "slug": "intra-day-long", "symbol": "NSE:SBIN", "side": "long", "trade_number": "1", "net_pnl_inr": 1000}
            upsert_master_csv(path, [row], ["date", "slug", "symbol", "side", "trade_number"])
            upsert_master_csv(path, [{**row, "net_pnl_inr": 1200}], ["date", "slug", "symbol", "side", "trade_number"])
            rows = read_csv(path)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["net_pnl_inr"], "1200")

    def test_generate_partial_report_exports_csvs_without_live_routing_changes(self) -> None:
        target_date = date(2026, 5, 7)
        with tempfile.TemporaryDirectory() as tmp:
            store = DailyReportStore(Path(tmp) / "reports.db")
            store.upsert_rows(
                "daily_candidates",
                [
                    {
                        "event_id": "candidate-1",
                        "date": target_date.isoformat(),
                        "slug": "intra-day-long",
                        "symbol": "NSE:SBIN",
                        "side": "long",
                        "received_at": "2026-05-07T04:00:00Z",
                        "regime_status": "long",
                        "accepted_status": "accepted",
                        "blocked_reason": None,
                        "raw_payload_json": "{}",
                    }
                ],
            )
            record = ManagedAlertRecord(
                slug="intra-day-long",
                symbol="NSE:SBIN",
                direction="long",
                strategy_name="Liquidity Sweep Confirm Stock50 Long Live",
                strategy_hash="hash",
                capital_per_trade=10000,
                alert_id="a1",
                alert_name="AlgoPine|intra-day-long|NSE:SBIN|long",
                status="active",
                desired_present=True,
            )
            watchlist = ChartinkWatchlistState(
                slug="intra-day-long",
                watchlist_name="Intra-day-long",
                txt_path="/tmp/intra-day-long.txt",
                symbols=["NSE:SBIN"],
                raw_symbols=["NSE:SBIN"],
                symbol_count=1,
                desired_revision=1,
                applied_revision=1,
                applied_symbols=["NSE:SBIN"],
                updated_at=datetime(2026, 5, 7, 4, 0, tzinfo=UTC),
                tradingview_sync_status="synced",
            )
            with patch("algopine_platform.daily_reports.REPORT_ROOT", Path(tmp) / "daily"), patch(
                "algopine_platform.daily_reports.list_watchlists",
                return_value=[watchlist],
            ), patch("algopine_platform.daily_reports.ManagedAlertRegistry", return_value=FakeRegistry([record])):
                summary = generate_daily_strategy_report(target_date, store=store, inspector=FakeInspector())

            self.assertEqual(summary.status, "partial")
            self.assertEqual(summary.metrics["total_trades"], 1)
            self.assertEqual(summary.metrics["net_pnl_inr"], 1000)
            self.assertTrue(Path(summary.files["trades.csv"]).exists())
            self.assertTrue(Path(summary.files["metrics.csv"]).exists())

    def test_generate_daily_report_api_endpoint(self) -> None:
        summary = DailyReportSummary(
            date=date(2026, 5, 7),
            status="partial",
            root_path="/tmp/report",
            files={"metrics.csv": "/tmp/report/metrics.csv"},
            metrics={"total_trades": 0},
            warnings=["patched"],
        )
        with patch("algopine_platform.api.generate_daily_strategy_report", return_value=summary):
            response = TestClient(create_app()).post("/api/daily-reports/2026-05-07/generate")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "partial")
        self.assertEqual(response.json()["metrics"]["total_trades"], 0)


if __name__ == "__main__":
    unittest.main()
