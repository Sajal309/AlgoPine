from __future__ import annotations

import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from algopine_platform.api import create_app
from algopine_platform.market_data import list_instruments
from algopine_platform.templates import PINE_TEMPLATE, PYTHON_TEMPLATE

FULL_PINE_IMPORT_SAMPLE = """//@version=6
strategy(
     "Rejection Strategy Nifty50",
     overlay=true,
     calc_on_every_tick=true,
     process_orders_on_close=true,
     pyramiding=0,
     initial_capital=100000
)

enableLong             = input.bool(true, "Enable Long")
enableMorningSession   = input.bool(true, "Morning Session ON")
morningSession         = input.session("0915-1200", "Morning Session Time")
entryTfMinutes         = input.int(5, "Entry TF (Minutes)", minval=1)
confirmationTfMinutes  = input.int(15, "Fibb Pivot Confirmation TF (Minutes)", minval=1)
confirmTf              = str.tostring(confirmationTfMinutes)
confirmOpen            = request.security(syminfo.tickerid, confirmTf, open, lookahead=barmerge.lookahead_off)

if confirmOpen > open
    strategy.entry("Long", strategy.long)
"""


class PlatformApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(create_app())

    def test_seeded_strategies_are_available(self) -> None:
        response = self.client.get("/api/strategies")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertGreaterEqual(len(payload), 2)
        self.assertTrue(any(item["language"] == "python" for item in payload))
        self.assertTrue(any(item["language"] == "pine" for item in payload))

    def test_create_strategy_returns_editable_initial_version(self) -> None:
        response = self.client.post(
            "/api/strategies",
            json={
                "name": "User Pine Strategy",
                "description": "Created from the UI",
                "language": "pine",
            },
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["name"], "User Pine Strategy")
        self.assertEqual(payload["language"], "pine")
        self.assertEqual(payload["latest_version_number"], 1)
        latest = self.client.get(f"/api/strategies/{payload['id']}/versions/latest")
        self.assertEqual(latest.status_code, 200)
        self.assertIn("source", latest.json())

    def test_create_python_strategy_version_and_run_index_backtest(self) -> None:
        strategies = self.client.get("/api/strategies").json()
        strategy = next(item for item in strategies if item["language"] == "python")
        version_response = self.client.post(
            f"/api/strategies/{strategy['id']}/versions",
            json={"source": PYTHON_TEMPLATE},
        )
        self.assertEqual(version_response.status_code, 200)
        version = version_response.json()
        backtest_response = self.client.post(
            "/api/backtests",
            json={
                "strategy_version_id": version["id"],
                "language": "python",
                "instrument": {"symbol": "NIFTY", "segment": "INDEX", "exchange": "NSE"},
                "timeframe": "5m",
                "start_date": "2025-09-08",
                "end_date": "2025-10-15",
                "input_values": {"fast": 9, "slow": 21},
                "execution_settings": {"initial_capital": 1000000, "order_size_pct": 100},
            },
        )
        self.assertEqual(backtest_response.status_code, 200)
        payload = backtest_response.json()
        self.assertIn("run_context", payload)
        self.assertIn("headline_metrics", payload)
        self.assertIn("detailed_metrics", payload)
        self.assertIn("robustness_report", payload)
        self.assertIn("trade_ledger", payload)
        self.assertIn("chart_payload", payload)
        metrics = self.client.get(f"/api/backtests/{payload['id']}/metrics").json()
        self.assertIn("headline_metrics", metrics)
        self.assertIn("all", metrics["detailed_metrics"])
        robustness = self.client.get(f"/api/backtests/{payload['id']}/robustness").json()
        self.assertIn("robustness_report", robustness)
        self.assertIn("parameter_sensitivity", robustness["robustness_report"])
        history = self.client.get("/api/backtests", params={"strategy_id": strategy["id"]})
        self.assertEqual(history.status_code, 200)
        self.assertTrue(any(item["id"] == payload["id"] for item in history.json()))
        bundle = self.client.get(f"/api/backtests/{payload['id']}/bundle")
        self.assertEqual(bundle.status_code, 200)
        self.assertEqual(bundle.json()["id"], payload["id"])

    def test_pine_subset_compiles_and_runs(self) -> None:
        strategies = self.client.get("/api/strategies").json()
        strategy = next(item for item in strategies if item["language"] == "pine")
        version_response = self.client.post(
            f"/api/strategies/{strategy['id']}/versions",
            json={"source": PINE_TEMPLATE},
        )
        self.assertEqual(version_response.status_code, 200)
        version = version_response.json()
        run = self.client.post(
            "/api/backtests",
            json={
                "strategy_version_id": version["id"],
                "language": "pine",
                "instrument": {"symbol": "ABB", "segment": "EQUITY", "exchange": "NSE"},
                "timeframe": "15m",
                "start_date": "2026-03-10",
                "end_date": "2026-03-27",
                "input_values": {"fast": 9, "slow": 21},
                "execution_settings": {"initial_capital": 500000, "order_size_pct": 50},
            },
        )
        self.assertEqual(run.status_code, 200)
        payload = run.json()
        self.assertIn("analytics_series", payload)
        self.assertIn("overlay_indicator_series", payload["chart_payload"])

    def test_invalid_pine_returns_typed_error(self) -> None:
        strategies = self.client.get("/api/strategies").json()
        strategy = next(item for item in strategies if item["language"] == "pine")
        response = self.client.post(
            f"/api/strategies/{strategy['id']}/versions",
            json={"source": 'strategy("Broken")\nfoo = ta.unknown(close, 5)'},
        )
        self.assertEqual(response.status_code, 200)
        version = response.json()
        run = self.client.post(
            "/api/backtests",
            json={
                "strategy_version_id": version["id"],
                "language": "pine",
                "instrument": {"symbol": "NIFTY", "segment": "INDEX", "exchange": "NSE"},
                "timeframe": "5m",
                "start_date": "2025-09-08",
                "end_date": "2025-10-15",
                "input_values": {},
                "execution_settings": {"initial_capital": 1000000, "order_size_pct": 100},
            },
        )
        self.assertEqual(run.status_code, 422)

    def test_full_pine_script_can_be_saved_but_not_executed_locally(self) -> None:
        created = self.client.post(
            "/api/strategies",
            json={
                "name": "Imported Full Pine",
                "description": "Should save even if local engine cannot run it",
                "language": "pine",
                "initial_source": FULL_PINE_IMPORT_SAMPLE,
            },
        )
        self.assertEqual(created.status_code, 200)
        strategy = created.json()
        latest = self.client.get(f"/api/strategies/{strategy['id']}/versions/latest")
        self.assertEqual(latest.status_code, 200)
        version = latest.json()
        self.assertTrue(any(field["name"] == "morningSession" for field in version["input_schema"]))
        run = self.client.post(
            "/api/backtests",
            json={
                "strategy_version_id": version["id"],
                "language": "pine",
                "instrument": {"symbol": "NIFTY", "segment": "INDEX", "exchange": "NSE"},
                "timeframe": "5m",
                "start_date": "2025-09-08",
                "end_date": "2025-10-15",
                "input_values": {"enableLong": True, "morningSession": "0915-1200"},
                "execution_settings": {"initial_capital": 1000000, "order_size_pct": 100},
            },
        )
        self.assertEqual(run.status_code, 422)
        self.assertIn("local backtest engine does not support full Pine Script", run.json()["detail"])

    def test_option_backtest_returns_per_leg_breakdown(self) -> None:
        strategies = self.client.get("/api/strategies").json()
        strategy = next(item for item in strategies if item["language"] == "python")
        version = self.client.post(
            f"/api/strategies/{strategy['id']}/versions",
            json={"source": PYTHON_TEMPLATE},
        ).json()
        run = self.client.post(
            "/api/backtests",
            json={
                "strategy_version_id": version["id"],
                "language": "python",
                "instrument": {"symbol": "BANKNIFTY", "segment": "OPTION", "exchange": "NSE"},
                "timeframe": "5m",
                "start_date": "2025-02-01",
                "end_date": "2025-02-20",
                "input_values": {"fast": 5, "slow": 13},
                "execution_settings": {"initial_capital": 300000, "order_size_pct": 100},
                "option_legs": [
                    {"id": "long-ce", "side": "buy", "option_type": "CE", "quantity": 1},
                    {"id": "short-pe", "side": "sell", "option_type": "PE", "quantity": 1},
                ],
            },
        )
        self.assertEqual(run.status_code, 200)
        payload = run.json()
        if payload["trade_ledger"]:
            self.assertIn("per_leg", payload["trade_ledger"][0])

    def test_instrument_listing_and_layout_roundtrip(self) -> None:
        response = self.client.get("/api/instruments", params={"segment": "EQUITY", "query": "ABB"})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(any(item["symbol"] == "ABB" for item in response.json()))
        strategies = self.client.get("/api/strategies").json()
        strategy_id = strategies[0]["id"]
        put = self.client.put(
            f"/api/layouts/{strategy_id}",
            json={
                "strategy_id": strategy_id,
                "active_tester_tab": "Metrics",
                "symbol": "NIFTY",
                "segment": "INDEX",
                "timeframe": "5m",
                "input_values": {"fast": 9},
            },
        )
        self.assertEqual(put.status_code, 200)
        get = self.client.get(f"/api/layouts/{strategy_id}")
        self.assertEqual(get.status_code, 200)
        self.assertEqual(get.json()["active_tester_tab"], "Metrics")


if __name__ == "__main__":
    unittest.main()
