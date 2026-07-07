from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
import re

from backend.config import Settings, get_settings

from .base import PlaywrightConnector


SYMBOL_PATTERN = re.compile(r"[A-Z][A-Z0-9\-]{1,18}")


@dataclass(slots=True)
class ChartInkScan:
    name: str
    url: str
    track: str


class ChartInkConnector(PlaywrightConnector):
    def __init__(self, settings: Settings | None = None, *, headless: bool = True) -> None:
        super().__init__("chartink", settings=settings, headless=headless)

    async def run_saved_scans(self, scans: list[ChartInkScan]) -> list[dict[str, object]]:
        if not scans:
            return []

        rows: list[dict[str, object]] = []
        async with self.open_page() as page:
            for scan in scans:
                await page.goto(scan.url, wait_until="domcontentloaded")
                await page.wait_for_timeout(1500)
                screenshot_path = self._screenshot_path(scan.name)
                await page.screenshot(path=str(screenshot_path), full_page=True)
                extracted = await page.evaluate(
                    """
                    () => {
                      const tables = Array.from(document.querySelectorAll('table'));
                      const target = tables.find((table) => table.innerText.includes('NSE') || table.innerText.includes('Stocks'));
                      if (!target) return [];
                      const dataRows = Array.from(target.querySelectorAll('tr')).slice(1, 31);
                      return dataRows.map((row) => Array.from(row.querySelectorAll('td')).map((cell) => cell.innerText.trim()));
                    }
                    """
                )
                rows.extend(self._normalize_rows(scan, extracted))
        return rows

    def _normalize_rows(self, scan: ChartInkScan, rows: list[list[str]]) -> list[dict[str, object]]:
        results: list[dict[str, object]] = []
        for cells in rows:
            joined = " ".join(cells)
            match = SYMBOL_PATTERN.search(joined)
            if not match:
                continue
            symbol = match.group(0).upper()
            results.append(
                {
                    "setup_id": f"{scan.track}:{scan.name}:{symbol}",
                    "symbol": symbol,
                    "scan_name": scan.name,
                    "track": scan.track,
                    "company_name": cells[1] if len(cells) > 1 else symbol,
                    "sector": cells[2] if len(cells) > 2 else None,
                    "relative_strength": 0.8 if scan.track == "leaders_52wh" else 0.7,
                    "sector_strength": 0.75,
                    "high_52w_ratio": 0.95 if scan.track == "leaders_52wh" else 0.6,
                    "payload": {
                        "raw_cells": cells,
                        "captured_at": datetime.now(UTC).isoformat(),
                        "liquidity_score": 0.8,
                        "base_quality": 0.75,
                        "continuation_quality": 0.7,
                    },
                }
            )
        return results

    def _screenshot_path(self, scan_name: str) -> Path:
        assert self.settings is not None
        safe_name = re.sub(r"[^a-zA-Z0-9_-]+", "_", scan_name.strip().lower())
        return self.settings.screenshots_dir / f"chartink_{safe_name}.png"

