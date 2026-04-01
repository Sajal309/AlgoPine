from __future__ import annotations

from dataclasses import dataclass

from .config import CostConfig


@dataclass(frozen=True)
class TransactionCostBreakdown:
    turnover: float
    brokerage: float
    stt: float
    exchange_transaction_charge: float
    sebi_charge: float
    stamp_duty: float
    gst: float
    total: float


def estimate_transaction_costs(config: CostConfig, *, price: float, quantity: int, side: str) -> TransactionCostBreakdown:
    turnover = max(price, 0.0) * max(quantity, 0)
    brokerage = turnover * config.brokerage_pct / 100.0
    exchange_transaction_charge = turnover * config.exchange_txn_pct / 100.0
    sebi_charge = turnover * config.sebi_turnover_pct / 100.0
    stt_rate = config.stt_buy_pct if side.upper() == "BUY" else config.stt_sell_pct
    stt = turnover * stt_rate / 100.0
    stamp_duty = turnover * config.stamp_duty_buy_pct / 100.0 if side.upper() == "BUY" else 0.0
    gst = (brokerage + exchange_transaction_charge + sebi_charge) * config.gst_pct / 100.0
    total = brokerage + stt + exchange_transaction_charge + sebi_charge + stamp_duty + gst
    return TransactionCostBreakdown(
        turnover=round(turnover, 4),
        brokerage=round(brokerage, 4),
        stt=round(stt, 4),
        exchange_transaction_charge=round(exchange_transaction_charge, 4),
        sebi_charge=round(sebi_charge, 4),
        stamp_duty=round(stamp_duty, 4),
        gst=round(gst, 4),
        total=round(total, 4),
    )
