from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import asdict
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Iterator

from .models import BacktestTrade, PaperFill, PaperOrder, PositionState, ScanCandidate, SignalEvent


SCHEMA = [
    """
    CREATE TABLE IF NOT EXISTS strategy_runs (
        run_id TEXT PRIMARY KEY,
        started_at TEXT NOT NULL,
        mode TEXT NOT NULL,
        status TEXT NOT NULL,
        metadata_json TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS candidates (
        run_id TEXT NOT NULL,
        scan_date TEXT NOT NULL,
        execution_date TEXT NOT NULL,
        symbol TEXT NOT NULL,
        payload_json TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS signals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        run_id TEXT NOT NULL,
        signal_type TEXT NOT NULL,
        timestamp TEXT NOT NULL,
        symbol TEXT NOT NULL,
        price REAL NOT NULL,
        details_json TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS paper_orders (
        run_id TEXT NOT NULL,
        order_id TEXT NOT NULL,
        symbol TEXT NOT NULL,
        status TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        PRIMARY KEY (run_id, order_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS paper_fills (
        run_id TEXT NOT NULL,
        order_id TEXT NOT NULL,
        symbol TEXT NOT NULL,
        payload_json TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS positions (
        run_id TEXT NOT NULL,
        correlation_id TEXT NOT NULL,
        symbol TEXT NOT NULL,
        status TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        PRIMARY KEY (run_id, correlation_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS trades (
        run_id TEXT NOT NULL,
        symbol TEXT NOT NULL,
        entry_time TEXT NOT NULL,
        exit_time TEXT NOT NULL,
        realized_pnl REAL NOT NULL,
        payload_json TEXT NOT NULL
    )
    """,
]


class SqliteStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _initialize(self) -> None:
        with self.connection() as conn:
            for statement in SCHEMA:
                conn.execute(statement)

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path)
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def start_run(self, mode: str, metadata: dict[str, Any]) -> str:
        now = datetime.now(UTC)
        run_id = f"{mode}-{now.strftime('%Y%m%d%H%M%S%f')}"
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO strategy_runs(run_id, started_at, mode, status, metadata_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                (run_id, now.isoformat(), mode, "running", json.dumps(metadata, default=str)),
            )
        return run_id

    def finish_run(self, run_id: str, status: str, metadata: dict[str, Any] | None = None) -> None:
        if metadata is None:
            with self.connection() as conn:
                row = conn.execute(
                    "SELECT metadata_json FROM strategy_runs WHERE run_id = ?",
                    (run_id,),
                ).fetchone()
            metadata = json.loads(row[0]) if row else {}
        with self.connection() as conn:
            conn.execute(
                """
                UPDATE strategy_runs
                SET status = ?, metadata_json = ?
                WHERE run_id = ?
                """,
                (status, json.dumps(metadata, default=str), run_id),
            )

    def record_candidates(self, run_id: str, candidates: list[ScanCandidate]) -> None:
        with self.connection() as conn:
            conn.executemany(
                """
                INSERT INTO candidates(run_id, scan_date, execution_date, symbol, payload_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                [
                    (
                        run_id,
                        candidate.scan_date.isoformat(),
                        candidate.execution_date.isoformat(),
                        candidate.symbol,
                        json.dumps(asdict(candidate), default=str),
                    )
                    for candidate in candidates
                ],
            )

    def record_signal(self, run_id: str, signal: SignalEvent) -> None:
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO signals(run_id, signal_type, timestamp, symbol, price, details_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    signal.signal_type,
                    signal.timestamp.isoformat(),
                    signal.symbol,
                    signal.price,
                    json.dumps(signal.details, default=str),
                ),
            )

    def record_order(self, run_id: str, order: PaperOrder) -> None:
        with self.connection() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO paper_orders(run_id, order_id, symbol, status, payload_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                (run_id, order.order_id, order.symbol, order.status, json.dumps(asdict(order), default=str)),
            )

    def record_fill(self, run_id: str, fill: PaperFill) -> None:
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO paper_fills(run_id, order_id, symbol, payload_json)
                VALUES (?, ?, ?, ?)
                """,
                (run_id, fill.order_id, fill.symbol, json.dumps(asdict(fill), default=str)),
            )

    def save_position(self, run_id: str, position: PositionState, status: str = "OPEN") -> None:
        with self.connection() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO positions(run_id, correlation_id, symbol, status, payload_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    position.correlation_id,
                    position.symbol,
                    status,
                    json.dumps(asdict(position), default=str),
                ),
            )

    def close_position(self, run_id: str, correlation_id: str) -> None:
        with self.connection() as conn:
            conn.execute(
                "UPDATE positions SET status = 'CLOSED' WHERE run_id = ? AND correlation_id = ?",
                (run_id, correlation_id),
            )

    def record_trade(self, run_id: str, trade: BacktestTrade) -> None:
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO trades(run_id, symbol, entry_time, exit_time, realized_pnl, payload_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    trade.symbol,
                    trade.entry_time.isoformat(),
                    trade.exit_time.isoformat(),
                    trade.realized_pnl,
                    json.dumps(asdict(trade), default=str),
                ),
            )

    def load_run_summary(self, run_id: str) -> dict[str, Any] | None:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT started_at, mode, status, metadata_json FROM strategy_runs WHERE run_id = ?",
                (run_id,),
            ).fetchone()
            if row is None:
                return None
            signals = conn.execute(
                "SELECT COUNT(*) FROM signals WHERE run_id = ?",
                (run_id,),
            ).fetchone()[0]
            orders = conn.execute(
                "SELECT COUNT(*) FROM paper_orders WHERE run_id = ?",
                (run_id,),
            ).fetchone()[0]
            fills = conn.execute(
                "SELECT COUNT(*) FROM paper_fills WHERE run_id = ?",
                (run_id,),
            ).fetchone()[0]
            trades = conn.execute(
                "SELECT COUNT(*) FROM trades WHERE run_id = ?",
                (run_id,),
            ).fetchone()[0]
            candidates = conn.execute(
                "SELECT COUNT(*) FROM candidates WHERE run_id = ?",
                (run_id,),
            ).fetchone()[0]
        return {
            "run_id": run_id,
            "started_at": row[0],
            "mode": row[1],
            "status": row[2],
            "metadata": json.loads(row[3]),
            "signals": signals,
            "orders": orders,
            "fills": fills,
            "trades": trades,
            "candidates": candidates,
        }

    def load_paper_realized_pnl(self, through_date: date) -> float:
        total = 0.0
        with self.connection() as conn:
            rows = conn.execute(
                """
                SELECT t.realized_pnl, s.metadata_json
                FROM trades t
                JOIN strategy_runs s ON s.run_id = t.run_id
                WHERE s.mode = 'paper'
                ORDER BY s.started_at
                """
            ).fetchall()
        for realized_pnl, metadata_json in rows:
            trade_date = _trade_date_from_metadata(metadata_json)
            if trade_date is None or trade_date > through_date:
                continue
            total += float(realized_pnl)
        return total

    def load_open_paper_positions(self, through_date: date) -> list[PositionState]:
        latest_by_correlation: dict[str, tuple[str, str]] = {}
        with self.connection() as conn:
            rows = conn.execute(
                """
                SELECT p.correlation_id, p.status, p.payload_json, s.metadata_json, s.started_at
                FROM positions p
                JOIN strategy_runs s ON s.run_id = p.run_id
                WHERE s.mode = 'paper'
                ORDER BY s.started_at, p.rowid
                """
            ).fetchall()
        for correlation_id, status, payload_json, metadata_json, _started_at in rows:
            trade_date = _trade_date_from_metadata(metadata_json)
            if trade_date is None or trade_date > through_date:
                continue
            latest_by_correlation[str(correlation_id)] = (str(status), str(payload_json))
        return [
            _position_from_payload(payload_json)
            for status, payload_json in latest_by_correlation.values()
            if status == "OPEN"
        ]


