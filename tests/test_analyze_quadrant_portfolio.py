#!/usr/bin/env python3
"""Unit tests for analyze-quadrant-portfolio.py.

Run: python3 -m pytest tests/test_analyze_quadrant_portfolio.py -v
"""

import csv
import importlib.util
import json
import os
import shutil
import sys
import tempfile

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "Trading View MCP", "scripts"))

spec = importlib.util.spec_from_file_location(
    "analyze_quadrant_portfolio",
    os.path.join(os.path.dirname(__file__), "..", "Trading View MCP", "scripts", "analyze-quadrant-portfolio.py"),
)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def make_trades_csv(filepath, rows):
    """Write a trades.csv with standard columns."""
    std_cols = [
        "symbol", "quadrant", "strategy_name", "trade_number", "side",
        "entry_time", "exit_time", "duration_minutes", "entry_price", "exit_price",
        "size", "notional", "net_pnl_inr", "net_pnl_pct", "cumulative_pnl_inr",
        "cumulative_pnl_pct", "favorable_excursion_inr", "favorable_excursion_pct",
        "adverse_excursion_inr", "adverse_excursion_pct", "mfe_capture_pct",
        "pnl_to_mae", "win_loss", "move_pct", "entry_label", "exit_label",
        "exit_type", "pnl_source", "has_net_pnl_inr", "has_mfe_mae", "extraction_warning",
    ]
    with open(filepath, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=std_cols)
        w.writeheader()
        for r in rows:
            full = {col: r.get(col, "") for col in std_cols}
            w.writerow(full)


