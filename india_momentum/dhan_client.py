from __future__ import annotations

import asyncio
import csv
import json
import ssl
import struct
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import AsyncIterator, Iterable
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .config import AppConfig
from .models import Candle, Instrument, Tick


class DhanClientError(RuntimeError):
    pass


@dataclass(frozen=True)
class FeedPacket:
    response_code: int
    exchange_segment_code: int
    security_id: str
    payload: dict[str, float | int]


def build_ssl_context(config: AppConfig) -> ssl.SSLContext:
    if config.dhan.allow_insecure_ssl:
        return ssl._create_unverified_context()  # noqa: S323
    if config.dhan.ca_bundle_path:
        return ssl.create_default_context(cafile=str(config.dhan.ca_bundle_path))
    return ssl.create_default_context()


class DhanClient:
    def __init__(
        self,
        config: AppConfig,
        access_token: str = "",
        *,
        request_throttle_seconds: float = 0.35,
        max_retries: int = 6,
    ) -> None:
        self.config = config
        self.access_token = access_token
        self.request_throttle_seconds = max(request_throttle_seconds, 0.0)
        self.max_retries = max(max_retries, 0)
        self._next_request_at = 0.0

    def profile(self) -> dict:
        return self._request_json("/profile", method="GET")

    def daily_history(
        self,
        security_id: str,
        exchange_segment: str,
        instrument: str,
        from_date: str,
        to_date: str,
    ) -> list[Candle]:
        payload = {
            "securityId": security_id,
            "exchangeSegment": exchange_segment,
            "instrument": instrument,
            "expiryCode": 0,
            "oi": False,
            "fromDate": from_date,
            "toDate": to_date,
        }
        try:
            data = self._request_json("/charts/historical", payload=payload)
        except DhanClientError as error:
            if _is_no_data_error(error):
                return []
            raise
        return parse_historical_candles(data, symbol_hint=security_id, source="dhan_daily")

    def intraday_history(
        self,
        security_id: str,
        exchange_segment: str,
        instrument: str,
        from_date: str,
        to_date: str,
        interval: str = "1",
    ) -> list[Candle]:
        payload = {
            "securityId": security_id,
            "exchangeSegment": exchange_segment,
            "instrument": instrument,
            "interval": interval,
            "oi": False,
            "fromDate": from_date,
            "toDate": to_date,
        }
        try:
            data = self._request_json("/charts/intraday", payload=payload)
        except DhanClientError as error:
            if _is_no_data_error(error):
                return []
            raise
        return parse_historical_candles(data, symbol_hint=security_id, source="dhan_intraday_1m")

    def download_instrument_master(self, destination: Path, force: bool = False) -> Path:
        if destination.exists() and not force:
            return destination
        destination.parent.mkdir(parents=True, exist_ok=True)
        context = build_ssl_context(self.config)
        try:
            with urlopen(self.config.dhan.master_csv_url, timeout=45, context=context) as response:
                destination.write_bytes(response.read())
        except OSError as error:
            raise DhanClientError(f"Failed to download Dhan instrument master from {self.config.dhan.master_csv_url}") from error
        return destination

    def load_instrument_master(self, destination: Path, force: bool = False) -> list[Instrument]:
        path = self.download_instrument_master(destination, force=force)
        with path.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            instruments: list[Instrument] = []
            for row in reader:
                mapped_exchange_segment = map_exchange_segment(row["SEM_EXM_EXCH_ID"], row["SEM_SEGMENT"])
                if not mapped_exchange_segment:
                    continue
                instruments.append(
                    Instrument(
                        trading_symbol=str(row["SEM_TRADING_SYMBOL"]).strip(),
                        security_id=str(row["SEM_SMST_SECURITY_ID"]).strip(),
                        exchange_segment=mapped_exchange_segment,
                        instrument=str(row["SEM_INSTRUMENT_NAME"]).strip() or "EQUITY",
                        series=str(row["SEM_SERIES"]).strip() or "EQ",
                        company_name=str(row["SM_SYMBOL_NAME"]).strip(),
                    )
                )
        return instruments

    async def stream_ticks(
        self,
        instruments: Iterable[tuple[str, str]],
    ) -> AsyncIterator[Tick]:
        if not self.access_token:
            raise DhanClientError("Dhan live market feed requires an access token.")
        try:
            import websockets
        except ModuleNotFoundError as error:  # pragma: no cover - dependency guard
            raise DhanClientError("websockets dependency is required for live feed streaming") from error

        instrument_list = list(instruments)
        query = urlencode(
            {
                "version": 2,
                "token": self.access_token,
                "clientId": self.config.dhan.client_id,
                "authType": 2,
            }
        )
        url = f"{self.config.dhan.market_feed_url}?{query}"
        async with websockets.connect(url, ping_interval=10, ping_timeout=40) as websocket:
            request = {
                "RequestCode": 15,
                "InstrumentCount": len(instrument_list),
                "InstrumentList": [
                    {"ExchangeSegment": exchange_segment, "SecurityId": security_id}
                    for exchange_segment, security_id in instrument_list
                ],
            }
            await websocket.send(json.dumps(request))
            async for message in websocket:
                if not isinstance(message, (bytes, bytearray)):
                    continue
                packet = parse_feed_packet(bytes(message))
                if packet.response_code not in {2, 4, 8}:
                    continue
                yield Tick(
                    timestamp=datetime.fromtimestamp(int(packet.payload["timestamp"])),
                    price=float(packet.payload["ltp"]),
                    volume=float(packet.payload.get("volume", 0.0)),
                    security_id=packet.security_id,
                    exchange_segment=str(packet.exchange_segment_code),
                )

    def _request_json(
        self,
        path: str,
        payload: dict | None = None,
        method: str = "POST",
    ) -> dict:
        context = build_ssl_context(self.config)
        headers = {"Content-Type": "application/json"}
        if self.config.dhan.client_id:
            headers["client-id"] = self.config.dhan.client_id
        if self.access_token:
            headers["access-token"] = self.access_token
        data = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
        url = f"{self.config.dhan.api_base_url}{path}"
        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            self._wait_for_request_slot()
            request = Request(
                url,
                data=data,
                headers=headers,
                method=method,
            )
            try:
                with urlopen(request, timeout=45, context=context) as response:
                    return json.loads(response.read().decode("utf-8"))
            except HTTPError as error:
                message = self._http_error_message(error)
                if not self._should_retry_http(error.code, attempt):
                    raise DhanClientError(f"Request to {path} failed with HTTP {error.code}: {message}") from error
                last_error = error
                self._sleep_before_retry(attempt, reason=f"HTTP {error.code}")
            except OSError as error:
                if attempt >= self.max_retries:
                    raise DhanClientError(f"Request to {path} failed") from error
                last_error = error
                self._sleep_before_retry(attempt, reason=error.__class__.__name__)
        raise DhanClientError(f"Request to {path} failed after retries") from last_error

    def _wait_for_request_slot(self) -> None:
        if self.request_throttle_seconds <= 0:
            return
        now = time.monotonic()
        if now < self._next_request_at:
            time.sleep(self._next_request_at - now)
        self._next_request_at = time.monotonic() + self.request_throttle_seconds

    def _sleep_before_retry(self, attempt: int, *, reason: str) -> None:
        delay = min(2 ** attempt, 20)
        time.sleep(delay)

    @staticmethod
    def _should_retry_http(status_code: int, attempt: int) -> bool:
        if attempt < 0:
            return False
        return status_code == 429 or status_code >= 500

    @staticmethod
    def _http_error_message(error: HTTPError) -> str:
        try:
            raw = error.read().decode("utf-8").strip()
        except Exception:
            raw = ""
        return raw or (error.reason if isinstance(error.reason, str) else "HTTP request failed")


