from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import Boolean, DateTime, Enum, Float, ForeignKey, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from .db import Base


class Track(StrEnum):
    LEADERS_52WH = "leaders_52wh"
    RECENT_IPO = "recent_ipo"


class CandidateStatus(StrEnum):
    DETECTED = "detected"
    ENRICHED = "enriched"
    REVIEW_READY = "review_ready"
    APPROVED = "approved"
    REJECTED = "rejected"
    WATCHLISTED = "watchlisted"
    ENTRY_TRIGGERED = "entry_triggered"
    OPEN = "open"
    TRAIL_ALERTED = "trail_alerted"
    EXITED = "exited"


class PositionStatus(StrEnum):
    OPEN = "open"
    CLOSED = "closed"


class AlertSource(StrEnum):
    CHARTINK = "chartink"
    TRADINGVIEW = "tradingview"


class AlertProcessingStatus(StrEnum):
    RECEIVED = "received"
    SKIPPED = "skipped"
    EXECUTED = "executed"
    REJECTED = "rejected"


class Candidate(Base):
    __tablename__ = "candidates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    setup_id: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    symbol: Mapped[str] = mapped_column(String(32), index=True)
    company_name: Mapped[str | None] = mapped_column(String(200))
    track: Mapped[Track] = mapped_column(Enum(Track), index=True)
    status: Mapped[CandidateStatus] = mapped_column(Enum(CandidateStatus), default=CandidateStatus.DETECTED, index=True)
    source_scan: Mapped[str | None] = mapped_column(String(200))
    sector: Mapped[str | None] = mapped_column(String(120))
    chartink_url: Mapped[str | None] = mapped_column(String(500))
    screener_url: Mapped[str | None] = mapped_column(String(500))
    chittorgarh_url: Mapped[str | None] = mapped_column(String(500))
    score: Mapped[float] = mapped_column(Float, default=0.0)
    fundamentals_ok: Mapped[bool] = mapped_column(Boolean, default=False)
    peer_pe_ok: Mapped[bool] = mapped_column(Boolean, default=False)
    story_ok: Mapped[bool] = mapped_column(Boolean, default=False)
    manual_approval: Mapped[bool] = mapped_column(Boolean, default=False)
    watchlist_name: Mapped[str | None] = mapped_column(String(80))
    ipo_listing_date: Mapped[str | None] = mapped_column(String(20))
    ipo_age_months: Mapped[int | None] = mapped_column(Integer)
    is_mainboard_ipo: Mapped[bool | None] = mapped_column(Boolean)
    breakout_level: Mapped[float | None] = mapped_column(Float)
    stop_level: Mapped[float | None] = mapped_column(Float)
    relative_strength: Mapped[float | None] = mapped_column(Float)
    sector_strength: Mapped[float | None] = mapped_column(Float)
    high_52w_ratio: Mapped[float | None] = mapped_column(Float)
    notes: Mapped[str | None] = mapped_column(Text)
    chartink_payload: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    screener_payload: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    chittorgarh_payload: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    watchlist_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    positions: Mapped[list["Position"]] = relationship(back_populates="candidate")


class Position(Base):
    __tablename__ = "positions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    candidate_id: Mapped[int | None] = mapped_column(ForeignKey("candidates.id"))
    setup_id: Mapped[str] = mapped_column(String(128), index=True)
    symbol: Mapped[str] = mapped_column(String(32), index=True)
    track: Mapped[Track] = mapped_column(Enum(Track), index=True)
    status: Mapped[PositionStatus] = mapped_column(Enum(PositionStatus), default=PositionStatus.OPEN, index=True)
    quantity: Mapped[float | None] = mapped_column(Float)
    entry_price: Mapped[float | None] = mapped_column(Float)
    stop_price: Mapped[float | None] = mapped_column(Float)
    trail_state: Mapped[str | None] = mapped_column(String(80))
    last_action: Mapped[str] = mapped_column(String(40))
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSON)

    candidate: Mapped[Candidate | None] = relationship(back_populates="positions")


class AlertEvent(Base):
    __tablename__ = "alert_events"
    __table_args__ = (UniqueConstraint("source", "checksum", name="uq_alert_source_checksum"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[AlertSource] = mapped_column(Enum(AlertSource), index=True)
    checksum: Mapped[str] = mapped_column(String(160), index=True)
    symbol: Mapped[str] = mapped_column(String(32), index=True)
    track: Mapped[Track | None] = mapped_column(Enum(Track))
    action: Mapped[str] = mapped_column(String(40))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    status: Mapped[AlertProcessingStatus] = mapped_column(Enum(AlertProcessingStatus), default=AlertProcessingStatus.RECEIVED)
    error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AppSetting(Base):
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[str] = mapped_column(String(200))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class WatchlistSyncRun(Base):
    __tablename__ = "watchlist_sync_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    exported_watchlists: Mapped[dict[str, Any]] = mapped_column(JSON)
    used_fallback_symbol_alerts: Mapped[bool] = mapped_column(Boolean, default=False)
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

