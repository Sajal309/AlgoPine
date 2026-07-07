from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
import re

from backend.models import Candidate

from .base import PlaywrightConnector


@dataclass(slots=True)
class IpoEnrichment:
    setup_id: str
    ipo_listing_date: str | None
    ipo_age_months: int | None
    is_mainboard_ipo: bool
    details: dict[str, object]


class ChittorgarhConnector(PlaywrightConnector):
    def __init__(self, *, headless: bool = True) -> None:
        super().__init__("chittorgarh", headless=headless)

    async def enrich_candidates(self, candidates: list[Candidate]) -> list[IpoEnrichment]:
        ipo_candidates = [candidate for candidate in candidates if candidate.track.value == "recent_ipo"]
        if not ipo_candidates:
            return []
        results: list[IpoEnrichment] = []
        async with self.open_page() as page:
            for candidate in ipo_candidates:
                target_url = candidate.chittorgarh_url or "https://www.chittorgarh.com/ipo/ipo-dashboard.asp"
                await page.goto(target_url, wait_until="domcontentloaded")
                await page.wait_for_timeout(1500)
                page_text = await page.text_content("body")
                text = page_text or ""
                age = candidate.ipo_age_months if candidate.ipo_age_months is not None else _estimate_age_from_text(text)
                results.append(
                    IpoEnrichment(
                        setup_id=candidate.setup_id,
                        ipo_listing_date=candidate.ipo_listing_date,
                        ipo_age_months=age,
                        is_mainboard_ipo="sme" not in text.lower(),
                        details={
                            "chittorgarh_url": target_url,
                            "captured_at": datetime.now(UTC).isoformat(),
                            "page_title": await page.title(),
                        },
                    )
                )
        return results


def _estimate_age_from_text(text: str) -> int | None:
    match = re.search(r"(20\d{2})", text)
    if not match:
        return None
    listed_year = int(match.group(1))
    current_year = datetime.now(UTC).year
    return max(0, (current_year - listed_year) * 12)

