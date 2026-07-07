from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session
import uvicorn

from .config import get_settings
from .db import get_db, init_db
from .schemas import (
    CandidateApprovalRequest,
    CandidateResponse,
    ChartInkWebhookPayload,
    ConnectorHealthResponse,
    KillSwitchRequest,
    KillSwitchResponse,
    PositionResponse,
    TradingViewAlertPayload,
    TradingViewExecutionResponse,
    WatchlistSyncResponse,
)
from .services.candidates import approve_candidate, list_candidates, upsert_chartink_candidate
from .services.connectors import connector_health, export_watchlists, set_kill_switch
from .services.execution import process_tradingview_alert


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="Swing Autopilot", version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.frontend_origin],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.post("/webhooks/chartink", response_model=CandidateResponse)
    def chartink_webhook(payload: ChartInkWebhookPayload, db: Session = Depends(get_db)) -> CandidateResponse:
        if settings.chartink_webhook_secret and payload.secret != settings.chartink_webhook_secret:
            raise HTTPException(status_code=403, detail="Invalid ChartInk webhook secret")
        candidate = upsert_chartink_candidate(db, payload)
        db.commit()
        db.refresh(candidate)
        return CandidateResponse.model_validate(candidate)

    @app.post("/webhooks/tradingview", response_model=TradingViewExecutionResponse)
    def tradingview_webhook(payload: TradingViewAlertPayload, db: Session = Depends(get_db)) -> TradingViewExecutionResponse:
        if settings.tradingview_webhook_secret and payload.secret != settings.tradingview_webhook_secret:
            raise HTTPException(status_code=403, detail="Invalid TradingView webhook secret")
        response = process_tradingview_alert(db, payload, settings)
        db.commit()
        return response

    @app.get("/api/candidates", response_model=list[CandidateResponse])
    def get_candidates(db: Session = Depends(get_db)) -> list[CandidateResponse]:
        return [CandidateResponse.model_validate(candidate) for candidate in list_candidates(db)]

    @app.post("/api/candidates/{candidate_id}/approve", response_model=CandidateResponse)
    def approve(candidate_id: int, payload: CandidateApprovalRequest, db: Session = Depends(get_db)) -> CandidateResponse:
        try:
            candidate = approve_candidate(db, candidate_id, payload)
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        db.commit()
        db.refresh(candidate)
        return CandidateResponse.model_validate(candidate)

    @app.post("/api/watchlists/sync", response_model=WatchlistSyncResponse)
    def sync_watchlists(db: Session = Depends(get_db)) -> WatchlistSyncResponse:
        response = export_watchlists(db)
        db.commit()
        return response

    @app.get("/api/positions", response_model=list[PositionResponse])
    def get_positions(db: Session = Depends(get_db)) -> list[PositionResponse]:
        from sqlalchemy import select

        from .models import Position

        positions = list(db.scalars(select(Position).order_by(Position.updated_at.desc())))
        return [PositionResponse.model_validate(position) for position in positions]

    @app.post("/api/kill-switch", response_model=KillSwitchResponse)
    def toggle_kill_switch(payload: KillSwitchRequest, db: Session = Depends(get_db)) -> KillSwitchResponse:
        enabled = set_kill_switch(db, payload.enabled)
        db.commit()
        return KillSwitchResponse(enabled=enabled)

    @app.get("/api/connectors/health", response_model=ConnectorHealthResponse)
    def get_connectors_health(db: Session = Depends(get_db)) -> ConnectorHealthResponse:
        return connector_health(db, settings)

    return app


app = create_app()


def run() -> None:
    settings = get_settings()
    uvicorn.run("backend.app:app", host=settings.app_host, port=settings.app_port, reload=False)


if __name__ == "__main__":
    run()
