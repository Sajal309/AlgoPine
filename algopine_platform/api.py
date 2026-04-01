from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from .execution import run_backtest
from .market_data import get_option_chain_snapshot, list_instruments
from .models import BacktestRequest, BacktestRunSummary, CreateStrategyPayload, InstrumentSummary, LayoutPayload, StrategyRecord
from .store import PlatformStore
from .strategy_runtime import (
    StrategyCompileError,
    analyze_pine_source,
    compile_pine_strategy,
    compile_python_strategy,
    explain_pine_runtime_failure,
)
from .templates import PINE_TEMPLATE, PYTHON_TEMPLATE


STORE = PlatformStore(Path("/Users/sajal/Documents/AlgoPine/data/sqlite/algopine_platform.db"))


def create_app() -> FastAPI:
    app = FastAPI(title="AlgoPine V1 API", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    seed_compiled_python = compile_python_strategy(PYTHON_TEMPLATE)
    seed_compiled_pine = compile_pine_strategy(PINE_TEMPLATE)
    STORE.ensure_seed_data(
        python_input_schema=[field.model_dump() for field in seed_compiled_python.input_schema],
        pine_input_schema=[field.model_dump() for field in seed_compiled_pine.input_schema],
        python_defaults={field.name: field.default for field in seed_compiled_python.input_schema},
        pine_defaults={field.name: field.default for field in seed_compiled_pine.input_schema},
    )

    @app.get("/api/strategies")
    def get_strategies() -> list[StrategyRecord]:
        return STORE.list_strategies()

    @app.post("/api/strategies")
    def create_strategy(payload: CreateStrategyPayload) -> StrategyRecord:
        initial_source = payload.initial_source or (PINE_TEMPLATE if payload.language == "pine" else PYTHON_TEMPLATE)
        try:
            if payload.language == "pine":
                analysis = analyze_pine_source(initial_source)
                input_schema = [field.model_dump() for field in analysis.input_schema]
                defaults = analysis.defaults
            else:
                compiled = compile_python_strategy(initial_source)
                input_schema = [field.model_dump() for field in compiled.input_schema]
                defaults = {field.name: field.default for field in compiled.input_schema}
        except StrategyCompileError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        strategy = STORE.create_strategy(
            name=payload.name,
            description=payload.description,
            language=payload.language,
        )
        STORE.create_strategy_version(
            strategy_id=strategy.id,
            source=initial_source,
            input_schema=input_schema,
            default_inputs=defaults,
        )
        created = STORE.get_strategy(strategy.id)
        if not created:
            raise HTTPException(status_code=500, detail="Strategy creation failed")
        return created

    @app.post("/api/strategies/{strategy_id}/versions")
    def create_strategy_version(strategy_id: str, payload: dict) -> dict:
        strategy = STORE.get_strategy(strategy_id)
        if not strategy:
            raise HTTPException(status_code=404, detail="Strategy not found")
        source = str(payload.get("source", ""))
        try:
            if strategy.language == "pine":
                analysis = analyze_pine_source(source)
                input_schema = [field.model_dump() for field in analysis.input_schema]
                defaults = analysis.defaults
            else:
                compiled = compile_python_strategy(source)
                input_schema = [field.model_dump() for field in compiled.input_schema]
                defaults = {field.name: field.default for field in compiled.input_schema}
        except StrategyCompileError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        version = STORE.create_strategy_version(
            strategy_id=strategy_id,
            source=source,
            input_schema=input_schema,
            default_inputs=defaults,
        )
        return version.model_dump()

    @app.get("/api/strategies/{strategy_id}/versions/latest")
    def get_latest_strategy_version(strategy_id: str) -> dict:
        version = STORE.get_latest_strategy_version(strategy_id)
        if not version:
            raise HTTPException(status_code=404, detail="Strategy version not found")
        return version.model_dump()

    @app.get("/api/strategy-versions/{version_id}")
    def get_strategy_version(version_id: str) -> dict:
        version = STORE.get_strategy_version(version_id)
        if not version:
            raise HTTPException(status_code=404, detail="Strategy version not found")
        return version.model_dump()

    @app.post("/api/backtests")
    def create_backtest(request: BacktestRequest) -> dict:
        version = STORE.get_strategy_version(request.strategy_version_id)
        if not version:
            raise HTTPException(status_code=404, detail="Strategy version not found")
        try:
            bundle = run_backtest(version, request)
        except StrategyCompileError as error:
            detail = explain_pine_runtime_failure(version.source, error) if request.language == "pine" else str(error)
            raise HTTPException(status_code=422, detail=detail) from error
        except FileNotFoundError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        STORE.save_backtest_bundle(version.strategy_id, version.id, bundle)
        return bundle.model_dump()

    @app.get("/api/backtests")
    def list_backtests(strategy_id: str | None = None, limit: int = 40) -> list[BacktestRunSummary]:
        return STORE.list_backtest_runs(strategy_id=strategy_id, limit=limit)

    @app.get("/api/backtests/{run_id}")
    def get_backtest(run_id: str) -> dict:
        bundle = STORE.get_backtest_bundle(run_id)
        if not bundle:
            raise HTTPException(status_code=404, detail="Backtest run not found")
        return {
            "id": bundle.id,
            "run_context": bundle.run_context,
            "strategy_snapshot": bundle.strategy_snapshot,
            "headline_metrics": bundle.headline_metrics,
            "created_at": bundle.created_at.isoformat(),
        }

    @app.get("/api/backtests/{run_id}/bundle")
    def get_backtest_bundle(run_id: str) -> dict:
        bundle = require_bundle(run_id)
        return bundle.model_dump()

    @app.get("/api/backtests/{run_id}/metrics")
    def get_backtest_metrics(run_id: str) -> dict:
        bundle = require_bundle(run_id)
        return {"headline_metrics": bundle.headline_metrics, "detailed_metrics": bundle.detailed_metrics}

    @app.get("/api/backtests/{run_id}/series")
    def get_backtest_series(run_id: str) -> dict:
        bundle = require_bundle(run_id)
        return {"analytics_series": bundle.analytics_series}

    @app.get("/api/backtests/{run_id}/robustness")
    def get_backtest_robustness(run_id: str) -> dict:
        bundle = require_bundle(run_id)
        return {"robustness_report": bundle.robustness_report}

    @app.get("/api/backtests/{run_id}/trades")
    def get_backtest_trades(run_id: str) -> dict:
        bundle = require_bundle(run_id)
        return {"trade_ledger": bundle.trade_ledger}

    @app.get("/api/backtests/{run_id}/chart")
    def get_backtest_chart(run_id: str) -> dict:
        bundle = require_bundle(run_id)
        return {"chart_payload": bundle.chart_payload}

    @app.get("/api/instruments")
    def get_instruments(segment: str, query: str = "") -> list[InstrumentSummary]:
        return list_instruments(segment.upper(), query)

    @app.get("/api/options/chain")
    def get_option_chain(underlying: str, expiry_selector: str = "current_week") -> dict:
        return get_option_chain_snapshot(underlying, expiry_selector)

    @app.get("/api/layouts/{strategy_id}")
    def get_layout(strategy_id: str) -> dict:
        layout = STORE.get_layout(strategy_id)
        return layout.model_dump() if layout else {"strategy_id": strategy_id}

    @app.put("/api/layouts/{strategy_id}")
    def put_layout(strategy_id: str, payload: LayoutPayload) -> dict:
        if payload.strategy_id != strategy_id:
            raise HTTPException(status_code=400, detail="strategy_id mismatch")
        return STORE.put_layout(payload).model_dump()

    def require_bundle(run_id: str):
        bundle = STORE.get_backtest_bundle(run_id)
        if not bundle:
            raise HTTPException(status_code=404, detail="Backtest run not found")
        return bundle

    return app
