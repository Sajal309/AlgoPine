from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from datetime import date

from .models import PositionState


class PaperPortfolio:
    def __init__(self, initial_equity: float) -> None:
        self.initial_equity = initial_equity
        self.realized_pnl = 0.0
        self.positions: dict[str, PositionState] = {}
        self.entry_counts_by_date: dict[date, int] = defaultdict(int)

    def account_equity(self) -> float:
        return self.initial_equity + self.realized_pnl

    def open_positions_count(self) -> int:
        return len(self.positions)

    def has_symbol(self, symbol: str) -> bool:
        return symbol in self.positions

    def gross_exposure_value(self) -> float:
        return sum(position.entry_price * position.remaining_quantity for position in self.positions.values())

    def sector_exposure_value(self, industry: str) -> float:
        return sum(
            position.entry_price * position.remaining_quantity
            for position in self.positions.values()
            if position.industry == industry
        )

    def new_positions_today(self, trade_date: date) -> int:
        return self.entry_counts_by_date[trade_date]

    def add_position(self, position: PositionState) -> None:
        self.positions[position.symbol] = position
        self.entry_counts_by_date[position.entry_time.date()] += 1

    def update_position(self, position: PositionState) -> None:
        self.positions[position.symbol] = position

    def close_position(self, symbol: str) -> PositionState:
        position = self.positions.pop(symbol)
        self.realized_pnl += position.realized_pnl
        return position

    def mark_to_market_value(self, close_prices: dict[str, float]) -> float:
        value = 0.0
        for symbol, position in self.positions.items():
            close = close_prices.get(symbol, position.entry_price)
            value += (close - position.entry_price) * position.remaining_quantity
        return value
