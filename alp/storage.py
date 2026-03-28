from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from .models import BacktestTrade, OrderRecord, PositionState, SignalEvent, StrategyState


SCHEMA = [
    """
    CREATE TABLE IF NOT EXISTS strategy_runs (
        run_id TEXT PRIMARY KEY,
        started_at TEXT NOT NULL,
        mode TEXT NOT NULL,
        metadata_json TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS positions (
        correlation_id TEXT PRIMARY KEY,
        opened_at TEXT NOT NULL,
        direction TEXT NOT NULL,
        status TEXT NOT NULL,
        payload_json TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS orders (
        correlation_id TEXT NOT NULL,
        order_id TEXT NOT NULL,
        created_at TEXT NOT NULL,
        status TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        PRIMARY KEY (correlation_id, order_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS fills (
        correlation_id TEXT NOT NULL,
        order_id TEXT NOT NULL,
        filled_at TEXT NOT NULL,
        quantity INTEGER NOT NULL,
        average_price REAL NOT NULL,
        payload_json TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS signals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        signal_type TEXT NOT NULL,
        timestamp TEXT NOT NULL,
        underlying_price REAL NOT NULL,
        details_json TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS engine_state (
        key TEXT PRIMARY KEY,
        updated_at TEXT NOT NULL,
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

    def upsert_engine_state(self, key: str, payload: dict[str, Any]) -> None:
        now = datetime.utcnow().isoformat()
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO engine_state(key, updated_at, payload_json)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET updated_at = excluded.updated_at, payload_json = excluded.payload_json
                """,
                (key, now, json.dumps(payload, default=str)),
            )

    def load_engine_state(self, key: str) -> dict[str, Any] | None:
        with self.connection() as conn:
            row = conn.execute("SELECT payload_json FROM engine_state WHERE key = ?", (key,)).fetchone()
        if not row:
            return None
        return json.loads(row[0])

    def record_signal(self, signal: SignalEvent) -> None:
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO signals(signal_type, timestamp, underlying_price, details_json)
                VALUES (?, ?, ?, ?)
                """,
                (
                    signal.signal_type,
                    signal.timestamp.isoformat(),
                    signal.underlying_price,
                    json.dumps(signal.details, default=str),
                ),
            )

    def record_order(self, order: OrderRecord) -> None:
        with self.connection() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO orders(correlation_id, order_id, created_at, status, payload_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    order.correlation_id,
                    order.order_id,
                    datetime.utcnow().isoformat(),
                    order.status,
                    json.dumps(asdict(order), default=str),
                ),
            )

    def save_position(self, position: PositionState, status: str = "OPEN") -> None:
        with self.connection() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO positions(correlation_id, opened_at, direction, status, payload_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    position.correlation_id,
                    position.entry_time.isoformat(),
                    position.direction,
                    status,
                    json.dumps(asdict(position), default=str),
                ),
            )

    def close_position(self, correlation_id: str) -> None:
        with self.connection() as conn:
            conn.execute(
                "UPDATE positions SET status = 'CLOSED' WHERE correlation_id = ?",
                (correlation_id,),
            )

    def save_strategy_state(self, state: StrategyState) -> None:
        payload = json.loads(json.dumps(asdict(state), default=str))
        self.upsert_engine_state("strategy_state", payload)

    def load_signals(self) -> list[dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT signal_type, timestamp, underlying_price, details_json FROM signals ORDER BY id"
            ).fetchall()
        return [
            {
                "signal_type": row[0],
                "timestamp": row[1],
                "underlying_price": row[2],
                "details": json.loads(row[3]),
            }
            for row in rows
        ]

    def write_backtest_trades(self, key: str, trades: list[BacktestTrade]) -> None:
        self.upsert_engine_state(f"backtest:{key}", {"trades": [asdict(trade) for trade in trades]})
