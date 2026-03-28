from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from .config import AppConfig
from .dhan_market_data import DhanHistoricalClient
from .models import OptionContract


class InstrumentSelectionError(RuntimeError):
    pass


def round_to_atm(price: float, strike_step: int) -> int:
    remainder = price % strike_step
    lower = price - remainder
    upper = lower + strike_step
    return int(upper if remainder >= strike_step / 2 else lower)


@dataclass
class OptionInstrumentSelector:
    config: AppConfig
    market_data: DhanHistoricalClient

    def select_nearest_weekly(self, underlying_price: float, trade_date: date, option_type: str) -> OptionContract:
        expiries = self.market_data.option_expiry_list(
            self.config.dhan.underlying_security_id,
            self.config.dhan.underlying_exchange_segment,
        )
        valid_expiries = [expiry for expiry in expiries if expiry >= trade_date.isoformat()]
        if not valid_expiries:
            raise InstrumentSelectionError("No valid option expiries returned by Dhan.")
        expiry = valid_expiries[0]
        strike = round_to_atm(underlying_price, self.config.strategy.atm_strike_step)
        chain = self.market_data.option_chain(
            self.config.dhan.underlying_security_id,
            self.config.dhan.underlying_exchange_segment,
            expiry,
        )
        strike_key = f"{float(strike):.6f}"
        option_bucket = chain["data"]["oc"].get(strike_key)
        if not option_bucket:
            raise InstrumentSelectionError(f"Strike {strike} not present in option chain for expiry {expiry}.")
        leg_key = "ce" if option_type == "CE" else "pe"
        leg = option_bucket[leg_key]
        return OptionContract(
            security_id=str(leg["security_id"]),
            expiry=expiry,
            strike=strike,
            option_type=option_type,
            exchange_segment=self.config.dhan.option_exchange_segment,
            instrument=self.config.dhan.option_instrument,
            last_price=float(leg.get("last_price", 0.0)),
        )
