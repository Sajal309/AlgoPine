from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import json

from backend.config import get_settings

from .base import PlaywrightConnector, BrowserAutomationError


@dataclass(slots=True)
class TradingViewSyncResult:
    success: bool
    mode: str
    detail: str


class TradingViewConnector(PlaywrightConnector):
    def __init__(self, *, headless: bool = True) -> None:
        super().__init__("tradingview", headless=headless)

    async def sync_watchlists(self, watchlists: dict[str, list[str]]) -> TradingViewSyncResult:
        manifest_path = self._write_manifest(watchlists)
        try:
            async with self.open_page() as page:
                await page.goto("https://www.tradingview.com/chart/", wait_until="domcontentloaded")
                await page.wait_for_timeout(2000)
                await page.screenshot(path=str(get_settings().screenshots_dir / "tradingview_sync.png"), full_page=True)
            return TradingViewSyncResult(
                success=True,
                mode="manifest_plus_browser_probe",
                detail=f"Manifest exported to {manifest_path}. TradingView session reached and snapshotted.",
            )
        except BrowserAutomationError as error:
            return TradingViewSyncResult(
                success=False,
                mode="manifest_only",
                detail=f"{error}. Watchlists exported to {manifest_path}.",
            )

    def _write_manifest(self, watchlists: dict[str, list[str]]) -> Path:
        settings = get_settings()
        manifest_path = settings.exports_dir / "tradingview_watchlists_manifest.json"
        manifest_path.write_text(json.dumps(watchlists, indent=2), encoding="utf-8")
        return manifest_path

