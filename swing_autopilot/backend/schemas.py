from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from .models import CandidateStatus, PositionStatus, Track


class CandidateApprovalRequest(BaseModel):
    fundamentals_ok: bool = True
    peer_pe_ok: bool = True
    story_ok: bool = True
    manual_approval: bool = True
    notes: str | None = None


class CandidateResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    setup_id: str
    symbol: str
    company_name: str | None
    track: Track
    status: CandidateStatus
    source_scan: str | None
    sector: str | None
    score: float
    fundamentals_ok: bool
    peer_pe_ok: bool
    story_ok: bool
    manual_approval: bool
    watchlist_name: str | None
    ipo_listing_date: str | None
    ipo_age_months: int | None
    is_mainboard_ipo: bool | None
    breakout_level: float | None
    stop_level: float | None
    relative_strength: float | None
    sector_strength: float | None
    high_52w_ratio: float | None
    notes: str | None
    created_at: datetime
    updated_at: datetime
    approved_at: datetime | None
    watchlist_synced_at: datetime | None


class PositionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    candidate_id: int | None
    setup_id: str
    symbol: str
    track: Track
    status: PositionStatus
    quantity: float | None
    entry_price: float | None
    stop_price: float | None
    trail_state: str | None
    last_action: str
    opened_at: datetime
    updated_at: datetime
    closed_at: datetime | None


class ChartInkWebhookPayload(BaseModel):
    secret: str
    track: Track
    symbol: str
    setup_id: str
    scan_name: str
    source_url: str | None = None
    company_name: str | None = None
    sector: str | None = None
    breakout_level: float | None = None
    stop_level: float | None = None
    relative_strength: float | None = None
    sector_strength: float | None = None
    high_52w_ratio: float | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


class TradingViewAlertPayload(BaseModel):
    secret: str
    track: Track
    symbol: str
    action: str
    setup_id: str
    entry_price: float | None = None
    stop_price: float | None = None
    trail_state: str | None = None
    timestamp: str
    checksum: str
    quantity: float | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


class KillSwitchRequest(BaseModel):
    enabled: bool


class KillSwitchResponse(BaseModel):
    enabled: bool


class ConnectorStatus(BaseModel):
    name: str
    healthy: bool
    detail: str


class ConnectorHealthResponse(BaseModel):
    connectors: list[ConnectorStatus]
    paper_trading: bool
    kill_switch_enabled: bool


class WatchlistSyncResponse(BaseModel):
    watchlists: dict[str, list[str]]
    fallback_symbol_alerts: bool
    exported_at: str


class TradingViewExecutionResponse(BaseModel):
    status: str
    forwarded: bool
    reason: str | None = None
    event_id: int | None = None
    position_id: int | None = None

