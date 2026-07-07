from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Candidate, CandidateStatus, Track
from ..schemas import CandidateApprovalRequest, ChartInkWebhookPayload
from .scoring import LeaderMetrics, RecentIpoMetrics, default_watchlist_for, score_leaders, score_recent_ipo


def list_candidates(db: Session) -> list[Candidate]:
    statement = select(Candidate).order_by(Candidate.score.desc(), Candidate.created_at.desc())
    return list(db.scalars(statement))


def get_candidate(db: Session, candidate_id: int) -> Candidate | None:
    return db.get(Candidate, candidate_id)


def get_candidate_by_setup(db: Session, setup_id: str) -> Candidate | None:
    statement = select(Candidate).where(Candidate.setup_id == setup_id)
    return db.scalar(statement)


def upsert_chartink_candidate(db: Session, payload: ChartInkWebhookPayload) -> Candidate:
    candidate = get_candidate_by_setup(db, payload.setup_id)
    if candidate is None:
        candidate = Candidate(
            setup_id=payload.setup_id,
            symbol=payload.symbol.upper(),
            company_name=payload.company_name,
            track=payload.track,
            status=CandidateStatus.DETECTED,
            source_scan=payload.scan_name,
            sector=payload.sector,
            chartink_url=payload.source_url,
            breakout_level=payload.breakout_level,
            stop_level=payload.stop_level,
            relative_strength=payload.relative_strength,
            sector_strength=payload.sector_strength,
            high_52w_ratio=payload.high_52w_ratio,
            chartink_payload=payload.payload,
        )
        db.add(candidate)
    else:
        candidate.source_scan = payload.scan_name
        candidate.chartink_url = payload.source_url
        candidate.company_name = payload.company_name or candidate.company_name
        candidate.sector = payload.sector or candidate.sector
        candidate.breakout_level = payload.breakout_level or candidate.breakout_level
        candidate.stop_level = payload.stop_level or candidate.stop_level
        candidate.relative_strength = payload.relative_strength or candidate.relative_strength
        candidate.sector_strength = payload.sector_strength or candidate.sector_strength
        candidate.high_52w_ratio = payload.high_52w_ratio or candidate.high_52w_ratio
        candidate.chartink_payload = payload.payload
        candidate.status = CandidateStatus.DETECTED

    candidate.score = _score_candidate(candidate)
    candidate.watchlist_name = default_watchlist_for(candidate.track)
    candidate.updated_at = datetime.now(UTC)
    db.flush()
    return candidate


def apply_screener_enrichment(db: Session, setup_id: str, payload: dict[str, Any]) -> Candidate | None:
    candidate = get_candidate_by_setup(db, setup_id)
    if candidate is None:
        return None
    candidate.screener_payload = payload
    candidate.screener_url = payload.get("screener_url") or candidate.screener_url
    candidate.fundamentals_ok = bool(payload.get("fundamentals_ok", candidate.fundamentals_ok))
    candidate.peer_pe_ok = bool(payload.get("peer_pe_ok", candidate.peer_pe_ok))
    candidate.story_ok = bool(payload.get("story_ok", candidate.story_ok))
    candidate.status = CandidateStatus.ENRICHED
    candidate.updated_at = datetime.now(UTC)
    db.flush()
    return candidate


def apply_ipo_enrichment(db: Session, setup_id: str, payload: dict[str, Any]) -> Candidate | None:
    candidate = get_candidate_by_setup(db, setup_id)
    if candidate is None:
        return None
    candidate.chittorgarh_payload = payload
    candidate.chittorgarh_url = payload.get("chittorgarh_url") or candidate.chittorgarh_url
    candidate.ipo_listing_date = payload.get("ipo_listing_date") or candidate.ipo_listing_date
    candidate.ipo_age_months = payload.get("ipo_age_months", candidate.ipo_age_months)
    candidate.is_mainboard_ipo = payload.get("is_mainboard_ipo", candidate.is_mainboard_ipo)
    candidate.score = _score_candidate(candidate)
    candidate.updated_at = datetime.now(UTC)
    db.flush()
    return candidate


def mark_review_ready(db: Session, setup_id: str) -> Candidate | None:
    candidate = get_candidate_by_setup(db, setup_id)
    if candidate is None:
        return None
    candidate.status = CandidateStatus.REVIEW_READY
    candidate.updated_at = datetime.now(UTC)
    db.flush()
    return candidate


def approve_candidate(db: Session, candidate_id: int, payload: CandidateApprovalRequest) -> Candidate:
    candidate = get_candidate(db, candidate_id)
    if candidate is None:
        raise LookupError(f"Candidate {candidate_id} not found")
    candidate.fundamentals_ok = payload.fundamentals_ok
    candidate.peer_pe_ok = payload.peer_pe_ok
    candidate.story_ok = payload.story_ok
    candidate.manual_approval = payload.manual_approval
    candidate.notes = payload.notes or candidate.notes
    candidate.approved_at = datetime.now(UTC)
    candidate.status = CandidateStatus.APPROVED if _eligible_for_watchlist(candidate) else CandidateStatus.REJECTED
    db.flush()
    return candidate


def approved_candidates(db: Session) -> list[Candidate]:
    statement = (
        select(Candidate)
        .where(Candidate.status == CandidateStatus.APPROVED)
        .order_by(Candidate.track.asc(), Candidate.score.desc())
    )
    return list(db.scalars(statement))


def mark_watchlisted(db: Session, candidates: list[Candidate]) -> None:
    now = datetime.now(UTC)
    for candidate in candidates:
        candidate.status = CandidateStatus.WATCHLISTED
        candidate.watchlist_synced_at = now
    db.flush()


def _eligible_for_watchlist(candidate: Candidate) -> bool:
    if not (candidate.fundamentals_ok and candidate.peer_pe_ok and candidate.story_ok and candidate.manual_approval):
        return False
    if candidate.track == Track.RECENT_IPO and candidate.is_mainboard_ipo is False:
        return False
    return True


def _score_candidate(candidate: Candidate) -> float:
    if candidate.track == Track.LEADERS_52WH:
        return score_leaders(
            LeaderMetrics(
                high_52w_ratio=float(candidate.high_52w_ratio or 0.0),
                relative_strength=float(candidate.relative_strength or 0.0),
                sector_strength=float(candidate.sector_strength or 0.0),
                liquidity_score=float((candidate.chartink_payload or {}).get("liquidity_score", 0.0)),
            )
        )
    return score_recent_ipo(
        RecentIpoMetrics(
            ipo_age_months=int(candidate.ipo_age_months or 24),
            relative_strength=float(candidate.relative_strength or 0.0),
            base_quality=float((candidate.chartink_payload or {}).get("base_quality", 0.0)),
            continuation_quality=float((candidate.chartink_payload or {}).get("continuation_quality", 0.0)),
        )
    )

