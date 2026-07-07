from __future__ import annotations

from tests.helpers import AppTestCase


class ExecutionControlsTests(AppTestCase):
    def test_kill_switch_blocks_execution(self) -> None:
        create_response = self.client.post(
            "/webhooks/chartink",
            json={
                "secret": "chartink-secret",
                "track": "leaders_52wh",
                "symbol": "KILL",
                "setup_id": "leaders_52wh:test:KILL",
                "scan_name": "daily-screen",
                "payload": {"liquidity_score": 0.9}
            },
        )
        candidate_id = create_response.json()["id"]
        self.client.post(
            f"/api/candidates/{candidate_id}/approve",
            json={
                "fundamentals_ok": True,
                "peer_pe_ok": True,
                "story_ok": True,
                "manual_approval": True
            },
        )
        sync_response = self.client.post("/api/watchlists/sync")
        self.assertEqual(sync_response.status_code, 200)
        kill_response = self.client.post("/api/kill-switch", json={"enabled": True})
        self.assertEqual(kill_response.status_code, 200)

        response = self.client.post(
            "/webhooks/tradingview",
            json={
                "secret": "tv-secret",
                "track": "leaders_52wh",
                "symbol": "KILL",
                "action": "entry",
                "setup_id": "leaders_52wh:test:KILL",
                "entry_price": 200.0,
                "stop_price": 190.0,
                "trail_state": "armed",
                "timestamp": "1710000010",
                "checksum": "leaders_52wh:test:KILL:entry:1710000010"
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["reason"], "kill_switch_enabled")
