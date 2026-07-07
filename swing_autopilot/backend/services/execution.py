from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session
import httpx

from ..config import Settings, get_settings
from ..models import AlertEvent, AlertProcessingStatus, AlertSource, Candidate, CandidateStatus, Position, PositionStatus
from ..schemas import TradingViewAlertPayload, TradingViewExecutionResponse
from .risk import evaluate_signal


def process_tradingview_alert(db: Session, payload: TradingViewAlertPayload, settings: Settings | None = None) -> TradingViewExecutionResponse:
    cfg = settings or get_settings()
    existing = db.scalar(select(AlertEvent).where(AlertEvent.checksum == payload.checksum))
    if existing is not None:
        return TradingViewExecutionResponse(
            status=AlertProcessingStatus.SKIPPED.value,
            forwarded=False,
            reason="duplicate_alert",
            event_id=existing.id,
        )

    allowed, reason = evaluate_signal(db, payload, cfg)
    event = AlertEvent(
        source=AlertSource.TRADINGVIEW,
        checksum=payload.checksum,
        symbol=payload.symbol.upper(),
        track=payload.track,
        action=payload.action,
        payload=payload.model_dump(),
        status=AlertProcessingStatus.RECEIVED,
    )
    db.add(event)
    db.flush()

    if not allowed:
        event.status = AlertProcessingStatus.SKIPPED if reason == "duplicate_alert" else AlertProcessingStatus.REJECTED
        event.error_message = reason
        event.processed_at = datetime.now(UTC)
        db.flush()
        return TradingViewExecutionResponse(status=event.status.value, forwarded=False, reason=reason, event_id=event.id)

    candidate = db.scalar(select(Candidate).where(Candidate.setup_id == payload.setup_id))
    position = _upsert_position(db, candidate, payload)
    forwarded = _forward_to_dhan(payload, cfg)

    event.status = AlertProcessingStatus.EXECUTED if forwarded else AlertProcessingStatus.REJECTED
    event.error_message = None if forwarded else "forward_to_dhan_failed"
    event.processed_at = datetime.now(UTC)
    db.flush()
    return TradingViewExecutionResponse(
        status=event.status.value,
        forwarded=forwarded,
        reason=None if forwarded else "forward_to_dhan_failed",
        event_id=event.id,
        position_id=position.id,
    )


def _upsert_position(db: Session, candidate: Candidate | None, payload: TradingViewAlertPayload) -> Position:
    existing = db.scalar(
        select(Position)
        .where(Position.setup_id == payload.setup_id)
        .where(Position.status == PositionStatus.OPEN)
    )

    if payload.action in {"entry", "add"}:
        if existing is None:
            existing = Position(
                candidate_id=candidate.id if candidate else None,
                setup_id=payload.setup_id,
                symbol=payload.symbol.upper(),
                track=payload.track,
                status=PositionStatus.OPEN,
                quantity=payload.quantity,
                entry_price=payload.entry_price,
                stop_price=payload.stop_price,
                trail_state=payload.trail_state,
                last_action=payload.action,
                payload=payload.model_dump(),
            )
            db.add(existing)
        else:
            existing.quantity = payload.quantity or existing.quantity
            existing.entry_price = payload.entry_price or existing.entry_price
            existing.stop_price = payload.stop_price or existing.stop_price
            existing.trail_state = payload.trail_state or existing.trail_state
            existing.last_action = payload.action
            existing.payload = payload.model_dump()
        if candidate is not None:
            candidate.status = CandidateStatus.OPEN if payload.action == "entry" else CandidateStatus.ENTRY_TRIGGERED
        db.flush()
        return existing

    if existing is None:
        existing = Position(
            candidate_id=candidate.id if candidate else None,
            setup_id=payload.setup_id,
            symbol=payload.symbol.upper(),
            track=payload.track,
            status=PositionStatus.CLOSED,
            quantity=payload.quantity,
            entry_price=payload.entry_price,
            stop_price=payload.stop_price,
            trail_state=payload.trail_state,
            last_action=payload.action,
            payload=payload.model_dump(),
            closed_at=datetime.now(UTC),
        )
        db.add(existing)
    else:
        existing.status = PositionStatus.CLOSED
        existing.stop_price = payload.stop_price or existing.stop_price
        existing.trail_state = payload.trail_state or existing.trail_state
        existing.last_action = payload.action
        existing.payload = payload.model_dump()
        existing.closed_at = datetime.now(UTC)
    if candidate is not None:
        candidate.status = CandidateStatus.EXITED if payload.action == "exit" else CandidateStatus.TRAIL_ALERTED
    db.flush()
    return existing


def _forward_to_dhan(payload: TradingViewAlertPayload, settings: Settings) -> bool:
    if settings.paper_trading:
        return True
    if not settings.dhan_webhook_url:
        return False

    execution_payload = {
        "symbol": payload.symbol,
        "track": payload.track.value,
        "action": payload.action,
        "setup_id": payload.setup_id,
        "entry_price": payload.entry_price,
        "stop_price": payload.stop_price,
        "trail_state": payload.trail_state,
        "timestamp": payload.timestamp,
        "checksum": payload.checksum,
        "quantity": payload.quantity,
        "meta": payload.payload,
    }
    if settings.dhan_webhook_secret:
        execution_payload["secret"] = settings.dhan_webhook_secret
    try:
        response = httpx.post(settings.dhan_webhook_url, json=execution_payload, timeout=10.0)
        response.raise_for_status()
        return True
    except httpx.HTTPError:
        return False