def make_trades_csv_no_exit_type(filepath, rows):
    """Write a trades.csv WITHOUT exit_type column (older runs)."""
    cols = [
        "symbol", "quadrant", "strategy_name", "trade_number", "side",
        "entry_time", "exit_time", "duration_minutes", "entry_price", "exit_price",
        "size", "notional", "net_pnl_inr", "net_pnl_pct", "cumulative_pnl_inr",
        "cumulative_pnl_pct", "favorable_excursion_inr", "favorable_excursion_pct",
        "adverse_excursion_inr", "adverse_excursion_pct", "mfe_capture_pct",
        "pnl_to_mae", "win_loss", "move_pct", "entry_label", "exit_label",
        "pnl_source", "has_net_pnl_inr", "has_mfe_mae", "extraction_warning",
    ]
    with open(filepath, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in rows:
            full = {col: r.get(col, "") for col in cols}
            w.writerow(full)


def make_verification_csv(filepath, rows):
    cols = [
        "symbol", "quadrant", "certification_status", "failure_reason",
        "strategy_fingerprint", "report_hash", "table_hash", "retry_count",
        "empty_confirm_method", "snapshot_reason", "snapshot_trade_count",
        "snapshot_filled_order_count",
    ]
    with open(filepath, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in rows:
            full = {col: r.get(col, "") for col in cols}
            w.writerow(full)


def make_run_certification(filepath, data):
    with open(filepath, "w") as f:
        json.dump(data, f)


# ─── Fixtures ─────────────────────────────────────────────────────────────────

@pytest.fixture
def temp_scan_root():
    with tempfile.TemporaryDirectory() as tmpdir:
        yield tmpdir


def setup_final_run(scan_root, date, run_name, trades, verification, cert_data):
    run_dir = os.path.join(scan_root, date, run_name)
    os.makedirs(run_dir, exist_ok=True)
    make_trades_csv(os.path.join(run_dir, "trades.csv"), trades)
    make_verification_csv(os.path.join(run_dir, "verification_status.csv"), verification)
    cert_path = os.path.join(run_dir, "run_certification.json")
    make_run_certification(cert_path, cert_data)
    return run_dir


def setup_final_run_no_exit_type(scan_root, date, run_name, trades, verification, cert_data):
    run_dir = os.path.join(scan_root, date, run_name)
    os.makedirs(run_dir, exist_ok=True)
    make_trades_csv_no_exit_type(os.path.join(run_dir, "trades.csv"), trades)
    make_verification_csv(os.path.join(run_dir, "verification_status.csv"), verification)
    cert_path = os.path.join(run_dir, "run_certification.json")
    make_run_certification(cert_path, cert_data)
    return run_dir


def make_manifest(entries, manifest_path):
    data = {
        "generated_at": "2026-05-19T00:00:00.000Z",
        "final_runs": entries.get("final_runs", {}),
        "repair_base_runs": entries.get("repair_base_runs", {}),
        "repair_patch_runs": entries.get("repair_patch_runs", {}),
        "completed_needs_repair_runs": entries.get("completed_needs_repair_runs", {}),
    }
    with open(manifest_path, "w") as f:
        json.dump(data, f, indent=2)


# ─── Tests ────────────────────────────────────────────────────────────────────

class TestBuildDataset:
    """Test build_effective_dataset with various run configurations."""

    def test_strict_final_included(self, temp_scan_root):
        """strict-final runs are loaded with correct data_quality flag."""
        trades = [
            {"symbol": "NSE:TEST1", "quadrant": "Q1", "side": "long",
             "net_pnl_inr": "100", "win_loss": "win",
             "entry_time": "2026-05-06 10:00:00", "exit_time": "2026-05-06 15:15:00",
             "exit_label": "EOD Exit", "exit_type": "eod",
             "duration_minutes": "315", "move_pct": "0.01",
             "favorable_excursion_inr": "150", "adverse_excursion_inr": "-20",
             "mfe_capture_pct": "66.67", "pnl_to_mae": "5.0",
             "has_net_pnl_inr": "true", "has_mfe_mae": "true"},
        ]
        verification = [
            {"symbol": "NSE:TEST1", "quadrant": "Q1", "certification_status": "certified_closed"},
            {"symbol": "NSE:TEST1", "quadrant": "Q2", "certification_status": "certified_no_trade"},
        ]
        cert = {"target_date": "2026-05-06", "certified_count": 2, "failed_count": 0, "final_pass": "certified_complete"}
        run_dir = setup_final_run(temp_scan_root, "2026-05-06", "run_A", trades, verification, cert)

        manifest_path = os.path.join(temp_scan_root, "FINAL_RUNS.json")
        manifest = {
            "final_runs": {
                "2026-05-06": {
                    "run_name": "run_A", "run_dir": run_dir,
                    "trade_count": 1, "planned_symbol_count": 1, "quadrant_result_count": 4,
                    "validation": {"strict_valid": True, "final_pass": "certified_complete",
                                   "certified_count": 2, "failed_count": 0},
                }
            }
        }
        make_manifest(manifest, manifest_path)

        loaded = mod.load_manifest(manifest_path)
        trades_df, verification_df, quality_df = mod.build_effective_dataset(loaded)

        assert len(trades_df) == 1
        assert trades_df["data_quality"].iloc[0] == "strict_final"
        assert len(quality_df) == 1
        assert quality_df["data_quality"].iloc[0] == "strict_final"

    def test_repair_patch_overrides_base(self, temp_scan_root):
        """Repair patch overrides base verification for overlapping (symbol, quadrant)."""
        base_trades = [
            {"symbol": "NSE:ABLE", "quadrant": "Q1", "side": "long",
             "net_pnl_inr": "50", "win_loss": "win",
             "entry_time": "2026-05-05 10:00:00", "exit_time": "2026-05-05 15:15:00",
             "exit_label": "EOD Exit", "exit_type": "eod", "move_pct": "0.005",
             "duration_minutes": "315",
             "favorable_excursion_inr": "100", "adverse_excursion_inr": "-10",
             "mfe_capture_pct": "50", "pnl_to_mae": "5.0",
             "has_net_pnl_inr": "true", "has_mfe_mae": "true"},
            {"symbol": "NSE:BAKER", "quadrant": "Q2", "side": "long",
             "net_pnl_inr": "-20", "win_loss": "loss",
             "entry_time": "2026-05-05 11:00:00", "exit_time": "2026-05-05 15:15:00",
             "exit_label": "EOD Exit", "exit_type": "eod", "move_pct": "-0.002",
             "duration_minutes": "255",
             "favorable_excursion_inr": "30", "adverse_excursion_inr": "-20",
             "mfe_capture_pct": "-66.67", "pnl_to_mae": "-1.0",
             "has_net_pnl_inr": "true", "has_mfe_mae": "true"},
        ]
        base_verification = [
            {"symbol": "NSE:ABLE", "quadrant": "Q1", "certification_status": "unverified"},
            {"symbol": "NSE:BAKER", "quadrant": "Q2", "certification_status": "unverified"},
        ]
        cert_base = {"target_date": "2026-05-05", "certified_count": 0, "failed_count": 2, "final_pass": "FAIL"}

        base_run = setup_final_run(temp_scan_root, "2026-05-05", "run_BASE", base_trades, base_verification, cert_base)

        patch_trades = []
        patch_verification = [
            {"symbol": "NSE:ABLE", "quadrant": "Q1", "certification_status": "certified_closed"},
        ]
        cert_patch = {"target_date": "2026-05-05", "certified_count": 4, "failed_count": 0,
                       "final_pass": "certified_complete", "planned_symbol_count": 1}

        patch_run = setup_final_run(temp_scan_root, "2026-05-05", "run_PATCH", patch_trades, patch_verification, cert_patch)

        manifest_path = os.path.join(temp_scan_root, "FINAL_RUNS.json")
        manifest = {
            "repair_base_runs": {
                "2026-05-05": {
                    "run_name": "run_BASE", "run_dir": base_run,
                    "trade_count": 2, "planned_symbol_count": 0,
                    "validation": {"strict_valid": False, "final_pass": "FAIL", "certified_count": 0, "failed_count": 2},
                }
            },
            "repair_patch_runs": {
                "2026-05-05": {
                    "run_name": "run_PATCH", "run_dir": patch_run,
                    "trade_count": 0, "planned_symbol_count": 1,
                    "validation": {"strict_valid": True, "final_pass": "certified_complete", "certified_count": 4, "failed_count": 0},
                }
            },
        }
        make_manifest(manifest, manifest_path)

        loaded = mod.load_manifest(manifest_path)
        trades_df, verification_df, quality_df = mod.build_effective_dataset(loaded)

        assert len(trades_df) == 2
        assert all(trades_df["data_quality"] == "repair_merged")
        assert len(quality_df) == 1
        assert quality_df["data_quality"].iloc[0] == "repair_merged"

    def test_completed_needs_repair_flagged(self, temp_scan_root):
        """completed_needs_repair runs are included but flagged."""
        trades = [
            {"symbol": "NSE:CHARLIE", "quadrant": "Q3", "side": "short",
             "net_pnl_inr": "75", "win_loss": "win",
             "entry_time": "2026-04-30 14:00:00", "exit_time": "2026-04-30 15:15:00",
             "exit_label": "EOD Exit", "exit_type": "eod",
             "duration_minutes": "75", "move_pct": "0.008",
             "favorable_excursion_inr": "120", "adverse_excursion_inr": "-15",
             "mfe_capture_pct": "62.5", "pnl_to_mae": "5.0",
             "has_net_pnl_inr": "true", "has_mfe_mae": "true"},
        ]
        verification = [
            {"symbol": "NSE:CHARLIE", "quadrant": "Q3", "certification_status": "certified_closed"},
            {"symbol": "NSE:CHARLIE", "quadrant": "Q4", "certification_status": "unverified",
             "failure_reason": "read_error"},
        ]
        cert = {"target_date": "2026-04-30", "certified_count": 3, "failed_count": 1, "final_pass": "FAIL"}

        run_dir = os.path.join(temp_scan_root, "2026-04-30", "run_CC")
        os.makedirs(run_dir, exist_ok=True)
        make_trades_csv(os.path.join(run_dir, "trades.csv"), trades)
        make_verification_csv(os.path.join(run_dir, "verification_status.csv"), verification)
        make_run_certification(os.path.join(run_dir, "run_certification.json"), cert)

        manifest_path = os.path.join(temp_scan_root, "FINAL_RUNS.json")
        manifest = {
            "completed_needs_repair_runs": {
                "2026-04-30": {
                    "run": "run_CC", "path": run_dir, "status": "completed_full_coverage_needs_repair",
                    "trade_count": 1, "planned_symbols": 1, "failed_count": 1,
                    "failed_quadrants": ["NSE:CHARLIE/Q4 unverified read_error"],
                }
            },
        }
        make_manifest(manifest, manifest_path)

        loaded = mod.load_manifest(manifest_path)
        trades_df, verification_df, quality_df = mod.build_effective_dataset(loaded)

        assert len(trades_df) == 1
        assert trades_df["data_quality"].iloc[0] == "completed_needs_repair"
        assert len(quality_df) == 1
        assert "NSE:CHARLIE/Q4" in quality_df["failed_quadrants"].iloc[0]

    def test_no_duplicate_trades_after_repair_merge(self, temp_scan_root):
        """Repair merge does not create duplicate trades."""
        base_trades = [
            {"symbol": "NSE:DELTA", "quadrant": "Q1", "side": "long",
             "net_pnl_inr": "100", "win_loss": "win",
             "entry_time": "2026-05-05 10:00:00", "exit_time": "2026-05-05 15:15:00",
             "exit_label": "EOD Exit", "exit_type": "eod",
             "duration_minutes": "300", "move_pct": "0.01",
             "favorable_excursion_inr": "150", "adverse_excursion_inr": "-20",
             "mfe_capture_pct": "66.67", "pnl_to_mae": "5.0",
             "has_net_pnl_inr": "true", "has_mfe_mae": "true"},
        ]
        # Patch has NO trades (same as real patches)
        patch_trades = []

        base_verification = [
            {"symbol": "NSE:DELTA", "quadrant": "Q1", "certification_status": "unverified"},
        ]
        patch_verification = [
            {"symbol": "NSE:DELTA", "quadrant": "Q1", "certification_status": "certified_closed"},
        ]
        cert_base = {"target_date": "2026-05-11", "certified_count": 0, "failed_count": 4, "final_pass": "FAIL"}
        cert_patch = {"target_date": "2026-05-11", "certified_count": 3, "failed_count": 1,
                       "final_pass": "certified_complete", "planned_symbol_count": 1}

        base_run = setup_final_run(temp_scan_root, "2026-05-11", "run_B", base_trades, base_verification, cert_base)
        patch_run = setup_final_run(temp_scan_root, "2026-05-11", "run_P", patch_trades, patch_verification, cert_patch)

        manifest_path = os.path.join(temp_scan_root, "FINAL_RUNS.json")
        manifest = {
            "repair_base_runs": {
                "2026-05-11": {
                    "run_name": "run_B", "run_dir": base_run, "trade_count": 1,
                    "validation": {"strict_valid": False, "final_pass": "FAIL", "certified_count": 0, "failed_count": 4},
                }
            },
            "repair_patch_runs": {
                "2026-05-11": {
                    "run_name": "run_P", "run_dir": patch_run, "trade_count": 0,
                    "validation": {"strict_valid": True, "final_pass": "certified_complete", "certified_count": 3, "failed_count": 1},
                }
            },
        }
        make_manifest(manifest, manifest_path)

        loaded = mod.load_manifest(manifest_path)
        trades_df, _, _ = mod.build_effective_dataset(loaded)

        assert len(trades_df) == 1, f"Expected 1 trade, got {len(trades_df)}"


class TestExitTypeDerivation:
    """Test exit_type derivation from exit_label."""

    def test_eod_derived(self):
        assert mod.derive_exit_type("EOD Exit") == "eod"

    def test_long_exit_derived(self):
        assert mod.derive_exit_type("Long Exit") == "trailing_sl"

    def test_short_exit_derived(self):
        assert mod.derive_exit_type("Short Exit") == "trailing_sl"

    def test_unknown_derived(self):
        assert mod.derive_exit_type("SomeRandomText") == "unknown"

    def test_nan_derived(self):
        assert mod.derive_exit_type(float("nan")) == "unknown"

    def test_missing_exit_type_filled_from_exit_label(self, temp_scan_root):
        """When exit_type column is missing, it's derived from exit_label."""
        trades = [
            {"symbol": "NSE:ECHO", "quadrant": "Q1", "side": "long",
             "net_pnl_inr": "10", "win_loss": "win",
             "entry_time": "2026-05-06 10:00:00", "exit_time": "2026-05-06 15:15:00",
             "exit_label": "EOD Exit",
             "duration_minutes": "315", "move_pct": "0.005",
             "favorable_excursion_inr": "40", "adverse_excursion_inr": "-5",
             "mfe_capture_pct": "25", "pnl_to_mae": "2.0",
             "has_net_pnl_inr": "true", "has_mfe_mae": "true"},
            {"symbol": "NSE:FOXTROT", "quadrant": "Q2", "side": "long",
             "net_pnl_inr": "-5", "win_loss": "loss",
             "entry_time": "2026-05-06 14:00:00", "exit_time": "2026-05-06 14:30:00",
             "exit_label": "Long Exit",
             "duration_minutes": "30", "move_pct": "-0.002",
             "favorable_excursion_inr": "10", "adverse_excursion_inr": "-5",
             "mfe_capture_pct": "-50", "pnl_to_mae": "-1.0",
             "has_net_pnl_inr": "true", "has_mfe_mae": "true"},
        ]
        verification = [
            {"symbol": "NSE:ECHO", "quadrant": "Q1", "certification_status": "certified_closed"},
            {"symbol": "NSE:FOXTROT", "quadrant": "Q2", "certification_status": "certified_closed"},
        ]
        cert = {"target_date": "2026-05-06", "certified_count": 2, "failed_count": 0, "final_pass": "certified_complete"}
        run_dir = setup_final_run_no_exit_type(temp_scan_root, "2026-05-06", "run_X", trades, verification, cert)

        manifest_path = os.path.join(temp_scan_root, "FINAL_RUNS.json")
        manifest = {
            "final_runs": {
                "2026-05-06": {
                    "run_name": "run_X", "run_dir": run_dir, "trade_count": 2,
                    "planned_symbol_count": 2, "quadrant_result_count": 8,
                    "validation": {"strict_valid": True, "final_pass": "certified_complete",
                                   "certified_count": 8, "failed_count": 0},
                }
            }
        }
        make_manifest(manifest, manifest_path)

        loaded = mod.load_manifest(manifest_path)
        trades_df, _, _ = mod.build_effective_dataset(loaded)

        assert "exit_type" in trades_df.columns
        eod_row = trades_df[trades_df["symbol"] == "NSE:ECHO"]
        assert eod_row["exit_type"].iloc[0] == "eod"
        sl_row = trades_df[trades_df["symbol"] == "NSE:FOXTROT"]
        assert sl_row["exit_type"].iloc[0] == "trailing_sl"

    def test_empty_exit_type_filled_from_exit_label(self, temp_scan_root):
        """When exit_type column exists but has empty values, they are filled."""
        trades = [
            {"symbol": "NSE:GOLF", "quadrant": "Q1", "side": "long",
             "net_pnl_inr": "20", "win_loss": "win",
             "entry_time": "2026-05-06 14:00:00", "exit_time": "2026-05-06 15:15:00",
             "exit_label": "EOD Exit", "exit_type": "",  # empty exit_type
             "duration_minutes": "75", "move_pct": "0.003",
             "favorable_excursion_inr": "50", "adverse_excursion_inr": "-10",
             "mfe_capture_pct": "40", "pnl_to_mae": "2.0",
             "has_net_pnl_inr": "true", "has_mfe_mae": "true"},
        ]
        verification = [
            {"symbol": "NSE:GOLF", "quadrant": "Q1", "certification_status": "certified_closed"},
        ]
        cert = {"target_date": "2026-05-06", "certified_count": 1, "failed_count": 0, "final_pass": "certified_complete"}
        run_dir = setup_final_run(temp_scan_root, "2026-05-06", "run_Z", trades, verification, cert)

        manifest_path = os.path.join(temp_scan_root, "FINAL_RUNS.json")
        manifest = {
            "final_runs": {
                "2026-05-06": {
                    "run_name": "run_Z", "run_dir": run_dir, "trade_count": 1,
                    "planned_symbol_count": 1, "quadrant_result_count": 4,
                    "validation": {"strict_valid": True, "final_pass": "certified_complete",
                                   "certified_count": 4, "failed_count": 0},
                }
            }
        }
        make_manifest(manifest, manifest_path)

        loaded = mod.load_manifest(manifest_path)
        trades_df, _, _ = mod.build_effective_dataset(loaded)

        assert trades_df["exit_type"].iloc[0] == "eod"


class TestFailedQuadrantsInQualityOutput:
    """Test that failed quadrants appear in data-quality output."""

    def test_failed_quadrants_in_data_quality_df(self, temp_scan_root):
        trades = [
            {"symbol": "NSE:HOTEL", "quadrant": "Q1", "side": "long",
             "net_pnl_inr": "50", "win_loss": "win",
             "entry_time": "2026-04-30 10:00:00", "exit_time": "2026-04-30 15:15:00",
             "exit_label": "EOD Exit", "exit_type": "eod",
             "duration_minutes": "300", "move_pct": "0.005",
             "favorable_excursion_inr": "100", "adverse_excursion_inr": "-10",
             "mfe_capture_pct": "50", "pnl_to_mae": "5.0",
             "has_net_pnl_inr": "true", "has_mfe_mae": "true"},
        ]
        verification = [
            {"symbol": "NSE:HOTEL", "quadrant": "Q1", "certification_status": "certified_closed"},
            {"symbol": "NSE:HOTEL", "quadrant": "Q2", "certification_status": "unverified",
             "failure_reason": "stale_report_data"},
        ]
        cert = {"target_date": "2026-04-30", "certified_count": 1, "failed_count": 1, "final_pass": "FAIL"}
        run_dir = os.path.join(temp_scan_root, "2026-04-30", "run_DQ")
        os.makedirs(run_dir, exist_ok=True)
        make_trades_csv(os.path.join(run_dir, "trades.csv"), trades)
        make_verification_csv(os.path.join(run_dir, "verification_status.csv"), verification)
        make_run_certification(os.path.join(run_dir, "run_certification.json"), cert)

        manifest_path = os.path.join(temp_scan_root, "FINAL_RUNS.json")
        manifest = {
            "completed_needs_repair_runs": {
                "2026-04-30": {
                    "run": "run_DQ", "path": run_dir, "status": "completed_full_coverage_needs_repair",
                    "trade_count": 1, "planned_symbols": 1, "failed_count": 1,
                    "failed_quadrants": ["NSE:HOTEL/Q2 stale_report_data"],
                }
            },
        }
        make_manifest(manifest, manifest_path)

        loaded = mod.load_manifest(manifest_path)
        _, verification_df, quality_df = mod.build_effective_dataset(loaded)

        assert len(quality_df) == 1
        assert "NSE:HOTEL/Q2 stale_report_data" in quality_df["failed_quadrants"].iloc[0]

        assert len(verification_df) > 0
        failed = verification_df[verification_df["certification_status"] == "unverified"]
        assert len(failed) == 1


class TestQuadrantDecisionRules:
    """Test that quadrant ranking labels choose/watch/ignore correctly."""

    def make_dummy_trades(self, quadrant, num_trades, win_count, avg_win, avg_loss, data_quality="strict_final"):
        trades = []
        for i in range(num_trades):
            wl = "win" if i < win_count else "loss"
            pnl = avg_win if wl == "win" else -abs(avg_loss)
            trades.append({
                "symbol": f"NSE:SYM{i}", "quadrant": quadrant, "side": "long",
                "net_pnl_inr": str(pnl), "win_loss": wl,
                "entry_time": "2026-05-06 10:00:00", "exit_time": "2026-05-06 15:15:00",
                "exit_label": "EOD Exit", "exit_type": "eod",
                "duration_minutes": "300", "move_pct": "0.01",
                "favorable_excursion_inr": str(pnl * 1.5), "adverse_excursion_inr": str(-pnl * 0.3),
                "mfe_capture_pct": "66", "pnl_to_mae": "3.0",
                "has_net_pnl_inr": "true", "has_mfe_mae": "true",
                "scan_date": "2026-05-06", "run_id": "test", "data_quality": data_quality,
                "day_of_week": "Wed", "week_id": "2026-W19",
            })
        return pd.DataFrame(trades)

    def test_choose_qualified_quadrant(self):
        """Quadrant with strong metrics should be marked 'choose'."""
        trades = self.make_dummy_trades("Q1", num_trades=30, win_count=18, avg_win=10, avg_loss=-5)
        row = {
            "label": "Q1", "quadrant": "Q1",
            "total_trades": 30, "net_pnl_inr": 120.0,
            "profit_factor": 2.0, "recovery_factor": 3.0,
            "expectancy_inr": 4.0, "win_rate": 60.0,
            "profitable_days_pct": 60.0, "failure_rate_pct": 2.0,
        }
        decision, reasons = mod.decide_quadrant(row, trades)
        assert decision == "choose"

    def test_watch_low_sample_size(self):
        """Quadrant with good metrics but low sample size should be 'watch'."""
        trades = self.make_dummy_trades("Q2", num_trades=10, win_count=7, avg_win=10, avg_loss=-5)
        row = {
            "label": "Q2", "quadrant": "Q2",
            "total_trades": 10, "net_pnl_inr": 35.0,
            "profit_factor": 2.0, "recovery_factor": 2.0,
            "expectancy_inr": 3.5, "win_rate": 70.0,
            "profitable_days_pct": 70.0, "failure_rate_pct": 5.0,
        }
        decision, reasons = mod.decide_quadrant(row, trades)
        assert decision == "watch"

    def test_ignore_negative_pnl(self):
        """Quadrant with negative P&L should be 'ignore'."""
        trades = self.make_dummy_trades("Q3", num_trades=30, win_count=10, avg_win=5, avg_loss=-8)
        row = {
            "label": "Q3", "quadrant": "Q3",
            "total_trades": 30, "net_pnl_inr": -50.0,
            "profit_factor": 0.5, "recovery_factor": None,
            "expectancy_inr": -1.67, "win_rate": 33.0,
            "profitable_days_pct": 20.0, "failure_rate_pct": 5.0,
        }
        decision, reasons = mod.decide_quadrant(row, trades)
        assert decision == "ignore"

    def test_ignore_severe_quality(self):
        """Quadrant with severe quality issues should be 'ignore'."""
        trades = self.make_dummy_trades("Q4", num_trades=30, win_count=18, avg_win=10, avg_loss=-5,
                                        data_quality="completed_needs_repair")
        row = {
            "label": "Q4", "quadrant": "Q4",
            "total_trades": 30, "net_pnl_inr": 120.0,
            "profit_factor": 2.0, "recovery_factor": 3.0,
            "expectancy_inr": 4.0, "win_rate": 60.0,
            "profitable_days_pct": 60.0, "failure_rate_pct": 35.0,
        }
        decision, reasons = mod.decide_quadrant(row, trades)
        assert decision == "ignore"
        assert "severe data quality" in reasons.lower() or "failure rate" in reasons.lower()


class TestMetrics:
    """Test the compute_metrics function."""

    def test_no_trades_returns_zeroes(self):
        df = pd.DataFrame()
        m = mod.compute_metrics(df, label="empty")
        assert m["total_trades"] == 0
        assert m["net_pnl_inr"] == 0.0
        assert m["win_rate"] is None

    def test_all_wins(self):
        df = pd.DataFrame({
            "net_pnl_inr": [10.0, 20.0, 30.0],
            "win_loss": ["win", "win", "win"],
            "move_pct": [0.01, 0.02, 0.03],
            "favorable_excursion_inr": [15.0, 25.0, 35.0],
            "adverse_excursion_inr": [-5.0, -3.0, -2.0],
            "mfe_capture_pct": [66.67, 80.0, 85.71],
            "pnl_to_mae": [2.0, 6.67, 15.0],
            "duration_minutes": [60.0, 90.0, 120.0],
        })
        m = mod.compute_metrics(df, label="wins")
        assert m["total_trades"] == 3
        assert m["win_trades"] == 3
        assert m["loss_trades"] == 0
        assert m["win_rate"] == 100.0
        assert m["net_pnl_inr"] == 60.0
        assert m["expectancy_inr"] == 20.0
        assert m["avg_win_inr"] == 20.0
        assert m["net_pnl_pct"] == 6.0
        assert m["expectancy_pct"] == 2.0
        assert m["profit_factor"] == "inf"

    def test_mixed_wins_losses(self):
        df = pd.DataFrame({
            "net_pnl_inr": [10.0, -5.0, 20.0, -10.0],
            "win_loss": ["win", "loss", "win", "loss"],
            "move_pct": [0.01, -0.005, 0.02, -0.01],
            "favorable_excursion_inr": [15.0, 2.0, 25.0, 3.0],
            "adverse_excursion_inr": [-3.0, -8.0, -2.0, -12.0],
            "mfe_capture_pct": [66.67, -62.5, 80.0, -83.33],
            "pnl_to_mae": [3.33, -0.625, 10.0, -0.833],
            "duration_minutes": [60.0, 45.0, 120.0, 90.0],
        })
        m = mod.compute_metrics(df, label="mixed")
        assert m["total_trades"] == 4
        assert m["win_trades"] == 2
        assert m["loss_trades"] == 2
        assert m["win_rate"] == 50.0
        assert m["net_pnl_inr"] == 15.0
        assert m["gross_profit_inr"] == 30.0
        assert m["gross_loss_inr"] == 15.0
        assert m["profit_factor"] == 2.0
        assert m["avg_win_inr"] == 15.0
        assert m["avg_loss_inr"] == -7.5
        assert m["expectancy_inr"] == 3.75
        assert m["net_pnl_pct"] == 1.5
        assert m["profit_factor_pct"] == 2.0
        assert m["expectancy_pct"] == 0.375
        # streaks: win, loss, win, loss -> longest win = 1, longest loss = 1
        assert m["longest_win_streak"] == 1
        assert m["longest_loss_streak"] == 1


class TestOutputHelpers:
    """Test report helper tables used by the dashboard/CSV outputs."""

    def test_quadrant_side_summary(self):
        df = pd.DataFrame({
            "scan_date": ["2026-05-06", "2026-05-06", "2026-05-06"],
            "quadrant": ["Q1", "Q1", "Q2"],
            "symbol": ["NSE:A", "NSE:B", "NSE:C"],
            "side": ["long", "short", "long"],
            "entry_time": ["2026-05-06 10:00:00"] * 3,
            "exit_time": ["2026-05-06 15:15:00"] * 3,
            "exit_type": ["eod"] * 3,
            "net_pnl_inr": [10.0, -5.0, 20.0],
            "win_loss": ["win", "loss", "win"],
            "move_pct": [0.01, -0.005, 0.02],
            "favorable_excursion_inr": [15.0, 2.0, 25.0],
            "adverse_excursion_inr": [-3.0, -8.0, -2.0],
            "favorable_excursion_pct": [1.5, 0.2, 2.5],
            "adverse_excursion_pct": [-0.3, -0.8, -0.2],
            "mfe_capture_pct": [66.67, -62.5, 80.0],
            "pnl_to_mae": [3.33, -0.625, 10.0],
            "duration_minutes": [60.0, 45.0, 120.0],
        })
        out = mod.build_quadrant_side_summary(df)
        q1_long = out[(out["quadrant"] == "Q1") & (out["side"] == "long")].iloc[0]
        q1_short = out[(out["quadrant"] == "Q1") & (out["side"] == "short")].iloc[0]
        assert q1_long["total_trades"] == 1
        assert q1_long["net_pnl_pct"] == 1.0
        assert q1_short["total_trades"] == 1
        assert q1_short["net_pnl_pct"] == -0.5

    def test_trades_by_day_quadrant_list(self):
        df = pd.DataFrame({
            "scan_date": ["2026-05-06", "2026-05-06"],
            "quadrant": ["Q1", "Q1"],
            "symbol": ["NSE:B", "NSE:A"],
            "side": ["short", "long"],
            "entry_time": ["2026-05-06 11:00:00", "2026-05-06 10:00:00"],
            "exit_time": ["2026-05-06 15:15:00", "2026-05-06 15:15:00"],
            "exit_type": ["eod", "eod"],
            "win_loss": ["loss", "win"],
            "net_pnl_inr": [-5.0, 10.0],
            "move_pct": [-0.005, 0.01],
        })
        out = mod.build_trades_by_day_quadrant(df)
        assert list(out["symbol"]) == ["NSE:A", "NSE:B"]
        assert list(out["trade_in_day_quadrant"]) == [1, 2]
        assert list(out["pnl_pct"]) == [1.0, -0.5]


class TestDrawdown:
    """Test the compute_drawdown_series function."""

    def test_no_trades(self):
        dd, max_dd = mod.compute_drawdown_series(pd.Series(dtype=float))
        assert len(dd) == 0
        assert max_dd == 0.0

    def test_single_win(self):
        dd, max_dd = mod.compute_drawdown_series(pd.Series([10.0]))
        assert max_dd == 0.0

    def test_single_loss(self):
        dd, max_dd = mod.compute_drawdown_series(pd.Series([-10.0]))
        assert max_dd == 10.0

    def test_sequence(self):
        dd, max_dd = mod.compute_drawdown_series(pd.Series([10.0, 5.0, 2.0, 22.0]))
        # Prepended 0: [0, 10, 5, 2, 22], running max: [0, 10, 10, 10, 22]
        # dd: [0, 0, -5, -8, 0], max_dd = 8
        assert max_dd == 8.0


class TestStreaks:
    """Test the compute_streaks function."""

    def test_alternating(self):
        wl = pd.Series(["win", "loss", "win", "loss"])
        lw, ll = mod.compute_streaks(wl)
        assert lw == 1
        assert ll == 1

    def test_consecutive_wins(self):
        wl = pd.Series(["win", "win", "win", "loss", "win"])
        lw, ll = mod.compute_streaks(wl)
        assert lw == 3
        assert ll == 1

    def test_consecutive_losses(self):
        wl = pd.Series(["win", "loss", "loss", "loss", "win"])
        lw, ll = mod.compute_streaks(wl)
        assert lw == 1
        assert ll == 3

    def test_no_trades(self):
        wl = pd.Series(dtype=str)
        lw, ll = mod.compute_streaks(wl)
        assert lw == 0
        assert ll == 0


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
