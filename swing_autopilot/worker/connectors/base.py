from __future__ import annotations

from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

from backend.config import Settings, get_settings


class BrowserAutomationError(RuntimeError):
    """Raised when Playwright is unavailable or automation fails."""


def _import_playwright():
    try:
        from playwright.async_api import async_playwright
    except ImportError as error:  # pragma: no cover - exercised only when missing
        raise BrowserAutomationError(
            "Playwright is not installed. Run `pip install -e .` inside swing_autopilot and `playwright install chromium`."
        ) from error
    return async_playwright


@dataclass(slots=True)
class PlaywrightConnector:
    profile_name: str
    settings: Settings | None = None
    headless: bool = True

    def __post_init__(self) -> None:
        self.settings = self.settings or get_settings()

    @property
    def profile_dir(self) -> Path:
        assert self.settings is not None
        return self.settings.browser_profiles_dir / self.profile_name

    @asynccontextmanager
    async def open_page(self):
        async_playwright = _import_playwright()
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        async with async_playwright() as playwright:
            context = await playwright.chromium.launch_persistent_context(
                str(self.profile_dir),
                headless=self.headless,
                viewport={"width": 1440, "height": 960},
            )
            try:
                page = context.pages[0] if context.pages else await context.new_page()
                yield page
            finally:
                await context.close()

