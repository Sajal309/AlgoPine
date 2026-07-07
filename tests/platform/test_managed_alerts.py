from __future__ import annotations

import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

from algopine_platform.managed_alerts import (
    ManagedAlertConfig,
    ManagedAlertRegistry,
    StrategyVariant,
    calculate_stock_quantity,
    managed_alert_name,
    reconcile_managed_alerts,
)
from algopine_platform.models import ChartinkWatchlistState
from algopine_platform.tradingview_strategy_alerts import StrategyAlert, StrategyAlertSpec
from algopine_platform.tradingview_strategy_alerts import NiftyVwapRegime, TradingViewStrategyAlertClient, parse_nifty_vwap_regime_values


class FakeStrategyAlertClient:
    def __init__(self, *, flat: bool = True, alerts: list[StrategyAlert] | None = None) -> None:
        self.flat = flat
        self.alerts = alerts or []
        self.created: list[StrategyAlertSpec] = []
        self.deleted: list[tuple[str | None, str | None]] = []
        self.flat_checks: list[StrategyAlertSpec] = []

    def list_alerts(self) -> list[StrategyAlert]:
        return self.alerts

    def create_strategy_alert(self, spec: StrategyAlertSpec) -> StrategyAlert:
        self.created.append(spec)
        return StrategyAlert(alert_id=f"alert-{len(self.created)}", name=spec.alert_name, symbol=spec.symbol)

    def delete_alert(self, *, alert_id: str | None = None, alert_name: str | None = None) -> bool:
        self.deleted.append((alert_id, alert_name))
        return True

    def is_strategy_flat(self, spec: StrategyAlertSpec) -> bool:
        self.flat_checks.append(spec)
        return self.flat


class StaticRegimeProvider:
    def __init__(self, status: str) -> None:
        regime = 1 if status == "long" else -1 if status == "short" else 0
        self.regime = NiftyVwapRegime(
            status=status,
            regime=regime,
            close=25000.0 if status != "unavailable" else None,
            vwap=24950.0 if status != "unavailable" else None,
            completed_at=datetime(2026, 4, 24, 9, 20, tzinfo=UTC) if status != "unavailable" else None,
            error="probe missing" if status == "unavailable" else None,
        )

    def get_nifty_vwap_regime(self) -> NiftyVwapRegime:
        return self.regime


