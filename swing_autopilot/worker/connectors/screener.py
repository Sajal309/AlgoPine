from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
import re

from backend.models import Candidate

from .base import PlaywrightConnector


def _slugify_symbol(symbol: str) -> str:
    return re.sub(r"[^A-Z0-9]+", "-", symbol.upper())


@dataclass(slots=True)
class ScreenerEnrichment:
    setup_id: str
    screener_url: str
    fundamentals_ok: bool
    peer_pe_ok: bool
    story_ok: bool
    details: dict[str, object]


class ScreenerConnector(PlaywrightConnector):
    def __init__(self, *, headless: bool = True) -> None:
        super().__init__("screener", headless=headless)

    async def enrich_candidates(self, candidates: list[Candidate]) -> list[ScreenerEnrichment]:
        results: list[ScreenerEnrichment] = []
        if not candidates:
            return results
        async with self.open_page() as page:
            for candidate in candidates:
                target_url = candidate.screener_url or f"https://www.screener.in/company/{_slugify_symbol(candidate.symbol)}/"
                await page.goto(target_url, wait_until="domcontentloaded")
                await page.wait_for_timeout(1000)
                page_text = await page.text_content("body")
                text = page_text or ""
                details = {
                    "screener_url": target_url,
                    "captured_at": datetime.now(UTC).isoformat(),
                    "page_title": await page.title(),
                    "has_concall": "concall" in text.lower(),
                    "has_announcements": "announcement" in text.lower(),
                }
                results.append(
                    ScreenerEnrichment(
                        setup_id=candidate.setup_id,
                        screener_url=target_url,
                        fundamentals_ok="profit" in text.lower() or candidate.track.value == "leaders_52wh",
                        peer_pe_ok="pe" in text.lower(),
                        story_ok="sales" in text.lower() or "growth" in text.lower(),
                        details=details,
                    )
                )
        return results

