from __future__ import annotations

from datetime import datetime
from typing import Any

from .config import AppConfig
from .costs import estimate_transaction_costs
from .models import BacktestTrade, Candle, PositionState, ScanCandidate, SignalEvent
from .portfolio import PaperPortfolio
from .risk import size_position, stop_width_pct


def locate_entry(
    config: AppConfig,
    portfolio: PaperPortfolio,
    candidate: ScanCandidate,
    bars: list[Candle],
) -> tuple[PositionState | None, list[SignalEvent], int | None]:
    if not bars:
        return None, [_skip(candidate, _first_timestamp(candidate, bars), "no_intraday_bars")], None
    opening_range = _opening_range(config, bars)
    if opening_range is None:
        return None, [_skip(candidate, bars[0].timestamp, "missing_opening_range")], None
    trigger_price = opening_range["high"] if candidate.setup_type == "potent_day" else candidate.trigger_price
    structural_stop = opening_range["low"] if candidate.setup_type == "potent_day" else candidate.structural_stop

    for index, bar in enumerate(bars):
        current_time = bar.timestamp.timetz().replace(tzinfo=None)
        if current_time < config.runtime.entry_window.start:
            continue
        if current_time > config.runtime.entry_window.end:
            break
        if bar.high < trigger_price:
            continue
        fill_index = min(index + 1, len(bars) - 1)
        fill_bar = bars[fill_index]
        entry_price = max(trigger_price, fill_bar.open)
        stop_price = structural_stop
        stop_source = "structural"
        if stop_width_pct(entry_price, stop_price) > config.risk.stop_width_cap_pct:
            stop_price = bar.low
            stop_source = "breakout_bar_low"
            if stop_price >= entry_price or stop_width_pct(entry_price, stop_price) > config.risk.stop_width_cap_pct:
                return None, [_skip(candidate, bar.timestamp, "stop_width_exceeds_4pct")], None
        decision = size_position(
            entry_price=entry_price,
            stop_price=stop_price,
            industry=candidate.industry,
            account_equity=portfolio.account_equity(),
            risk_multiplier=candidate.risk_multiplier,
            portfolio=portfolio,
            config=config.risk,
        )
        if decision.quantity <= 0:
            return None, [_skip(candidate, bar.timestamp, decision.reason)], None
        entry_costs = estimate_transaction_costs(
            config.costs,
            price=entry_price,
            quantity=decision.quantity,
            side="BUY",
        )
        position = PositionState(
            symbol=candidate.symbol,
            company_name=candidate.company_name,
            industry=candidate.industry,
            security_id=candidate.security_id,
            exchange_segment=candidate.exchange_segment,
            instrument=candidate.instrument,
            setup_type=candidate.setup_type,
            correlation_id=f"{candidate.symbol}-{fill_bar.timestamp.strftime('%Y%m%d%H%M%S')}",
            entry_scan_date=candidate.scan_date,
            entry_time=fill_bar.timestamp,
            entry_price=entry_price,
            quantity=decision.quantity,
            remaining_quantity=decision.quantity,
            initial_stop=stop_price,
            active_stop=stop_price,
            target_price=entry_price + (entry_price - stop_price) * config.risk.partial_take_profit_r,
            entry_reason=stop_source,
            planned_risk_amount=decision.risk_budget,
            actual_risk_amount=decision.actual_risk_amount,
            risk_utilization=decision.risk_utilization,
            transaction_costs=entry_costs.total,
            realized_pnl=-entry_costs.total,
        )
        signal = SignalEvent(
            signal_type="entry",
            timestamp=fill_bar.timestamp,
            symbol=candidate.symbol,
            price=entry_price,
            details={
                "setup_type": candidate.setup_type,
                "trigger_price": trigger_price,
                "stop_price": stop_price,
                "stop_source": stop_source,
                "quantity": decision.quantity,
                "score": candidate.score,
                "correlation_id": position.correlation_id,
                "risk_budget": round(decision.risk_budget, 4),
                "actual_risk_amount": round(decision.actual_risk_amount, 4),
                "risk_utilization": round(decision.risk_utilization, 4),
                "entry_costs": entry_costs.total,
            },
        )
        return position, [signal], fill_index
    return None, [_skip(candidate, bars[-1].timestamp, "no_breakout_in_window")], None


