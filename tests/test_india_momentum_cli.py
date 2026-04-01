from __future__ import annotations

import tempfile
import unittest
from argparse import Namespace
from datetime import date, datetime, timedelta
from pathlib import Path

from india_momentum.backfill import write_parquet_candles
from india_momentum.cli import command_backtest, command_paper, command_scan
from india_momentum.config import load_config
from india_momentum.models import Candle
from india_momentum.storage import SqliteStore


MASTER_HEADER = (
    "SEM_EXM_EXCH_ID,SEM_SEGMENT,SEM_SMST_SECURITY_ID,SEM_INSTRUMENT_NAME,"
    "SEM_EXPIRY_CODE,SEM_TRADING_SYMBOL,SEM_LOT_UNITS,SEM_CUSTOM_SYMBOL,SEM_EXPIRY_DATE,"
    "SEM_STRIKE_PRICE,SEM_OPTION_TYPE,SEM_TICK_SIZE,SEM_EXPIRY_FLAG,SEM_EXCH_INSTRUMENT_TYPE,"
    "SEM_SERIES,SM_SYMBOL_NAME\n"
)


class IndiaMomentumCliTests(unittest.TestCase):
    def test_scan_backtest_and_paper_commands_write_isolated_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            self._seed_environment(root)
            config_path = root / "config.toml"
            config_path.write_text(self._config_text(root), encoding="utf-8")
            command_scan(Namespace(config=config_path, scan_date="2026-03-10"))
            command_backtest(Namespace(config=config_path, from_date="2026-03-11", to_date="2026-03-12"))
            command_paper(Namespace(config=config_path, trade_date="2026-03-11"))
            command_paper(Namespace(config=config_path, trade_date="2026-03-12"))

            self.assertTrue((root / "output/india_momentum/scans/2026-03-10/candidates.csv").exists())
            self.assertTrue((root / "output/india_momentum/backtests/2026-03-11_2026-03-12/trades.csv").exists())
            self.assertTrue((root / "output/india_momentum/backtests/2026-03-11_2026-03-12/performance_summary.json").exists())
            self.assertTrue((root / "output/india_momentum/backtests/2026-03-11_2026-03-12/setup_stats.csv").exists())
            self.assertTrue((root / "output/india_momentum/backtests/2026-03-11_2026-03-12/setup_reports/inside_day/summary.json").exists())
            self.assertTrue((root / "output/india_momentum/paper/2026-03-11/metadata.json").exists())
            self.assertTrue((root / "output/india_momentum/paper/2026-03-12/metadata.json").exists())
            self.assertIn("TESTCO", (root / "output/india_momentum/scans/2026-03-10/candidates.csv").read_text(encoding="utf-8"))
            self.assertIn("TESTCO", (root / "output/india_momentum/backtests/2026-03-11_2026-03-12/trades.csv").read_text(encoding="utf-8"))
            self.assertIn("TESTCO", (root / "output/india_momentum/paper/2026-03-11/positions.csv").read_text(encoding="utf-8"))
            self.assertIn("TESTCO", (root / "output/india_momentum/paper/2026-03-12/trades.csv").read_text(encoding="utf-8"))

            config = load_config(config_path)
            store = SqliteStore(config.paths.sqlite_path)
            summaries = []
            with store.connection() as conn:
                rows = conn.execute("SELECT run_id FROM strategy_runs ORDER BY started_at").fetchall()
            for row in rows:
                summaries.append(store.load_run_summary(row[0]))
            self.assertTrue(any(summary and summary["mode"] == "paper" for summary in summaries))

    def _seed_environment(self, root: Path) -> None:
        reference_root = root / "data/india_momentum/reference"
        reference_root.mkdir(parents=True, exist_ok=True)
        (reference_root / "nifty500.csv").write_text(
            "Company Name,Industry,Symbol,Series,ISIN Code\n"
            "Test Co,Capital Goods,TESTCO,EQ,INE000000001\n",
            encoding="utf-8",
        )
        (reference_root / "dhan_instrument_master.csv").write_text(
            MASTER_HEADER
            + "NSE,E,1234,EQUITY,0,TESTCO,1.0,Test Co,,,XX,0.05,NA,ES,EQ,TESTCO LTD\n"
            + "NSE,I,13,INDEX,0,NIFTY,1.0,Nifty 50,0001-01-01,,XX,0.05,,INDEX,X,NIFTY\n",
            encoding="utf-8",
        )

        daily_root = root / "data/india_momentum/parquet/daily"
        intraday_root = root / "data/india_momentum/parquet/intraday"
        write_parquet_candles(daily_root / "NIFTY.parquet", self._benchmark_history())
        write_parquet_candles(daily_root / "TESTCO.parquet", self._stock_history())
        write_parquet_candles(intraday_root / "TESTCO.parquet", self._intraday_history())

    def _benchmark_history(self) -> list[Candle]:
        bars: list[Candle] = []
        start = date(2026, 3, 10) - timedelta(days=70)
        for offset in range(80):
            trade_date = start + timedelta(days=offset)
            value = 200 + offset
            bars.append(
                Candle(
                    timestamp=datetime.combine(trade_date, datetime.min.time()),
                    open=value - 1,
                    high=value + 1,
                    low=value - 2,
                    close=value,
                    volume=1_000_000,
                    symbol="NIFTY",
                    source="test",
                )
            )
        return bars

    def _stock_history(self) -> list[Candle]:
        bars: list[Candle] = []
        start = date(2026, 3, 10) - timedelta(days=70)
        for offset in range(68):
            trade_date = start + timedelta(days=offset)
            value = 100 + offset * 0.05
            bars.append(
                Candle(
                    timestamp=datetime.combine(trade_date, datetime.min.time()),
                    open=value - 0.3,
                    high=value + 0.7,
                    low=value - 0.7,
                    close=value + 0.4,
                    volume=1_200_000,
                    symbol="TESTCO",
                    source="test",
                )
            )
        bars.append(
            Candle(
                timestamp=datetime(2026, 3, 9),
                open=108.0,
                high=111.0,
                low=107.0,
                close=109.5,
                volume=2_000_000,
                symbol="TESTCO",
                source="test",
            )
        )
        bars.append(
            Candle(
                timestamp=datetime(2026, 3, 10),
                open=109.0,
                high=110.0,
                low=108.0,
                close=109.8,
                volume=2_100_000,
                symbol="TESTCO",
                source="test",
            )
        )
        bars.append(
            Candle(
                timestamp=datetime(2026, 3, 11),
                open=110.0,
                high=116.5,
                low=109.9,
                close=116.2,
                volume=2_500_000,
                symbol="TESTCO",
                source="test",
            )
        )
        bars.append(
            Candle(
                timestamp=datetime(2026, 3, 12),
                open=115.8,
                high=116.0,
                low=109.0,
                close=109.6,
                volume=2_300_000,
                symbol="TESTCO",
                source="test",
            )
        )
        return bars

    def _intraday_history(self) -> list[Candle]:
        values = [
            ("09:15", 109.1, 109.3, 109.0, 109.2),
            ("09:16", 109.2, 109.4, 109.1, 109.3),
            ("09:17", 109.3, 109.5, 109.2, 109.4),
            ("09:18", 109.3, 109.4, 109.2, 109.3),
            ("09:19", 109.2, 109.5, 109.1, 109.4),
            ("09:20", 109.3, 109.6, 109.2, 109.5),
            ("09:21", 109.4, 109.7, 109.3, 109.6),
            ("09:22", 109.4, 109.7, 109.4, 109.6),
            ("09:23", 109.5, 109.8, 109.4, 109.7),
            ("09:24", 109.6, 109.8, 109.5, 109.7),
            ("09:25", 109.7, 109.9, 109.6, 109.8),
            ("09:26", 109.8, 109.9, 109.6, 109.8),
            ("09:27", 109.7, 109.9, 109.6, 109.8),
            ("09:28", 109.8, 109.9, 109.7, 109.8),
            ("09:29", 109.8, 109.9, 109.7, 109.8),
            ("09:30", 109.9, 110.1, 109.8, 110.0),
            ("09:31", 110.2, 110.6, 110.0, 110.4),
            ("09:32", 110.5, 117.0, 110.4, 116.5),
            ("15:20", 116.4, 116.6, 116.1, 116.2),
        ]
        bars: list[Candle] = []
        for raw_time, open_, high, low, close in values:
            hour, minute = raw_time.split(":")
            bars.append(
                Candle(
                    timestamp=datetime(2026, 3, 11, int(hour), int(minute)),
                    open=open_,
                    high=high,
                    low=low,
                    close=close,
                    volume=50_000,
                    symbol="TESTCO",
                    source="test",
                )
            )
        next_day_values = [
            ("09:15", 110.1, 110.2, 109.2, 109.5),
            ("09:16", 109.5, 109.8, 109.0, 109.4),
            ("15:20", 109.4, 109.6, 109.2, 109.5),
        ]
        for raw_time, open_, high, low, close in next_day_values:
            hour, minute = raw_time.split(":")
            bars.append(
                Candle(
                    timestamp=datetime(2026, 3, 12, int(hour), int(minute)),
                    open=open_,
                    high=high,
                    low=low,
                    close=close,
                    volume=50_000,
                    symbol="TESTCO",
                    source="test",
                )
            )
        return bars

    def _config_text(self, root: Path) -> str:
        return f"""
[dhan]
client_id = ""
access_token = ""
benchmark_symbol = "NIFTY"
benchmark_security_id = "13"
benchmark_exchange_segment = "IDX_I"
benchmark_instrument = "INDEX"

[universe]
reference_path = "{root / 'data/india_momentum/reference/nifty500.csv'}"

[paths]
root = "{root}"
reference_root = "{root / 'data/india_momentum/reference'}"
reference_path = "{root / 'data/india_momentum/reference/nifty500.csv'}"
instrument_master_path = "{root / 'data/india_momentum/reference/dhan_instrument_master.csv'}"
sqlite_path = "{root / 'data/india_momentum/sqlite/engine.db'}"
daily_parquet_root = "{root / 'data/india_momentum/parquet/daily'}"
intraday_parquet_root = "{root / 'data/india_momentum/parquet/intraday'}"
scan_output_root = "{root / 'output/india_momentum/scans'}"
backtest_output_root = "{root / 'output/india_momentum/backtests'}"
paper_output_root = "{root / 'output/india_momentum/paper'}"
logs_root = "{root / 'logs/india_momentum'}"
        """.strip()


if __name__ == "__main__":
    unittest.main()
