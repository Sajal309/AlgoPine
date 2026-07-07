from __future__ import annotations

from tests.helpers import AppTestCase


class ApiFlowTests(AppTestCase):
    def _create_candidate(self, *, track: str = "leaders_52wh", setup_id: str = "leaders_52wh:test:ABC") -> int:
        response = self.client.post(
            "/webhooks/chartink",
            json={
                "secret": "chartink-secret",
                "track": track,
                "symbol": "ABC",
                "setup_id": setup_id,
                "scan_name": "daily-screen",
                "company_name": "ABC Limited",
                "sector": "Capital Goods",
                "relative_strength": 0.92,
                "sector_strength": 0.81,
                "high_52w_ratio": 0.97,
                "payload": {"liquidity_score": 0.88},
            },
        )
        self.assertEqual(response.status_code, 200)
        return response.json()["id"]

    def test_chartink_webhook_creates_candidate(self) -> None:
        candidate_id = self._create_candidate()
        response = self.client.get("/api/candidates")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(len(payload), 1)
        self.assertEqual(payload[0]["id"], candidate_id)
        self.assertEqual(payload[0]["symbol"], "ABC")

    def test_approval_and_watchlist_sync(self) -> None:
        candidate_id = self._create_candidate(track="recent_ipo", setup_id="recent_ipo:test:ABC")
        approve_response = self.client.post(
            f"/api/candidates/{candidate_id}/approve",
            json={
                "fundamentals_ok": True,
                "peer_pe_ok": True,
                "story_ok": True,
                "manual_approval": True,
                "notes": "Approved after review.",
            },
        )
        self.assertEqual(approve_response.status_code, 200)
        self.assertEqual(approve_response.json()["status"], "approved")

        sync_response = self.client.post("/api/watchlists/sync")
        self.assertEqual(sync_response.status_code, 200)
        self.assertIn("ABC", sync_response.json()["watchlists"]["SWING_IPO_LIVE"])

    def test_tradingview_alert_rejects_unapproved_candidate(self) -> None:
        self._create_candidate()
        response = self.client.post(
            "/webhooks/tradingview",
            json={
                "secret": "tv-secret",
                "track": "leaders_52wh",
                "symbol": "ABC",
                "action": "entry",
                "setup_id": "leaders_52wh:test:ABC",
                "entry_price": 123.4,
                "stop_price": 118.0,
                "trail_state": "armed",
                "timestamp": "1710000000",
                "checksum": "leaders_52wh:test:ABC:entry:1710000000",
                "quantity": 10
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "rejected")
        self.assertEqual(response.json()["reason"], "candidate_not_watchlisted")

    def test_duplicate_alert_is_skipped(self) -> None:
        candidate_id = self._create_candidate()
        approve_response = self.client.post(
            f"/api/candidates/{candidate_id}/approve",
            json={
                "fundamentals_ok": True,
                "peer_pe_ok": True,
                "story_ok": True,
                "manual_approval": True
            },
        )
        self.assertEqual(approve_response.status_code, 200)
        sync_response = self.client.post("/api/watchlists/sync")
        self.assertEqual(sync_response.status_code, 200)

        payload = {
            "secret": "tv-secret",
            "track": "leaders_52wh",
            "symbol": "ABC",
            "action": "entry",
            "setup_id": "leaders_52wh:test:ABC",
            "entry_price": 123.4,
            "stop_price": 118.0,
            "trail_state": "armed",
            "timestamp": "1710000000",
            "checksum": "leaders_52wh:test:ABC:entry:1710000000",
            "quantity": 10
        }
        first = self.client.post("/webhooks/tradingview", json=payload)
        second = self.client.post("/webhooks/tradingview", json=payload)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json()["status"], "executed")
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.json()["status"], "skipped")
        self.assertEqual(second.json()["reason"], "duplicate_alert")
