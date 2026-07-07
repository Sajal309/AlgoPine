from __future__ import annotations

from datetime import UTC, date, datetime
from hashlib import sha256
from pathlib import Path
import uuid

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response

from .backtest_io import bundle_to_json_bytes, bundle_trades_to_csv_bytes, imported_backtest_bundle_from_upload
from .chartink_reconcile import autostart_watchlist_reconcile, get_runtime_status, request_reconcile
from .chartink_tv_orchestrator.runtime import reconcile_orchestrator_cycle, set_runtime_auto, start_runtime_manual, stop_runtime_manual
from .chartink_watchlists import export_watchlist_text, list_watchlists, load_watchlist_state, process_webhook
from .daily_reports import DailyReportStore, generate_daily_strategy_report
from .dhan_trades import DhanTradeCollectorError, DhanTradeFetchPayload, collect_dhan_trade_performance
from .kotak_trades import KotakTradeCollectorError, KotakTradeFetchPayload, collect_kotak_trade_performance

from .execution import run_backtest
from .local_tunnel import get_tunnel_status, launch_tunnel, stop_tunnel
from .managed_alerts import (
    ManagedAlertRegistry,
    get_managed_alert_config_payload,
)
from .market_data import (
    clear_dhan_data_credentials,
    detect_timeframe,
    download_dhan_data_api_bars,
    download_yahoo_finance_bars,
    fetch_quotes,
    get_dhan_data_credentials_status,
    get_option_chain_snapshot,
    list_instruments,
    parse_tradingview_csv,
    resolve_dhan_security_id,
    save_dhan_data_credentials,
)
from .models import (
    BacktestRequest,
    BacktestRunSummary,
    CalculateIndicatorsRequest,
    ChartDataset,
    ChartinkRuntimeStatus,
    ChartinkWebhookPayload,
    CompareBacktestResult,
    CreateIndicatorPayload,
    CreateStrategyPayload,
    CreateStrategyResponse,
    DhanDataApiCredentialsPayload,
    DhanDataApiCredentialsStatus,
    DhanDatasetRequest,
    CreateWatchlistPayload,
    EnsureAlternateStrategyResponse,
    IndicatorInstanceCreatePayload,
    IndicatorInstanceSettingsPayload,
    IndicatorRecord,
    ManagedAlertConfigPayload,
    DailyReportSummary,
    TradingViewIndicatorApplyPayload,
    LocalTunnelStatus,
    TradingViewSessionStatus,
    InstrumentSummary,
    LayoutPayload,
    StrategyRecord,
    UpdateWatchlistPayload,
    WatchlistRecord,
    YahooDatasetRequest,
)
from .store import PlatformStore
from .strategy_conversion import alternate_language, convert_strategy_source, ensure_alternate_name, unwrap_generated_pine_python_wrapper
from .strategy_runtime import (
    StrategyCompileError,
    analyze_pine_source,
    compile_pine_indicator,
    compile_pine_strategy,
    compile_python_strategy,
    explain_pine_indicator_runtime_failure,
    explain_pine_runtime_failure,
)
from .templates import PINE_INDICATOR_TEMPLATE, PINE_TEMPLATE, PYTHON_TEMPLATE, SEEDED_INDICATOR_TEMPLATES
from .tradingview_service import get_session_status, launch_session, search_indicators


STORE = PlatformStore(Path("/Users/sajal/Documents/AlgoPine/data/sqlite/algopine_platform.db"))


