from __future__ import annotations

import unittest
from unittest.mock import patch
from pathlib import Path
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from algopine_platform.api import create_app
from algopine_platform.chartink_watchlists import list_pending_watchlists, mark_watchlist_regime, watchlist_needs_reconcile
from algopine_platform.chartink_tradingview_sync import sync_watchlist_to_tradingview
from algopine_platform.market_data import list_instruments
from algopine_platform.models import ChartinkWatchlistState
from algopine_platform.templates import PINE_INDICATOR_TEMPLATE, PINE_TEMPLATE, PYTHON_TEMPLATE
from algopine_platform.tradingview_ax_sync import ensure_tradingview_runtime, get_tradingview_runtime_status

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

ADVANCED_LIQUIDITY_SAMPLE = """//@version=6
strategy("Liquidity Sweep Confirm Nifty50 Live", overlay=true, max_lines_count=500, max_boxes_count=500, max_labels_count=500, max_bars_back=3000, pyramiding=0, process_orders_on_close=true, calc_on_order_fills=true)

pivotLen = input.int(5, "Pivot Length")
liqAtrLen = input.int(10, "ATR Length")
marginInput = input.float(4.2, "Margin")
minCluster = input.int(3, "Min Equal High/Low Count")
visLiq = input.int(10, "# Visible Liquidity Boxes")
useBuyLiqTimeFilter = input.bool(true, "Use Buyside Liquidity Time Filter")
buyLiqSession = input.session("0915-1515", "Buyside Liquidity Session")
useSellLiqTimeFilter = input.bool(true, "Use Sellside Liquidity Time Filter")
sellLiqSession = input.session("0915-1515", "Sellside Liquidity Session")
enableLong = input.bool(true, "Enable Long Entries")
enableShort = input.bool(true, "Enable Short Entries")
triggerTfMin = input.int(1, "Trigger Timeframe (min)")
entryTfMin = input.int(1, "Entry Timeframe (min)")
entryExpiryBars = input.int(1, "Entry Expiry (entry candles)")
useLiquiditySL = input.bool(true, "Use Sweep High/Low SL")
useAtrInitSL = input.bool(true, "Use ATR Initial SL")
initAtrLen = input.int(10, "ATR Initial SL Length")
initAtrMult = input.float(8.0, "ATR Initial SL Multiplier")
useRRExit = input.bool(true, "Use Risk Reward Target")
rrRatio = input.float(7.0, "Risk Reward Ratio")
step1TriggerPct = input.float(20.0, "Step 1 Trigger (% of Target)")
step1MoveToRiskPct = input.float(50.0, "Step 1 Move SL To (% of Risk)")
step2TriggerPct = input.float(40.0, "Step 2 Trigger (% of Target)")
step2MoveToRiskPct = input.float(0.0, "Step 2 Move SL To (% of Risk)")
step3TriggerPct = input.float(70.0, "Step 3 Trigger (% of Target)")
step3MoveToTargetPct = input.float(50.0, "Step 3 Move SL To (% of Target)")
enableMorning = input.bool(true, "Enable Morning Session")
morningSession = input.session("0915-1515", "Morning Session")
maxMorningTrades = input.int(1, "Morning Max Trades")
enableAfternoon = input.bool(true, "Enable Afternoon Session")
afternoonSession = input.session("0915-1515", "Afternoon Session")
maxAfternoonTrades = input.int(1, "Afternoon Max Trades")
enableEodExit = input.bool(true, "Enable EOD Exit")
eodHour = input.int(15, "EOD Exit Hour")
eodMinute = input.int(15, "EOD Exit Minute")
showBuyLiq = input.bool(true, "Show Buyside Liquidity")
showSellLiq = input.bool(true, "Show Sellside Liquidity")
buyColor = input.color(color.new(#fa451c, 0), "Buyside Color")
sellColor = input.color(color.new(#1ce4fa, 0), "Sellside Color")

type Liquidity
    box  bx
    bool broken
    bool brokenTop
    bool brokenBtm
    line ln

var Liquidity[] buyZones = array.new<Liquidity>()
var Liquidity[] sellZones = array.new<Liquidity>()
newTriggerBar = ta.change(time(str.tostring(triggerTfMin))) != 0
newEntryBar = ta.change(time(str.tostring(entryTfMin))) != 0
trgClose = request.security(syminfo.tickerid, str.tostring(triggerTfMin), close[1], lookahead=barmerge.lookahead_on)
entClose = request.security(syminfo.tickerid, str.tostring(entryTfMin), close[1], lookahead=barmerge.lookahead_on)
strategy.exit("Long Exit", from_entry="Long", stop=close - 10, limit=close + 10)
plotshape(newTriggerBar ? high : na)
"""


class PlatformApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(create_app())

    def setUp(self) -> None:
        state_dir = Path("/Users/sajal/Documents/AlgoPine/data/chartink_watchlists/state")
        txt_dir = Path("/Users/sajal/Documents/AlgoPine/data/chartink_watchlists")
        for slug in (
            "test-index-long",
            "test-manual-short",
            "test-chartink-long",
            "test-hour-window",
            "test-hour-reset",
            "test-regime-retention",
        ):
            state_path = state_dir / f"{slug}.json"
            txt_path = txt_dir / f"{slug}.txt"
            if state_path.exists():
                state_path.unlink()
            if txt_path.exists():
                txt_path.unlink()

    def test_seeded_strategies_are_available(self) -> None:
        response = self.client.get("/api/strategies")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertGreaterEqual(len(payload), 6)
        self.assertTrue(any(item["language"] == "python" for item in payload))
        self.assertTrue(any(item["language"] == "pine" for item in payload))
        self.assertTrue(any(item["name"] == "Momentum Flip Python" for item in payload))
        self.assertTrue(any(item["name"] == "VWAP Bias Pine" for item in payload))

    def test_seeded_indicators_are_available(self) -> None:
        response = self.client.get("/api/indicators")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertGreaterEqual(len(payload), 5)
        self.assertTrue(any(item["name"] == "EMA Overlay" for item in payload))
        self.assertTrue(any(item["name"] == "TWAP" for item in payload))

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
        self.assertEqual(payload["strategy"]["name"], "User Pine Strategy")
        self.assertEqual(payload["strategy"]["language"], "pine")
        self.assertEqual(payload["strategy"]["latest_version_number"], 1)
        self.assertTrue(payload["alternate_generated"])
        latest = self.client.get(f"/api/strategies/{payload['strategy']['id']}/versions/latest")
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

    def test_walk_forward_report_stitches_out_of_sample_results_with_costs(self) -> None:
        strategies = self.client.get("/api/strategies").json()
        strategy = next(item for item in strategies if item["name"] == "EMA Crossover Python")
        version = self.client.get(f"/api/strategies/{strategy['id']}/versions/latest").json()
        backtest_response = self.client.post(
            "/api/backtests",
            json={
                "strategy_version_id": version["id"],
                "language": "python",
                "instrument": {"symbol": "NIFTY", "segment": "INDEX", "exchange": "NSE"},
                "timeframe": "5m",
                "start_date": "2024-03-16",
                "end_date": "2025-12-05",
                "input_values": {"fast": 9, "slow": 21},
                "execution_settings": {
                    "initial_capital": 1000000,
                    "order_size_pct": 100,
                    "transaction_cost_percent": 0.1,
                },
                "robustness_settings": {
                    "parameter_sensitivity": True,
                    "walk_forward": True,
                    "monte_carlo": False,
                    "return_distribution": False,
                    "walk_forward_folds": 4,
                    "walk_forward_train_months": 12,
                    "walk_forward_test_months": 3,
                },
            },
        )
        self.assertEqual(backtest_response.status_code, 200)
        payload = backtest_response.json()
        walk_forward = payload["robustness_report"]["walk_forward"]
        self.assertEqual(walk_forward["status"], "ok")
        self.assertGreaterEqual(walk_forward["aggregate"]["fold_count"], 2)
        self.assertIn("retail_optimized", walk_forward)
        self.assertIn("charts", walk_forward)
        self.assertIn("walk_forward_equity_curve", walk_forward["charts"])
        self.assertIn("retail_equity_curve", walk_forward["charts"])
        self.assertTrue(any("transaction_cost_amount" in trade for trade in payload["trade_ledger"]))
        self.assertTrue(any(float(trade.get("transaction_cost_amount", 0.0)) > 0 for trade in payload["trade_ledger"]))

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

    def test_compare_backtest_runs_primary_and_alternate(self) -> None:
        created = self.client.post(
            "/api/strategies",
            json={
                "name": "Compare Seed Pine",
                "description": "Local compare fixture",
                "language": "pine",
                "initial_source": PINE_TEMPLATE,
                "generate_alternate": True,
            },
        )
        self.assertEqual(created.status_code, 200)
        strategy = created.json()["strategy"]
        version = self.client.get(f"/api/strategies/{strategy['id']}/versions/latest").json()
        run = self.client.post(
            "/api/backtests/compare",
            json={
                "strategy_version_id": version["id"],
                "language": "pine",
                "instrument": {"symbol": "NIFTY", "segment": "INDEX", "exchange": "NSE"},
                "timeframe": "5m",
                "start_date": "2025-09-08",
                "end_date": "2025-10-15",
                "input_values": {"fast": 9, "slow": 21},
                "execution_settings": {"initial_capital": 1000000, "order_size_pct": 100},
            },
        )
        self.assertEqual(run.status_code, 200)
        payload = run.json()
        self.assertIn("primary_bundle", payload)
        self.assertIn("alternate_bundle", payload)
        self.assertIn("comparison", payload)
        self.assertIn("headline_metrics", payload["comparison"])

    def test_ensure_alternate_strategy_generates_missing_pair(self) -> None:
        created = self.client.post(
            "/api/strategies",
            json={
                "name": "Ensure Alternate Later",
                "description": "Create without alternate, generate later",
                "language": "pine",
                "initial_source": PINE_TEMPLATE,
                "generate_alternate": False,
            },
        )
        self.assertEqual(created.status_code, 200)
        strategy = created.json()["strategy"]
        ensure = self.client.post(f"/api/strategies/{strategy['id']}/ensure-alternate")
        self.assertEqual(ensure.status_code, 200)
        payload = ensure.json()
        self.assertEqual(payload["strategy"]["language"], "python")
        self.assertTrue(payload["generated"])
        strategies = self.client.get("/api/strategies").json()
        family = [item for item in strategies if item.get("family_id") == strategy.get("family_id")]
        self.assertTrue(any(item["language"] == "python" for item in family))

    def test_ensure_alternate_strategy_generates_native_python_for_advanced_liquidity_family(self) -> None:
        created = self.client.post(
            "/api/strategies",
            json={
                "name": "Liquidity Native Python",
                "description": "Create without alternate, generate later",
                "language": "pine",
                "initial_source": ADVANCED_LIQUIDITY_SAMPLE,
                "generate_alternate": False,
            },
        )
        self.assertEqual(created.status_code, 200)
        strategy = created.json()["strategy"]
        ensure = self.client.post(f"/api/strategies/{strategy['id']}/ensure-alternate")
        self.assertEqual(ensure.status_code, 200)
        payload = ensure.json()
        self.assertEqual(payload["strategy"]["language"], "python")
        self.assertTrue(payload["generated"])
        self.assertIsNotNone(payload["strategy_version"])
        self.assertEqual(payload["strategy_version"]["strategy_engine"], "local_python_native")
        self.assertEqual(payload["strategy_version"]["source_class"], "advanced_liquidity_mtf")
        self.assertNotIn("compile_pine_strategy(PINE_SOURCE)", payload["strategy_version"]["source"])

    def test_advanced_liquidity_family_runs_in_pine_and_python(self) -> None:
        created = self.client.post(
            "/api/strategies",
            json={
                "name": "Advanced Liquidity Family",
                "description": "advanced pine",
                "language": "pine",
                "initial_source": ADVANCED_LIQUIDITY_SAMPLE,
                "generate_alternate": False,
            },
        )
        self.assertEqual(created.status_code, 200)
        primary_strategy = created.json()["strategy"]
        ensured = self.client.post(f"/api/strategies/{primary_strategy['id']}/ensure-alternate")
        self.assertEqual(ensured.status_code, 200)
        python_strategy = ensured.json()["strategy"]
        pine_version = self.client.get(f"/api/strategies/{primary_strategy['id']}/versions/latest").json()
        python_version = self.client.get(f"/api/strategies/{python_strategy['id']}/versions/latest").json()
        pine_run = self.client.post(
            "/api/backtests",
            json={
                "strategy_version_id": pine_version["id"],
                "language": "pine",
                "instrument": {"symbol": "NIFTY", "segment": "INDEX", "exchange": "NSE"},
                "timeframe": "1m",
                "start_date": "2025-09-08",
                "end_date": "2025-10-15",
                "input_values": {},
                "execution_settings": {"initial_capital": 1000000, "order_size_pct": 100},
            },
        )
        python_run = self.client.post(
            "/api/backtests",
            json={
                "strategy_version_id": python_version["id"],
                "language": "python",
                "instrument": {"symbol": "NIFTY", "segment": "INDEX", "exchange": "NSE"},
                "timeframe": "1m",
                "start_date": "2025-09-08",
                "end_date": "2025-10-15",
                "input_values": {},
                "execution_settings": {"initial_capital": 1000000, "order_size_pct": 100},
            },
        )
        self.assertEqual(pine_run.status_code, 200)
        self.assertEqual(python_run.status_code, 200)
        self.assertEqual(pine_run.json()["run_context"]["engine"], "local_pine_advanced")
        self.assertEqual(python_run.json()["run_context"]["engine"], "local_python_native")
        self.assertEqual(pine_run.json()["headline_metrics"]["total_trades"], python_run.json()["headline_metrics"]["total_trades"])
        self.assertAlmostEqual(
            float(pine_run.json()["headline_metrics"]["total_pnl_amount"]),
            float(python_run.json()["headline_metrics"]["total_pnl_amount"]),
            places=2,
        )
        self.assertIn("zone_annotations", pine_run.json()["chart_payload"])

    def test_create_indicator_and_attach_to_run(self) -> None:
        created = self.client.post(
            "/api/indicators",
            json={
                "name": "User EMA Overlay",
                "description": "Indicator import from Pine source",
                "initial_source": PINE_INDICATOR_TEMPLATE,
            },
        )
        self.assertEqual(created.status_code, 200)
        indicator = created.json()
        latest_indicator = self.client.get(f"/api/indicators/{indicator['id']}/versions/latest")
        self.assertEqual(latest_indicator.status_code, 200)
        indicator_version = latest_indicator.json()

        strategies = self.client.get("/api/strategies").json()
        strategy = next(item for item in strategies if item["language"] == "python")
        strategy_version = self.client.get(f"/api/strategies/{strategy['id']}/versions/latest").json()
        run = self.client.post(
            "/api/backtests",
            json={
                "strategy_version_id": strategy_version["id"],
                "language": "python",
                "instrument": {"symbol": "NIFTY", "segment": "INDEX", "exchange": "NSE"},
                "timeframe": "5m",
                "start_date": "2025-09-08",
                "end_date": "2025-10-15",
                "input_values": {"fast": 9, "slow": 21},
                "indicator_version_ids": [indicator_version["id"]],
                "indicator_input_values": {indicator_version["id"]: {"fast": 12, "slow": 30}},
                "execution_settings": {"initial_capital": 1000000, "order_size_pct": 100},
            },
        )
        self.assertEqual(run.status_code, 200)
        payload = run.json()
        overlays = payload["chart_payload"]["overlay_indicator_series"]
        self.assertTrue(any(series["label"] == "Fast EMA" for series in overlays))
        attached = payload["strategy_snapshot"]["attached_indicators"]
        self.assertEqual(attached[0]["indicator_version_id"], indicator_version["id"])

    def test_indicator_list_hides_duplicates_and_promotes_unsupported_to_tradingview_remote(self) -> None:
        duplicate_payload = {
            "name": "Duplicate EMA Overlay",
            "description": "dedupe",
            "initial_source": PINE_INDICATOR_TEMPLATE,
        }
        first = self.client.post("/api/indicators", json=duplicate_payload)
        second = self.client.post("/api/indicators", json=duplicate_payload)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)

        unsupported = self.client.post(
            "/api/indicators",
            json={
                "name": "Unsupported Indicator",
                "description": "unsupported",
                "initial_source": """//@version=5
indicator("Unsupported Indicator", overlay=true)
length = input.int(9, "Length")
series = request.security(syminfo.tickerid, "15", ta.ema(close, length))
plot(series)
""",
            },
        )
        self.assertEqual(unsupported.status_code, 200)
        unsupported_indicator = unsupported.json()
        self.assertEqual(unsupported_indicator["engine"], "tradingview_remote")
        self.assertFalse(unsupported_indicator["is_local_runnable"])
        self.assertTrue(unsupported_indicator["is_tradingview_runnable"])

        indicators = self.client.get("/api/indicators").json()
        duplicate_matches = [item for item in indicators if item["name"] == "Duplicate EMA Overlay"]
        self.assertEqual(len(duplicate_matches), 1)
        self.assertTrue(any(item["name"] == "Unsupported Indicator" for item in indicators))

    def test_remote_indicator_instance_switches_chart_to_linked_mode(self) -> None:
        created_indicator = self.client.post(
            "/api/indicators",
            json={
                "name": "Remote Lux Indicator",
                "description": "TradingView backed",
                "initial_source": """//@version=5
indicator("Remote Lux Indicator", overlay=true)
series = request.security(syminfo.tickerid, "15", ta.ema(close, 9))
plot(series)
""",
            },
        )
        self.assertEqual(created_indicator.status_code, 200)
        indicator = created_indicator.json()
        self.assertEqual(indicator["engine"], "tradingview_remote")

        strategies = self.client.get("/api/strategies").json()
        strategy = next(item for item in strategies if item["language"] == "python")
        strategy_version = self.client.get(f"/api/strategies/{strategy['id']}/versions/latest").json()

        instance_response = self.client.post(
            "/api/indicator-instances",
            json={
                "strategy_id": strategy["id"],
                "indicator_id": indicator["id"],
                "display_name": "Remote Lux Indicator",
            },
        )
        self.assertEqual(instance_response.status_code, 200)
        instance = instance_response.json()
        self.assertEqual(instance["engine"], "tradingview_remote")

        run = self.client.post(
            "/api/backtests",
            json={
                "strategy_version_id": strategy_version["id"],
                "language": "python",
                "instrument": {"symbol": "NIFTY", "segment": "INDEX", "exchange": "NSE"},
                "timeframe": "5m",
                "start_date": "2025-09-08",
                "end_date": "2025-10-15",
                "input_values": {"fast": 9, "slow": 21},
                "indicator_instance_ids": [instance["id"]],
                "execution_settings": {"initial_capital": 1000000, "order_size_pct": 100},
            },
        )
        self.assertEqual(run.status_code, 200)
        payload = run.json()
        self.assertEqual(payload["chart_payload"]["chart_mode"], "tradingview_linked_chart")
        self.assertEqual(payload["run_context"]["chart_mode"], "tradingview_linked_chart")
        self.assertEqual(len(payload["chart_payload"]["remote_indicator_instances"]), 1)
        self.assertEqual(payload["strategy_snapshot"]["attached_indicators"][0]["indicator_instance_id"], instance["id"])

    def test_tradingview_indicator_search_and_settings_endpoints(self) -> None:
        search = self.client.get("/api/tradingview/indicators/search", params={"q": "EMA"})
        self.assertEqual(search.status_code, 200)
        results = search.json()
        self.assertTrue(any("ema" in item["display_name"].lower() or "ema" in item["name"].lower() for item in results))

        strategies = self.client.get("/api/strategies").json()
        strategy = next(item for item in strategies if item["language"] == "pine")
        apply_response = self.client.post(
            "/api/tradingview/indicators/apply",
            json={
                "strategy_id": strategy["id"],
                "name": "Supertrend",
                "display_name": "Supertrend",
                "source_type": "tradingview_builtin",
                "tradingview_name": "Supertrend",
            },
        )
        self.assertEqual(apply_response.status_code, 200)
        instance = apply_response.json()["instance"]

        update = self.client.put(
            f"/api/tradingview/indicators/{instance['id']}/settings",
            json={
                "input_values": {"Length": 10},
                "style_values": {"color": "#f97315"},
                "visibility_values": {"visible": True},
                "timeframe_override": "15",
                "wait_for_timeframe_closes": True,
            },
        )
        self.assertEqual(update.status_code, 200)
        payload = update.json()
        self.assertEqual(payload["input_values"]["Length"], 10)
        self.assertEqual(payload["style_values"]["color"], "#f97315")
        self.assertTrue(payload["visibility_values"]["visible"])
        self.assertEqual(payload["timeframe_override"], "15")
        self.assertTrue(payload["wait_for_timeframe_closes"])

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
        strategy = created.json()["strategy"]
        latest = self.client.get(f"/api/strategies/{strategy['id']}/versions/latest")
        self.assertEqual(latest.status_code, 200)
        version = latest.json()
        self.assertEqual(version["source_class"], "remote_only")
        self.assertEqual(version["preferred_engine"], "tradingview_remote")
        self.assertTrue(any(field["name"] == "morningSession" for field in version["input_schema"]))
        ensure = self.client.post(f"/api/strategies/{strategy['id']}/ensure-alternate")
        self.assertEqual(ensure.status_code, 422)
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
        self.assertIn("remote-only", run.json()["detail"])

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
                "indicator_version_ids": ["indicator-version-1"],
                "indicator_input_values": {"indicator-version-1": {"length": 20}},
            },
        )
        self.assertEqual(put.status_code, 200)
        get = self.client.get(f"/api/layouts/{strategy_id}")
        self.assertEqual(get.status_code, 200)
        self.assertEqual(get.json()["active_tester_tab"], "Metrics")
        self.assertEqual(get.json()["indicator_version_ids"], ["indicator-version-1"])

    def test_chartink_webhook_exports_tradingview_ready_watchlist_txt(self) -> None:
        slug = "test-chartink-long"
        with patch(
            "algopine_platform.chartink_watchlists.utcnow",
            return_value=datetime(2026, 4, 17, 4, 0, tzinfo=UTC),
        ):
            response = self.client.post(
                f"/api/chartink/watchlists/{slug}/webhook",
                json={
                    "stocks": "reliance, tcs, infy, tcs",
                    "scan_name": "Intra day screener",
                    "scan_url": "https://chartink.com/screener/intra-day-screener-47",
                    "alert_name": "Alert for Intra-Day Screener",
                },
            )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["slug"], slug)
        self.assertEqual(payload["symbol_count"], 3)
        self.assertEqual(payload["symbols"], ["NSE:RELIANCE", "NSE:TCS", "NSE:INFY"])
        self.assertEqual(payload["desired_revision"], 1)
        self.assertEqual(payload["applied_revision"], 1)
        self.assertEqual(payload["reconcile_status"], "synced")
        self.assertEqual(payload["tradingview_sync_status"], "synced")
        self.assertIn("auto-apply is disabled", payload["tradingview_sync_detail"])
        txt = self.client.get(f"/api/chartink/watchlists/{slug}/txt")
        self.assertEqual(txt.status_code, 200)
        self.assertEqual(txt.text, "NSE:RELIANCE\nNSE:TCS\nNSE:INFY\n")

    def test_chartink_watchlist_index_lists_known_states(self) -> None:
        slug = "test-index-long"
        with patch(
            "algopine_platform.chartink_watchlists.utcnow",
            return_value=datetime(2026, 4, 17, 4, 0, tzinfo=UTC),
        ):
            self.client.post(
                f"/api/chartink/watchlists/{slug}/webhook",
                json={
                    "stocks": ["RELIANCE", "TCS"],
                    "scan_url": "https://chartink.com/screener/intra-day-screener-47",
                },
            )
        response = self.client.get("/api/chartink/watchlists")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(any(item["slug"] == slug for item in payload))
        detail = self.client.get(f"/api/chartink/watchlists/{slug}")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["watchlist_name"], "Test Index Long")
        self.assertEqual(detail.json()["symbols"], ["NSE:RELIANCE", "NSE:TCS"])
        self.assertEqual(detail.json()["reconcile_status"], "synced")
        self.assertEqual(detail.json()["tradingview_sync_status"], "synced")

    def test_chartink_watchlist_manual_sync_endpoint(self) -> None:
        slug = "test-manual-short"
        with patch(
            "algopine_platform.chartink_watchlists.utcnow",
            return_value=datetime(2026, 4, 17, 4, 0, tzinfo=UTC),
        ):
            self.client.post(
                f"/api/chartink/watchlists/{slug}/webhook",
                json={"stocks": ["SBIN", "ITC"]},
            )
        with patch(
            "algopine_platform.chartink_watchlists.utcnow",
            return_value=datetime(2026, 4, 17, 4, 1, tzinfo=UTC),
        ):
            response = self.client.post(f"/api/chartink/watchlists/{slug}/sync")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["slug"], slug)
        self.assertEqual(payload["symbols"], ["NSE:SBIN", "NSE:ITC"])
        self.assertEqual(payload["reconcile_status"], "synced")
        self.assertEqual(payload["tradingview_sync_status"], "synced")
        self.assertIsNone(payload["reconcile_requested_at"])

    def test_chartink_watchlist_accumulates_alerts_within_one_hour(self) -> None:
        slug = "test-hour-window"
        times = [
            datetime(2026, 4, 17, 9, 20, tzinfo=UTC),
            datetime(2026, 4, 17, 9, 22, tzinfo=UTC),
            datetime(2026, 4, 17, 9, 25, tzinfo=UTC),
        ]
        with patch(
            "algopine_platform.chartink_watchlists.utcnow",
            side_effect=times,
        ):
            first = self.client.post(
                f"/api/chartink/watchlists/{slug}/webhook",
                json={"stocks": ["RELIANCE", "TCS"]},
            )
            second = self.client.post(
                f"/api/chartink/watchlists/{slug}/webhook",
                json={"stocks": ["INFY", "RELIANCE"]},
            )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        payload = second.json()
        self.assertEqual(payload["symbols"], ["NSE:RELIANCE", "NSE:TCS", "NSE:INFY"])
        self.assertEqual(payload["symbol_count"], 3)
        self.assertEqual(payload["latest_alert_symbols"], ["NSE:INFY", "NSE:RELIANCE"])
        self.assertEqual(payload["latest_alert_symbol_count"], 2)
        self.assertEqual(payload["alert_count_in_window"], 2)
        self.assertEqual(payload["window_started_at"], "2026-04-17T09:20:00Z")
        self.assertIsNone(payload["window_expires_at"])
        self.assertEqual(payload["desired_revision"], 2)
        txt = self.client.get(f"/api/chartink/watchlists/{slug}/txt")
        self.assertEqual(txt.status_code, 200)
        self.assertEqual(txt.text, "NSE:RELIANCE\nNSE:TCS\nNSE:INFY\n")

    def test_chartink_watchlist_keeps_accumulating_after_one_hour(self) -> None:
        slug = "test-hour-reset"
        times = [
            datetime(2026, 4, 17, 9, 20, tzinfo=UTC),
            datetime(2026, 4, 17, 10, 20, tzinfo=UTC),
        ]
        with patch(
            "algopine_platform.chartink_watchlists.utcnow",
            side_effect=times,
        ):
            self.client.post(
                f"/api/chartink/watchlists/{slug}/webhook",
                json={"stocks": ["RELIANCE", "TCS"]},
            )
            second = self.client.post(
                f"/api/chartink/watchlists/{slug}/webhook",
                json={"stocks": ["HDFCAMC", "UNITDSPR"]},
            )
        self.assertEqual(second.status_code, 200)
        payload = second.json()
        self.assertEqual(payload["symbols"], ["NSE:RELIANCE", "NSE:TCS", "NSE:HDFCAMC", "NSE:UNITDSPR"])
        self.assertEqual(payload["symbol_count"], 4)
        self.assertEqual(payload["latest_alert_symbols"], ["NSE:HDFCAMC", "NSE:UNITDSPR"])
        self.assertEqual(payload["alert_count_in_window"], 2)
        self.assertEqual(payload["window_started_at"], "2026-04-17T09:20:00Z")
        self.assertIsNone(payload["window_expires_at"])
        self.assertEqual(payload["desired_revision"], 2)
        txt = self.client.get(f"/api/chartink/watchlists/{slug}/txt")
        self.assertEqual(txt.status_code, 200)
        self.assertEqual(txt.text, "NSE:RELIANCE\nNSE:TCS\nNSE:HDFCAMC\nNSE:UNITDSPR\n")

    def test_chartink_watchlist_keeps_symbols_when_regime_changes(self) -> None:
        slug = "test-regime-retention"
        times = [
            datetime(2026, 4, 17, 9, 20, tzinfo=UTC),
            datetime(2026, 4, 17, 9, 22, tzinfo=UTC),
            datetime(2026, 4, 17, 9, 25, tzinfo=UTC),
        ]
        with patch(
            "algopine_platform.chartink_watchlists.utcnow",
            side_effect=times,
        ):
            first = self.client.post(f"/api/chartink/watchlists/{slug}/webhook", json={"stocks": ["RELIANCE"]})
            mark_watchlist_regime(slug, regime_status="long", allowed=True, reason=None)
            second = self.client.post(f"/api/chartink/watchlists/{slug}/webhook", json={"stocks": ["TCS"]})
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)

        retained = mark_watchlist_regime(
            slug,
            regime_status="short",
            allowed=False,
            reason="NIFTY is below VWAP; short regime blocks long watchlist mutation.",
        )
        self.assertEqual(retained.symbols, ["NSE:RELIANCE", "NSE:TCS"])
        self.assertEqual(retained.symbol_count, 2)
        self.assertEqual(retained.latest_alert_symbols, ["NSE:TCS"])
        self.assertEqual(retained.latest_alert_symbol_count, 1)
        self.assertEqual(retained.alert_count_in_window, 2)
        self.assertEqual(retained.window_started_at, datetime(2026, 4, 17, 9, 20, tzinfo=UTC))
        self.assertIsNone(retained.window_expires_at)
        self.assertEqual(retained.desired_revision, 2)
        self.assertEqual(retained.tradingview_sync_status, "blocked")

    def test_chartink_watchlist_queues_reconcile_outside_market_hours(self) -> None:
        slug = "test-market-closed"
        with patch(
            "algopine_platform.chartink_watchlists.utcnow",
            return_value=datetime(2026, 4, 17, 16, 30, tzinfo=UTC),
        ):
            response = self.client.post(
                f"/api/chartink/watchlists/{slug}/webhook",
                json={"stocks": ["RELIANCE", "TCS"]},
            )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["tradingview_sync_status"], "synced")
        self.assertIn("auto-apply is disabled", payload["tradingview_sync_detail"])
        self.assertEqual(payload["reconcile_status"], "synced")

    def test_chartink_watchlist_reconcile_waits_for_webhook_burst_to_settle(self) -> None:
        requested_at = datetime(2026, 4, 17, 4, 0, tzinfo=UTC)
        state = ChartinkWatchlistState(
            slug="intra-day-long",
            watchlist_name="Intra-day-long",
            txt_path="/tmp/intra-day-long.txt",
            symbols=["NSE:SBIN"],
            symbol_count=1,
            desired_revision=2,
            applied_revision=1,
            updated_at=requested_at,
            reconcile_requested_at=requested_at,
            reconcile_status="pending",
        )

        self.assertFalse(watchlist_needs_reconcile(state, requested_at + timedelta(seconds=10)))
        self.assertTrue(watchlist_needs_reconcile(state, requested_at + timedelta(seconds=21)))

    def test_chartink_pending_watchlists_excludes_unsettled_production_state(self) -> None:
        requested_at = datetime(2026, 4, 17, 4, 0, tzinfo=UTC)
        state = ChartinkWatchlistState(
            slug="intra-day-short",
            watchlist_name="Intra-day-short",
            txt_path="/tmp/intra-day-short.txt",
            symbols=["NSE:SBIN"],
            symbol_count=1,
            desired_revision=2,
            applied_revision=1,
            updated_at=requested_at,
            reconcile_requested_at=requested_at,
            reconcile_status="pending",
        )

        with patch("algopine_platform.chartink_watchlists.list_watchlists", return_value=[state]):
            self.assertEqual(list_pending_watchlists(requested_at + timedelta(seconds=10)), [])
            self.assertEqual(list_pending_watchlists(requested_at + timedelta(seconds=21)), [state])

    def test_chartink_watchlist_degraded_reconcile_uses_failure_backoff(self) -> None:
        attempted_at = datetime(2026, 4, 17, 4, 0, tzinfo=UTC)
        state = ChartinkWatchlistState(
            slug="intra-day-short",
            watchlist_name="Intra-day-short",
            txt_path="/tmp/intra-day-short.txt",
            symbols=["NSE:SBIN"],
            symbol_count=1,
            desired_revision=2,
            applied_revision=1,
            updated_at=attempted_at,
            reconcile_requested_at=None,
            last_attempt_at=attempted_at,
            reconcile_status="degraded",
            consecutive_failures=3,
        )

        with patch("algopine_platform.chartink_watchlists.APPLY_TO_TRADINGVIEW", True):
            self.assertFalse(watchlist_needs_reconcile(state, attempted_at + timedelta(seconds=119)))
            self.assertTrue(watchlist_needs_reconcile(state, attempted_at + timedelta(seconds=240)))

            pending_after_webhook = state.model_copy(
                update={
                    "reconcile_status": "pending",
                    "reconcile_requested_at": attempted_at + timedelta(seconds=30),
                    "updated_at": attempted_at + timedelta(seconds=30),
                }
            )
            self.assertFalse(watchlist_needs_reconcile(pending_after_webhook, attempted_at + timedelta(seconds=120)))

        self.assertTrue(watchlist_needs_reconcile(state, attempted_at + timedelta(seconds=21)))

    def test_chartink_runtime_status_endpoint(self) -> None:
        tunnel_payload = {
            "status": "running",
            "provider": "ngrok",
            "local_url": "http://127.0.0.1:8000",
            "public_url": "https://example.ngrok-free.app",
            "pid": 12345,
            "started_at": "2026-04-16T20:52:32.972184Z",
            "detail": None,
            "webhook_urls": {
                "intra-day-long": "https://example.ngrok-free.app/api/chartink/watchlists/intra-day-long/webhook",
                "intra-day-short": "https://example.ngrok-free.app/api/chartink/watchlists/intra-day-short/webhook",
            },
        }
        runtime_payload = {
            "backend_status": "running",
            "worker": {
                "status": "running",
                "pid": 222,
                "owner": "host:222",
                "heartbeat_at": "2026-04-17T04:01:00Z",
                "current_slug": "intra-day-long",
                "detail": "market_open",
            },
            "tradingview": {
                "status": "running",
                "pid": 333,
                "window_title": "NIFTY / Nifty50 Live",
                "accessibility_ready": True,
                "detail": None,
            },
            "tunnel": tunnel_payload,
            "pending_watchlists": 1,
            "degraded_watchlists": 0,
            "synced_watchlists": 1,
        }
        with patch("algopine_platform.api.get_runtime_status", return_value=runtime_payload):
            response = self.client.get("/api/chartink/runtime/status")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["worker"]["status"], "running")

    def test_chartink_runtime_manual_controls(self) -> None:
        runtime_payload = {
            "backend_status": "running",
            "control": {
                "mode": "manual_on",
                "enabled": True,
                "market_open": False,
                "autostart_allowed": True,
                "updated_at": "2026-04-17T04:01:00Z",
                "detail": "Runtime manually turned on.",
            },
            "worker": {"status": "running"},
            "tradingview": {"status": "running"},
            "tunnel": {"status": "stopped", "provider": "ngrok"},
            "pending_watchlists": 0,
            "degraded_watchlists": 0,
            "synced_watchlists": 0,
            "managed_alerts": {"configured": True, "status": "ok"},
        }
        with patch("algopine_platform.api.start_runtime_manual") as start, patch(
            "algopine_platform.api.get_runtime_status",
            return_value=runtime_payload,
        ):
            response = self.client.post("/api/chartink/runtime/start")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["control"]["mode"], "manual_on")
        start.assert_called_once()

        stopped_payload = {
            **runtime_payload,
            "control": {**runtime_payload["control"], "mode": "manual_off", "enabled": False, "autostart_allowed": False},
            "worker": {"status": "stopped"},
        }
        with patch("algopine_platform.api.stop_runtime_manual") as stop, patch(
            "algopine_platform.api.get_runtime_status",
            return_value=stopped_payload,
        ):
            response = self.client.post("/api/chartink/runtime/stop")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["control"]["mode"], "manual_off")
        stop.assert_called_once()

        auto_payload = {
            **runtime_payload,
            "control": {**runtime_payload["control"], "mode": "auto", "enabled": False, "autostart_allowed": False},
            "worker": {"status": "stopped"},
        }
        with patch("algopine_platform.api.set_runtime_auto") as auto, patch(
            "algopine_platform.api.get_runtime_status",
            return_value=auto_payload,
        ):
            response = self.client.post("/api/chartink/runtime/auto")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["control"]["mode"], "auto")
        auto.assert_called_once()

    def test_chartink_managed_alert_config_endpoint(self) -> None:
        response = self.client.get("/api/chartink/managed-alerts/config")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["enabled"])
        self.assertIn("intra-day-long", payload["variants"])
        self.assertIn("source_path", payload["variants"]["intra-day-long"])

    def test_chartink_managed_alert_manual_reconcile_endpoint(self) -> None:
        with patch(
            "algopine_platform.api.reconcile_orchestrator_cycle",
            return_value={"status": "ok", "managed_alerts": {"enabled": True, "attempted": 1, "created": 1}},
        ):
            response = self.client.post("/api/chartink/managed-alerts/reconcile")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["managed_alerts"]["created"], 1)


class TradingViewWatchlistSyncTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(create_app())

    def test_sync_returns_local_worker_result(self) -> None:
        with patch(
            "algopine_platform.chartink_tradingview_sync.sync_watchlist_via_accessibility",
            return_value=type(
                "Result",
                (),
                {
                    "status": "synced",
                    "detail": "TradingView watchlist Intra-day-long matched the requested symbol set.",
                    "mode": "ax",
                    "applied_symbols": ["NSE:SBIN"],
                },
            )(),
        ), patch(
            "algopine_platform.chartink_tradingview_sync._sync_watchlist_via_local_worker",
            return_value=type(
                "Result",
                (),
                {
                    "status": "synced",
                    "detail": "TradingView watchlist Intra-day-long matched the requested symbol set via local worker.",
                    "mode": "local_cdp",
                    "applied_symbols": ["NSE:SBIN"],
                },
            )(),
        ), patch(
            "algopine_platform.chartink_tradingview_sync.APPLY_TO_TRADINGVIEW",
            True,
        ):
            result = sync_watchlist_to_tradingview("Intra-day-long", ["NSE:SBIN"])
        self.assertEqual(result.status, "synced")
        self.assertEqual(result.mode, "local_cdp")
        self.assertEqual(result.applied_symbols, ["NSE:SBIN"])

    def test_sync_exports_only_by_default_without_touching_tradingview(self) -> None:
        with patch(
            "algopine_platform.chartink_tradingview_sync.sync_watchlist_via_accessibility",
        ) as ax_sync, patch(
            "algopine_platform.chartink_tradingview_sync._sync_watchlist_via_local_worker",
        ) as local_sync:
            result = sync_watchlist_to_tradingview("Intra-day-long", ["NSE:SBIN"])
        self.assertEqual(result.status, "synced")
        self.assertEqual(result.mode, "manifest_only")
        self.assertEqual(result.applied_symbols, ["NSE:SBIN"])
        self.assertIn("auto-apply is disabled", result.detail)
        local_sync.assert_not_called()
        ax_sync.assert_not_called()

    def test_sync_does_not_fallback_to_accessibility_when_apply_enabled_by_default(self) -> None:
        with patch(
            "algopine_platform.chartink_tradingview_sync.sync_watchlist_via_accessibility",
        ) as ax_sync, patch(
            "algopine_platform.chartink_tradingview_sync._sync_watchlist_via_local_worker",
            return_value=type(
                "Result",
                (),
                {
                    "status": "failed",
                    "detail": "Local worker failed.",
                    "mode": "local_cdp",
                    "applied_symbols": [],
                },
            )(),
        ), patch(
            "algopine_platform.chartink_tradingview_sync.APPLY_TO_TRADINGVIEW",
            True,
        ):
            result = sync_watchlist_to_tradingview("Intra-day-long", ["NSE:SBIN"])
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.mode, "local_cdp")
        self.assertIn("Accessibility fallback is disabled", result.detail)
        ax_sync.assert_not_called()

    def test_sync_returns_partial_local_result_without_accessibility_fallback(self) -> None:
        with patch(
            "algopine_platform.chartink_tradingview_sync.sync_watchlist_via_accessibility",
        ) as ax_sync, patch(
            "algopine_platform.chartink_tradingview_sync._sync_watchlist_via_local_worker",
            return_value=type(
                "Result",
                (),
                {
                    "status": "partial",
                    "detail": "15 symbols remain queued.",
                    "mode": "local_cdp",
                    "applied_symbols": ["NSE:SBIN"],
                },
            )(),
        ), patch(
            "algopine_platform.chartink_tradingview_sync.APPLY_TO_TRADINGVIEW",
            True,
        ):
            result = sync_watchlist_to_tradingview("Intra-day-long", ["NSE:SBIN", "NSE:ITC"])
        self.assertEqual(result.status, "partial")
        self.assertEqual(result.applied_symbols, ["NSE:SBIN"])
        ax_sync.assert_not_called()

    def test_sync_uses_upload_file_mode_when_apply_enabled(self) -> None:
        completed = type(
            "Completed",
            (),
            {
                "returncode": 0,
                "stdout": '{"success": true, "mode": "upload_file", "symbols": ["NSE:SBIN"]}',
                "stderr": "",
            },
        )()
        with patch("algopine_platform.chartink_tradingview_sync.APPLY_TO_TRADINGVIEW", True), patch(
            "algopine_platform.chartink_tradingview_sync.LOCAL_SYNC_MODE",
            "upload_file",
        ), patch("algopine_platform.chartink_tradingview_sync.subprocess.run", return_value=completed) as run:
            result = sync_watchlist_to_tradingview("Intra-day-long", ["NSE:SBIN"], txt_path="/tmp/intra-day-long.txt")
        self.assertEqual(result.status, "synced")
        self.assertIn("file upload", result.detail)
        command = run.call_args.args[0]
        self.assertIn("--file", command)
        self.assertIn("/tmp/intra-day-long.txt", command)
        self.assertLess(command.index("--file"), command.index("NSE:SBIN"))

    def test_runtime_status_reports_blank_chart_as_degraded(self) -> None:
        with patch(
            "algopine_platform.tradingview_ax_sync._run_healthcheck",
            return_value={
                "success": False,
                "status": "degraded",
                "reason": "blank_chart",
                "detail": "TradingView chart target is blank/white and needs a force restart.",
                "target": {"title": "NIFTY"},
            },
        ):
            status = get_tradingview_runtime_status()
        self.assertEqual(status.status, "degraded")
        self.assertIn("blank/white", status.detail or "")

    def test_runtime_ensure_returns_repaired_cdp_connection(self) -> None:
        with patch(
            "algopine_platform.tradingview_ax_sync._run_healthcheck",
            return_value={
                "success": True,
                "status": "running",
                "detail": "TradingView chart is reachable and the chart shell is usable through CDP.",
                "window_title": "NIFTY / Nifty50 Live",
                "repair_action": "force_restarted_tradingview",
            },
        ):
            status = ensure_tradingview_runtime()
        self.assertEqual(status.status, "running")
        self.assertEqual(status.window_title, "NIFTY / Nifty50 Live")
        self.assertIn("force_restarted_tradingview", status.detail or "")

    def test_sync_returns_failure_when_enabled_accessibility_apply_fails(self) -> None:
        with patch(
            "algopine_platform.chartink_tradingview_sync.sync_watchlist_via_accessibility",
            return_value=type(
                "Result",
                (),
                {
                    "status": "failed",
                    "detail": "Add symbol dialog did not appear.",
                    "mode": "ax",
                    "applied_symbols": [],
                },
            )(),
        ), patch(
            "algopine_platform.chartink_tradingview_sync._sync_watchlist_via_local_worker",
            return_value=type(
                "Result",
                (),
                {
                    "status": "failed",
                    "detail": "Local worker also failed.",
                    "mode": "local_cdp",
                    "applied_symbols": [],
                },
            )(),
        ), patch(
            "algopine_platform.chartink_tradingview_sync.ENABLE_AX_FALLBACK",
            True,
        ), patch(
            "algopine_platform.chartink_tradingview_sync.APPLY_TO_TRADINGVIEW",
            True,
        ):
            result = sync_watchlist_to_tradingview("Intra-day-long", ["NSE:SBIN", "NSE:ITC"])
        self.assertEqual(result.status, "failed")
        self.assertIn("Add symbol dialog", result.detail)
        self.assertIn("Local worker also failed.", result.detail)

    def test_chartink_tunnel_endpoints(self) -> None:
        tunnel_payload = {
            "status": "running",
            "provider": "ngrok",
            "local_url": "http://127.0.0.1:8000",
            "public_url": "https://example.ngrok-free.app",
            "pid": 12345,
            "started_at": "2026-04-16T20:52:32.972184Z",
            "detail": None,
            "webhook_urls": {
                "intra-day-long": "https://example.ngrok-free.app/api/chartink/watchlists/intra-day-long/webhook",
                "intra-day-short": "https://example.ngrok-free.app/api/chartink/watchlists/intra-day-short/webhook",
            },
        }
        with patch("algopine_platform.api.get_tunnel_status", return_value=tunnel_payload):
            response = self.client.get("/api/chartink/tunnel")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["public_url"], "https://example.ngrok-free.app")
        with patch("algopine_platform.api.launch_tunnel", return_value=tunnel_payload):
            launch = self.client.post("/api/chartink/tunnel/launch")
        self.assertEqual(launch.status_code, 200)
        self.assertEqual(launch.json()["webhook_urls"]["intra-day-long"], tunnel_payload["webhook_urls"]["intra-day-long"])
        stopped_payload = {**tunnel_payload, "status": "stopped"}
        with patch("algopine_platform.api.stop_tunnel", return_value=stopped_payload):
            stop = self.client.post("/api/chartink/tunnel/stop")
        self.assertEqual(stop.status_code, 200)
        self.assertEqual(stop.json()["status"], "stopped")

    def test_delete_backtest_and_strategy(self) -> None:
        create_response = self.client.post(
            "/api/strategies",
            json={
                "name": "Delete Me",
                "description": "Disposable",
                "language": "python",
                "generate_alternate": False,
            },
        )
        self.assertEqual(create_response.status_code, 200)
        strategy = create_response.json()["strategy"]
        version = self.client.get(f"/api/strategies/{strategy['id']}/versions/latest").json()
        run = self.client.post(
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
        self.assertEqual(run.status_code, 200)
        run_id = run.json()["id"]
        delete_run = self.client.delete(f"/api/backtests/{run_id}")
        self.assertEqual(delete_run.status_code, 200)
        delete_strategy = self.client.delete(f"/api/strategies/{strategy['id']}")
        self.assertEqual(delete_strategy.status_code, 200)


class PlatformWatchlistTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(create_app())

    def test_watchlist_crud_and_import(self) -> None:
        # 1. Create a watchlist
        create_resp = self.client.post(
            "/api/watchlists",
            json={"name": "Test Watchlist", "symbols": ["RELIANCE.NS", "TCS.NS"]},
        )
        self.assertEqual(create_resp.status_code, 200)
        wl = create_resp.json()
        self.assertEqual(wl["name"], "Test Watchlist")
        self.assertEqual(wl["symbols"], ["RELIANCE.NS", "TCS.NS"])
        wl_id = wl["id"]

        # 2. Get watchlist
        get_resp = self.client.get(f"/api/watchlists/{wl_id}")
        self.assertEqual(get_resp.status_code, 200)
        self.assertEqual(get_resp.json()["name"], "Test Watchlist")

        # 3. List watchlists
        list_resp = self.client.get("/api/watchlists")
        self.assertEqual(list_resp.status_code, 200)
        self.assertTrue(any(item["id"] == wl_id for item in list_resp.json()))

        # 4. Update watchlist
        update_resp = self.client.put(
            f"/api/watchlists/{wl_id}",
            json={"name": "Updated Watchlist", "symbols": ["RELIANCE.NS"]},
        )
        self.assertEqual(update_resp.status_code, 200)
        self.assertEqual(update_resp.json()["name"], "Updated Watchlist")
        self.assertEqual(update_resp.json()["symbols"], ["RELIANCE.NS"])

        # 5. Get quotes (mock yfinance)
        with patch("algopine_platform.market_data.fetch_quotes") as mock_fetch:
            mock_fetch.return_value = [
                {"symbol": "RELIANCE.NS", "last": 2500.0, "change": 10.0, "change_percent": 0.4, "error": None}
            ]
            quotes_resp = self.client.get(f"/api/watchlists/{wl_id}/quotes")
            self.assertEqual(quotes_resp.status_code, 200)
            self.assertEqual(quotes_resp.json()[0]["symbol"], "RELIANCE.NS")
            self.assertEqual(quotes_resp.json()[0]["last"], 2500.0)

        # 6. Import watchlist
        tv_content = """###MY_SECT
NSE:RELIANCE
BSE:TCS
"""
        import_resp = self.client.post(
            "/api/watchlists/import",
            files={"file": ("watchlist.txt", tv_content, "text/plain")},
            data={"name": "TV Import"},
        )
        self.assertEqual(import_resp.status_code, 200)
        imported_wl = import_resp.json()
        self.assertEqual(imported_wl["name"], "TV Import")
        self.assertEqual(imported_wl["symbols"], ["RELIANCE.NS", "TCS.BO"])

        # 7. Delete watchlist
        delete_resp = self.client.delete(f"/api/watchlists/{wl_id}")
        self.assertEqual(delete_resp.status_code, 200)
        self.assertTrue(delete_resp.json()["deleted"])

        # 8. Check deleted
        get_deleted = self.client.get(f"/api/watchlists/{wl_id}")
        self.assertEqual(get_deleted.status_code, 404)


if __name__ == "__main__":
    unittest.main()
