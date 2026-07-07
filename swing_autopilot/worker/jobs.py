from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import UTC, datetime
import asyncio
import json
from pathlib import Path

from sqlalchemy import delete, select

from backend.db import session_scope
from backend.models import Candidate, CandidateStatus, Track
from backend.schemas import ChartInkWebhookPayload
from backend.services.candidates import (
    apply_ipo_enrichment,
    apply_screener_enrichment,
    approved_candidates,
    list_candidates,
    mark_review_ready,
    upsert_chartink_candidate,
)
from backend.services.connectors import export_candidates_snapshot, export_watchlists
from worker.connectors.chartink import ChartInkConnector, ChartInkScan
from worker.connectors.chittorgarh import ChittorgarhConnector
from worker.connectors.screener import ScreenerConnector
from worker.connectors.tradingview import TradingViewConnector


@dataclass(slots=True)
class JobResult:
    name: str
    ran_at: str
    detail: str


def load_connector_config() -> dict[str, object]:
    from backend.config import get_settings

    config_path = get_settings().root_dir / "runtime" / "connector_config.json"
    if not config_path.exists():
        return {"chartink_scans": []}
    return json.loads(config_path.read_text(encoding="utf-8"))


async def run_chartink_ingestion(*, headless: bool = True) -> JobResult:
    config = load_connector_config()
    scans = [
        ChartInkScan(name=item["name"], url=item["url"], track=item["track"])
        for item in config.get("chartink_scans", [])
    ]
    rows = await ChartInkConnector(headless=headless).run_saved_scans(scans)
    with session_scope() as db:
        for row in rows:
            payload = ChartInkWebhookPayload(
                secret="internal-worker",
                track=Track(row["track"]),
                symbol=str(row["symbol"]),
                setup_id=str(row["setup_id"]),
                scan_name=str(row["scan_name"]),
                company_name=row.get("company_name"),
                sector=row.get("sector"),
                relative_strength=float(row.get("relative_strength") or 0.0),
                sector_strength=float(row.get("sector_strength") or 0.0),
                high_52w_ratio=float(row.get("high_52w_ratio") or 0.0),
                payload=dict(row.get("payload") or {}),
            )
            upsert_chartink_candidate(db, payload)
    return JobResult("chartink_ingestion", datetime.now(UTC).isoformat(), f"Ingested {len(rows)} scan candidates.")


async def run_evening_enrichment(*, headless: bool = True) -> JobResult:
    with session_scope() as db:
        candidates = list(db.scalars(select(Candidate).where(Candidate.status.in_([CandidateStatus.DETECTED, CandidateStatus.ENRICHED]))))

    screener_results = await ScreenerConnector(headless=headless).enrich_candidates(candidates)
    ipo_results = await ChittorgarhConnector(headless=headless).enrich_candidates(candidates)

    with session_scope() as db:
        for result in screener_results:
            apply_screener_enrichment(
                db,
                result.setup_id,
                {
                    "screener_url": result.screener_url,
                    "fundamentals_ok": result.fundamentals_ok,
                    "peer_pe_ok": result.peer_pe_ok,
                    "story_ok": result.story_ok,
                    **result.details,
                },
            )
        for result in ipo_results:
            apply_ipo_enrichment(
                db,
                result.setup_id,
                {
                    "ipo_listing_date": result.ipo_listing_date,
                    "ipo_age_months": result.ipo_age_months,
                    "is_mainboard_ipo": result.is_mainboard_ipo,
                    **result.details,
                },
            )
        refreshed = list_candidates(db)
        for candidate in refreshed:
            if candidate.status in {CandidateStatus.DETECTED, CandidateStatus.ENRICHED}:
                mark_review_ready(db, candidate.setup_id)
        export_candidates_snapshot(refreshed)
    return JobResult("evening_enrichment", datetime.now(UTC).isoformat(), f"Enriched {len(screener_results)} candidates.")


async def run_watchlist_sync(*, headless: bool = True) -> JobResult:
    with session_scope() as db:
        sync_response = export_watchlists(db)
        approved = approved_candidates(db)

    result = await TradingViewConnector(headless=headless).sync_watchlists(sync_response.watchlists)
    return JobResult(
        "watchlist_sync",
        datetime.now(UTC).isoformat(),
        f"Synced {sum(len(values) for values in sync_response.watchlists.values())} approved symbols. {result.detail}",
    )