def parse_historical_candles(payload: dict, symbol_hint: str, source: str) -> list[Candle]:
    data = payload["data"] if "data" in payload else payload
    timestamps = [datetime.fromtimestamp(int(value)) for value in data["timestamp"]]
    candles: list[Candle] = []
    for index, timestamp in enumerate(timestamps):
        candles.append(
            Candle(
                timestamp=timestamp,
                open=float(data["open"][index]),
                high=float(data["high"][index]),
                low=float(data["low"][index]),
                close=float(data["close"][index]),
                volume=float(data.get("volume", [0.0] * len(timestamps))[index]),
                symbol=symbol_hint,
                source=source,
            )
        )
    return candles


def map_exchange_segment(exchange: str, segment: str) -> str | None:
    mapping = {
        ("NSE", "E"): "NSE_EQ",
        ("BSE", "E"): "BSE_EQ",
        ("NSE", "I"): "IDX_I",
        ("BSE", "I"): "IDX_B",
    }
    return mapping.get((exchange.strip(), segment.strip()))


def parse_feed_packet(message: bytes) -> FeedPacket:
    if len(message) < 16:
        raise DhanClientError(f"Malformed feed packet of length {len(message)}")
    response_code = message[0]
    exchange_segment_code = message[3]
    security_id = str(struct.unpack_from("<i", message, 4)[0])
    payload: dict[str, float | int]
    if response_code == 2:
        payload = {
            "ltp": struct.unpack_from("<f", message, 8)[0],
            "timestamp": struct.unpack_from("<i", message, 12)[0],
        }
    elif response_code == 4:
        payload = {
            "ltp": struct.unpack_from("<f", message, 8)[0],
            "timestamp": struct.unpack_from("<i", message, 14)[0],
            "volume": struct.unpack_from("<i", message, 22)[0],
        }
    elif response_code == 8:
        payload = {
            "ltp": struct.unpack_from("<f", message, 8)[0],
            "timestamp": struct.unpack_from("<i", message, 14)[0],
            "volume": struct.unpack_from("<i", message, 22)[0],
            "oi": struct.unpack_from("<i", message, 34)[0],
        }
    else:
        payload = {}
    return FeedPacket(
        response_code=response_code,
        exchange_segment_code=exchange_segment_code,
        security_id=security_id,
        payload=payload,
    )


def _is_no_data_error(error: DhanClientError) -> bool:
    text = str(error)
    return "DH-905" in text or "no data present" in text.lower()
