from __future__ import annotations

from unittest.mock import AsyncMock, patch

from backend.config import get_settings
from backend.db import session_scope
from backend.schemas import CandidateApprovalRequest, ChartInkWebhookPayload
from backend.services.candidates import approve_candidate, upsert_chartink_candidate
from tests.helpers import AppTestCase
from worker.jobs import run_async_job, run_watchlist_sync
from worker.connectors.tradingview import TradingViewSyncResult


class WorkerJobTests(AppTestCase):
    def test_watchlist_sync_job_exports_approved_symbols(self) -> None:
        with session_scope() as db:
            candidate = upsert_chartink_candidate(
                db,
                ChartInkWebhookPayload(
                    secret="chartink-secret",
                    track="leaders_52wh",
                    symbol="SYNC",
                    setup_id="leaders_52wh:test:SYNC",
                    scan_name="scan",
                    payload={"liquidity_score": 0.8},
                ),
            )
            approve_candidate(
                db,
                candidate.id,
                payload=CandidateApprovalRequest(
                    fundamentals_ok=True,
                    peer_pe_ok=True,
                    story_ok=True,
                    manual_approval=True,
                    notes="ready",
                ),
            )

        with patch(
            "worker.connectors.tradingview.TradingViewConnector.sync_watchlists",
            new=AsyncMock(return_value=TradingViewSyncResult(success=True, mode="test", detail="ok")),
        ):
            result = run_async_job(run_watchlist_sync(headless=True))

        self.assertEqual(result.name, "watchlist_sync")
        export_path = get_settings().exports_dir / "current_watchlists.json"
        self.assertTrue(export_path.exists())
