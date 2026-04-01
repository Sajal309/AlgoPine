from __future__ import annotations

import io
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from india_momentum.config import load_config
from india_momentum.dhan_client import DhanClient


class _Response:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload

    def __enter__(self) -> "_Response":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False

    def read(self) -> bytes:
        return self.payload


class IndiaMomentumDhanClientTests(unittest.TestCase):
    def test_profile_retries_after_rate_limit(self) -> None:
        config = load_config(Path("/Users/sajal/Documents/AlgoPine/india_momentum/example.toml"))
        client = DhanClient(config, access_token="token", request_throttle_seconds=0.0, max_retries=2)
        rate_limit = HTTPError(
            url="https://api.dhan.co/v2/profile",
            code=429,
            msg="Too Many Requests",
            hdrs=None,
            fp=io.BytesIO(b'{"errorMessage":"slow down"}'),
        )
        with (
            patch("india_momentum.dhan_client.urlopen", side_effect=[rate_limit, _Response(b'{"status":"ok"}')]),
            patch("india_momentum.dhan_client.time.sleep"),
        ):
            payload = client.profile()
        self.assertEqual(payload["status"], "ok")

    def test_daily_history_returns_empty_on_no_data_response(self) -> None:
        config = load_config(Path("/Users/sajal/Documents/AlgoPine/india_momentum/example.toml"))
        client = DhanClient(config, access_token="token", request_throttle_seconds=0.0, max_retries=0)
        no_data = HTTPError(
            url="https://api.dhan.co/v2/charts/historical",
            code=400,
            msg="Bad Request",
            hdrs=None,
            fp=io.BytesIO(b'{"errorCode":"DH-905","errorMessage":"no data present"}'),
        )
        with patch("india_momentum.dhan_client.urlopen", side_effect=[no_data]):
            candles = client.daily_history("1234", "NSE_EQ", "EQUITY", "2025-09-01", "2025-09-30")
        self.assertEqual(candles, [])


if __name__ == "__main__":
    unittest.main()
