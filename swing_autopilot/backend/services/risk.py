from __future__ import annotations

from datetime import UTC, datetime, timedelta, time

from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from ..config import Settings, get_settings
from ..models import AlertEvent, Candidate, CandidateStatus, Position, PositionStatus, Track
from ..schemas import TradingViewAlertPayload
from .connectors import is_kill_switch_enabled


def evaluate_signal(db: Session, payload: TradingViewAlertPayload, settings: Settings | None = None) -> tuple[bool, str | None]:
    cfg = settings or get_settings()
    if is_kill_switch_enabled(db):
        return False, "kill_switch_enabled"

    if _is_duplicate(db, payload.checksum):
        return False, "duplicate_alert"

    if not _within_market_hours(cfg):
        return False, "outside_market_hours"

    candidate = db.scalar(select(Candidate).where(Candidate.setup_id == payload.setup_id))
    if candidate is None:
        return False, "unknown_setup"
    if candidate.status not in {CandidateStatus.WATCHLISTED, CandidateStatus.OPEN, CandidateStatus.ENTRY_TRIGGERED, CandidateStatus.TRAIL_ALERTED}:
        return False, "candidate_not_watchlisted"
    if not (candidate.fundamentals_ok and candidate.peer_pe_ok and candidate.story_ok and candidate.manual_approval):
        return False, "approval_gate_not_satisfied"

    if payload.action in {"entry", "add"}:
        open_count = db.scalar(select(func.count(Position.id)).where(Position.status == PositionStatus.OPEN)) or 0
        if open_count >= cfg.max_open_positions:
            return False, "max_open_positions_reached"

        track_count = db.scalar(
            select(func.count(Position.id))
            .where(Position.status == PositionStatus.OPEN)
            .where(Position.track == payload.track)
        ) or 0
        if track_count >= cfg.max_positions_per_track:
            return False, "max_positions_per_track_reached"

        if _reentry_cooldown_active(db, payload.symbol, cfg):
            return False, "reentry_cooldown_active"

    return True, None


def _is_duplicate(db: Session, checksum: str) -> bool:
    return db.scalar(select(AlertEvent).where(AlertEvent.checksum == checksum)) is not None


def _within_market_hours(settings: Settings) -> bool:
    if not settings.enforce_market_hours:
        return True
    now = datetime.now(UTC).astimezone().timetz().replace(tzinfo=None)
    open_hour, open_minute = settings.market_open_hhmm
    close_hour, close_minute = settings.market_close_hhmm
    start = time(open_hour, open_minute)
    end = time(close_hour, close_minute)
    return start <= now <= end


def _reentry_cooldown_active(db: Session, symbol: str, settings: Settings) -> bool:
    latest_closed = db.scalar(
        select(Position)
        .where(Position.symbol == symbol)
        .where(Position.status == PositionStatus.CLOSED)
        .order_by(desc(Position.updated_at))
    )
    if latest_closed is None or latest_closed.closed_at is None:
        return False
    return latest_closed.closed_at >= datetime.now(UTC) - timedelta(minutes=settings.reentry_cooldown_minutes)
