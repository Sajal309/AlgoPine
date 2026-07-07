from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import os
import unittest

from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import reset_settings_cache
from backend.db import init_db, reset_database_state


class AppTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = TemporaryDirectory()
        database_path = Path(self.temp_dir.name) / "app.db"
        os.environ["DATABASE_URL"] = f"sqlite:///{database_path}"
        os.environ["CHARTINK_WEBHOOK_SECRET"] = "chartink-secret"
        os.environ["TRADINGVIEW_WEBHOOK_SECRET"] = "tv-secret"
        os.environ["PAPER_TRADING"] = "true"
        os.environ["ENFORCE_MARKET_HOURS"] = "false"
        reset_settings_cache()
        reset_database_state()
        init_db()
        self.client = TestClient(create_app())

    def tearDown(self) -> None:
        self.client.close()
        reset_database_state()
        reset_settings_cache()
        for key in [
            "DATABASE_URL",
            "CHARTINK_WEBHOOK_SECRET",
            "TRADINGVIEW_WEBHOOK_SECRET",
            "PAPER_TRADING",
            "ENFORCE_MARKET_HOURS",
        ]:
            os.environ.pop(key, None)
        self.temp_dir.cleanup()

