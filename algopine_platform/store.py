from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import closing
from datetime import UTC, date, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any

from .models import (
    BacktestBundle,
    BacktestRunSummary,
    ChartDataset,
    IndicatorInstanceRecord,
    IndicatorRecord,
    IndicatorVersionRecord,
    LayoutPayload,
    StrategyRecord,
    StrategyVersionRecord,
    WatchlistRecord,
)
from .templates import PINE_TEMPLATE, PYTHON_TEMPLATE, SEEDED_INDICATOR_TEMPLATES, SEEDED_STRATEGY_FAMILIES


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
                    family_id text,
                    paired_strategy_id text,
                    auto_generated integer not null default 0,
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
                    strategy_engine text not null default 'local_python_native',
                    source_class text not null default 'subset',
                    pine_runnable integer not null default 1,
                    python_runnable integer not null default 1,
                    tradingview_runnable integer not null default 0,
                    preferred_engine text not null default 'local_python_native',
                    compatibility_issues_json text not null default '[]',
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
                create table if not exists indicators (
                    id text primary key,
                    name text not null,
                    description text not null default '',
                    language text not null,
                    engine text not null default 'local_pine_subset',
                    source_type text not null default 'source_visible',
                    display_name text,
                    tradingview_name text,
                    tradingview_symbol text,
                    is_local_runnable integer not null default 1,
                    is_tradingview_runnable integer not null default 1,
                    created_at text not null
                );
                create table if not exists indicator_versions (
                    id text primary key,
                    indicator_id text not null references indicators(id),
                    version integer not null,
                    source text not null,
                    source_hash text not null,
                    input_schema_json text not null,
                    default_inputs_json text not null,
                    created_at text not null
                );
                create table if not exists indicator_instances (
                    id text primary key,
                    strategy_id text not null references strategies(id),
                    indicator_id text not null references indicators(id),
                    indicator_version_id text references indicator_versions(id),
                    display_name text not null,
                    engine text not null,
                    source_type text not null,
                    input_values_json text not null default '{}',
                    style_values_json text not null default '{}',
                    visibility_values_json text not null default '{}',
                    timeframe_override text,
                    wait_for_timeframe_closes integer not null default 0,
                    remote_binding_id text,
                    layout_order integer not null default 0,
                    last_synced_at text,
                    created_at text not null,
                    updated_at text not null
                );
                create table if not exists chart_datasets (
                    id text primary key,
                    name text not null,
                    symbol_hint text not null default '',
                    timeframe text not null,
                    bar_count integer not null,
                    file_path text not null,
                    created_at text not null
                );
                create table if not exists watchlists (
                    id text primary key,
                    name text not null,
                    symbols_json text not null default '[]',
                    source text not null default 'manual',
                    created_at text not null,
                    updated_at text not null
                );
                """
            )
            strategy_columns = {row["name"] for row in conn.execute("pragma table_info(strategies)").fetchall()}
            if "family_id" not in strategy_columns:
                conn.execute("alter table strategies add column family_id text")
            if "paired_strategy_id" not in strategy_columns:
                conn.execute("alter table strategies add column paired_strategy_id text")
            if "auto_generated" not in strategy_columns:
                conn.execute("alter table strategies add column auto_generated integer not null default 0")
            conn.execute("update strategies set family_id = coalesce(family_id, id)")
            strategy_version_columns = {row["name"] for row in conn.execute("pragma table_info(strategy_versions)").fetchall()}
            strategy_version_additions = {
                "strategy_engine": "alter table strategy_versions add column strategy_engine text not null default 'local_python_native'",
                "source_class": "alter table strategy_versions add column source_class text not null default 'subset'",
                "pine_runnable": "alter table strategy_versions add column pine_runnable integer not null default 1",
                "python_runnable": "alter table strategy_versions add column python_runnable integer not null default 1",
                "tradingview_runnable": "alter table strategy_versions add column tradingview_runnable integer not null default 0",
                "preferred_engine": "alter table strategy_versions add column preferred_engine text not null default 'local_python_native'",
                "compatibility_issues_json": "alter table strategy_versions add column compatibility_issues_json text not null default '[]'",
            }
            for column_name, sql in strategy_version_additions.items():
                if column_name not in strategy_version_columns:
                    conn.execute(sql)
            indicator_columns = {row["name"] for row in conn.execute("pragma table_info(indicators)").fetchall()}
            indicator_additions = {
                "engine": "alter table indicators add column engine text not null default 'local_pine_subset'",
                "source_type": "alter table indicators add column source_type text not null default 'source_visible'",
                "display_name": "alter table indicators add column display_name text",
                "tradingview_name": "alter table indicators add column tradingview_name text",
                "tradingview_symbol": "alter table indicators add column tradingview_symbol text",
                "is_local_runnable": "alter table indicators add column is_local_runnable integer not null default 1",
                "is_tradingview_runnable": "alter table indicators add column is_tradingview_runnable integer not null default 1",
            }
            for column_name, sql in indicator_additions.items():
                if column_name not in indicator_columns:
                    conn.execute(sql)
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
        indicator_templates: list[dict[str, str]] | None = None,
    ) -> None:
        self.ensure_seed_strategies()
        self.ensure_seed_indicators(indicator_templates or SEEDED_INDICATOR_TEMPLATES)

    def ensure_seed_strategies(self) -> None:
        existing = {strategy.name.strip().lower() for strategy in self.list_strategies()}
        for family in SEEDED_STRATEGY_FAMILIES:
            family_id = str(uuid.uuid4())
            created_ids: dict[str, str] = {}
            for language in ("python", "pine"):
                item = family[language]
                if item["name"].strip().lower() in existing:
                    strategy = self.find_strategy_by_name(item["name"])
                    if strategy:
                        created_ids[language] = strategy.id
                    continue
                strategy = self.create_strategy(
                    item["name"],
                    item["description"],
                    language,
                    family_id=family_id,
                )
                if language == "pine":
                    analysis_schema = self._analyze_pine_inputs(item["source"])
                    self.create_strategy_version(
                        strategy.id,
                        item["source"],
                        analysis_schema["input_schema"],
                        analysis_schema["defaults"],
                        strategy_engine=analysis_schema["strategy_engine"],
                        source_class=analysis_schema["source_class"],
                        pine_runnable=analysis_schema["pine_runnable"],
                        python_runnable=analysis_schema["python_runnable"],
                        tradingview_runnable=analysis_schema["tradingview_runnable"],
                        preferred_engine=analysis_schema["preferred_engine"],
                        compatibility_issues=analysis_schema["compatibility_issues"],
                    )
                else:
                    analysis_schema = self._analyze_python_inputs(item["source"])
                    self.create_strategy_version(
                        strategy.id,
                        item["source"],
                        analysis_schema["input_schema"],
                        analysis_schema["defaults"],
                        strategy_engine=analysis_schema["strategy_engine"],
                        source_class=analysis_schema["source_class"],
                        pine_runnable=analysis_schema["pine_runnable"],
                        python_runnable=analysis_schema["python_runnable"],
                        tradingview_runnable=analysis_schema["tradingview_runnable"],
                        preferred_engine=analysis_schema["preferred_engine"],
                        compatibility_issues=analysis_schema["compatibility_issues"],
                    )
                created_ids[language] = strategy.id
                existing.add(item["name"].strip().lower())
            if "python" in created_ids and "pine" in created_ids:
                self.link_strategy_pair(created_ids["python"], created_ids["pine"])

    def find_strategy_by_name(self, name: str) -> StrategyRecord | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                """
                select
                    s.*,
                    sv.id as latest_version_id,
                    sv.version as latest_version_number,
                    sv.strategy_engine,
                    sv.source_class,
                    sv.pine_runnable,
                    sv.python_runnable,
                    sv.tradingview_runnable,
                    sv.preferred_engine,
                    sv.compatibility_issues_json
                from strategies s
                left join strategy_versions sv
                    on sv.id = (
                        select id from strategy_versions
                        where strategy_id = s.id
                        order by version desc
                        limit 1
                    )
                where lower(s.name) = lower(?)
                order by s.created_at desc
                limit 1
                """,
                (name,),
            ).fetchone()
        return self._hydrate_strategy_record(dict(row)) if row else None

    def _analyze_pine_inputs(self, source: str) -> dict[str, Any]:
        from .strategy_runtime import analyze_pine_source

        analysis = analyze_pine_source(source)
        return {
            "input_schema": [field.model_dump() for field in analysis.input_schema],
            "defaults": analysis.defaults,
            "strategy_engine": analysis.strategy_engine,
            "source_class": analysis.source_class,
            "pine_runnable": analysis.pine_runnable,
            "python_runnable": analysis.python_runnable,
            "tradingview_runnable": analysis.tradingview_runnable,
            "preferred_engine": analysis.preferred_engine,
            "compatibility_issues": analysis.compatibility_issues,
        }

    def _analyze_python_inputs(self, source: str) -> dict[str, Any]:
        from .strategy_runtime import compile_python_strategy

        compiled = compile_python_strategy(source)
        return {
            "input_schema": [field.model_dump() for field in compiled.input_schema],
            "defaults": {field.name: field.default for field in compiled.input_schema},
            "strategy_engine": "local_python_native",
            "source_class": "advanced_liquidity_mtf" if compiled.metadata.get("family") == "advanced_liquidity_mtf" else "subset",
            "pine_runnable": True,
            "python_runnable": True,
            "tradingview_runnable": compiled.metadata.get("family") == "advanced_liquidity_mtf",
            "preferred_engine": "local_python_native",
            "compatibility_issues": [],
        }

    def ensure_seed_indicators(self, templates: list[dict[str, str]]) -> None:
        existing = {ind.name.strip().lower() for ind in self.list_indicators()}
        for item in templates:
            name = item["name"]
            if name.strip().lower() in existing:
                indicator = self.find_indicator_by_name(name)
                if indicator:
                    self.update_indicator(
                        indicator.id,
                        engine="local_pine_subset",
                        is_local_runnable=True,
                    )
                    with closing(self._connect()) as conn:
                        conn.execute(
                            "update indicator_instances set engine = ? where indicator_id = ?",
                            ("local_pine_subset", indicator.id),
                        )
                        conn.commit()
                continue
            record = self.create_indicator(
                name=name,
                description=item.get("description", ""),
                language="pine",
            )
            self.create_indicator_version(
                indicator_id=record.id,
                source=item["source"],
                input_schema=item.get("input_schema", []),  # type: ignore[arg-type]
                default_inputs=item.get("default_inputs", {}),  # type: ignore[arg-type]
            )

    def list_strategies(self) -> list[StrategyRecord]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                """
                select
                    s.*,
                    sv.id as latest_version_id,
                    sv.version as latest_version_number,
                    sv.strategy_engine,
                    sv.source_class,
                    sv.pine_runnable,
                    sv.python_runnable,
                    sv.tradingview_runnable,
                    sv.preferred_engine,
                    sv.compatibility_issues_json
                from strategies s
                left join strategy_versions sv
                    on sv.id = (
                        select id from strategy_versions
                        where strategy_id = s.id
                        order by version desc
                        limit 1
                    )
                order by s.auto_generated asc, s.created_at desc
                """
            ).fetchall()
        return [self._hydrate_strategy_record(dict(row)) for row in rows]

    def create_strategy(
        self,
        name: str,
        description: str,
        language: str,
        *,
        family_id: str | None = None,
        paired_strategy_id: str | None = None,
        auto_generated: bool = False,
    ) -> StrategyRecord:
        record = StrategyRecord(
            id=str(uuid.uuid4()),
            name=name,
            description=description,
            language=language,
            family_id=family_id,
            paired_strategy_id=paired_strategy_id,
            auto_generated=auto_generated,
            created_at=datetime.now(UTC),
        )
        with closing(self._connect()) as conn:
            conn.execute(
                "insert into strategies (id, name, description, language, family_id, paired_strategy_id, auto_generated, created_at) values (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    record.id,
                    record.name,
                    record.description,
                    record.language,
                    record.family_id or record.id,
                    record.paired_strategy_id,
                    1 if record.auto_generated else 0,
                    record.created_at.isoformat(),
                ),
            )
            conn.commit()
        return record

    def link_strategy_pair(self, left_strategy_id: str, right_strategy_id: str) -> None:
        left = self.get_strategy(left_strategy_id)
        right = self.get_strategy(right_strategy_id)
        if not left or not right:
            return
        family_id = left.family_id or right.family_id or left.id
        with closing(self._connect()) as conn:
            conn.execute(
                "update strategies set family_id = ?, paired_strategy_id = ? where id = ?",
                (family_id, right_strategy_id, left_strategy_id),
            )
            conn.execute(
                "update strategies set family_id = ?, paired_strategy_id = ? where id = ?",
                (family_id, left_strategy_id, right_strategy_id),
            )
            conn.commit()

    def list_indicators(self) -> list[IndicatorRecord]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                """
                select
                    i.*,
                    iv.id as latest_version_id,
                    iv.version as latest_version_number
                from indicators i
                left join indicator_versions iv
                    on iv.id = (
                        select id from indicator_versions
                        where indicator_id = i.id
                        order by version desc
                        limit 1
                    )
                order by i.created_at desc
                """
            ).fetchall()
        return [self._hydrate_indicator_record(dict(row)) for row in rows]

    def create_indicator(
        self,
        name: str,
        description: str,
        language: str = "pine",
        *,
        engine: str = "local_pine_subset",
        source_type: str = "source_visible",
        display_name: str | None = None,
        tradingview_name: str | None = None,
        tradingview_symbol: str | None = None,
        is_local_runnable: bool = True,
        is_tradingview_runnable: bool = True,
    ) -> IndicatorRecord:
        record = IndicatorRecord(
            id=str(uuid.uuid4()),
            name=name,
            description=description,
            language="pine",
            engine=engine,  # type: ignore[arg-type]
            source_type=source_type,  # type: ignore[arg-type]
            display_name=display_name,
            tradingview_name=tradingview_name,
            tradingview_symbol=tradingview_symbol,
            is_local_runnable=is_local_runnable,
            is_tradingview_runnable=is_tradingview_runnable,
            created_at=datetime.now(UTC),
        )
        with closing(self._connect()) as conn:
            conn.execute(
                """
                insert into indicators (
                    id, name, description, language, engine, source_type, display_name,
                    tradingview_name, tradingview_symbol, is_local_runnable, is_tradingview_runnable, created_at
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.id,
                    record.name,
                    record.description,
                    record.language,
                    record.engine,
                    record.source_type,
                    record.display_name,
                    record.tradingview_name,
                    record.tradingview_symbol,
                    1 if record.is_local_runnable else 0,
                    1 if record.is_tradingview_runnable else 0,
                    record.created_at.isoformat(),
                ),
            )
            conn.commit()
        return record

    def get_indicator(self, indicator_id: str) -> IndicatorRecord | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                """
                select
                    i.*,
                    iv.id as latest_version_id,
                    iv.version as latest_version_number
                from indicators i
                left join indicator_versions iv
                    on iv.id = (
                        select id from indicator_versions
                        where indicator_id = i.id
                        order by version desc
                        limit 1
                    )
                where i.id = ?
                """,
                (indicator_id,),
            ).fetchone()
        return self._hydrate_indicator_record(dict(row)) if row else None

    def update_indicator(
        self,
        indicator_id: str,
        *,
        name: str | None = None,
        description: str | None = None,
        engine: str | None = None,
        source_type: str | None = None,
        display_name: str | None = None,
        tradingview_name: str | None = None,
        tradingview_symbol: str | None = None,
        is_local_runnable: bool | None = None,
        is_tradingview_runnable: bool | None = None,
    ) -> IndicatorRecord | None:
        current = self.get_indicator(indicator_id)
        if not current:
            return None
        with closing(self._connect()) as conn:
            conn.execute(
                """
                update indicators
                set name = ?, description = ?, engine = ?, source_type = ?, display_name = ?,
                    tradingview_name = ?, tradingview_symbol = ?, is_local_runnable = ?, is_tradingview_runnable = ?
                where id = ?
                """,
                (
                    name or current.name,
                    description if description is not None else current.description,
                    engine or current.engine,
                    source_type or current.source_type,
                    display_name if display_name is not None else current.display_name,
                    tradingview_name if tradingview_name is not None else current.tradingview_name,
                    tradingview_symbol if tradingview_symbol is not None else current.tradingview_symbol,
                    1 if (is_local_runnable if is_local_runnable is not None else current.is_local_runnable) else 0,
                    1 if (is_tradingview_runnable if is_tradingview_runnable is not None else current.is_tradingview_runnable) else 0,
                    indicator_id,
                ),
            )
            conn.commit()
        return self.get_indicator(indicator_id)

    def find_indicator_by_name(self, name: str) -> IndicatorRecord | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                """
                select
                    i.*,
                    iv.id as latest_version_id,
                    iv.version as latest_version_number
                from indicators i
                left join indicator_versions iv
                    on iv.id = (
                        select id from indicator_versions
                        where indicator_id = i.id
                        order by version desc
                        limit 1
                    )
                where lower(i.name) = lower(?)
                order by i.created_at desc
                limit 1
                """,
                (name,),
            ).fetchone()
        return self._hydrate_indicator_record(dict(row)) if row else None

    def get_strategy(self, strategy_id: str) -> StrategyRecord | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                """
                select
                    s.*,
                    sv.id as latest_version_id,
                    sv.version as latest_version_number,
                    sv.strategy_engine,
                    sv.source_class,
                    sv.pine_runnable,
                    sv.python_runnable,
                    sv.tradingview_runnable,
                    sv.preferred_engine,
                    sv.compatibility_issues_json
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
        return self._hydrate_strategy_record(dict(row)) if row else None

    def get_strategy_pair(self, strategy_id: str, target_language: str | None = None) -> StrategyRecord | None:
        strategy = self.get_strategy(strategy_id)
        if not strategy:
            return None
        with closing(self._connect()) as conn:
            if target_language:
                row = conn.execute(
                    """
                    select
                        s.*,
                        sv.id as latest_version_id,
                        sv.version as latest_version_number,
                        sv.strategy_engine,
                        sv.source_class,
                        sv.pine_runnable,
                        sv.python_runnable,
                        sv.tradingview_runnable,
                        sv.preferred_engine,
                        sv.compatibility_issues_json
                    from strategies s
                    left join strategy_versions sv
                        on sv.id = (
                            select id from strategy_versions
                            where strategy_id = s.id
                            order by version desc
                            limit 1
                        )
                    where s.family_id = ? and s.id != ? and s.language = ?
                    order by s.created_at desc
                    limit 1
                    """,
                    (strategy.family_id or strategy.id, strategy_id, target_language),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    select
                        s.*,
                        sv.id as latest_version_id,
                        sv.version as latest_version_number,
                        sv.strategy_engine,
                        sv.source_class,
                        sv.pine_runnable,
                        sv.python_runnable,
                        sv.tradingview_runnable,
                        sv.preferred_engine,
                        sv.compatibility_issues_json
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
                    (strategy.paired_strategy_id,),
                ).fetchone() if strategy.paired_strategy_id else None
        return self._hydrate_strategy_record(dict(row)) if row else None

    def create_strategy_version(
        self,
        strategy_id: str,
        source: str,
        input_schema: list[dict[str, Any]],
        default_inputs: dict[str, Any],
        *,
        strategy_engine: str = "local_python_native",
        source_class: str = "subset",
        pine_runnable: bool = True,
        python_runnable: bool = True,
        tradingview_runnable: bool = False,
        preferred_engine: str = "local_python_native",
        compatibility_issues: list[str] | None = None,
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
                strategy_engine=strategy_engine,  # type: ignore[arg-type]
                source_class=source_class,  # type: ignore[arg-type]
                pine_runnable=pine_runnable,
                python_runnable=python_runnable,
                tradingview_runnable=tradingview_runnable,
                preferred_engine=preferred_engine,  # type: ignore[arg-type]
                compatibility_issues=compatibility_issues or [],
                created_at=datetime.now(UTC),
            )
            conn.execute(
                """
                insert into strategy_versions (
                    id, strategy_id, version, source, source_hash,
                    input_schema_json, default_inputs_json, strategy_engine, source_class,
                    pine_runnable, python_runnable, tradingview_runnable, preferred_engine,
                    compatibility_issues_json, created_at
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.id,
                    record.strategy_id,
                    record.version,
                    record.source,
                    record.source_hash,
                    json.dumps([field.model_dump() for field in record.input_schema]),
                    json.dumps(record.default_inputs),
                    record.strategy_engine,
                    record.source_class,
                    1 if record.pine_runnable else 0,
                    1 if record.python_runnable else 0,
                    1 if record.tradingview_runnable else 0,
                    record.preferred_engine,
                    json.dumps(record.compatibility_issues),
                    record.created_at.isoformat(),
                ),
            )
            conn.commit()
        return record

    def create_indicator_version(
        self,
        indicator_id: str,
        source: str,
        input_schema: list[dict[str, Any]],
        default_inputs: dict[str, Any],
    ) -> IndicatorVersionRecord:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "select coalesce(max(version), 0) as max_version from indicator_versions where indicator_id = ?",
                (indicator_id,),
            ).fetchone()
            version = int(row["max_version"]) + 1
            record = IndicatorVersionRecord(
                id=str(uuid.uuid4()),
                indicator_id=indicator_id,
                version=version,
                source=source,
                source_hash=sha256(source.encode("utf-8")).hexdigest(),
                input_schema=input_schema,  # type: ignore[arg-type]
                default_inputs=default_inputs,
                created_at=datetime.now(UTC),
            )
            conn.execute(
                """
                insert into indicator_versions (
                    id, indicator_id, version, source, source_hash,
                    input_schema_json, default_inputs_json, created_at
                ) values (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.id,
                    record.indicator_id,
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
        return self._hydrate_strategy_version(dict(row))

    def get_latest_strategy_version(self, strategy_id: str) -> StrategyVersionRecord | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "select * from strategy_versions where strategy_id = ? order by version desc limit 1",
                (strategy_id,),
            ).fetchone()
        if not row:
            return None
        return self._hydrate_strategy_version(dict(row))

    def get_indicator_version(self, version_id: str) -> IndicatorVersionRecord | None:
        with closing(self._connect()) as conn:
            row = conn.execute("select * from indicator_versions where id = ?", (version_id,)).fetchone()
        if not row:
            return None
        payload = dict(row)
        payload["input_schema"] = json.loads(payload.pop("input_schema_json"))
        payload["default_inputs"] = json.loads(payload.pop("default_inputs_json"))
        return IndicatorVersionRecord.model_validate(payload)

    def get_latest_indicator_version(self, indicator_id: str) -> IndicatorVersionRecord | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "select * from indicator_versions where indicator_id = ? order by version desc limit 1",
                (indicator_id,),
            ).fetchone()
        if not row:
            return None
        payload = dict(row)
        payload["input_schema"] = json.loads(payload.pop("input_schema_json"))
        payload["default_inputs"] = json.loads(payload.pop("default_inputs_json"))
        return IndicatorVersionRecord.model_validate(payload)

    def delete_backtest_run(self, run_id: str) -> bool:
        with closing(self._connect()) as conn:
            result = conn.execute("delete from backtest_runs where id = ?", (run_id,))
            conn.commit()
        return result.rowcount > 0

    def delete_strategy(self, strategy_id: str) -> bool:
        strategy = self.get_strategy(strategy_id)
        if not strategy:
            return False
        with closing(self._connect()) as conn:
            conn.execute("delete from indicator_instances where strategy_id = ?", (strategy_id,))
            conn.execute("delete from backtest_runs where strategy_id = ?", (strategy_id,))
            conn.execute("delete from strategy_versions where strategy_id = ?", (strategy_id,))
            conn.execute("delete from layouts where strategy_id = ?", (strategy_id,))
            conn.execute("delete from strategies where id = ?", (strategy_id,))
            if strategy.paired_strategy_id:
                conn.execute("update strategies set paired_strategy_id = null where id = ?", (strategy.paired_strategy_id,))
            conn.commit()
        return True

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
                    symbol=run_context.get("source_symbol") or instrument.get("symbol", ""),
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

    def create_indicator_instance(
        self,
        *,
        strategy_id: str,
        indicator: IndicatorRecord,
        indicator_version_id: str | None = None,
        display_name: str | None = None,
        input_values: dict[str, Any] | None = None,
        style_values: dict[str, Any] | None = None,
        visibility_values: dict[str, Any] | None = None,
        timeframe_override: str | None = None,
        wait_for_timeframe_closes: bool = False,
        remote_binding_id: str | None = None,
        layout_order: int = 0,
    ) -> IndicatorInstanceRecord:
        now = datetime.now(UTC)
        record = IndicatorInstanceRecord(
            id=str(uuid.uuid4()),
            strategy_id=strategy_id,
            indicator_id=indicator.id,
            indicator_version_id=indicator_version_id,
            display_name=display_name or indicator.display_name or indicator.name,
            engine=indicator.engine,
            source_type=indicator.source_type,
            input_values=input_values or {},
            style_values=style_values or {},
            visibility_values=visibility_values or {},
            timeframe_override=timeframe_override,
            wait_for_timeframe_closes=wait_for_timeframe_closes,
            remote_binding_id=remote_binding_id,
            layout_order=layout_order,
            created_at=now,
            updated_at=now,
        )
        with closing(self._connect()) as conn:
            conn.execute(
                """
                insert into indicator_instances (
                    id, strategy_id, indicator_id, indicator_version_id, display_name, engine, source_type,
                    input_values_json, style_values_json, visibility_values_json, timeframe_override,
                    wait_for_timeframe_closes, remote_binding_id, layout_order, last_synced_at, created_at, updated_at
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.id,
                    record.strategy_id,
                    record.indicator_id,
                    record.indicator_version_id,
                    record.display_name,
                    record.engine,
                    record.source_type,
                    json.dumps(record.input_values),
                    json.dumps(record.style_values),
                    json.dumps(record.visibility_values),
                    record.timeframe_override,
                    1 if record.wait_for_timeframe_closes else 0,
                    record.remote_binding_id,
                    record.layout_order,
                    record.last_synced_at.isoformat() if record.last_synced_at else None,
                    record.created_at.isoformat(),
                    record.updated_at.isoformat(),
                ),
            )
            conn.commit()
        return record

    def list_indicator_instances(self, strategy_id: str) -> list[IndicatorInstanceRecord]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "select * from indicator_instances where strategy_id = ? order by layout_order asc, created_at asc",
                (strategy_id,),
            ).fetchall()
        return [self._hydrate_indicator_instance(dict(row)) for row in rows]

    def get_indicator_instance(self, instance_id: str) -> IndicatorInstanceRecord | None:
        with closing(self._connect()) as conn:
            row = conn.execute("select * from indicator_instances where id = ?", (instance_id,)).fetchone()
        return self._hydrate_indicator_instance(dict(row)) if row else None

    def update_indicator_instance_settings(
        self,
        instance_id: str,
        *,
        input_values: dict[str, Any],
        style_values: dict[str, Any],
        visibility_values: dict[str, Any],
        timeframe_override: str | None,
        wait_for_timeframe_closes: bool,
        remote_binding_id: str | None = None,
        last_synced_at: datetime | None = None,
    ) -> IndicatorInstanceRecord | None:
        current = self.get_indicator_instance(instance_id)
        if not current:
            return None
        updated_at = datetime.now(UTC)
        with closing(self._connect()) as conn:
            conn.execute(
                """
                update indicator_instances
                set input_values_json = ?, style_values_json = ?, visibility_values_json = ?,
                    timeframe_override = ?, wait_for_timeframe_closes = ?, remote_binding_id = ?,
                    last_synced_at = ?, updated_at = ?
                where id = ?
                """,
                (
                    json.dumps(input_values),
                    json.dumps(style_values),
                    json.dumps(visibility_values),
                    timeframe_override,
                    1 if wait_for_timeframe_closes else 0,
                    remote_binding_id if remote_binding_id is not None else current.remote_binding_id,
                    last_synced_at.isoformat() if last_synced_at else (current.last_synced_at.isoformat() if current.last_synced_at else None),
                    updated_at.isoformat(),
                    instance_id,
                ),
            )
            conn.commit()
        return self.get_indicator_instance(instance_id)

    def delete_indicator_instance(self, instance_id: str) -> bool:
        with closing(self._connect()) as conn:
            result = conn.execute("delete from indicator_instances where id = ?", (instance_id,))
            conn.commit()
        return result.rowcount > 0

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

    def save_dataset(self, name: str, symbol_hint: str, timeframe: str, bar_count: int, file_path: str, dataset_id: str | None = None) -> ChartDataset:
        record = ChartDataset(
            id=dataset_id or str(uuid.uuid4()),
            name=name,
            symbol_hint=symbol_hint,
            timeframe=timeframe,  # type: ignore[arg-type]
            bar_count=bar_count,
            file_path=file_path,
            created_at=datetime.now(UTC),
        )
        with closing(self._connect()) as conn:
            conn.execute(
                "insert into chart_datasets (id, name, symbol_hint, timeframe, bar_count, file_path, created_at) values (?, ?, ?, ?, ?, ?, ?)",
                (record.id, record.name, record.symbol_hint, record.timeframe, record.bar_count, record.file_path, record.created_at.isoformat()),
            )
            conn.commit()
        return record

    def list_datasets(self) -> list[ChartDataset]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "select id, name, symbol_hint, timeframe, bar_count, file_path, created_at from chart_datasets order by created_at desc"
            ).fetchall()
        return [
            ChartDataset(
                id=row["id"],
                name=row["name"],
                symbol_hint=row["symbol_hint"],
                timeframe=row["timeframe"],
                bar_count=row["bar_count"],
                file_path=row["file_path"],
                created_at=datetime.fromisoformat(row["created_at"]),
            )
            for row in rows
        ]

    def get_dataset(self, dataset_id: str) -> ChartDataset | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "select id, name, symbol_hint, timeframe, bar_count, file_path, created_at from chart_datasets where id = ?",
                (dataset_id,),
            ).fetchone()
        if not row:
            return None
        return ChartDataset(
            id=row["id"],
            name=row["name"],
            symbol_hint=row["symbol_hint"],
            timeframe=row["timeframe"],
            bar_count=row["bar_count"],
            file_path=row["file_path"],
            created_at=datetime.fromisoformat(row["created_at"]),
        )

    def delete_dataset(self, dataset_id: str) -> bool:
        dataset = self.get_dataset(dataset_id)
        if not dataset:
            return False
        with closing(self._connect()) as conn:
            conn.execute("delete from chart_datasets where id = ?", (dataset_id,))
            conn.commit()
        try:
            Path(dataset.file_path).unlink(missing_ok=True)
        except Exception:
            pass
        return True

    def _hydrate_indicator_record(self, payload: dict[str, Any]) -> IndicatorRecord:
        payload["is_local_runnable"] = bool(payload.get("is_local_runnable", 1))
        payload["is_tradingview_runnable"] = bool(payload.get("is_tradingview_runnable", 1))
        return IndicatorRecord.model_validate(payload)

    def _hydrate_strategy_record(self, payload: dict[str, Any]) -> StrategyRecord:
        payload["pine_runnable"] = bool(payload.get("pine_runnable", 1))
        payload["python_runnable"] = bool(payload.get("python_runnable", 1))
        payload["tradingview_runnable"] = bool(payload.get("tradingview_runnable", 0))
        payload["compatibility_issues"] = json.loads(payload.pop("compatibility_issues_json", "[]") or "[]")
        return StrategyRecord.model_validate(payload)

    def _hydrate_strategy_version(self, payload: dict[str, Any]) -> StrategyVersionRecord:
        payload["input_schema"] = json.loads(payload.pop("input_schema_json"))
        payload["default_inputs"] = json.loads(payload.pop("default_inputs_json"))
        payload["pine_runnable"] = bool(payload.get("pine_runnable", 1))
        payload["python_runnable"] = bool(payload.get("python_runnable", 1))
        payload["tradingview_runnable"] = bool(payload.get("tradingview_runnable", 0))
        payload["compatibility_issues"] = json.loads(payload.pop("compatibility_issues_json", "[]") or "[]")
        return StrategyVersionRecord.model_validate(payload)

    def _hydrate_indicator_instance(self, payload: dict[str, Any]) -> IndicatorInstanceRecord:
        payload["input_values"] = json.loads(payload.pop("input_values_json"))
        payload["style_values"] = json.loads(payload.pop("style_values_json"))
        payload["visibility_values"] = json.loads(payload.pop("visibility_values_json"))
        payload["wait_for_timeframe_closes"] = bool(payload.get("wait_for_timeframe_closes", 0))
        if payload.get("last_synced_at"):
            payload["last_synced_at"] = datetime.fromisoformat(payload["last_synced_at"])
        return IndicatorInstanceRecord.model_validate(payload)

    def list_watchlists(self) -> list[WatchlistRecord]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "select * from watchlists order by updated_at desc"
            ).fetchall()
        return [self._hydrate_watchlist(dict(row)) for row in rows]

    def create_watchlist(
        self,
        name: str,
        symbols: list[str],
        source: str = "manual",
    ) -> WatchlistRecord:
        now = datetime.now(UTC).isoformat()
        record_id = str(uuid.uuid4())
        with closing(self._connect()) as conn:
            conn.execute(
                "insert into watchlists (id, name, symbols_json, source, created_at, updated_at) values (?, ?, ?, ?, ?, ?)",
                (record_id, name, json.dumps(symbols), source, now, now),
            )
            conn.commit()
        return WatchlistRecord(
            id=record_id,
            name=name,
            symbols=symbols,
            source=source,
            created_at=datetime.fromisoformat(now),
            updated_at=datetime.fromisoformat(now),
        )

    def get_watchlist(self, watchlist_id: str) -> WatchlistRecord | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "select * from watchlists where id = ?", (watchlist_id,)
            ).fetchone()
        return self._hydrate_watchlist(dict(row)) if row else None

    def update_watchlist(
        self,
        watchlist_id: str,
        *,
        name: str | None = None,
        symbols: list[str] | None = None,
    ) -> WatchlistRecord | None:
        current = self.get_watchlist(watchlist_id)
        if not current:
            return None
        new_name = name if name is not None else current.name
        new_symbols = symbols if symbols is not None else current.symbols
        now = datetime.now(UTC).isoformat()
        with closing(self._connect()) as conn:
            conn.execute(
                "update watchlists set name = ?, symbols_json = ?, updated_at = ? where id = ?",
                (new_name, json.dumps(new_symbols), now, watchlist_id),
            )
            conn.commit()
        return self.get_watchlist(watchlist_id)

    def delete_watchlist(self, watchlist_id: str) -> bool:
        with closing(self._connect()) as conn:
            cursor = conn.execute(
                "delete from watchlists where id = ?", (watchlist_id,)
            )
            conn.commit()
        return cursor.rowcount > 0

    def _hydrate_watchlist(self, row: dict[str, Any]) -> WatchlistRecord:
        return WatchlistRecord(
            id=row["id"],
            name=row["name"],
            symbols=json.loads(row.get("symbols_json", "[]")),
            source=row.get("source", "manual"),
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )
