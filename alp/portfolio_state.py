from __future__ import annotations

from dataclasses import asdict

from .models import PositionState, StrategyState
from .storage import SqliteStore


class PortfolioStateStore:
    def __init__(self, store: SqliteStore) -> None:
        self.store = store

    def persist(self, state: StrategyState) -> None:
        self.store.save_strategy_state(state)
        if state.position:
            self.store.save_position(state.position)

    def mark_closed(self, position: PositionState) -> None:
        self.store.close_position(position.correlation_id)

    def snapshot(self, state: StrategyState) -> dict:
        return asdict(state)