def process_position_day(
    config: AppConfig,
    position: PositionState,
    bars: list[Candle],
    *,
    daily_ema9: float | None,
    start_index: int = 0,
    force_close: bool = False,
) -> tuple[PositionState, list[SignalEvent], BacktestTrade | None]:
    if position.partial_exit_quantity > 0 and daily_ema9 is not None:
        position.active_stop = max(position.active_stop, position.entry_price, daily_ema9)

    signals: list[SignalEvent] = []
    partial_qty = int(position.quantity * config.risk.partial_take_profit_fraction)
    for index in range(start_index, len(bars)):
        bar = bars[index]
        next_bar = bars[index + 1] if index + 1 < len(bars) else None
        next_open = next_bar.open if next_bar else bar.close
        next_time = next_bar.timestamp if next_bar else bar.timestamp
        if bar.low <= position.active_stop:
            exit_price = min(position.active_stop, next_open)
            closed = _close_position(config, position, next_time, exit_price, "hard_stop")
            signals.append(
                SignalEvent(
                    signal_type="exit",
                    timestamp=next_time,
                    symbol=position.symbol,
                    price=exit_price,
                    details={"reason": "hard_stop", "correlation_id": position.correlation_id},
                )
            )
            return closed, signals, _trade_from_position(closed)
        if (
            partial_qty > 0
            and position.partial_exit_quantity == 0
            and partial_qty < position.remaining_quantity
            and bar.high >= position.target_price
        ):
            partial_price = min(position.target_price, next_open)
            realized = (partial_price - position.entry_price) * partial_qty
            exit_costs = estimate_transaction_costs(
                config.costs,
                price=partial_price,
                quantity=partial_qty,
                side="SELL",
            )
            position.remaining_quantity -= partial_qty
            position.partial_exit_quantity = partial_qty
            position.partial_exit_price = partial_price
            position.partial_exit_time = next_time
            position.gross_realized_pnl += realized
            position.transaction_costs += exit_costs.total
            position.realized_pnl += realized - exit_costs.total
            position.active_stop = max(position.active_stop, position.entry_price, daily_ema9 or position.entry_price)
            signals.append(
                SignalEvent(
                    signal_type="partial_exit",
                    timestamp=next_time,
                    symbol=position.symbol,
                    price=partial_price,
                    details={
                        "quantity": partial_qty,
                        "correlation_id": position.correlation_id,
                        "exit_costs": exit_costs.total,
                    },
                )
            )

    if bars:
        close_bar = bars[-1]
        if daily_ema9 is not None and close_bar.close < daily_ema9:
            closed = _close_position(config, position, close_bar.timestamp, close_bar.close, "close_below_ema9")
            signals.append(
                SignalEvent(
                    signal_type="exit",
                    timestamp=close_bar.timestamp,
                    symbol=position.symbol,
                    price=close_bar.close,
                    details={"reason": "close_below_ema9", "correlation_id": position.correlation_id},
                )
            )
            return closed, signals, _trade_from_position(closed)
        if force_close:
            closed = _close_position(config, position, close_bar.timestamp, close_bar.close, "force_close")
            signals.append(
                SignalEvent(
                    signal_type="exit",
                    timestamp=close_bar.timestamp,
                    symbol=position.symbol,
                    price=close_bar.close,
                    details={"reason": "force_close", "correlation_id": position.correlation_id},
                )
            )
            return closed, signals, _trade_from_position(closed)
    return position, signals, None


def _close_position(
    config: AppConfig,
    position: PositionState,
    exit_time: datetime,
    exit_price: float,
    reason: str,
) -> PositionState:
    remaining_gross = (exit_price - position.entry_price) * position.remaining_quantity
    exit_costs = estimate_transaction_costs(
        config.costs,
        price=exit_price,
        quantity=position.remaining_quantity,
        side="SELL",
    )
    realized = position.realized_pnl + remaining_gross - exit_costs.total
    position.gross_realized_pnl += remaining_gross
    position.transaction_costs += exit_costs.total
    position.remaining_quantity = 0
    position.exit_time = exit_time
    position.exit_price = exit_price
    position.exit_reason = reason
    position.realized_pnl = realized
    return position


def _trade_from_position(position: PositionState) -> BacktestTrade:
    realized_r = position.realized_pnl / position.actual_risk_amount if position.actual_risk_amount > 0 else 0.0
    return BacktestTrade(
        symbol=position.symbol,
        company_name=position.company_name,
        industry=position.industry,
        setup_type=position.setup_type,
        entry_time=position.entry_time,
        exit_time=position.exit_time or position.entry_time,
        entry_price=position.entry_price,
        exit_price=position.exit_price or position.entry_price,
        quantity=position.quantity,
        partial_exit_price=position.partial_exit_price,
        partial_exit_quantity=position.partial_exit_quantity,
        gross_pnl=round(position.gross_realized_pnl, 4),
        transaction_costs=round(position.transaction_costs, 4),
        realized_pnl=round(position.realized_pnl, 4),
        realized_r=round(realized_r, 4),
        actual_risk_amount=round(position.actual_risk_amount, 4),
        risk_utilization=round(position.risk_utilization, 4),
        reason=position.exit_reason or "unknown",
    )


def _opening_range(config: AppConfig, bars: list[Candle]) -> dict[str, float] | None:
    selected = [
        bar
        for bar in bars
        if config.runtime.orb_window.start <= bar.timestamp.time() < config.runtime.orb_window.end
    ]
    if not selected:
        return None
    return {
        "high": max(bar.high for bar in selected),
        "low": min(bar.low for bar in selected),
    }


def _skip(candidate: ScanCandidate, timestamp: datetime, reason: str) -> SignalEvent:
    return SignalEvent(
        signal_type="skip",
        timestamp=timestamp,
        symbol=candidate.symbol,
        price=candidate.setup_close,
        details={"reason": reason, "setup_type": candidate.setup_type},
    )


def _first_timestamp(candidate: ScanCandidate, bars: list[Candle]) -> datetime:
    if bars:
        return bars[0].timestamp
    return datetime.combine(candidate.execution_date, config_time_stub())


def config_time_stub():
    from datetime import time

    return time(9, 15)