class ManagedAlertTests(unittest.TestCase):
    def test_fixed_capital_quantity_uses_at_least_one_share(self) -> None:
        self.assertEqual(calculate_stock_quantity(10000, 2500), 4)
        self.assertEqual(calculate_stock_quantity(10000, 11000), 1)
        self.assertEqual(calculate_stock_quantity(10000, 0), 1)

    def test_reconcile_creates_alerts_for_every_regime_aligned_watchlist_member(self) -> None:
        with self._fixture() as fixture:
            client = FakeStrategyAlertClient()
            result = reconcile_managed_alerts(
                registry=fixture.registry,
                client=client,
                regime_provider=StaticRegimeProvider("long"),
                watchlists=[
                    self._watchlist("intra-day-long", ["NSE:SBIN", "NSE:RELIANCE", "NSE:TCS"]),
                    self._watchlist("intra-day-short", ["NSE:TCS"]),
                ],
                config=fixture.config,
                write_status=False,
            )

            self.assertEqual(result["created"], 3)
            self.assertEqual(result["regime_blocked_short"], 1)
            self.assertCountEqual(
                [item.alert_name for item in client.created],
                [
                    "AlgoPine|intra-day-long|NSE:SBIN|long",
                    "AlgoPine|intra-day-long|NSE:RELIANCE|long",
                    "AlgoPine|intra-day-long|NSE:TCS|long",
                ],
            )
            records = fixture.registry.list_records()
            self.assertEqual({record.status for record in records}, {"active"})

    def test_reconcile_creates_short_alert_in_short_regime(self) -> None:
        with self._fixture() as fixture:
            client = FakeStrategyAlertClient()
            result = reconcile_managed_alerts(
                registry=fixture.registry,
                client=client,
                regime_provider=StaticRegimeProvider("short"),
                watchlists=[
                    self._watchlist("intra-day-long", ["NSE:SBIN"]),
                    self._watchlist("intra-day-short", ["NSE:TCS"]),
                ],
                config=fixture.config,
                write_status=False,
            )

            self.assertEqual(result["created"], 1)
            self.assertEqual(result["regime_blocked_long"], 1)
            self.assertEqual(client.created[0].alert_name, "AlgoPine|intra-day-short|NSE:TCS|short")

    def test_regime_flip_deletes_opposite_flat_alert(self) -> None:
        with self._fixture() as fixture:
            client = FakeStrategyAlertClient(flat=True)
            reconcile_managed_alerts(
                registry=fixture.registry,
                client=client,
                regime_provider=StaticRegimeProvider("long"),
                watchlists=[self._watchlist("intra-day-long", ["NSE:SBIN"])],
                config=fixture.config,
                write_status=False,
            )
            result = reconcile_managed_alerts(
                registry=fixture.registry,
                client=client,
                regime_provider=StaticRegimeProvider("short"),
                watchlists=[self._watchlist("intra-day-long", [])],
                config=fixture.config,
                write_status=False,
            )

            self.assertEqual(result["deleted"], 1)
            record = fixture.registry.get_record("intra-day-long", "NSE:SBIN")
            self.assertIsNotNone(record)
            self.assertEqual(record.status, "deleted")

    def test_regime_flip_holds_opposite_open_alert(self) -> None:
        with self._fixture() as fixture:
            client = FakeStrategyAlertClient(flat=False)
            reconcile_managed_alerts(
                registry=fixture.registry,
                client=client,
                regime_provider=StaticRegimeProvider("long"),
                watchlists=[self._watchlist("intra-day-long", ["NSE:SBIN"])],
                config=fixture.config,
                write_status=False,
            )
            result = reconcile_managed_alerts(
                registry=fixture.registry,
                client=client,
                regime_provider=StaticRegimeProvider("short"),
                watchlists=[self._watchlist("intra-day-long", [])],
                config=fixture.config,
                write_status=False,
            )

            self.assertEqual(result["held"], 1)
            record = fixture.registry.get_record("intra-day-long", "NSE:SBIN")
            self.assertIsNotNone(record)
            self.assertEqual(record.status, "hold_open_trade")

    def test_off_regime_member_is_not_purged_while_still_in_accumulated_watchlist(self) -> None:
        with self._fixture() as fixture:
            client = FakeStrategyAlertClient(flat=True)
            reconcile_managed_alerts(
                registry=fixture.registry,
                client=client,
                regime_provider=StaticRegimeProvider("long"),
                watchlists=[self._watchlist("intra-day-long", ["NSE:SBIN"])],
                config=fixture.config,
                write_status=False,
            )
            result = reconcile_managed_alerts(
                registry=fixture.registry,
                client=client,
                regime_provider=StaticRegimeProvider("short"),
                watchlists=[self._watchlist("intra-day-long", ["NSE:SBIN"])],
                config=fixture.config,
                write_status=False,
            )

            self.assertEqual(result["deleted"], 0)
            self.assertEqual(client.flat_checks, [])
            record = fixture.registry.get_record("intra-day-long", "NSE:SBIN")
            self.assertIsNotNone(record)
            self.assertEqual(record.status, "active")
            self.assertTrue(record.desired_present)

    def test_desired_watchlist_alerts_are_created_before_old_cleanup(self) -> None:
        with self._fixture() as fixture:
            client = FakeStrategyAlertClient(flat=True)
            old = fixture.registry.upsert_desired(
                slug="intra-day-long",
                symbol="NSE:OLD",
                variant=fixture.config.variants["intra-day-long"],
            )
            fixture.registry.mark_created(old, StrategyAlert(alert_id="old-alert", name=old.alert_name, symbol=old.symbol))
            active = fixture.registry.get_record("intra-day-long", "NSE:OLD")
            self.assertIsNotNone(active)
            fixture.registry.mark_not_desired(active)

            result = reconcile_managed_alerts(
                registry=fixture.registry,
                client=client,
                regime_provider=StaticRegimeProvider("long"),
                watchlists=[self._watchlist("intra-day-long", ["NSE:SBIN", "NSE:RELIANCE"])],
                config=fixture.config,
                write_status=False,
            )

            self.assertEqual(result["created"], 2)
            self.assertEqual([item.symbol for item in client.created], ["NSE:RELIANCE", "NSE:SBIN"])
            self.assertEqual(client.deleted, [("old-alert", old.alert_name)])

    def test_neutral_regime_blocks_new_alerts(self) -> None:
        with self._fixture() as fixture:
            client = FakeStrategyAlertClient()
            result = reconcile_managed_alerts(
                registry=fixture.registry,
                client=client,
                regime_provider=StaticRegimeProvider("neutral"),
                watchlists=[
                    self._watchlist("intra-day-long", ["NSE:SBIN"]),
                    self._watchlist("intra-day-short", ["NSE:TCS"]),
                ],
                config=fixture.config,
                write_status=False,
            )

            self.assertEqual(result["created"], 0)
            self.assertEqual(result["regime_blocked_neutral"], 2)
            self.assertEqual(client.created, [])

    def test_unavailable_regime_pauses_new_alert_creation(self) -> None:
        with self._fixture() as fixture:
            client = FakeStrategyAlertClient()
            result = reconcile_managed_alerts(
                registry=fixture.registry,
                client=client,
                regime_provider=StaticRegimeProvider("unavailable"),
                watchlists=[
                    self._watchlist("intra-day-long", ["NSE:SBIN"]),
                    self._watchlist("intra-day-short", ["NSE:TCS"]),
                ],
                config=fixture.config,
                write_status=False,
            )

            self.assertEqual(result["created"], 0)
            self.assertEqual(result["status"], "degraded")
            self.assertTrue(result["degraded"])
            self.assertEqual(result["regime_blocked_unavailable"], 2)
            self.assertEqual(client.created, [])
            self.assertEqual(fixture.registry.list_records(), [])

    def test_unavailable_regime_keeps_existing_active_alerts(self) -> None:
        with self._fixture() as fixture:
            client = FakeStrategyAlertClient()
            reconcile_managed_alerts(
                registry=fixture.registry,
                client=client,
                regime_provider=StaticRegimeProvider("long"),
                watchlists=[self._watchlist("intra-day-long", ["NSE:SBIN"])],
                config=fixture.config,
                write_status=False,
            )
            result = reconcile_managed_alerts(
                registry=fixture.registry,
                client=client,
                regime_provider=StaticRegimeProvider("unavailable"),
                watchlists=[self._watchlist("intra-day-long", ["NSE:SBIN"])],
                config=fixture.config,
                write_status=False,
            )

            self.assertEqual(result["created"], 0)
            self.assertEqual(result["deleted"], 0)
            self.assertEqual(result["status"], "degraded")
            self.assertEqual(result["regime_blocked_unavailable"], 1)
            record = fixture.registry.get_record("intra-day-long", "NSE:SBIN")
            self.assertIsNotNone(record)
            self.assertEqual(record.status, "active")

    def test_unavailable_regime_does_not_retry_existing_pending_create(self) -> None:
        with self._fixture() as fixture:
            client = FakeStrategyAlertClient()
            fixture.registry.upsert_desired(slug="intra-day-long", symbol="NSE:SBIN", variant=fixture.config.variants["intra-day-long"])

            result = reconcile_managed_alerts(
                registry=fixture.registry,
                client=client,
                regime_provider=StaticRegimeProvider("unavailable"),
                watchlists=[self._watchlist("intra-day-long", ["NSE:SBIN"])],
                config=fixture.config,
                write_status=False,
            )

            self.assertEqual(result["created"], 0)
            self.assertEqual(result["attempted"], 1)
            self.assertEqual(client.created, [])
            record = fixture.registry.get_record("intra-day-long", "NSE:SBIN")
            self.assertIsNotNone(record)
            self.assertEqual(record.status, "pending_create")

    def test_not_desired_pending_without_alert_id_is_deleted_locally(self) -> None:
        with self._fixture() as fixture:
            client = FakeStrategyAlertClient(flat=False)
            record = fixture.registry.upsert_desired(
                slug="intra-day-long",
                symbol="NSE:SBIN",
                variant=fixture.config.variants["intra-day-long"],
            )
            fixture.registry.mark_not_desired(record)

            result = reconcile_managed_alerts(
                registry=fixture.registry,
                client=client,
                regime_provider=StaticRegimeProvider("long"),
                watchlists=[self._watchlist("intra-day-long", [])],
                config=fixture.config,
                write_status=False,
            )

            self.assertEqual(result["created"], 0)
            self.assertEqual(client.flat_checks, [])
            updated = fixture.registry.get_record("intra-day-long", "NSE:SBIN")
            self.assertIsNotNone(updated)
            self.assertEqual(updated.status, "deleted")

    def test_failed_record_with_missing_tradingview_alert_is_deleted_locally(self) -> None:
        with self._fixture() as fixture:
            record = fixture.registry.upsert_desired(
                slug="intra-day-long",
                symbol="NSE:SBIN",
                variant=fixture.config.variants["intra-day-long"],
            )
            created = StrategyAlert(alert_id="alert-old", name=record.alert_name, symbol=record.symbol)
            fixture.registry.mark_created(record, created)
            active = fixture.registry.get_record("intra-day-long", "NSE:SBIN")
            self.assertIsNotNone(active)
            fixture.registry.mark_not_desired(active)
            failed = fixture.registry.mark_failed(active, "No strategy found on chart.")
            client = FakeStrategyAlertClient(flat=False, alerts=[])

            result = reconcile_managed_alerts(
                registry=fixture.registry,
                client=client,
                regime_provider=StaticRegimeProvider("long"),
                watchlists=[self._watchlist("intra-day-long", [])],
                config=fixture.config,
                write_status=False,
            )

            self.assertEqual(result["created"], 0)
            self.assertEqual(client.flat_checks, [])
            updated = fixture.registry.get_record(failed.slug, failed.symbol)
            self.assertIsNotNone(updated)
            self.assertEqual(updated.status, "deleted")

    def test_alert_limit_failed_record_is_not_requeued_automatically(self) -> None:
        with self._fixture() as fixture:
            client = FakeStrategyAlertClient()
            record = fixture.registry.upsert_desired(
                slug="intra-day-long",
                symbol="NSE:SBIN",
                variant=fixture.config.variants["intra-day-long"],
            )
            fixture.registry.mark_failed(
                record,
                "TradingView active alert limit reached; alert not present in TradingView after creation attempt.",
            )

            result = reconcile_managed_alerts(
                registry=fixture.registry,
                client=client,
                regime_provider=StaticRegimeProvider("long"),
                watchlists=[self._watchlist("intra-day-long", ["NSE:SBIN"])],
                config=fixture.config,
                write_status=False,
            )

            self.assertEqual(result["created"], 0)
            self.assertEqual(client.created, [])
            updated = fixture.registry.get_record("intra-day-long", "NSE:SBIN")
            self.assertIsNotNone(updated)
            self.assertEqual(updated.status, "failed")

    def test_reconcile_deletes_removed_flat_symbol(self) -> None:
        with self._fixture() as fixture:
            client = FakeStrategyAlertClient(flat=True)
            reconcile_managed_alerts(
                registry=fixture.registry,
                client=client,
                regime_provider=StaticRegimeProvider("long"),
                watchlists=[self._watchlist("intra-day-long", ["NSE:SBIN"])],
                config=fixture.config,
                write_status=False,
            )
            result = reconcile_managed_alerts(
                registry=fixture.registry,
                client=client,
                regime_provider=StaticRegimeProvider("long"),
                watchlists=[self._watchlist("intra-day-long", [])],
                config=fixture.config,
                write_status=False,
            )

            self.assertEqual(result["deleted"], 1)
            record = fixture.registry.get_record("intra-day-long", "NSE:SBIN")
            self.assertIsNotNone(record)
            self.assertEqual(record.status, "deleted")
            self.assertFalse(record.desired_present)

    def test_reconcile_holds_removed_symbol_while_strategy_open(self) -> None:
        with self._fixture() as fixture:
            client = FakeStrategyAlertClient(flat=False)
            reconcile_managed_alerts(
                registry=fixture.registry,
                client=client,
                regime_provider=StaticRegimeProvider("long"),
                watchlists=[self._watchlist("intra-day-long", ["NSE:SBIN"])],
                config=fixture.config,
                write_status=False,
            )
            result = reconcile_managed_alerts(
                registry=fixture.registry,
                client=client,
                regime_provider=StaticRegimeProvider("long"),
                watchlists=[self._watchlist("intra-day-long", [])],
                config=fixture.config,
                write_status=False,
            )

            self.assertEqual(result["held"], 1)
            record = fixture.registry.get_record("intra-day-long", "NSE:SBIN")
            self.assertIsNotNone(record)
            self.assertEqual(record.status, "hold_open_trade")
            self.assertFalse(record.desired_present)

    def test_strategy_source_change_recreates_alert(self) -> None:
        with self._fixture() as fixture:
            client = FakeStrategyAlertClient()
            reconcile_managed_alerts(
                registry=fixture.registry,
                client=client,
                regime_provider=StaticRegimeProvider("long"),
                watchlists=[self._watchlist("intra-day-long", ["NSE:SBIN"])],
                config=fixture.config,
                write_status=False,
            )
            fixture.long_source.write_text("//@version=6\nstrategy(\"Changed\")\n")
            changed_config = fixture.build_config()
            result = reconcile_managed_alerts(
                registry=fixture.registry,
                client=client,
                regime_provider=StaticRegimeProvider("long"),
                watchlists=[self._watchlist("intra-day-long", ["NSE:SBIN"])],
                config=changed_config,
                write_status=False,
            )

            self.assertEqual(result["created"], 1)
            self.assertEqual(len(client.deleted), 1)
            record = fixture.registry.get_record("intra-day-long", "NSE:SBIN")
            self.assertIsNotNone(record)
            self.assertEqual(record.status, "active")

    def test_managed_alert_name_is_stable(self) -> None:
        self.assertEqual(
            managed_alert_name("intra-day-long", "NSE:SBIN", "long"),
            "AlgoPine|intra-day-long|NSE:SBIN|long",
        )

    def test_parse_nifty_vwap_regime_probe_values(self) -> None:
        payload = {
            "success": True,
            "studies": [
                {
                    "name": "AlgoPine NIFTY VWAP Regime Probe",
                    "values": {
                        "AlgoPine Regime": "1",
                        "AlgoPine NIFTY Close": "25,100.50",
                        "AlgoPine NIFTY VWAP": "25,000.00",
                        "AlgoPine NIFTY VWAP Diff %": "0.40",
                        "AlgoPine NIFTY Candle Time": "1777022400000",
                    },
                }
            ],
        }

        regime = parse_nifty_vwap_regime_values(payload, now=datetime(2026, 4, 24, 9, 20, tzinfo=UTC))

        self.assertEqual(regime.status, "long")
        self.assertTrue(regime.long_allowed)
        self.assertEqual(regime.close, 25100.50)
        self.assertEqual(regime.vwap, 25000.00)
        self.assertEqual(regime.completed_at, datetime(2026, 4, 24, 9, 20, tzinfo=UTC))

    def test_parse_nifty_vwap_regime_accepts_tradingview_unicode_minus(self) -> None:
        payload = {
            "success": True,
            "studies": [
                {
                    "name": "AlgoPine NIFTY VWAP Regime Probe",
                    "values": {
                        "AlgoPine Regime": "−1.00",
                        "AlgoPine NIFTY Close": "23,818.60",
                        "AlgoPine NIFTY VWAP": "23,892.72",
                        "AlgoPine NIFTY VWAP Diff %": "−0.31",
                        "AlgoPine NIFTY Candle Time": "1,777,526,100,000.00",
                    },
                }
            ],
        }

        regime = parse_nifty_vwap_regime_values(payload, now=datetime(2026, 4, 30, 5, 25, tzinfo=UTC))

        self.assertEqual(regime.status, "short")
        self.assertTrue(regime.short_allowed)
        self.assertEqual(regime.regime, -1)
        self.assertEqual(regime.diff_pct, -0.31)

    def test_parse_nifty_vwap_regime_missing_probe(self) -> None:
        regime = parse_nifty_vwap_regime_values({"success": True, "studies": []})

        self.assertEqual(regime.status, "unavailable")
        self.assertFalse(regime.available)

    def test_parse_nifty_vwap_regime_unreadable_probe(self) -> None:
        failed_read = parse_nifty_vwap_regime_values({"success": False, "error": "data window unavailable"})

        self.assertEqual(failed_read.status, "unavailable")
        self.assertIn("data window unavailable", failed_read.error or "")

        payload = {
            "success": True,
            "studies": [
                {
                    "name": "AlgoPine NIFTY VWAP Regime Probe",
                    "values": {
                        "AlgoPine NIFTY Close": "25,100.50",
                        "AlgoPine NIFTY VWAP": "25,000.00",
                        "AlgoPine NIFTY VWAP Diff %": "0.40",
                        "AlgoPine NIFTY Candle Time": "1777022400000",
                    },
                }
            ],
        }

        regime = parse_nifty_vwap_regime_values(payload, now=datetime(2026, 4, 24, 9, 20, tzinfo=UTC))

        self.assertEqual(regime.status, "unavailable")
        self.assertIn("AlgoPine Regime", regime.error or "")

    def test_parse_nifty_vwap_regime_stale_probe(self) -> None:
        payload = {
            "success": True,
            "studies": [
                {
                    "name": "AlgoPine NIFTY VWAP Regime Probe",
                    "values": {
                        "AlgoPine Regime": "-1",
                        "AlgoPine NIFTY Close": "25,000.00",
                        "AlgoPine NIFTY VWAP": "25,100.00",
                        "AlgoPine NIFTY VWAP Diff %": "-0.40",
                        "AlgoPine NIFTY Candle Time": "1777022100000",
                    },
                }
            ],
        }

        regime = parse_nifty_vwap_regime_values(payload, now=datetime(2026, 4, 24, 9, 40, tzinfo=UTC), max_age_seconds=900)

        self.assertEqual(regime.status, "stale")
        self.assertFalse(regime.available)

    def test_stock_pine_variants_include_nifty_vwap_gate(self) -> None:
        root = Path("/Users/sajal/Documents/AlgoPine")
        for file_name, gate_name in [
            ("liquidity_sweep_confirm_stocks_long_live.pine", "allowLongByRegime"),
            ("liquidity_sweep_confirm_stocks_short_live.pine", "allowShortByRegime"),
        ]:
            source = (root / "strategies/pinescript/live_dhan_alerts" / file_name).read_text()
            self.assertIn('input.symbol("NSE:NIFTY"', source)
            self.assertIn("ta.vwap(hlc3)[1]", source)
            self.assertIn(gate_name, source)
            self.assertIn("if shortConfirmCloseDistanceOK and allowShortByRegime", source)
            self.assertIn("if longConfirmCloseDistanceOK and allowLongByRegime", source)

    def test_nifty_vwap_probe_source_exposes_stable_labels(self) -> None:
        source = Path(
            "/Users/sajal/Documents/AlgoPine/strategies/pinescript/live_dhan_alerts/algopine_nifty_vwap_regime_probe.pine"
        ).read_text()

        self.assertIn('indicator("AlgoPine NIFTY VWAP Regime Probe"', source)
        self.assertIn('title="AlgoPine Regime"', source)
        self.assertIn('title="AlgoPine NIFTY VWAP"', source)
        self.assertIn('title="AlgoPine NIFTY Candle Time"', source)

    def test_strategy_apply_retries_after_save_script_dialog(self) -> None:
        with self._fixture() as fixture:
            client = ModalThenReadyTradingViewClient()
            spec = StrategyAlertSpec(
                alert_name="AlgoPine|intra-day-long|NSE:SBIN|long",
                symbol="NSE:SBIN",
                strategy_name="Long Strategy",
                strategy_source_path=fixture.long_source,
                webhook_url="https://dhan.example/webhook",
            )

            result = client._apply_strategy_to_chart(spec)

            self.assertEqual(result["button_clicked"], "Add to chart")
            self.assertEqual(client.commands.count(("pine", "compile")), 2)

    def test_strategy_apply_forces_add_to_chart_after_hidden_pine_save(self) -> None:
        with self._fixture() as fixture:
            client = HiddenSaveTradingViewClient()
            spec = StrategyAlertSpec(
                alert_name="AlgoPine|intra-day-long|NSE:SBIN|long",
                symbol="NSE:SBIN",
                strategy_name="Long Strategy",
                strategy_source_path=fixture.long_source,
                webhook_url="https://dhan.example/webhook",
            )

            result = client._apply_strategy_to_chart(spec)

            self.assertEqual(result["button_clicked"], "Add to chart")
            self.assertTrue(result["forced_add_to_chart"])

    def test_create_strategy_alert_uses_stepwise_dom_flow(self) -> None:
        with self._fixture() as fixture:
            client = CreateFlowTradingViewClient()
            spec = StrategyAlertSpec(
                alert_name="AlgoPine|intra-day-long|NSE:SBIN|long",
                symbol="NSE:SBIN",
                strategy_name="Long Strategy",
                strategy_source_path=fixture.long_source,
                webhook_url="https://dhan.example/webhook",
            )

            created = client._create_strategy_alert_via_dom(spec)

            self.assertEqual(created["alert_id"], "alert-101")
            self.assertNotIn(("ui", "keyboard", "ArrowDown"), client.commands)
            self.assertNotIn(("ui", "keyboard", "Enter"), client.commands)
            self.assertEqual(client.list_calls, 2)

    def test_create_strategy_alert_fails_when_alert_never_appears_in_list(self) -> None:
        with self._fixture() as fixture:
            client = MissingCreatedAlertTradingViewClient()
            spec = StrategyAlertSpec(
                alert_name="AlgoPine|intra-day-long|NSE:SBIN|long",
                symbol="NSE:SBIN",
                strategy_name="Long Strategy",
                strategy_source_path=fixture.long_source,
                webhook_url="https://dhan.example/webhook",
            )

            with self.assertRaisesRegex(Exception, "active alert limit"):
                client._create_strategy_alert_via_dom(spec)

            self.assertEqual(client.list_calls, 11)

    @staticmethod
    def _watchlist(slug: str, symbols: list[str]) -> ChartinkWatchlistState:
        return ChartinkWatchlistState(
            slug=slug,
            watchlist_name=slug,
            txt_path=f"/tmp/{slug}.txt",
            symbols=symbols,
            symbol_count=len(symbols),
            updated_at=datetime(2026, 4, 24, tzinfo=UTC),
        )

    @staticmethod
    def _fixture():
        return ManagedAlertFixture()


