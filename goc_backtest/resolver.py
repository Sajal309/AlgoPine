from __future__ import annotations

import json
import ssl
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Callable
from urllib.error import URLError
from urllib.parse import quote
from urllib.request import urlopen

from .models import NormalizedTrade, ResolvedInstrument, UnderlyingSpec


MONTHLY_FORMAT = "%y%b"

UNDERLYING_SPECS: dict[str, UnderlyingSpec] = {
    "NIFTY": UnderlyingSpec(symbol="NIFTY", strike_step=50, exchange="NSE", lot_size=65),
    "BANKNIFTY": UnderlyingSpec(symbol="BANKNIFTY", strike_step=100, exchange="NSE", lot_size=30),
    "SENSEX": UnderlyingSpec(symbol="SENSEX", strike_step=100, exchange="BSE", lot_size=20),
}


MONTH_TOKEN_OVERRIDES = {10: "O", 11: "N", 12: "D"}


class ResolutionError(RuntimeError):
    pass


@dataclass(frozen=True)
class SearchResponse:
    query: str
    payload: dict


FetchSearch = Callable[[str], SearchResponse]


def round_to_atm(price: float, step: int) -> int:
    remainder = price % step
    lower = price - remainder
    upper = lower + step
    return int(upper if remainder >= step / 2 else lower)


def default_fetch_search(query: str) -> SearchResponse:
    encoded = quote(query, safe="")
    url = f"https://gocharting.com/api/instruments/exactSearch?q={encoded}"
    try:
        with urlopen(url, timeout=20) as response:
            payload = json.load(response)
    except URLError as error:
        reason = getattr(error, "reason", None)
        if isinstance(reason, ssl.SSLCertVerificationError):
            insecure_context = ssl._create_unverified_context()
            with urlopen(url, timeout=20, context=insecure_context) as response:
                payload = json.load(response)
        else:
            raise
    return SearchResponse(query=query, payload=payload)


def resolve_option_contract(
    trade: NormalizedTrade,
    fetch_search: FetchSearch = default_fetch_search,
) -> ResolvedInstrument:
    spec = UNDERLYING_SPECS[trade.underlying]
    strike = round_to_atm(trade.entry_spot_price, spec.strike_step)

    valid_hits: list[ResolvedInstrument] = []
    for candidate in generate_symbol_candidates(spec.symbol, trade.entry_time.date(), strike, trade.option_side):
        response = fetch_search(f"{spec.exchange}:{candidate}")
        hit = pick_exact_hit(
            response=response,
            symbol=candidate,
            underlying=spec.symbol,
            exchange=spec.exchange,
            strike=strike,
            option_side=trade.option_side,
            trade_date=trade.entry_time.date(),
        )
        if hit:
            valid_hits.append(hit)

    if not valid_hits:
        raise ResolutionError(
            f"No exactSearch match found for {trade.underlying} trade #{trade.trade_no} "
            f"at strike {strike} {trade.option_side}"
        )

    valid_hits.sort(key=lambda hit: (hit.expiry, hit.symbol))
    return valid_hits[0]


def generate_symbol_candidates(underlying: str, trade_date: date, strike: int, option_side: str) -> list[str]:
    candidates: list[str] = []
    seen: set[str] = set()

    for offset in range(0, 15):
        expiry = trade_date + timedelta(days=offset)
        yy = expiry.strftime("%y")
        mon_short = expiry.strftime("%b").upper()
        dd = expiry.strftime("%d")
        month_token = MONTH_TOKEN_OVERRIDES.get(expiry.month, str(expiry.month))
        month_two_digit = expiry.strftime("%m")
        monthly = f"{underlying}{yy}{mon_short}{strike}{option_side}"
        weekly_compact = f"{underlying}{yy}{month_token}{dd}{strike}{option_side}"
        weekly_padded = f"{underlying}{yy}{month_two_digit}{dd}{strike}{option_side}"
        weekly_numeric = f"{underlying}{yy}{expiry.strftime('%m%d')}{strike}{option_side}"
        for candidate in (weekly_compact, weekly_padded, weekly_numeric, monthly):
            if candidate not in seen:
                seen.add(candidate)
                candidates.append(candidate)

    return candidates


def pick_exact_hit(
    response: SearchResponse,
    symbol: str,
    underlying: str,
    exchange: str,
    strike: int,
    option_side: str,
    trade_date: date,
) -> ResolvedInstrument | None:
    results = response.payload.get("payload", {}).get("results", [])
    for result in results:
        if result.get("symbol") != symbol:
            continue
        if result.get("exchange") != exchange:
            continue
        if result.get("segment") != "OPTIONS":
            continue
        if result.get("underlying_symbol") != underlying:
            continue
        if int(result.get("strike_price", 0)) != strike:
            continue
        if normalize_option_type(result.get("option_type")) != option_side:
            continue
        expiry = result.get("expiry")
        if not expiry or date.fromisoformat(expiry) < trade_date:
            continue
        return ResolvedInstrument(
            exchange=result["exchange"],
            segment=result["segment"],
            symbol=result["symbol"],
            name=result.get("name", result["symbol"]),
            expiry=expiry,
            strike_price=int(result["strike_price"]),
            option_type=normalize_option_type(result["option_type"]),
            underlying_symbol=result["underlying_symbol"],
            contract_size=int(result.get("contract_size", 1)),
            tick_size=float(result.get("tick_size", 0.05)),
            resolution_method="exact_search",
            source_query=response.query,
            raw=result,
        )
    return None


def normalize_option_type(option_type: str) -> str:
    value = option_type.upper()
    if value in {"CALL", "CE"}:
        return "CE"
    if value in {"PUT", "PE"}:
        return "PE"
    raise ValueError(f"Unknown option type: {option_type}")