def _trade_date_from_metadata(metadata_json: str) -> date | None:
    metadata = json.loads(metadata_json)
    trade_date = metadata.get("trade_date")
    if not trade_date:
        return None
    return date.fromisoformat(str(trade_date))


def _position_from_payload(payload_json: str) -> PositionState:
    payload = json.loads(payload_json)
    return PositionState(
        symbol=str(payload["symbol"]),
        company_name=str(payload["company_name"]),
        industry=str(payload["industry"]),
        security_id=str(payload["security_id"]),
        exchange_segment=str(payload["exchange_segment"]),
        instrument=str(payload["instrument"]),
        setup_type=str(payload["setup_type"]),
        correlation_id=str(payload["correlation_id"]),
        entry_scan_date=date.fromisoformat(str(payload["entry_scan_date"])),
        entry_time=datetime.fromisoformat(str(payload["entry_time"])),
        entry_price=float(payload["entry_price"]),
        quantity=int(payload["quantity"]),
        remaining_quantity=int(payload["remaining_quantity"]),
        initial_stop=float(payload["initial_stop"]),
        active_stop=float(payload["active_stop"]),
        target_price=float(payload["target_price"]),
        entry_reason=str(payload["entry_reason"]),
        planned_risk_amount=float(payload.get("planned_risk_amount", 0.0)),
        actual_risk_amount=float(payload.get("actual_risk_amount", 0.0)),
        risk_utilization=float(payload.get("risk_utilization", 0.0)),
        partial_exit_price=float(payload["partial_exit_price"]) if payload.get("partial_exit_price") is not None else None,
        partial_exit_quantity=int(payload.get("partial_exit_quantity", 0)),
        partial_exit_time=datetime.fromisoformat(str(payload["partial_exit_time"])) if payload.get("partial_exit_time") else None,
        exit_price=float(payload["exit_price"]) if payload.get("exit_price") is not None else None,
        exit_time=datetime.fromisoformat(str(payload["exit_time"])) if payload.get("exit_time") else None,
        exit_reason=str(payload["exit_reason"]) if payload.get("exit_reason") else None,
        gross_realized_pnl=float(payload.get("gross_realized_pnl", 0.0)),
        transaction_costs=float(payload.get("transaction_costs", 0.0)),
        realized_pnl=float(payload.get("realized_pnl", 0.0)),
    )