class ManagedAlertFixture:
    def __enter__(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.long_source = root / "long.pine"
        self.short_source = root / "short.pine"
        self.long_source.write_text("//@version=6\nstrategy(\"Long\")\n")
        self.short_source.write_text("//@version=6\nstrategy(\"Short\")\n")
        self.registry = ManagedAlertRegistry(root / "alerts.db")
        self.config = self.build_config()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.tmp.cleanup()

    def build_config(self) -> ManagedAlertConfig:
        return ManagedAlertConfig(
            enabled=True,
            variants={
                "intra-day-long": StrategyVariant(
                    slug="intra-day-long",
                    direction="long",
                    strategy_name="Long Strategy",
                    source_path=self.long_source,
                    capital_per_trade=10000,
                    webhook_url="https://dhan.example/webhook",
                ),
                "intra-day-short": StrategyVariant(
                    slug="intra-day-short",
                    direction="short",
                    strategy_name="Short Strategy",
                    source_path=self.short_source,
                    capital_per_trade=10000,
                    webhook_url="https://dhan.example/webhook",
                ),
            },
        )


class ModalThenReadyTradingViewClient(TradingViewStrategyAlertClient):
    def __init__(self) -> None:
        super().__init__()
        self.commands: list[tuple[str, ...]] = []
        self.compile_count = 0

    def _run_tv(self, *args: str, timeout: int) -> dict:
        self.commands.append(tuple(args))
        if args[:2] == ("pine", "set"):
            return {"success": True}
        if args == ("pine", "compile"):
            self.compile_count += 1
            return {
                "success": True,
                "has_errors": False,
                "button_clicked": "Pine Save" if self.compile_count == 1 else "Add to chart",
            }
        return {"success": True}

    def _eval_ui(self, expression: str, *, timeout: int):
        return {"handled": self.compile_count == 1, "saved": True}

    def _eval_ui_sync(self, expression: str, *, timeout: int):
        return self._eval_ui(expression, timeout=timeout)

    def _study_present(self, name: str) -> bool:
        return self.compile_count >= 2

    def _sleep(self, seconds: float) -> None:
        return None


class HiddenSaveTradingViewClient(TradingViewStrategyAlertClient):
    def __init__(self) -> None:
        super().__init__()
        self.added = False

    def _run_tv(self, *args: str, timeout: int) -> dict:
        if args[:2] == ("pine", "set"):
            return {"success": True}
        if args == ("pine", "compile"):
            return {"success": True, "has_errors": False, "button_clicked": "Pine Save"}
        return {"success": True}

    def _eval_ui(self, expression: str, *, timeout: int):
        if "Save Script" in expression:
            return {"handled": False}
        self.added = True
        return {"clicked": "Add to chart"}

    def _eval_ui_sync(self, expression: str, *, timeout: int):
        return self._eval_ui(expression, timeout=timeout)

    def _study_present(self, name: str) -> bool:
        return self.added

    def _sleep(self, seconds: float) -> None:
        return None


class CreateFlowTradingViewClient(TradingViewStrategyAlertClient):
    def __init__(self) -> None:
        super().__init__()
        self.commands: list[tuple[str, ...]] = []
        self.eval_results = [
            {"success": True},
            {"success": False, "needs_keyboard": True, "error": "Strategy entry not directly clickable"},
            {"success": True},
            {"success": True},
            {"strategy_selected": True, "text": "Long Strategy"},
            {"success": True},
            {"success": True},
            {"success": True},
            {"success": True},
        ]
        self.list_calls = 0

    def list_alerts(self) -> list[StrategyAlert]:
        self.list_calls += 1
        if self.list_calls == 1:
            return []
        return [StrategyAlert(alert_id="alert-101", name="AlgoPine|intra-day-long|NSE:SBIN|long")]

    def _eval_ui(self, expression: str, *, timeout: int):
        self.commands.append(("eval",))
        return self.eval_results.pop(0)

    def _run_tv(self, *args: str, timeout: int) -> dict:
        self.commands.append(tuple(args))
        return {"success": True}

    def _sleep(self, seconds: float) -> None:
        return None


class MissingCreatedAlertTradingViewClient(CreateFlowTradingViewClient):
    def list_alerts(self) -> list[StrategyAlert]:
        self.list_calls += 1
        return []


if __name__ == "__main__":
    unittest.main()