def create_app() -> FastAPI:
    app = FastAPI(title="AlgoPine V1 API", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:5174",
            "http://127.0.0.1:5174",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def cors_safe_errors(request, call_next):
        origin = request.headers.get("origin")
        try:
            response = await call_next(request)
        except Exception as error:
            response = JSONResponse(
                status_code=500,
                content={"detail": f"Backend error: {type(error).__name__}: {error}"},
            )
        if origin in {"http://localhost:5173", "http://127.0.0.1:5173", "http://localhost:5174", "http://127.0.0.1:5174"}:
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Access-Control-Allow-Credentials"] = "true"
            response.headers["Vary"] = "Origin"
        return response

    seed_compiled_python = compile_python_strategy(PYTHON_TEMPLATE)
    seed_compiled_pine = compile_pine_strategy(PINE_TEMPLATE)
    indicator_templates = []
    for template in SEEDED_INDICATOR_TEMPLATES:
        analysis = analyze_pine_source(template["source"])
        indicator_templates.append(
            {
                **template,
                "input_schema": [field.model_dump() for field in analysis.input_schema],
                "default_inputs": analysis.defaults,
            }
        )
    STORE.ensure_seed_data(
        python_input_schema=[field.model_dump() for field in seed_compiled_python.input_schema],
        pine_input_schema=[field.model_dump() for field in seed_compiled_pine.input_schema],
        python_defaults={field.name: field.default for field in seed_compiled_python.input_schema},
        pine_defaults={field.name: field.default for field in seed_compiled_pine.input_schema},
        indicator_templates=indicator_templates,
    )

    @app.get("/api/strategies")
    def get_strategies() -> list[StrategyRecord]:
        return STORE.list_strategies()

    @app.post("/api/strategies")
    def create_strategy(payload: CreateStrategyPayload) -> CreateStrategyResponse:
        initial_source = payload.initial_source or (PINE_TEMPLATE if payload.language == "pine" else PYTHON_TEMPLATE)
        try:
            analysis_payload = analyze_strategy_source_for_language(payload.language, initial_source)
            input_schema = analysis_payload["input_schema"]
            defaults = analysis_payload["defaults"]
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
            strategy_engine=analysis_payload["strategy_engine"],
            source_class=analysis_payload["source_class"],
            pine_runnable=analysis_payload["pine_runnable"],
            python_runnable=analysis_payload["python_runnable"],
            tradingview_runnable=analysis_payload["tradingview_runnable"],
            preferred_engine=analysis_payload["preferred_engine"],
            compatibility_issues=analysis_payload["compatibility_issues"],
        )
        created = STORE.get_strategy(strategy.id)
        if not created:
            raise HTTPException(status_code=500, detail="Strategy creation failed")
        alternate_strategy = None
        alternate_error = None
        if payload.generate_alternate:
            try:
                alternate_strategy, _alternate_version, _generated = ensure_alternate_for_version(created, STORE.get_latest_strategy_version(created.id), force_generate=True)
            except StrategyCompileError as error:
                alternate_error = str(error)
        return CreateStrategyResponse(
            strategy=created,
            alternate_strategy=alternate_strategy,
            alternate_generated=alternate_strategy is not None,
            alternate_error=alternate_error,
        )

    @app.get("/api/indicators")
    def get_indicators() -> list[IndicatorRecord]:
        visible: list[IndicatorRecord] = []
        seen_names: set[str] = set()
        for indicator in STORE.list_indicators():
            normalized_name = indicator.name.strip().lower()
            if normalized_name in seen_names:
                continue
            visible.append(indicator)
            seen_names.add(normalized_name)
        return visible

    @app.post("/api/indicators")
    def create_indicator(payload: CreateIndicatorPayload) -> IndicatorRecord:
        initial_source = payload.initial_source or PINE_INDICATOR_TEMPLATE
        try:
            analysis = analyze_pine_source(initial_source)
        except StrategyCompileError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        local_runnable = True
        engine = "local_pine_subset"
        try:
            compile_pine_indicator(initial_source)
        except StrategyCompileError:
            local_runnable = False
            engine = "tradingview_remote"
        indicator = STORE.create_indicator(
            name=payload.name,
            description=payload.description,
            language="pine",
            engine=engine,
            source_type=payload.source_type,
            display_name=payload.name,
            tradingview_name=payload.tradingview_name or payload.name,
            is_local_runnable=local_runnable,
            is_tradingview_runnable=True,
        )
        STORE.create_indicator_version(
            indicator_id=indicator.id,
            source=initial_source,
            input_schema=[field.model_dump() for field in analysis.input_schema],
            default_inputs=analysis.defaults,
        )
        created = STORE.get_indicator(indicator.id)
        if not created:
            raise HTTPException(status_code=500, detail="Indicator creation failed")
        return created

    @app.post("/api/indicators/{indicator_id}/versions")
    def create_indicator_version(indicator_id: str, payload: dict) -> dict:
        indicator = STORE.get_indicator(indicator_id)
        if not indicator:
            raise HTTPException(status_code=404, detail="Indicator not found")
        source = str(payload.get("source", ""))
        try:
            analysis = analyze_pine_source(source)
        except StrategyCompileError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        local_runnable = True
        engine = indicator.engine
        try:
            compile_pine_indicator(source)
            engine = "local_pine_subset"
        except StrategyCompileError:
            local_runnable = False
            engine = "tradingview_remote"
        version = STORE.create_indicator_version(
            indicator_id=indicator_id,
            source=source,
            input_schema=[field.model_dump() for field in analysis.input_schema],
            default_inputs=analysis.defaults,
        )
        STORE.update_indicator(
            indicator_id,
            engine=engine,
            is_local_runnable=local_runnable,
            is_tradingview_runnable=True,
        )
        return version.model_dump()

    @app.get("/api/tradingview/session")
    def get_tradingview_session(symbol: str = "NIFTY", timeframe: str = "5m") -> TradingViewSessionStatus:
        return get_session_status(symbol, timeframe)

    @app.post("/api/tradingview/session/launch")
    def launch_tradingview_session(symbol: str = "NIFTY", timeframe: str = "5m") -> TradingViewSessionStatus:
        return launch_session(symbol, timeframe)

    @app.get("/api/tradingview/indicators/search")
    def search_tradingview_indicators(q: str = "") -> list[dict]:
        return [item.model_dump() for item in search_indicators(q, STORE.list_indicators())]

    @app.get("/api/chartink/watchlists")
    def get_chartink_watchlists() -> list[dict]:
        return [state.model_dump(mode="json") for state in list_watchlists()]

    @app.get("/api/chartink/runtime/status")
    def get_chartink_runtime() -> ChartinkRuntimeStatus:
        return get_runtime_status()

    @app.post("/api/chartink/runtime/start")
    def start_chartink_runtime() -> ChartinkRuntimeStatus:
        start_runtime_manual()
        return get_runtime_status()

    @app.post("/api/chartink/runtime/stop")
    def stop_chartink_runtime() -> ChartinkRuntimeStatus:
        stop_runtime_manual()
        return get_runtime_status()

    @app.post("/api/chartink/runtime/auto")
    def auto_chartink_runtime() -> ChartinkRuntimeStatus:
        set_runtime_auto()
        return get_runtime_status()

    @app.get("/api/chartink/tunnel")
    def get_chartink_tunnel() -> LocalTunnelStatus:
        return get_tunnel_status()

    @app.post("/api/chartink/tunnel/launch")
    def launch_chartink_tunnel() -> LocalTunnelStatus:
        return launch_tunnel()

    @app.post("/api/chartink/tunnel/stop")
    def stop_chartink_tunnel() -> LocalTunnelStatus:
        return stop_tunnel()

    @app.get("/api/chartink/watchlists/{slug}")
    def get_chartink_watchlist(slug: str) -> dict:
        state = load_watchlist_state(slug)
        if not state:
            raise HTTPException(status_code=404, detail="ChartInk watchlist state not found")
        return state.model_dump(mode="json")

    @app.get("/api/chartink/watchlists/{slug}/txt", response_class=PlainTextResponse)
    def get_chartink_watchlist_txt(slug: str) -> str:
        state = load_watchlist_state(slug)
        if not state:
            raise HTTPException(status_code=404, detail="ChartInk watchlist state not found")
        return export_watchlist_text(slug)

    @app.post("/api/chartink/watchlists/{slug}/webhook")
    def ingest_chartink_watchlist_webhook(slug: str, payload: ChartinkWebhookPayload) -> dict:
        state = process_webhook(slug, payload)
        autostart_watchlist_reconcile()
        return state.model_dump(mode="json")

    @app.post("/api/chartink/watchlists/{slug}/sync")
    def sync_chartink_watchlist(slug: str) -> dict:
        try:
            state = request_reconcile(slug)
        except FileNotFoundError as error:
            raise HTTPException(status_code=404, detail="ChartInk watchlist state not found") from error
        return state

    @app.get("/api/chartink/managed-alerts")
    def get_chartink_managed_alerts() -> list[dict]:
        return [record.model_dump(mode="json") for record in ManagedAlertRegistry().list_records()]

    @app.get("/api/chartink/managed-alerts/config")
    def get_chartink_managed_alert_config() -> ManagedAlertConfigPayload:
        return get_managed_alert_config_payload()

    @app.post("/api/chartink/managed-alerts/reconcile")
    def reconcile_chartink_managed_alerts() -> dict:
        try:
            return reconcile_orchestrator_cycle()
        except Exception as error:
            raise HTTPException(status_code=500, detail=str(error)) from error

    @app.post("/api/daily-reports/{target_date}/generate")
    def generate_daily_report(target_date: date) -> DailyReportSummary:
        return generate_daily_strategy_report(target_date)

    @app.get("/api/daily-reports")
    def list_daily_reports() -> list[DailyReportSummary]:
        return DailyReportStore().list_report_runs()

    @app.get("/api/daily-reports/{target_date}")
    def get_daily_report(target_date: date) -> DailyReportSummary:
        report = DailyReportStore().get_report_run(target_date)
        if not report:
            raise HTTPException(status_code=404, detail="Daily report not found")
        return report

    @app.get("/api/daily-reports/{target_date}/files/{name}")
    def get_daily_report_file(target_date: date, name: str) -> FileResponse:
        report = DailyReportStore().get_report_run(target_date)
        if not report:
            raise HTTPException(status_code=404, detail="Daily report not found")
        path = report.files.get(name)
        if not path or not Path(path).exists():
            raise HTTPException(status_code=404, detail="Daily report file not found")
        return FileResponse(path)

    @app.post("/api/indicator-instances")
    def create_indicator_instance(payload: IndicatorInstanceCreatePayload) -> dict:
        strategy = STORE.get_strategy(payload.strategy_id)
        if not strategy:
            raise HTTPException(status_code=404, detail="Strategy not found")
        indicator = STORE.get_indicator(payload.indicator_id)
        if not indicator:
            raise HTTPException(status_code=404, detail="Indicator not found")
        indicator_version_id = payload.indicator_version_id or indicator.latest_version_id
        default_inputs = {}
        if indicator_version_id:
            version = STORE.get_indicator_version(indicator_version_id)
            if version:
                default_inputs = version.default_inputs
        instance = STORE.create_indicator_instance(
            strategy_id=payload.strategy_id,
            indicator=indicator,
            indicator_version_id=indicator_version_id,
            display_name=payload.display_name,
            input_values=default_inputs,
            remote_binding_id=indicator.tradingview_name or indicator.name if indicator.engine == "tradingview_remote" else None,
            layout_order=payload.layout_order,
        )
        return instance.model_dump()

    @app.get("/api/indicator-instances")
    def list_indicator_instances(strategy_id: str) -> list[dict]:
        return [item.model_dump() for item in STORE.list_indicator_instances(strategy_id)]

    @app.get("/api/indicator-instances/{instance_id}")
    def get_indicator_instance(instance_id: str) -> dict:
        instance = STORE.get_indicator_instance(instance_id)
        if not instance:
            raise HTTPException(status_code=404, detail="Indicator instance not found")
        return instance.model_dump()

    @app.delete("/api/indicator-instances/{instance_id}")
    def delete_indicator_instance(instance_id: str) -> dict:
        if not STORE.delete_indicator_instance(instance_id):
            raise HTTPException(status_code=404, detail="Indicator instance not found")
        return {"deleted": True, "indicator_instance_id": instance_id}

    @app.post("/api/tradingview/indicators/apply")
    def apply_tradingview_indicator(payload: TradingViewIndicatorApplyPayload) -> dict:
        strategy = STORE.get_strategy(payload.strategy_id)
        if not strategy:
            raise HTTPException(status_code=404, detail="Strategy not found")
        indicator = STORE.get_indicator(payload.indicator_id) if payload.indicator_id else STORE.find_indicator_by_name(payload.name)
        analysis = None
        local_runnable = False
        engine = "tradingview_remote"
        if payload.source:
            analysis = analyze_pine_source(payload.source)
            try:
                compile_pine_indicator(payload.source)
                local_runnable = True
                engine = "local_pine_subset"
            except StrategyCompileError:
                local_runnable = False
                engine = "tradingview_remote"
        if not indicator:
            indicator = STORE.create_indicator(
                name=payload.name,
                description="TradingView-backed indicator reference",
                language="pine",
                engine=engine,
                source_type=payload.source_type,
                display_name=payload.display_name or payload.name,
                tradingview_name=payload.tradingview_name or payload.name,
                is_local_runnable=local_runnable,
                is_tradingview_runnable=True,
            )
        else:
            indicator = STORE.update_indicator(
                indicator.id,
                engine=engine,
                source_type=payload.source_type,
                display_name=payload.display_name or indicator.display_name,
                tradingview_name=payload.tradingview_name or indicator.tradingview_name or indicator.name,
                is_local_runnable=local_runnable or indicator.is_local_runnable,
                is_tradingview_runnable=True,
            ) or indicator
        indicator_version_id = indicator.latest_version_id
        if payload.source and analysis:
            version = STORE.create_indicator_version(
                indicator_id=indicator.id,
                source=payload.source,
                input_schema=[field.model_dump() for field in analysis.input_schema],
                default_inputs=analysis.defaults,
            )
            indicator_version_id = version.id
        instance = STORE.create_indicator_instance(
            strategy_id=payload.strategy_id,
            indicator=indicator,
            indicator_version_id=indicator_version_id,
            display_name=payload.display_name or indicator.display_name or indicator.name,
            input_values=analysis.defaults if analysis else {},
            remote_binding_id=payload.tradingview_name or indicator.tradingview_name or indicator.name,
            layout_order=len(STORE.list_indicator_instances(payload.strategy_id)),
        )
        return {"indicator": indicator.model_dump(), "instance": instance.model_dump()}

    @app.put("/api/tradingview/indicators/{instance_id}/settings")
    def update_tradingview_indicator_settings(instance_id: str, payload: IndicatorInstanceSettingsPayload) -> dict:
        instance = STORE.update_indicator_instance_settings(
            instance_id,
            input_values=payload.input_values,
            style_values=payload.style_values,
            visibility_values=payload.visibility_values,
            timeframe_override=payload.timeframe_override,
            wait_for_timeframe_closes=payload.wait_for_timeframe_closes,
        )
        if not instance:
            raise HTTPException(status_code=404, detail="Indicator instance not found")
        return instance.model_dump()

    @app.post("/api/tradingview/indicators/{instance_id}/sync")
    def sync_tradingview_indicator(instance_id: str) -> dict:
        instance = STORE.get_indicator_instance(instance_id)
        if not instance:
            raise HTTPException(status_code=404, detail="Indicator instance not found")
        session = get_session_status()
        synced = STORE.update_indicator_instance_settings(
            instance_id,
            input_values=instance.input_values,
            style_values=instance.style_values,
            visibility_values=instance.visibility_values,
            timeframe_override=instance.timeframe_override,
            wait_for_timeframe_closes=instance.wait_for_timeframe_closes,
            last_synced_at=datetime.now(UTC),
        )
        return {
            "instance": synced.model_dump() if synced else instance.model_dump(),
            "tradingview_link_status": "ready" if session.status == "running" else "reconnect_required",
        }

    @app.get("/api/indicators/{indicator_id}/versions/latest")
    def get_latest_indicator_version(indicator_id: str) -> dict:
        version = STORE.get_latest_indicator_version(indicator_id)
        if not version:
            raise HTTPException(status_code=404, detail="Indicator version not found")
        return version.model_dump()

    @app.get("/api/indicator-versions/{version_id}")
    def get_indicator_version(version_id: str) -> dict:
        version = STORE.get_indicator_version(version_id)
        if not version:
            raise HTTPException(status_code=404, detail="Indicator version not found")
        return version.model_dump()

    @app.post("/api/strategies/{strategy_id}/versions")
    def create_strategy_version(strategy_id: str, payload: dict) -> dict:
        strategy = STORE.get_strategy(strategy_id)
        if not strategy:
            raise HTTPException(status_code=404, detail="Strategy not found")
        source = str(payload.get("source", ""))
        try:
            analysis_payload = analyze_strategy_source_for_language(strategy.language, source)
            input_schema = analysis_payload["input_schema"]
            defaults = analysis_payload["defaults"]
        except StrategyCompileError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        version = STORE.create_strategy_version(
            strategy_id=strategy_id,
            source=source,
            input_schema=input_schema,
            default_inputs=defaults,
            strategy_engine=analysis_payload["strategy_engine"],
            source_class=analysis_payload["source_class"],
            pine_runnable=analysis_payload["pine_runnable"],
            python_runnable=analysis_payload["python_runnable"],
            tradingview_runnable=analysis_payload["tradingview_runnable"],
            preferred_engine=analysis_payload["preferred_engine"],
            compatibility_issues=analysis_payload["compatibility_issues"],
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

    @app.delete("/api/strategies/{strategy_id}")
    def delete_strategy(strategy_id: str) -> dict:
        if not STORE.delete_strategy(strategy_id):
            raise HTTPException(status_code=404, detail="Strategy not found")
        return {"deleted": True, "strategy_id": strategy_id}

    @app.post("/api/strategies/{strategy_id}/ensure-alternate")
    def ensure_strategy_alternate(strategy_id: str) -> EnsureAlternateStrategyResponse:
        strategy = STORE.get_strategy(strategy_id)
        if not strategy:
            raise HTTPException(status_code=404, detail="Strategy not found")
        version = STORE.get_latest_strategy_version(strategy_id)
        try:
            alternate_strategy, _alternate_version, generated = ensure_alternate_for_version(
                strategy,
                version,
                force_generate=True,
            )
        except StrategyCompileError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        return EnsureAlternateStrategyResponse(strategy=alternate_strategy, strategy_version=_alternate_version, generated=generated)

    @app.post("/api/backtests")
    def create_backtest(request: BacktestRequest) -> dict:
        version = STORE.get_strategy_version(request.strategy_version_id)
        if not version:
            raise HTTPException(status_code=404, detail="Strategy version not found")
        strategy = STORE.get_strategy(version.strategy_id)
        if not strategy:
            raise HTTPException(status_code=404, detail="Strategy not found")
        if version.preferred_engine == "tradingview_remote":
            raise HTTPException(
                status_code=422,
                detail=(
                    "This strategy is classified as remote-only. TradingView-backed remote strategy execution "
                    "has not been enabled for local backtests in this build yet."
                ),
            )
        if request.run_both_versions:
            return create_compare_backtest(request).model_dump()
        indicator_instances, indicator_versions = resolve_indicator_dependencies(request)
        try:
            bundle = run_backtest(version, request, indicator_versions=indicator_versions, indicator_instances=indicator_instances, store=STORE)
        except StrategyCompileError as error:
            detail = explain_pine_runtime_failure(version.source, error) if request.language == "pine" else str(error)
            raise HTTPException(status_code=422, detail=detail) from error
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        except (NameError, TypeError) as error:
            raise HTTPException(status_code=422, detail=f"Strategy runtime error: {error}") from error
        except FileNotFoundError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        STORE.save_backtest_bundle(version.strategy_id, version.id, bundle)
        return bundle.model_dump()

    @app.post("/api/indicators/calculate")
    def calculate_indicators(payload: CalculateIndicatorsRequest) -> dict:
        from .runtime_api import Bar
        from .strategy_runtime import compile_indicator
        
        bars = []
        for bar in payload.candles:
            timestamp = bar.get("timestamp") or bar.get("time")
            if not timestamp:
                continue
            bars.append(
                Bar(
                    timestamp=str(timestamp),
                    open=float(bar["open"]),
                    high=float(bar["high"]),
                    low=float(bar["low"]),
                    close=float(bar["close"]),
                    volume=float(bar.get("volume", 0.0))
                )
            )
            
        overlay_series = []
        for instance_id in payload.indicator_instance_ids:
            instance = STORE.get_indicator_instance(instance_id)
            if not instance or instance.engine != "local_pine_subset":
                continue
            if not instance.indicator_version_id:
                continue
            version = STORE.get_indicator_version(instance.indicator_version_id)
            if not version:
                continue
            try:
                compiled = compile_indicator(version)
                inputs = {
                    **version.default_inputs,
                    **instance.input_values
                }
                res = compiled.run(bars, inputs)
                for series in res.get("indicator_series", []):
                    overlay_series.append({
                        "id": f"{instance_id}-{series['id']}",
                        "label": f"{instance.display_name} ({series['label']})" if len(res.get("indicator_series", [])) > 1 else instance.display_name,
                        "color": series.get("color", "#2e6f95"),
                        "points": [
                            {"time": bar.get("timestamp") or bar.get("time"), "value": value}
                            for bar, value in zip(payload.candles, series["values"], strict=False)
                            if value is not None
                        ]
                    })
            except Exception as e:
                pass
                
        return {"overlay_indicator_series": overlay_series}

    @app.post("/api/backtests/compare")
    def create_compare_backtest(request: BacktestRequest) -> CompareBacktestResult:
        primary_version = STORE.get_strategy_version(request.strategy_version_id)
        if not primary_version:
            raise HTTPException(status_code=404, detail="Strategy version not found")
        primary_strategy = STORE.get_strategy(primary_version.strategy_id)
        if not primary_strategy:
            raise HTTPException(status_code=404, detail="Strategy not found")
        indicator_instances, indicator_versions = resolve_indicator_dependencies(request)
        try:
            primary_bundle = run_backtest(primary_version, request, indicator_versions=indicator_versions, indicator_instances=indicator_instances, store=STORE)
            STORE.save_backtest_bundle(primary_strategy.id, primary_version.id, primary_bundle)
            alternate_strategy, alternate_version, generated = ensure_alternate_for_version(
                primary_strategy,
                primary_version,
                force_generate=request.generate_alternate_if_missing,
            )
            alternate_request = request.model_copy(deep=True)
            alternate_request.strategy_version_id = alternate_version.id
            alternate_request.language = alternate_strategy.language
            alternate_bundle = run_backtest(alternate_version, alternate_request, indicator_versions=indicator_versions, indicator_instances=indicator_instances, store=STORE)
            STORE.save_backtest_bundle(alternate_strategy.id, alternate_version.id, alternate_bundle)
        except StrategyCompileError as error:
            detail = explain_pine_runtime_failure(primary_version.source, error) if request.language == "pine" else str(error)
            raise HTTPException(status_code=422, detail=detail) from error
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        except (NameError, TypeError) as error:
            raise HTTPException(status_code=422, detail=f"Strategy runtime error: {error}") from error
        return CompareBacktestResult(
            primary_bundle=primary_bundle,
            alternate_bundle=alternate_bundle,
            alternate_strategy=alternate_strategy,
            generated_alternate=generated,
            comparison=build_bundle_comparison(primary_bundle, alternate_bundle, primary_strategy.language, alternate_strategy.language),
        )

    @app.get("/api/backtests")
    def list_backtests(strategy_id: str | None = None, limit: int = 40) -> list[BacktestRunSummary]:
        return STORE.list_backtest_runs(strategy_id=strategy_id, limit=limit)

    @app.post("/api/backtests/import")
    async def import_backtest(
        file: UploadFile = File(...),
        strategy_version_id: str = Form(...),
        label: str | None = Form(None),
        symbol: str | None = Form(None),
        timeframe: str | None = Form(None),
        initial_capital: float = Form(1000000.0),
    ) -> dict:
        version = STORE.get_strategy_version(strategy_version_id)
        if not version:
            raise HTTPException(status_code=404, detail="Strategy version not found")
        strategy = STORE.get_strategy(version.strategy_id)
        if not strategy:
            raise HTTPException(status_code=404, detail="Strategy not found")
        content = await file.read()
        try:
            bundle = imported_backtest_bundle_from_upload(
                filename=file.filename or "imported-backtest",
                content=content,
                strategy_version=version,
                label=label,
                symbol=symbol,
                timeframe=timeframe,
                initial_capital=initial_capital,
            )
        except (UnicodeDecodeError, ValueError, KeyError) as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        STORE.save_backtest_bundle(strategy.id, version.id, bundle)
        return bundle.model_dump()

    @app.delete("/api/backtests/{run_id}")
    def delete_backtest(run_id: str) -> dict:
        if not STORE.delete_backtest_run(run_id):
            raise HTTPException(status_code=404, detail="Backtest run not found")
        return {"deleted": True, "run_id": run_id}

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

    @app.get("/api/backtests/{run_id}/export")
    def export_backtest(run_id: str, format: str = "json") -> Response:
        bundle = require_bundle(run_id)
        safe_id = "".join(char if char.isalnum() or char in {"-", "_"} else "-" for char in run_id)
        if format == "json":
            return Response(
                content=bundle_to_json_bytes(bundle),
                media_type="application/json",
                headers={"Content-Disposition": f'attachment; filename="algopine-backtest-{safe_id}.json"'},
            )
        if format == "csv":
            return Response(
                content=bundle_trades_to_csv_bytes(bundle),
                media_type="text/csv",
                headers={"Content-Disposition": f'attachment; filename="algopine-trades-{safe_id}.csv"'},
            )
        raise HTTPException(status_code=422, detail="Unsupported export format. Use json or csv.")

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

    @app.post("/api/datasets")
    def upload_dataset(file: UploadFile = File(...)) -> ChartDataset:
        import json
        from pathlib import Path
        bars = parse_tradingview_csv(file.file)
        if not bars:
            raise HTTPException(status_code=422, detail="No valid OHLC rows found in CSV")
        dataset_id = str(uuid.uuid4())
        datasets_dir = Path("/Users/sajal/Documents/AlgoPine/data/datasets")
        datasets_dir.mkdir(parents=True, exist_ok=True)
        file_path = datasets_dir / f"{dataset_id}.json"
        file_path.write_text(json.dumps(bars), encoding="utf-8")
        name = file.filename or dataset_id
        symbol_hint = name.replace(".csv", "").split("_")[0]
        return STORE.save_dataset(
            name=name,
            symbol_hint=symbol_hint,
            timeframe=detect_timeframe(bars),
            bar_count=len(bars),
            file_path=str(file_path),
            dataset_id=dataset_id,
        )

    @app.post("/api/datasets/yahoo")
    def create_yahoo_dataset(payload: YahooDatasetRequest) -> ChartDataset:
        import json
        from pathlib import Path
        try:
            bars = download_yahoo_finance_bars(payload.symbol, payload.period, payload.interval)
        except (RuntimeError, ValueError) as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        dataset_id = str(uuid.uuid4())
        datasets_dir = Path("/Users/sajal/Documents/AlgoPine/data/datasets")
        datasets_dir.mkdir(parents=True, exist_ok=True)
        file_path = datasets_dir / f"{dataset_id}.json"
        file_path.write_text(json.dumps(bars), encoding="utf-8")
        symbol = payload.symbol.strip().upper()
        name = payload.name or f"Yahoo {symbol} {payload.period} {payload.interval}"
        return STORE.save_dataset(
            name=name,
            symbol_hint=symbol,
            timeframe=detect_timeframe(bars),
            bar_count=len(bars),
            file_path=str(file_path),
            dataset_id=dataset_id,
        )

    @app.get("/api/datasets/yahoo/download")
    def download_yahoo_dataset(symbol: str, period: str = "max", interval: str = "1d") -> Response:
        import csv
        import io
        if interval not in {"1m", "5m", "15m", "30m", "1h", "1d"}:
            raise HTTPException(status_code=422, detail="Unsupported Yahoo interval.")
        try:
            bars = download_yahoo_finance_bars(symbol, period, interval)
        except (RuntimeError, ValueError) as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        output = io.StringIO()
        writer = csv.DictWriter(output, fieldnames=["timestamp", "open", "high", "low", "close", "volume"])
        writer.writeheader()
        for bar in bars:
            writer.writerow({field: bar.get(field, "") for field in writer.fieldnames})
        safe_symbol = "".join(char if char.isalnum() or char in {"-", "_", "."} else "-" for char in symbol.strip().upper()) or "SYMBOL"
        safe_period = "".join(char if char.isalnum() or char in {"-", "_"} else "-" for char in period)
        safe_interval = "".join(char if char.isalnum() or char in {"-", "_"} else "-" for char in interval)
        return Response(
            content=output.getvalue().encode("utf-8"),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="yahoo-ohlcv-{safe_symbol}-{safe_period}-{safe_interval}.csv"'},
        )

    @app.get("/api/dhan/data/credentials")
    def get_dhan_data_credentials() -> DhanDataApiCredentialsStatus:
        return get_dhan_data_credentials_status()

    @app.get("/api/dhan/data/resolve")
    def resolve_dhan_data_symbol(symbol: str, exchange_segment: str = "NSE_EQ", instrument: str = "EQUITY") -> dict:
        try:
            security_id = resolve_dhan_security_id(symbol, exchange_segment=exchange_segment, instrument=instrument)
        except (RuntimeError, ValueError) as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        return {
            "symbol": symbol,
            "security_id": security_id,
            "exchange_segment": exchange_segment,
            "instrument": instrument,
        }

    @app.put("/api/dhan/data/credentials")
    def put_dhan_data_credentials(payload: DhanDataApiCredentialsPayload) -> DhanDataApiCredentialsStatus:
        try:
            return save_dhan_data_credentials(access_token=payload.access_token, client_id=payload.client_id)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    @app.delete("/api/dhan/data/credentials")
    def delete_dhan_data_credentials() -> DhanDataApiCredentialsStatus:
        return clear_dhan_data_credentials()

    @app.post("/api/datasets/dhan")
    def create_dhan_dataset(payload: DhanDatasetRequest) -> ChartDataset:
        import json
        from pathlib import Path
        try:
            bars = download_dhan_data_api_bars(
                security_id=payload.security_id,
                exchange_segment=payload.exchange_segment,
                instrument=payload.instrument,
                interval=payload.interval,
                from_date=payload.from_date,
                to_date=payload.to_date,
                oi=payload.oi,
                access_token=payload.access_token,
                client_id=payload.client_id,
                use_saved_credentials=payload.use_saved_credentials,
            )
        except (RuntimeError, ValueError) as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        dataset_id = str(uuid.uuid4())
        datasets_dir = Path("/Users/sajal/Documents/AlgoPine/data/datasets")
        datasets_dir.mkdir(parents=True, exist_ok=True)
        file_path = datasets_dir / f"{dataset_id}.json"
        file_path.write_text(json.dumps(bars), encoding="utf-8")
        security = payload.security_id.strip().upper()
        name = payload.name or f"Dhan {security} {payload.interval} {payload.from_date.isoformat()} to {payload.to_date.isoformat()}"
        return STORE.save_dataset(
            name=name,
            symbol_hint=security,
            timeframe=detect_timeframe(bars),
            bar_count=len(bars),
            file_path=str(file_path),
            dataset_id=dataset_id,
        )

    @app.get("/api/datasets/dhan/download")
    def download_dhan_dataset(
        security_id: str,
        exchange_segment: str = "NSE_EQ",
        instrument: str = "EQUITY",
        interval: str = "1d",
        from_date: date | None = None,
        to_date: date | None = None,
        oi: bool = False,
        expiry_date: date | None = None,
        strike_prices: str | None = None,
        option_type: str = "Both",
    ) -> Response:
        import csv
        import io
        import zipfile
        from .market_data import find_matching_dhan_options

        if not from_date or not to_date:
            raise HTTPException(status_code=422, detail="from_date and to_date are required.")

        is_options = instrument in ("OPTIDX", "OPTSTK")
        has_option_params = bool(expiry_date or strike_prices)

        if is_options:
            contracts = []
            if expiry_date:
                strikes = None
                if strike_prices:
                    try:
                        strikes = [float(s.strip()) for s in strike_prices.split(",") if s.strip()]
                    except ValueError as error:
                        raise HTTPException(status_code=422, detail=f"Invalid strike prices format. Must be comma-separated numbers: {error}")
                
                opt_types = ["CE", "PE"] if option_type == "Both" else [option_type]
                try:
                    contracts = find_matching_dhan_options(
                        underlying=security_id,
                        exchange_segment=exchange_segment,
                        instrument=instrument,
                        expiry_date=expiry_date,
                        strike_prices=strikes,
                        option_types=opt_types,
                    )
                except Exception:
                    pass

            if contracts:
                output = io.BytesIO()
                successes = []
                failures = []

                with zipfile.ZipFile(output, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
                    for contract in contracts:
                        trading_symbol = contract.get("SEM_TRADING_SYMBOL") or ""
                        sec_id = contract.get("SEM_SMST_SECURITY_ID") or ""
                        if not trading_symbol or not sec_id:
                            continue
                        try:
                            bars = download_dhan_data_api_bars(
                                security_id=sec_id,
                                exchange_segment=exchange_segment,
                                instrument=instrument,
                                interval=interval,
                                from_date=from_date,
                                to_date=to_date,
                                oi=oi,
                                use_saved_credentials=True,
                            )
                            archive.writestr(f"{_safe_download_token(trading_symbol)}.csv", _bars_to_csv_text(bars))
                            successes.append({"symbol": trading_symbol, "rows": len(bars)})
                        except (RuntimeError, ValueError) as error:
                            failures.append({"symbol": trading_symbol, "error": str(error)})
                    
                    if not successes:
                        raise HTTPException(status_code=422, detail=f"Failed to download any option contracts. Errors: {failures}")

                    manifest = {
                        "underlying": security_id,
                        "exchange_segment": exchange_segment,
                        "instrument": instrument,
                        "interval": interval,
                        "from_date": from_date.isoformat(),
                        "to_date": to_date.isoformat(),
                        "expiry_date": expiry_date.isoformat() if expiry_date else None,
                        "strike_prices": strikes,
                        "option_type": option_type,
                        "contracts_matched": len(contracts),
                        "contracts_downloaded": len(successes),
                        "contracts_failed": len(failures),
                        "successes": successes,
                        "failures": failures,
                    }
                    import json
                    archive.writestr("manifest.json", json.dumps(manifest, indent=2))
                    
                    if failures:
                        failures_io = io.StringIO()
                        writer = csv.DictWriter(failures_io, fieldnames=["symbol", "error"])
                        writer.writeheader()
                        for failure in failures:
                            writer.writerow(failure)
                        archive.writestr("failed_symbols.csv", failures_io.getvalue())

                output.seek(0)
                safe_symbol = _safe_download_token(security_id)
                safe_interval = "".join(char if char.isalnum() or char in {"-", "_"} else "-" for char in interval)
                expiry_str = f"-exp-{expiry_date.isoformat()}" if expiry_date else ""
                filename = f"dhan-options-{safe_symbol}{expiry_str}-{safe_interval}.zip"
                return Response(
                    content=output.getvalue(),
                    media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'},
                )
            
            else:
                effective_strike_prices = strike_prices or "ATM"
                strikes = [s.strip() for s in effective_strike_prices.split(",") if s.strip()]
                opt_types = ["CE", "PE"] if option_type == "Both" else [option_type]

                from .market_data import resolve_dhan_security_id, download_dhan_rolling_option_bars
                underlying_id = None
                if security_id.isdigit():
                    underlying_id = security_id
                else:
                    try:
                        underlying_id = resolve_dhan_security_id(security_id, exchange_segment="IDX_I", instrument="INDEX")
                    except Exception:
                        try:
                            underlying_id = resolve_dhan_security_id(security_id, exchange_segment="NSE_EQ", instrument="EQUITY")
                        except Exception as e:
                            raise HTTPException(status_code=422, detail=f"Could not resolve underlying symbol '{security_id}': {e}")

                output = io.BytesIO()
                successes = []
                failures = []

                with zipfile.ZipFile(output, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
                    for strike in strikes:
                        for opt_type in opt_types:
                            trading_symbol = f"{security_id}_{strike}_{opt_type}"
                            try:
                                bars = download_dhan_rolling_option_bars(
                                    underlying_id=underlying_id,
                                    interval=interval,
                                    strike=strike,
                                    option_type=opt_type,
                                    from_date=from_date,
                                    to_date=to_date,
                                    use_saved_credentials=True,
                                )
                                archive.writestr(f"{_safe_download_token(trading_symbol)}.csv", _bars_to_csv_text(bars))
                                successes.append({"symbol": trading_symbol, "rows": len(bars)})
                            except Exception as error:
                                failures.append({"symbol": trading_symbol, "error": str(error)})
                    
                    if not successes:
                        raise HTTPException(status_code=422, detail=f"Failed to download any rolling options. Errors: {failures}")

                    manifest = {
                        "underlying": security_id,
                        "exchange_segment": exchange_segment,
                        "instrument": instrument,
                        "interval": interval,
                        "from_date": from_date.isoformat(),
                        "to_date": to_date.isoformat(),
                        "strike_prices": strikes,
                        "option_type": option_type,
                        "contracts_downloaded": len(successes),
                        "contracts_failed": len(failures),
                        "successes": successes,
                        "failures": failures,
                    }
                    import json
                    archive.writestr("manifest.json", json.dumps(manifest, indent=2))
                    
                    if failures:
                        failures_io = io.StringIO()
                        writer = csv.DictWriter(failures_io, fieldnames=["symbol", "error"])
                        writer.writeheader()
                        for failure in failures:
                            writer.writerow(failure)
                        archive.writestr("failed_symbols.csv", failures_io.getvalue())

                output.seek(0)
                safe_symbol = _safe_download_token(security_id)
                safe_interval = "".join(char if char.isalnum() or char in {"-", "_"} else "-" for char in interval)
                filename = f"dhan-options-{safe_symbol}-rolling-{safe_interval}.zip"
                return Response(
                    content=output.getvalue(),
                    media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'},
                )


        else:
            try:
                bars = download_dhan_data_api_bars(
                    security_id=security_id,
                    exchange_segment=exchange_segment,
                    instrument=instrument,
                    interval=interval,
                    from_date=from_date,
                    to_date=to_date,
                    oi=oi,
                    use_saved_credentials=True,
                )
            except (RuntimeError, ValueError) as error:
                raise HTTPException(status_code=422, detail=str(error)) from error
            output = _bars_to_csv_text(bars)
            safe_security = _safe_download_token(security_id)
            safe_interval = "".join(char if char.isalnum() or char in {"-", "_"} else "-" for char in interval)
            return Response(
                content=output.encode("utf-8"),
                media_type="text/csv",
                headers={"Content-Disposition": f'attachment; filename="dhan-ohlcv-{safe_security}-{safe_interval}.csv"'},
            )

    @app.get("/api/datasets")
    def list_datasets() -> list[ChartDataset]:
        return STORE.list_datasets()

    @app.get("/api/datasets/{dataset_id}")
    def get_dataset(dataset_id: str) -> ChartDataset:
        dataset = STORE.get_dataset(dataset_id)
        if not dataset:
            raise HTTPException(status_code=404, detail="Dataset not found")
        return dataset

    @app.delete("/api/datasets/{dataset_id}")
    def delete_dataset(dataset_id: str) -> dict:
        if not STORE.delete_dataset(dataset_id):
            raise HTTPException(status_code=404, detail="Dataset not found")
        return {"deleted": True, "dataset_id": dataset_id}

    @app.get("/api/instruments")
    def get_instruments(segment: str, query: str = "") -> list[InstrumentSummary]:
        return list_instruments(segment.upper(), query)

    @app.get("/api/options/chain")
    def get_option_chain(underlying: str, expiry_selector: str = "current_week") -> dict:
        return get_option_chain_snapshot(underlying, expiry_selector)

    @app.post("/api/dhan/trades/performance")
    def get_dhan_trade_performance(payload: DhanTradeFetchPayload) -> dict:
        try:
            return collect_dhan_trade_performance(payload)
        except DhanTradeCollectorError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    @app.post("/api/dhan/trades/compare")
    async def compare_dhan_trades(
        dhan_trades_json: str = Form(...),
        files: list[UploadFile] = File(...),
        start_date: str = Form("2026-06-01"),
        end_date: str = Form(None),
        date_tolerance: int = Form(0),
        capital_limit: float = Form(25000.0)
    ) -> dict:
        import json
        from .dhan_trades import compare_dhan_with_tv_data
        try:
            dhan_trades = json.loads(dhan_trades_json)
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Invalid dhan_trades_json: {e}")
            
        tv_files = []
        for file in files:
            try:
                contents = (await file.read()).decode("utf-8", errors="ignore")
                tv_files.append({
                    "filename": file.filename,
                    "contents": contents
                })
            except Exception as e:
                continue
                
        try:
            result = compare_dhan_with_tv_data(
                dhan_trades=dhan_trades,
                tv_files=tv_files,
                start_date_str=start_date,
                end_date_str=end_date,
                date_tolerance=date_tolerance,
                capital_limit=capital_limit
            )
            return result
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Comparison failed: {e}")

    @app.post("/api/dhan/trades/compare_internal")
    def compare_dhan_trades_internal(
        dhan_trades_json: str = Form(...),
        start_date: str = Form("2026-06-01"),
        end_date: str = Form(None),
        date_tolerance: int = Form(0),
        capital_limit: float = Form(25000.0)
    ) -> dict:
        import json
        from .dhan_trades import compare_dhan_with_tv_internal
        try:
            dhan_trades = json.loads(dhan_trades_json)
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Invalid dhan_trades_json: {e}")
            
        try:
            result = compare_dhan_with_tv_internal(
                dhan_trades=dhan_trades,
                start_date_str=start_date,
                end_date_str=end_date,
                date_tolerance=date_tolerance,
                capital_limit=capital_limit
            )
            return result
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Internal comparison failed: {e}")

    @app.post("/api/kotak/trades/performance")
    def get_kotak_trade_performance(payload: KotakTradeFetchPayload) -> dict:
        try:
            return collect_kotak_trade_performance(payload)
        except KotakTradeCollectorError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    @app.post("/api/kotak/trades/import")
    def import_kotak_trades(client_id: str = Form(...), files: list[UploadFile] = File(...)) -> dict:
        from algopine_platform.kotak_trades import parse_kotak_csv, save_imported_kotak_trades
        total_added = 0
        errors = []
        all_parsed = []
        for file in files:
            try:
                content = file.file.read().decode("utf-8", errors="ignore")
                parsed = parse_kotak_csv(content, client_id)
                added = save_imported_kotak_trades(client_id, parsed)
                total_added += added
                all_parsed.extend(parsed)
            except Exception as e:
                errors.append(f"File {file.filename} failed: {str(e)}")
                
        if errors and total_added == 0:
            raise HTTPException(status_code=400, detail="; ".join(errors))
            
        min_date = None
        max_date = None
        for trade in all_parsed:
            ex_tm = trade.get("exchange_time")
            if ex_tm:
                date_str = ex_tm.split()[0]
                if min_date is None or date_str < min_date:
                    min_date = date_str
                if max_date is None or date_str > max_date:
                    max_date = date_str
            
        return {
            "status": "success",
            "added_trades": total_added,
            "min_date": min_date,
            "max_date": max_date,
            "warnings": errors
        }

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

    def ensure_alternate_for_version(
        primary_strategy: StrategyRecord,
        primary_version,
        *,
        force_generate: bool,
    ):
        if primary_version is None:
            raise HTTPException(status_code=404, detail="Primary strategy version not found")
        target_language = alternate_language(primary_strategy.language)
        alternate_strategy = STORE.get_strategy_pair(primary_strategy.id, target_language=target_language)
        generated = False
        if not alternate_strategy and not force_generate:
            raise HTTPException(status_code=422, detail="No alternate strategy version is available for comparison.")
        if not alternate_strategy:
            converted = convert_strategy_source(primary_version.source, primary_strategy.language, primary_strategy.name)
            alternate_strategy = STORE.create_strategy(
                name=ensure_alternate_name(primary_strategy, converted.language),
                description=converted.description,
                language=converted.language,
                family_id=primary_strategy.family_id or primary_strategy.id,
                paired_strategy_id=primary_strategy.id,
                auto_generated=True,
            )
            STORE.link_strategy_pair(primary_strategy.id, alternate_strategy.id)
            alternate_analysis = analyze_strategy_source_for_language(converted.language, converted.source)
            alternate_version = STORE.create_strategy_version(
                strategy_id=alternate_strategy.id,
                source=converted.source,
                input_schema=alternate_analysis["input_schema"],
                default_inputs=alternate_analysis["defaults"],
                strategy_engine=alternate_analysis["strategy_engine"],
                source_class=alternate_analysis["source_class"],
                pine_runnable=alternate_analysis["pine_runnable"],
                python_runnable=alternate_analysis["python_runnable"],
                tradingview_runnable=alternate_analysis["tradingview_runnable"],
                preferred_engine=alternate_analysis["preferred_engine"],
                compatibility_issues=alternate_analysis["compatibility_issues"],
            )
            generated = True
            return STORE.get_strategy(alternate_strategy.id), alternate_version, generated
        latest_alternate_version = STORE.get_latest_strategy_version(alternate_strategy.id)
        try:
            converted = convert_strategy_source(primary_version.source, primary_strategy.language, primary_strategy.name)
            if not latest_alternate_version or latest_alternate_version.source_hash != sha256(converted.source.encode("utf-8")).hexdigest():
                alternate_analysis = analyze_strategy_source_for_language(converted.language, converted.source)
                latest_alternate_version = STORE.create_strategy_version(
                    strategy_id=alternate_strategy.id,
                    source=converted.source,
                    input_schema=alternate_analysis["input_schema"],
                    default_inputs=alternate_analysis["defaults"],
                    strategy_engine=alternate_analysis["strategy_engine"],
                    source_class=alternate_analysis["source_class"],
                    pine_runnable=alternate_analysis["pine_runnable"],
                    python_runnable=alternate_analysis["python_runnable"],
                    tradingview_runnable=alternate_analysis["tradingview_runnable"],
                    preferred_engine=alternate_analysis["preferred_engine"],
                    compatibility_issues=alternate_analysis["compatibility_issues"],
                )
                generated = True
        except StrategyCompileError:
            # Primary strategy uses advanced constructs that cannot be auto-converted.
            # If an alternate with a valid version already exists, use it as-is.
            if not latest_alternate_version:
                raise
        return alternate_strategy, latest_alternate_version, generated

    def analyze_strategy_source_for_language(language: str, source: str) -> dict:
        if language == "pine":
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
        wrapped_pine_source = unwrap_generated_pine_python_wrapper(source)
        if wrapped_pine_source is not None:
            analysis = analyze_pine_source(wrapped_pine_source)
            return {
                "input_schema": [field.model_dump() for field in analysis.input_schema],
                "defaults": analysis.defaults,
                "strategy_engine": "local_python_native" if analysis.source_class != "remote_only" else "tradingview_remote",
                "source_class": analysis.source_class,
                "pine_runnable": analysis.pine_runnable,
                "python_runnable": analysis.python_runnable,
                "tradingview_runnable": analysis.tradingview_runnable,
                "preferred_engine": "local_python_native" if analysis.source_class != "remote_only" else "tradingview_remote",
                "compatibility_issues": analysis.compatibility_issues,
            }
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

    def resolve_indicator_dependencies(request: BacktestRequest):
        indicator_instances = []
        indicator_versions = []
        seen_version_ids: set[str] = set()
        for instance_id in request.indicator_instance_ids:
            instance = STORE.get_indicator_instance(instance_id)
            if not instance:
                raise HTTPException(status_code=404, detail=f"Indicator instance not found: {instance_id}")
            indicator_instances.append(instance)
            if instance.engine == "local_pine_subset" and instance.indicator_version_id:
                if instance.indicator_version_id in seen_version_ids:
                    continue
                version = STORE.get_indicator_version(instance.indicator_version_id)
                if not version:
                    raise HTTPException(status_code=404, detail=f"Indicator version not found: {instance.indicator_version_id}")
                indicator_versions.append(version)
                seen_version_ids.add(instance.indicator_version_id)
        for version_id in request.indicator_version_ids:
            if version_id in seen_version_ids:
                continue
            indicator_version = STORE.get_indicator_version(version_id)
            if not indicator_version:
                raise HTTPException(status_code=404, detail=f"Indicator version not found: {version_id}")
            indicator_versions.append(indicator_version)
            seen_version_ids.add(version_id)
        return indicator_instances, indicator_versions

    def build_bundle_comparison(primary_bundle, alternate_bundle, primary_language: str, alternate_language_value: str) -> dict:
        primary_metrics = primary_bundle.headline_metrics
        alternate_metrics = alternate_bundle.headline_metrics
        keys = sorted(set(primary_metrics) | set(alternate_metrics))
        headline = {}
        for key in keys:
            primary_value = primary_metrics.get(key)
            alternate_value = alternate_metrics.get(key)
            delta = None
            if isinstance(primary_value, (int, float)) and isinstance(alternate_value, (int, float)):
                delta = round(float(alternate_value) - float(primary_value), 4)
            headline[key] = {
                primary_language: primary_value,
                alternate_language_value: alternate_value,
                "delta": delta,
            }
        return {"headline_metrics": headline}

    def parse_tradingview_watchlist_txt(content: str) -> tuple[str, list[str]]:
        """Parse a TradingView .txt watchlist export.

        Returns (section_name, list_of_symbols).
        TradingView format:
            ###SECTION_NAME
            NSE:RELIANCE
            NSE:TCS
            ...
        """
        lines = content.strip().splitlines()
        section_name = "Imported Watchlist"
        symbols: list[str] = []
        for line in lines:
            stripped = line.strip()
            if not stripped:
                continue
            if stripped.startswith("###"):
                section_name = stripped.lstrip("#").strip() or section_name
                continue
            if stripped.startswith("#"):
                continue
            # Strip exchange prefix: "NSE:RELIANCE" -> "RELIANCE"
            if ":" in stripped:
                parts = stripped.split(":", 1)
                exchange = parts[0].strip().upper()
                raw_symbol = parts[1].strip().upper()
            else:
                exchange = ""
                raw_symbol = stripped.upper()
            if not raw_symbol:
                continue
            # Add .NS suffix for NSE symbols (yfinance convention)
            if exchange in ("", "NSE") and not raw_symbol.startswith("^") and "." not in raw_symbol:
                raw_symbol = f"{raw_symbol}.NS"
            elif exchange == "BSE" and "." not in raw_symbol:
                raw_symbol = f"{raw_symbol}.BO"
            symbols.append(raw_symbol)
        return section_name, symbols

    @app.get("/api/watchlists")
    def list_watchlists() -> list[dict]:
        return [wl.model_dump(mode="json") for wl in STORE.list_watchlists()]

    @app.post("/api/watchlists")
    def create_watchlist_endpoint(payload: CreateWatchlistPayload) -> dict:
        record = STORE.create_watchlist(
            name=payload.name,
            symbols=payload.symbols,
            source="manual",
        )
        return record.model_dump(mode="json")

    @app.get("/api/watchlists/{watchlist_id}")
    def get_watchlist_endpoint(watchlist_id: str) -> dict:
        record = STORE.get_watchlist(watchlist_id)
        if not record:
            raise HTTPException(status_code=404, detail="Watchlist not found")
        return record.model_dump(mode="json")

    @app.put("/api/watchlists/{watchlist_id}")
    def update_watchlist_endpoint(watchlist_id: str, payload: UpdateWatchlistPayload) -> dict:
        record = STORE.update_watchlist(
            watchlist_id,
            name=payload.name,
            symbols=payload.symbols,
        )
        if not record:
            raise HTTPException(status_code=404, detail="Watchlist not found")
        return record.model_dump(mode="json")

    @app.delete("/api/watchlists/{watchlist_id}")
    def delete_watchlist_endpoint(watchlist_id: str) -> dict:
        if not STORE.delete_watchlist(watchlist_id):
            raise HTTPException(status_code=404, detail="Watchlist not found")
        return {"deleted": True, "watchlist_id": watchlist_id}

    @app.post("/api/watchlists/import")
    async def import_watchlist(file: UploadFile = File(...), name: str | None = Form(None)) -> dict:
        content = (await file.read()).decode("utf-8")
        section_name, symbols = parse_tradingview_watchlist_txt(content)
        watchlist_name = name or section_name or (file.filename or "Imported").replace(".txt", "")
        record = STORE.create_watchlist(
            name=watchlist_name,
            symbols=symbols,
            source="tradingview_import",
        )
        return record.model_dump(mode="json")

    @app.get("/api/watchlists/{watchlist_id}/quotes")
    def get_watchlist_quotes(watchlist_id: str) -> list[dict]:
        record = STORE.get_watchlist(watchlist_id)
        if not record:
            raise HTTPException(status_code=404, detail="Watchlist not found")
        from .market_data import fetch_quotes
        return fetch_quotes(record.symbols)

    @app.get("/api/watchlists/{watchlist_id}/dhan/download")
    def download_dhan_watchlist_dataset(
        watchlist_id: str,
        exchange_segment: str = "NSE_EQ",
        instrument: str = "EQUITY",
        interval: str = "1d",
        from_date: date | None = None,
        to_date: date | None = None,
        oi: bool = False,
    ) -> Response:
        import csv
        import io
        import json
        import zipfile

        record = STORE.get_watchlist(watchlist_id)
        if not record:
            raise HTTPException(status_code=404, detail="Watchlist not found")
        if not from_date or not to_date:
            raise HTTPException(status_code=422, detail="from_date and to_date are required.")
        output = io.BytesIO()
        successes: list[dict] = []
        failures: list[dict] = []
        with zipfile.ZipFile(output, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
            for raw_symbol in record.symbols:
                symbol = _dhan_download_symbol(raw_symbol)
                try:
                    bars = download_dhan_data_api_bars(
                        security_id=symbol,
                        exchange_segment=exchange_segment,
                        instrument=instrument,
                        interval=interval,
                        from_date=from_date,
                        to_date=to_date,
                        oi=oi,
                        use_saved_credentials=True,
                    )
                except (RuntimeError, ValueError) as error:
                    failures.append({"symbol": raw_symbol, "resolved_input": symbol, "error": str(error)})
                    continue
                archive.writestr(f"{_safe_download_token(symbol)}.csv", _bars_to_csv_text(bars))
                successes.append({"symbol": raw_symbol, "resolved_input": symbol, "rows": len(bars)})
            manifest = {
                "watchlist_id": watchlist_id,
                "watchlist_name": record.name,
                "exchange_segment": exchange_segment,
                "instrument": instrument,
                "interval": interval,
                "from_date": from_date.isoformat(),
                "to_date": to_date.isoformat(),
                "symbols_requested": len(record.symbols),
                "symbols_downloaded": len(successes),
                "symbols_failed": len(failures),
                "successes": successes,
                "failures": failures,
            }
            archive.writestr("manifest.json", json.dumps(manifest, indent=2))
            if failures:
                failures_io = io.StringIO()
                writer = csv.DictWriter(failures_io, fieldnames=["symbol", "resolved_input", "error"])
                writer.writeheader()
                for failure in failures:
                    writer.writerow(failure)
                archive.writestr("failed_symbols.csv", failures_io.getvalue())
        if not successes:
            detail = failures[0]["error"] if failures else "watchlist is empty"
            raise HTTPException(status_code=422, detail=f"No symbols downloaded. First failure: {detail}")
        safe_name = _safe_download_token(record.name or "watchlist")
        return Response(
            content=output.getvalue(),
            media_type="application/zip",
            headers={
                "Content-Disposition": (
                    f'attachment; filename="dhan-watchlist-ohlcv-{safe_name}-{interval}-'
                    f'{from_date.isoformat()}-to-{to_date.isoformat()}.zip"'
                )
            },
        )

    def _bars_to_csv_text(bars: list[dict]) -> str:
        import csv
        import io

        output = io.StringIO()
        writer = csv.DictWriter(output, fieldnames=["timestamp", "open", "high", "low", "close", "volume"])
        writer.writeheader()
        for bar in bars:
            writer.writerow({field: bar.get(field, "") for field in writer.fieldnames})
        return output.getvalue()

    def _dhan_download_symbol(raw_symbol: str) -> str:
        symbol = str(raw_symbol).strip().upper()
        if ":" in symbol:
            symbol = symbol.split(":", 1)[1].strip()
        if symbol.endswith(".NS") or symbol.endswith(".BO"):
            symbol = symbol[:-3]
        return symbol

    def _safe_download_token(value: str) -> str:
        return "".join(char if char.isalnum() or char in {"-", "_", "."} else "-" for char in str(value).strip().upper()) or "SYMBOL"

    return app
