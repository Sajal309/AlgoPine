from __future__ import annotations

import asyncio
import json
import struct
from dataclasses import dataclass
from datetime import datetime
from typing import AsyncIterator, Iterable
from urllib.parse import urlencode
from urllib.request import Request

from .config import AppConfig
from .http_utils import json_request
from .models import HistoricalSeries, Tick


class MarketDataError(RuntimeError):
    pass


@dataclass(frozen=True)
class FeedPacket:
    response_code: int
    exchange_segment_code: int
    security_id: str
    payload: dict


class DhanHistoricalClient:
    def __init__(self, config: AppConfig, access_token: str) -> None:
        self.config = config
        self.access_token = access_token

    def daily_history(
        self,
        security_id: str,
        exchange_segment: str,
        instrument: str,
        from_date: str,
        to_date: str,
    ) -> HistoricalSeries:
        payload = {
            "securityId": security_id,
            "exchangeSegment": exchange_segment,
            "instrument": instrument,
            "expiryCode": 0,
            "oi": False,
            "fromDate": from_date,
            "toDate": to_date,
        }
        data = self._post("/charts/historical", payload)
        return parse_historical_series(data)

    def intraday_history(
        self,
        security_id: str,
        exchange_segment: str,
        instrument: str,
        interval: str,
        from_date: str,
        to_date: str,
        *,
        oi: bool = False,
    ) -> HistoricalSeries:
        payload = {
            "securityId": security_id,
            "exchangeSegment": exchange_segment,
            "instrument": instrument,
            "interval": interval,
            "oi": oi,
            "fromDate": from_date,
            "toDate": to_date,
        }
        data = self._post("/charts/intraday", payload)
        return parse_historical_series(data)

    def rolling_option_history(
        self,
        security_id: str,
        interval: str,
        expiry_flag: str,
        expiry_code: int,
        strike: str,
        option_type: str,
        from_date: str,
        to_date: str,
    ) -> HistoricalSeries:
        normalized_expiry_code = max(int(expiry_code), 1)
        payload = {
            "exchangeSegment": self.config.dhan.option_exchange_segment,
            "interval": interval,
            "securityId": int(security_id),
            "instrument": self.config.dhan.option_instrument,
            "expiryFlag": expiry_flag,
            "expiryCode": normalized_expiry_code,
            "strike": strike,
            "drvOptionType": option_type,
            "requiredData": ["open", "high", "low", "close", "volume", "spot", "strike"],
            "fromDate": from_date,
            "toDate": to_date,
        }
        data = self._post("/charts/rollingoption", payload)
        leg_key = "ce" if option_type == "CALL" else "pe"
        leg = data["data"][leg_key]
        return parse_historical_series(leg)

    def option_expiry_list(self, underlying_security_id: str, underlying_segment: str) -> list[str]:
        payload = {
            "UnderlyingScrip": int(underlying_security_id),
            "UnderlyingSeg": underlying_segment,
        }
        data = self._post("/optionchain/expirylist", payload, include_client_id=True)
        return list(data["data"])

    def option_chain(self, underlying_security_id: str, underlying_segment: str, expiry: str) -> dict:
        payload = {
            "UnderlyingScrip": int(underlying_security_id),
            "UnderlyingSeg": underlying_segment,
            "Expiry": expiry,
        }
        return self._post("/optionchain", payload, include_client_id=True)

    def profile(self) -> dict:
        return self._get("/profile")

    def _post(self, path: str, payload: dict, *, include_client_id: bool = False) -> dict:
        headers = {
            "access-token": self.access_token,
            "client-id": self.config.dhan.client_id,
        }
        request = Request(
            f"{self.config.dhan.api_base_url}{path}",
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json", **headers},
        )
        return json_request(request, timeout=30, dhan_config=self.config.dhan)

    def _get(self, path: str) -> dict:
        request = Request(
            f"{self.config.dhan.api_base_url}{path}",
            method="GET",
            headers={
                "access-token": self.access_token,
                "client-id": self.config.dhan.client_id,
            },
        )
        return json_request(request, timeout=20, dhan_config=self.config.dhan)


class DhanMarketFeedClient:
    def __init__(self, config: AppConfig, access_token: str) -> None:
        self.config = config
        self.access_token = access_token

    async def stream_ticks(
        self,
        instruments: Iterable[tuple[str, str]],
    ) -> AsyncIterator[Tick]:
        try:
            import websockets
        except ModuleNotFoundError as error:  # pragma: no cover - dependency guard
            raise MarketDataError("websockets dependency is required for live feed streaming") from error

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
                "RequestCode": self.config.dhan.market_feed_request_code,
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
                ltp = float(packet.payload["ltp"])
                timestamp = datetime.fromtimestamp(packet.payload["timestamp"])
                yield Tick(
                    timestamp=timestamp,
                    price=ltp,
                    volume=float(packet.payload.get("volume", 0.0)),
                    security_id=packet.security_id,
                    exchange_segment=str(packet.exchange_segment_code),
                )


def parse_historical_series(payload: dict) -> HistoricalSeries:
    data = payload["data"] if "data" in payload else payload
    timestamps = [datetime.fromtimestamp(item) for item in data["timestamp"]]
    extra = {
        key: list(values)
        for key, values in data.items()
        if key not in {"timestamp", "open", "high", "low", "close", "volume", "oi"}
    }
    return HistoricalSeries(
        timestamps=timestamps,
        open=[float(value) for value in data["open"]],
        high=[float(value) for value in data["high"]],
        low=[float(value) for value in data["low"]],
        close=[float(value) for value in data["close"]],
        volume=[float(value) for value in data.get("volume", [0.0] * len(timestamps))],
        open_interest=[float(value) for value in data["oi"]] if "oi" in data else None,
        extra=extra,
    )


def parse_feed_packet(message: bytes) -> FeedPacket:
    if len(message) < 16:
        raise MarketDataError(f"Malformed feed packet of length {len(message)}")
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
