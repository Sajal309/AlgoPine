from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import closing
from datetime import UTC, date, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any

from .models import BacktestBundle, BacktestRunSummary, LayoutPayload, StrategyRecord, StrategyVersionRecord
from .templates import PINE_TEMPLATE, PYTHON_TEMPLATE


class PlatformStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with closing(self._connect()) as conn:
            conn.executescript(
                """
                create table if not exists strategies (
                    id text primary key,
                    name text not null,
                    description text not null default '',
                    language text not null,
                    created_at text not null
                );
                create table if not exists strategy_versions (
                    id text primary key,
                    strategy_id text not null references strategies(id),
                    version integer not null,
                    source text not null,
                    source_hash text not null,
                    input_schema_json text not null,
                    default_inputs_json text not null,
                    created_at text not null
                );
                create table if not exists backtest_runs (
                    id text primary key,
                    strategy_id text not null,
                    strategy_version_id text not null,
                    run_context_json text not null,
                    strategy_snapshot_json text not null,
                    headline_metrics_json text not null,
                    detailed_metrics_json text not null,
                    analytics_series_json text not null,
                    robustness_report_json text not null default '{}',
                    trade_ledger_json text not null,
                    chart_payload_json text not null,
                    created_at text not null
                );
                create table if not exists layouts (
                    strategy_id text primary key,
                    layout_json text not null,
                    updated_at text not null
                );
                """
            )
            columns = {row["name"] for row in conn.execute("pragma table_info(backtest_runs)").fetchall()}
            if "robustness_report_json" not in columns:
                conn.execute("alter table backtest_runs add column robustness_report_json text not null default '{}'")
            conn.commit()

    def ensure_seed_data(
        self,
        *,
        python_input_schema: list[dict[str, Any]],
        pine_input_schema: list[dict[str, Any]],
        python_defaults: dict[str, Any],
        pine_defaults: dict[str, Any],
    ) -> None:
        if self.list_strategies():
            return
        python_strategy = self.create_strategy("EMA Crossover Python", "Seeded Python strategy", "python")
        self.create_strategy_version(
            python_strategy.id,
            PYTHON_TEMPLATE,
            python_input_schema,
            python_defaults,
        )
        pine_strategy = self.create_strategy("EMA Crossover Pine", "Seeded Pine subset strategy", "pine")
        self.create_strategy_version(
            pine_strategy.id,
            PINE_TEMPLATE,
            pine_input_schema,
            pine_defaults,
        )

    def list_strategies(self) -> list[StrategyRecord]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                """
                select
                    s.*,
                    sv.id as latest_version_id,
                    sv.version as latest_version_number
                from strategies s
                left join strategy_versions sv
                    on sv.id = (
                        select id from strategy_versions
                        where strategy_id = s.id
                        order by version desc
                        limit 1
                    )
                order by s.created_at desc
                """
            ).fetchall()
        return [StrategyRecord.model_validate(dict(row)) for row in rows]

    def create_strategy(self, name: str, description: str, language: str) -> StrategyRecord:
        record = StrategyRecord(
            id=str(uuid.uuid4()),
            name=name,
            description=description,
            language=language,
            created_at=datetime.now(UTC),
        )
        with closing(self._connect()) as conn:
            conn.execute(
                "insert into strategies (id, name, description, language, created_at) values (?, ?, ?, ?, ?)",
                (record.id, record.name, record.description, record.language, record.created_at.isoformat()),
            )
            conn.commit()
        return record

    def get_strategy(self, strategy_id: str) -> StrategyRecord | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                """
                select
                    s.*,
                    sv.id as latest_version_id,
                    sv.version as latest_version_number
                from strategies s
                left join strategy_versions sv
                    on sv.id = (
                        select id from strategy_versions
                        where strategy_id = s.id
                        order by version desc
                        limit 1
                    )
                where s.id = ?
                """,
                (strategy_id,),
            ).fetchone()
        return StrategyRecord.model_validate(dict(row)) if row else None

    def create_strategy_version(
        self,
        strategy_id: str,
        source: str,
        input_schema: list[dict[str, Any]],
        default_inputs: dict[str, Any],
    ) -> StrategyVersionRecord:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "select coalesce(max(version), 0) as max_version from strategy_versions where strategy_id = ?",
                (strategy_id,),
            ).fetchone()
            version = int(row["max_version"]) + 1
            record = StrategyVersionRecord(
                id=str(uuid.uuid4()),
                strategy_id=strategy_id,
                version=version,
                source=source,
                source_hash=sha256(source.encode("utf-8")).hexdigest(),
                input_schema=input_schema,  # type: ignore[arg-type]
                default_inputs=default_inputs,
                created_at=datetime.now(UTC),
            )
            conn.execute(
                """
                insert into strategy_versions (
                    id, strategy_id, version, source, source_hash,
                    input_schema_json, default_inputs_json, created_at
                ) values (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.id,
                    record.strategy_id,
                    record.version,
                    record.source,
                    record.source_hash,
                    json.dumps([field.model_dump() for field in record.input_schema]),
                    json.dumps(record.default_inputs),
                    record.created_at.isoformat(),
                ),
            )
            conn.commit()
        return record

    def get_strategy_version(self, version_id: str) -> StrategyVersionRecord | None:
        with closing(self._connect()) as conn:
            row = conn.execute("select * from strategy_versions where id = ?", (version_id,)).fetchone()
        if not row:
            return None
        payload = dict(row)
        payload["input_schema"] = json.loads(payload.pop("input_schema_json"))
        payload["default_inputs"] = json.loads(payload.pop("default_inputs_json"))
        return StrategyVersionRecord.model_validate(payload)

    def get_latest_strategy_version(self, strategy_id: str) -> StrategyVersionRecord | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "select * from strategy_versions where strategy_id = ? order by version desc limit 1",
                (strategy_id,),
            ).fetchone()
        if not row:
            return None
        payload = dict(row)
        payload["input_schema"] = json.loads(payload.pop("input_schema_json"))
        payload["default_inputs"] = json.loads(payload.pop("default_inputs_json"))
        return StrategyVersionRecord.model_validate(payload)

    def save_backtest_bundle(self, strategy_id: str, strategy_version_id: str, bundle: BacktestBundle) -> BacktestBundle:
        with closing(self._connect()) as conn:
            conn.execute(
                """
                insert into backtest_runs (
                    id, strategy_id, strategy_version_id, run_context_json, strategy_snapshot_json,
                    headline_metrics_json, detailed_metrics_json, analytics_series_json,
                    robustness_report_json, trade_ledger_json, chart_payload_json, created_at
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    bundle.id,
                    strategy_id,
                    strategy_version_id,
                    json.dumps(bundle.run_context),
                    json.dumps(bundle.strategy_snapshot),
                    json.dumps(bundle.headline_metrics),
                    json.dumps(bundle.detailed_metrics),
                    json.dumps(bundle.analytics_series),
                    json.dumps(bundle.robustness_report),
                    json.dumps(bundle.trade_ledger),
                    json.dumps(bundle.chart_payload),
                    bundle.created_at.isoformat(),
                ),
            )
            conn.commit()
        return bundle

    def get_backtest_bundle(self, run_id: str) -> BacktestBundle | None:
        with closing(self._connect()) as conn:
            row = conn.execute("select * from backtest_runs where id = ?", (run_id,)).fetchone()
        if not row:
            return None
        payload = dict(row)
        return BacktestBundle(
            id=payload["id"],
            run_context=json.loads(payload["run_context_json"]),
            strategy_snapshot=json.loads(payload["strategy_snapshot_json"]),
            headline_metrics=json.loads(payload["headline_metrics_json"]),
            detailed_metrics=json.loads(payload["detailed_metrics_json"]),
            analytics_series=json.loads(payload["analytics_series_json"]),
            robustness_report=json.loads(payload.get("robustness_report_json") or "{}"),
            trade_ledger=json.loads(payload["trade_ledger_json"]),
            chart_payload=json.loads(payload["chart_payload_json"]),
            created_at=datetime.fromisoformat(payload["created_at"]),
        )

    def list_backtest_runs(self, strategy_id: str | None = None, limit: int = 50) -> list[BacktestRunSummary]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                """
                select
                    r.id,
                    r.strategy_id,
                    r.strategy_version_id,
                    r.run_context_json,
                    r.headline_metrics_json,
                    r.created_at,
                    s.name as strategy_name
                from backtest_runs r
                join strategies s on s.id = r.strategy_id
                where (? is null or r.strategy_id = ?)
                order by r.created_at desc
                limit ?
                """,
                (strategy_id, strategy_id, limit),
            ).fetchall()
        summaries: list[BacktestRunSummary] = []
        for row in rows:
            run_context = json.loads(row["run_context_json"])
            metrics = json.loads(row["headline_metrics_json"])
            instrument = run_context.get("instrument_selection", {})
            date_range = run_context.get("date_range", {})
            summaries.append(
                BacktestRunSummary(
                    id=row["id"],
                    strategy_id=row["strategy_id"],
                    strategy_name=row["strategy_name"],
                    strategy_version_id=row["strategy_version_id"],
                    language=run_context.get("language", "python"),
                    symbol=instrument.get("symbol", ""),
                    segment=instrument.get("segment", "INDEX"),
                    timeframe=run_context.get("timeframe", "5m"),
                    start_date=date.fromisoformat(date_range.get("start", "1970-01-01")),
                    end_date=date.fromisoformat(date_range.get("end", "1970-01-01")),
                    total_pnl_amount=float(metrics.get("total_pnl_amount", 0.0) or 0.0),
                    total_trades=int(metrics.get("total_trades", 0) or 0),
                    profit_factor=float(metrics.get("profit_factor", 0.0) or 0.0),
                    created_at=datetime.fromisoformat(row["created_at"]),
                )
            )
        return summaries

    def put_layout(self, payload: LayoutPayload) -> LayoutPayload:
        with closing(self._connect()) as conn:
            conn.execute(
                """
                insert into layouts (strategy_id, layout_json, updated_at)
                values (?, ?, ?)
                on conflict(strategy_id) do update set
                    layout_json = excluded.layout_json,
                    updated_at = excluded.updated_at
                """,
                (
                    payload.strategy_id,
                    payload.model_dump_json(),
                    datetime.now(UTC).isoformat(),
                ),
            )
            conn.commit()
        return payload

    def get_layout(self, strategy_id: str) -> LayoutPayload | None:
        with closing(self._connect()) as conn:
            row = conn.execute("select layout_json from layouts where strategy_id = ?", (strategy_id,)).fetchone()
        return LayoutPayload.model_validate_json(row["layout_json"]) if row else None
