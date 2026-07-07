from __future__ import annotations

import unittest
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from algopine_platform.chartink_tv_orchestrator import runtime
from algopine_platform.models import ChartinkWatchlistState
from algopine_platform.tradingview_strategy_alerts import NiftyVwapRegime


class FakeRegimeClient:
    def __init__(self, regime: NiftyVwapRegime) -> None:
        self.regime = regime
        self.regime_reads = 0

    def get_nifty_vwap_regime(self) -> NiftyVwapRegime:
        self.regime_reads += 1
        return self.regime


class ChartinkTvOrchestratorTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        lock_patch = patch.object(runtime, "ORCHESTRATOR_LOCK_PATH", Path(self._tmpdir.name) / "orchestrator.lock")
        lock_patch.start()
        self.addCleanup(lock_patch.stop)

    def test_long_regime_syncs_only_long_watchlist_and_reconciles_alerts_once(self) -> None:
        client = FakeRegimeClient(NiftyVwapRegime(status="long", regime=1))
        states = [
            self._watchlist("intra-day-long", ["NSE:SBIN"]),
            self._watchlist("intra-day-short", ["NSE:TCS"]),
        ]
        marked: list[tuple[str, bool, str | None]] = []
        synced: list[str] = []
        managed_calls: list[str] = []

        def mark(slug: str, *, regime_status: str, allowed: bool, reason: str | None, worker_owner: str | None = None):
            marked.append((slug, allowed, reason))
            state = next(item for item in states if item.slug == slug)
            return state.model_copy(
                update={
                    "regime_status": regime_status,
                    "regime_allowed": allowed,
                    "regime_blocked_reason": reason,
                    "tradingview_sync_status": "pending" if allowed else "blocked",
                }
            )

        with patch.object(runtime, "_production_states", return_value=states), patch.object(
            runtime,
            "_prewarm_tradingview",
        ), patch.object(runtime, "mark_watchlist_regime", side_effect=mark), patch.object(
            runtime,
            "_orchestrator_watchlist_needs_reconcile",
            return_value=True,
        ), patch.object(
            runtime,
            "_reconcile_watchlist",
            side_effect=lambda slug, worker_owner: synced.append(slug) or {"slug": slug},
        ), patch.object(
            runtime,
            "reconcile_managed_alerts",
            side_effect=lambda **kwargs: managed_calls.append(kwargs["regime_provider"].get_nifty_vwap_regime().status)
            or {"attempted": 0},
        ):
            result = runtime.reconcile_orchestrator_cycle(
                client=client,
                now=datetime(2026, 4, 24, 3, 55, tzinfo=UTC),
            )

        self.assertEqual(result["status"], "ok")
        self.assertEqual(client.regime_reads, 1)
        self.assertEqual(synced, ["intra-day-long"])
        self.assertEqual(marked[0], ("intra-day-long", True, None))
        self.assertEqual(marked[1][0], "intra-day-short")
        self.assertFalse(marked[1][1])
        self.assertIn("blocks short", marked[1][2] or "")
        self.assertEqual(managed_calls, ["long"])

    def test_neutral_regime_blocks_watchlist_mutation_but_still_runs_alert_cleanup_path(self) -> None:
        client = FakeRegimeClient(NiftyVwapRegime(status="neutral", regime=0))
        states = [
            self._watchlist("intra-day-long", ["NSE:SBIN"]),
            self._watchlist("intra-day-short", ["NSE:TCS"]),
        ]
        blocked: list[str] = []
        synced: list[str] = []
        managed_calls: list[str] = []

        def mark(slug: str, *, allowed: bool, **kwargs):
            if not allowed:
                blocked.append(slug)
            return next(item for item in states if item.slug == slug)

        with patch.object(runtime, "_production_states", return_value=states), patch.object(
            runtime,
            "_prewarm_tradingview",
        ), patch.object(runtime, "mark_watchlist_regime", side_effect=mark), patch.object(
            runtime,
            "_reconcile_watchlist",
            side_effect=lambda slug, worker_owner: synced.append(slug) or {"slug": slug},
        ), patch.object(
            runtime,
            "reconcile_managed_alerts",
            side_effect=lambda **kwargs: managed_calls.append(kwargs["regime_provider"].get_nifty_vwap_regime().status)
            or {"attempted": 2},
        ):
            result = runtime.reconcile_orchestrator_cycle(
                client=client,
                now=datetime(2026, 4, 24, 3, 55, tzinfo=UTC),
            )

        self.assertEqual(result["status"], "ok")
        self.assertEqual(blocked, ["intra-day-long", "intra-day-short"])
        self.assertEqual(synced, [])
        self.assertEqual(managed_calls, ["neutral"])

    def test_blocked_regime_retains_watchlist_without_empty_reset_sync(self) -> None:
        client = FakeRegimeClient(NiftyVwapRegime(status="short", regime=-1))
        states = [self._watchlist("intra-day-long", ["NSE:SBIN"])]
        retained_state = states[0].model_copy(
            update={
                "regime_status": "short",
                "regime_allowed": False,
                "regime_blocked_reason": "NIFTY is below VWAP; short regime blocks long watchlist mutation.",
                "reconcile_status": "blocked",
                "tradingview_sync_status": "blocked",
            }
        )
        synced: list[str] = []

        with patch.object(runtime, "_production_states", return_value=states), patch.object(
            runtime,
            "_prewarm_tradingview",
        ), patch.object(runtime, "mark_watchlist_regime", return_value=retained_state), patch.object(
            runtime,
            "_reconcile_watchlist",
            side_effect=lambda slug, worker_owner: synced.append(slug) or {"slug": slug},
        ), patch.object(
            runtime,
            "reconcile_managed_alerts",
            return_value={"attempted": 0},
        ):
            result = runtime.reconcile_orchestrator_cycle(
                client=client,
                now=datetime(2026, 4, 24, 3, 55, tzinfo=UTC),
            )

        self.assertEqual(result["status"], "ok")
        self.assertEqual(synced, [])
        self.assertEqual(result["watchlists"][0]["symbols"], ["NSE:SBIN"])

    def test_no_stock_work_before_first_0920_webhook(self) -> None:
        client = FakeRegimeClient(NiftyVwapRegime(status="long", regime=1))
        states = [self._watchlist("intra-day-long", ["NSE:SBIN"], updated_at=datetime(2026, 4, 24, 3, 45, tzinfo=UTC))]

        with patch.object(runtime, "_production_states", return_value=states), patch.object(
            runtime,
            "_prewarm_tradingview",
        ), patch.object(runtime, "mark_watchlist_regime") as mark, patch.object(
            runtime,
            "reconcile_managed_alerts",
        ) as managed:
            result = runtime.reconcile_orchestrator_cycle(
                client=client,
                now=datetime(2026, 4, 24, 3, 49, tzinfo=UTC),
            )

        self.assertEqual(result["status"], "prewarm_wait")
        self.assertEqual(client.regime_reads, 0)
        mark.assert_not_called()
        managed.assert_not_called()

    def test_autostart_skips_auto_mode_outside_market_hours(self) -> None:
        with patch.object(
            runtime,
            "get_runtime_control",
            return_value=runtime.ChartinkRuntimeControl(
                mode="auto",
                enabled=False,
                market_open=False,
                autostart_allowed=False,
            ),
        ), patch.object(runtime, "_start_launch_agent") as start:
            runtime.autostart_watchlist_reconcile()

        start.assert_not_called()

    def test_autostart_allows_manual_on_outside_market_hours(self) -> None:
        with patch.object(
            runtime,
            "get_runtime_control",
            return_value=runtime.ChartinkRuntimeControl(
                mode="manual_on",
                enabled=True,
                market_open=False,
                autostart_allowed=True,
            ),
        ), patch.object(runtime, "_start_launch_agent") as start:
            runtime.autostart_watchlist_reconcile()

        start.assert_called_once()

    def test_market_closed_auto_cycle_requests_worker_stop(self) -> None:
        with patch.object(runtime, "_prewarm_tradingview") as prewarm:
            result = runtime.reconcile_orchestrator_cycle(
                client=FakeRegimeClient(NiftyVwapRegime(status="long", regime=1)),
                now=datetime(2026, 4, 24, 11, 0, tzinfo=UTC),
            )

        self.assertEqual(result["status"], "market_closed")
        self.assertTrue(result["stop_after_cycle"])
        prewarm.assert_not_called()

    def test_manual_off_cycle_is_disabled(self) -> None:
        with patch.object(
            runtime,
            "get_runtime_control",
            return_value=runtime.ChartinkRuntimeControl(
                mode="manual_off",
                enabled=False,
                market_open=True,
                autostart_allowed=False,
            ),
        ), patch.object(runtime, "_write_worker_status") as write_status:
            result = runtime.reconcile_orchestrator_cycle(
                client=FakeRegimeClient(NiftyVwapRegime(status="long", regime=1)),
                now=datetime(2026, 4, 24, 3, 55, tzinfo=UTC),
            )

        self.assertEqual(result["status"], "disabled")
        write_status.assert_called_once()

    def test_orchestrator_lock_rejects_nested_owner(self) -> None:
        with runtime.orchestrator_lock():
            with self.assertRaises(RuntimeError):
                with runtime.orchestrator_lock():
                    pass

    @staticmethod
    def _watchlist(
        slug: str,
        symbols: list[str],
        *,
        updated_at: datetime = datetime(2026, 4, 24, 3, 50, tzinfo=UTC),
    ) -> ChartinkWatchlistState:
        return ChartinkWatchlistState(
            slug=slug,
            watchlist_name=slug,
            txt_path=f"/tmp/{slug}.txt",
            symbols=symbols,
            raw_symbols=symbols,
            symbol_count=len(symbols),
            desired_revision=1,
            applied_revision=0,
            updated_at=updated_at,
            window_started_at=updated_at,
            reconcile_status="pending",
            tradingview_sync_status="pending",
        )


if __name__ == "__main__":
    unittest.main()