async def run_daily_pipeline(*, headless: bool = True) -> list[JobResult]:
    return [
        await run_chartink_ingestion(headless=headless),
        await run_evening_enrichment(headless=headless),
        await run_watchlist_sync(headless=headless),
    ]


def run_async_job(coro) -> JobResult | list[JobResult]:
    return asyncio.run(coro)


def import_chartink_csv(
    csv_path: Path,
    *,
    track: Track,
    scan_name: str | None = None,
    mark_ready: bool = True,
    latest_only: bool = False,
    replace_scan: bool = False,
) -> JobResult:
    if not csv_path.exists():
        raise FileNotFoundError(f"CSV file not found: {csv_path}")

    resolved_scan_name = scan_name or csv_path.stem
    rows_to_import = _read_chartink_csv_rows(csv_path, latest_only=latest_only)
    imported = 0
    with session_scope() as db:
        if replace_scan:
            db.execute(
                delete(Candidate)
                .where(Candidate.track == track)
                .where(Candidate.source_scan == resolved_scan_name)
            )

        for row in rows_to_import:
            symbol = (row.get("symbol") or "").strip().upper()
            raw_date = (row.get("date") or "").strip()
            if not symbol or not raw_date:
                continue
            payload = ChartInkWebhookPayload(
                secret="manual-import",
                track=track,
                symbol=symbol,
                setup_id=_build_import_setup_id(track, resolved_scan_name, raw_date, symbol),
                scan_name=resolved_scan_name,
                company_name=(row.get("company_name") or "").strip() or None,
                sector=(row.get("sector") or "").strip() or None,
                relative_strength=_default_relative_strength(track),
                sector_strength=_default_sector_strength(track),
                high_52w_ratio=_default_high_52w_ratio(track),
                payload=_build_import_payload(row, csv_path.name, raw_date, track),
            )
            candidate = upsert_chartink_candidate(db, payload)
            if mark_ready:
                mark_review_ready(db, candidate.setup_id)
            imported += 1

        export_candidates_snapshot(list_candidates(db))

    return JobResult(
        name="chartink_csv_import",
        ran_at=datetime.now(UTC).isoformat(),
        detail=f"Imported {imported} rows from {csv_path.name} into {track.value}.",
    )


def _read_chartink_csv_rows(csv_path: Path, *, latest_only: bool) -> list[dict[str, str]]:
    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        required_fields = {"date", "symbol"}
        missing = required_fields - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"Missing required CSV columns: {', '.join(sorted(missing))}")
        rows = [dict(row) for row in reader]

    if not latest_only:
        return rows

    latest_date = max(
        datetime.strptime((row.get("date") or "").strip(), "%d-%m-%Y").date()
        for row in rows
        if (row.get("date") or "").strip()
    )
    return [
        row
        for row in rows
        if (row.get("date") or "").strip()
        and datetime.strptime(row["date"].strip(), "%d-%m-%Y").date() == latest_date
    ]


def _build_import_setup_id(track: Track, scan_name: str, raw_date: str, symbol: str) -> str:
    safe_scan = "".join(ch.lower() if ch.isalnum() else "-" for ch in scan_name).strip("-")
    normalized_date = raw_date.replace("/", "-")
    return f"{track.value}:{safe_scan}:{normalized_date}:{symbol}"


def _build_import_payload(row: dict[str, str], file_name: str, raw_date: str, track: Track) -> dict[str, object]:
    marketcap = (row.get("marketcapname") or "").strip()
    payload: dict[str, object] = {
        "import_source": "manual_csv",
        "import_file": file_name,
        "scan_date": raw_date,
        "marketcapname": marketcap or None,
        "raw_row": row,
    }
    if track == Track.LEADERS_52WH:
        payload["liquidity_score"] = _marketcap_liquidity_score(marketcap)
    else:
        payload["base_quality"] = 0.55
        payload["continuation_quality"] = 0.55
    return payload


def _marketcap_liquidity_score(marketcap: str) -> float:
    normalized = marketcap.strip().lower()
    if normalized == "largecap":
        return 0.9
    if normalized == "midcap":
        return 0.7
    if normalized == "smallcap":
        return 0.5
    return 0.4


def _default_high_52w_ratio(track: Track) -> float:
    return 1.0 if track == Track.LEADERS_52WH else 0.0


def _default_relative_strength(track: Track) -> float:
    return 0.65 if track == Track.LEADERS_52WH else 0.5


def _default_sector_strength(track: Track) -> float:
    return 0.6 if track == Track.LEADERS_52WH else 0.5
