from __future__ import annotations

from calendar import monthrange
import json
import ssl
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import lru_cache
import time
from typing import Callable
from urllib.error import URLError
from urllib.parse import quote
from urllib.request import urlopen

from .models import NormalizedTrade, ResolvedInstrument, UnderlyingSpec


MONTHLY_FORMAT = "%y%b"

UNDERLYING_SPECS: dict[str, UnderlyingSpec] = {
    "NIFTY": UnderlyingSpec(symbol="NIFTY", strike_step=50, exchange="NSE", lot_size=65, weekly_expiry_weekday=1),
    "BANKNIFTY": UnderlyingSpec(symbol="BANKNIFTY", strike_step=100, exchange="NSE", lot_size=30),
    "SENSEX": UnderlyingSpec(symbol="SENSEX", strike_step=100, exchange="BSE", lot_size=20, weekly_expiry_weekday=1),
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
    return SearchResponse(query=query, payload=_fetch_search_payload(query))


@lru_cache(maxsize=2048)
def _fetch_search_payload(query: str) -> dict:
    encoded = quote(query, safe="")
    url = f"https://gocharting.com/api/instruments/exactSearch?q={encoded}"
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            with urlopen(url, timeout=20) as response:
                return json.load(response)
        except URLError as error:
            reason = getattr(error, "reason", None)
            if isinstance(reason, ssl.SSLCertVerificationError):
                insecure_context = ssl._create_unverified_context()
                with urlopen(url, timeout=20, context=insecure_context) as response:
                    return json.load(response)
            last_error = error
            if attempt == 2:
                raise
            time.sleep(1.5 * (attempt + 1))
    if last_error is not None:
        raise last_error
    raise RuntimeError(f"Unable to fetch exactSearch payload for {query}")


def strike_for_trade(price: float, step: int, option_side: str) -> int:
    lower = int(price // step) * step
    if option_side == "PE":
        return lower
    if option_side != "CE":
        raise ValueError(f"Unknown option side: {option_side}")
    return lower if abs(price - lower) < 1e-9 else lower + step


def resolve_option_contract(
    trade: NormalizedTrade,
    fetch_search: FetchSearch = default_fetch_search,
) -> ResolvedInstrument:
    spec = UNDERLYING_SPECS[trade.underlying]
    strike = strike_for_trade(trade.entry_spot_price, spec.strike_step, trade.option_side)
    for candidate in generate_symbol_candidates(spec.symbol, trade.entry_time.date(), strike, trade.option_side):
        response = fetch_search(f"{spec.exchange}:{candidate}")
        hit = pick_exact_hit(
            response=response,
            symbol=candidate,
            underlying=spec.symbol,
            exchange=spec.exchange,
            strike=strike,
            option_side=trade.option_side,
            min_expiry_date=max(trade.entry_time.date(), trade.exit_time.date()),
        )
        if hit:
            return hit

    raise ResolutionError(
        f"No exactSearch match found for {trade.underlying} trade #{trade.trade_no} "
        f"at strike {strike} {trade.option_side}"
    )


def generate_symbol_candidates(underlying: str, trade_date: date, strike: int, option_side: str) -> list[str]:
    candidates: list[str] = []
    seen: set[str] = set()
    spec = UNDERLYING_SPECS.get(underlying)

    current_monthly, next_monthly = candidate_monthly_expiries(trade_date)
    if spec is None or spec.weekly_expiry_weekday is None:
        _add_candidate(candidates, seen, monthly_symbol(underlying, current_monthly, strike, option_side))
        _add_candidate(candidates, seen, monthly_symbol(underlying, next_monthly, strike, option_side))
        return candidates

    prefer_monthly = is_monthly_expiry_week(trade_date, spec.weekly_expiry_weekday)
    if prefer_monthly:
        _add_candidate(candidates, seen, monthly_symbol(underlying, current_monthly, strike, option_side))

    for offset in range(0, 15):
        expiry = trade_date + timedelta(days=offset)
        for candidate in weekly_symbols(underlying, expiry, strike, option_side):
            _add_candidate(candidates, seen, candidate)

    _add_candidate(candidates, seen, monthly_symbol(underlying, current_monthly, strike, option_side))
    _add_candidate(candidates, seen, monthly_symbol(underlying, next_monthly, strike, option_side))

    return candidates


def weekly_symbols(underlying: str, expiry: date, strike: int, option_side: str) -> tuple[str, str, str]:
    yy = expiry.strftime("%y")
    dd = expiry.strftime("%d")
    month_token = MONTH_TOKEN_OVERRIDES.get(expiry.month, str(expiry.month))
    month_two_digit = expiry.strftime("%m")
    return (
        f"{underlying}{yy}{month_token}{dd}{strike}{option_side}",
        f"{underlying}{yy}{month_two_digit}{dd}{strike}{option_side}",
        f"{underlying}{yy}{expiry.strftime('%m%d')}{strike}{option_side}",
    )


def monthly_symbol(underlying: str, expiry: date, strike: int, option_side: str) -> str:
    return f"{underlying}{expiry.strftime('%y%b').upper()}{strike}{option_side}"


def candidate_monthly_expiries(trade_date: date) -> tuple[date, date]:
    current_month = date(trade_date.year, trade_date.month, 1)
    next_month = date(trade_date.year + (1 if trade_date.month == 12 else 0), 1 if trade_date.month == 12 else trade_date.month + 1, 1)
    return (current_month, next_month)


def is_monthly_expiry_week(trade_date: date, expiry_weekday: int) -> bool:
    monthly_expiry = last_weekday_of_month(trade_date.year, trade_date.month, expiry_weekday)
    return monthly_expiry - timedelta(days=7) < trade_date <= monthly_expiry


def last_weekday_of_month(year: int, month: int, weekday: int) -> date:
    last_day = date(year, month, monthrange(year, month)[1])
    days_back = (last_day.weekday() - weekday) % 7
    return last_day - timedelta(days=days_back)


def _add_candidate(candidates: list[str], seen: set[str], candidate: str) -> None:
    if candidate not in seen:
        seen.add(candidate)
        candidates.append(candidate)


def pick_exact_hit(
    response: SearchResponse,
    symbol: str,
    underlying: str,
    exchange: str,
    strike: int,
    option_side: str,
    min_expiry_date: date,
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
        if not expiry or date.fromisoformat(expiry) < min_expiry_date:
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
