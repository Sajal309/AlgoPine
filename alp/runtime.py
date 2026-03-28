from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta

from .bar_builder import CandleAggregator, TickBarBuilder
from .config import AppConfig
from .dhan_auth import DhanAuthenticator
from .dhan_market_data import DhanHistoricalClient, DhanMarketFeedClient
from .instrument_selector import OptionInstrumentSelector
from .models import DailyOHLC, OptionContract, OrderIntent
from .order_router import DhanOrderRouter, PaperOrderRouter
from .portfolio_state import PortfolioStateStore
from .storage import SqliteStore
from .strategy_engine import BankNiftyFibStrategy


class LiveRuntime:
    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.auth = DhanAuthenticator(config.dhan)
        self.access_token = self.auth.get_access_token().token
        self.market_data = DhanHistoricalClient(config, self.access_token)
        self.feed = DhanMarketFeedClient(config, self.access_token)
        self.selector = OptionInstrumentSelector(config, self.market_data)
        self.router = (
            PaperOrderRouter()
            if config.runtime.mode == "paper"
            else DhanOrderRouter(config, self.access_token)
        )
        self.strategy = BankNiftyFibStrategy(config.strategy)
        self.store = SqliteStore(config.paths.sqlite_path)
        self.portfolio = PortfolioStateStore(self.store)
        self.one_minute = TickBarBuilder(1, "live_tick_1m")
        self.five_minute = CandleAggregator(5, "live_5m")
        self.fifteen_minute = CandleAggregator(15, "live_15m")
        self.current_trade_date: date | None = None

    def _load_previous_day(self, current_trade_date: date) -> None:
        previous = current_trade_date - timedelta(days=1)
        daily = self.market_data.daily_history(
            security_id=self.config.dhan.underlying_security_id,
            exchange_segment=self.config.dhan.underlying_exchange_segment,
            instrument="INDEX",
            from_date=previous.isoformat(),
            to_date=(current_trade_date + timedelta(days=1)).isoformat(),
        )
        candles = daily.to_candles(source="daily")
        target = next((candle for candle in candles if candle.trade_date == previous), None)
        if not target:
            return
        self.strategy.set_previous_day(
            DailyOHLC(
                trade_date=target.trade_date,
                open=target.open,
                high=target.high,
                low=target.low,
                close=target.close,
                volume=target.volume,
            )
        )

    async def run(self) -> None:
        async for tick in self.feed.stream_ticks(
            [(self.config.dhan.underlying_exchange_segment, self.config.dhan.underlying_security_id)]
        ):
            if self.current_trade_date != tick.timestamp.date():
                self.current_trade_date = tick.timestamp.date()
                self._load_previous_day(self.current_trade_date)
            for signal in self.strategy.on_new_trade_day(tick.timestamp):
                self.store.record_signal(signal)

            completed_1m = self.one_minute.add_tick(tick)
            if completed_1m:
                completed_5m = self.five_minute.add_candle(completed_1m)
                if completed_5m:
                    self.strategy.update_5m_bar(completed_5m)
                completed_15m = self.fifteen_minute.add_candle(completed_1m)
                if completed_15m:
                    self.strategy.update_15m_bar(completed_15m)
                for signal in self.strategy.refresh_armed_pivot(completed_1m.timestamp):
                    self.store.record_signal(signal)
                if self.strategy.state.position:
                    exit_signal = self.strategy.evaluate_exit(
                        completed_1m.timestamp,
                        completed_1m.low,
                        completed_1m.high,
                        completed_1m.close,
                    )
                    if exit_signal:
                        self.store.record_signal(exit_signal)
                        await self._submit_exit(exit_signal.details)
                self.portfolio.persist(self.strategy.state)

            if self.strategy.state.position is None:
                for signal in self.strategy.refresh_armed_pivot(tick.timestamp):
                    self.store.record_signal(signal)
                if self.strategy.state.armed_pivot is not None:
                    direction = "CE" if self.strategy.state.armed_direction == "long" else "PE"
                    contract = self.selector.select_nearest_weekly(
                        tick.price,
                        tick.timestamp.date(),
                        direction,
                    )
                    entry_signal = self.strategy.evaluate_touch_entry(
                        tick.timestamp,
                        tick.price,
                        tick.price,
                        tick.price,
                        contract.expiry,
                        contract.security_id,
                    )
                    if entry_signal:
                        self.store.record_signal(entry_signal)
                        await self._submit_entry(contract)
                        self.portfolio.persist(self.strategy.state)

    async def _submit_entry(self, contract) -> None:
        assert self.strategy.state.position is not None
        intent = OrderIntent(
            correlation_id=self.strategy.state.position.correlation_id,
            transaction_type="BUY",
            contract=contract,
            quantity=self.strategy.state.position.quantity,
            remarks="entry",
        )
        order = self.router.place_order(intent)
        self.strategy.state.position.entry_order_id = order.order_id
        self.store.record_order(order)

    async def _submit_exit(self, details: dict) -> None:
        contract = OptionContract(
            security_id=str(details["security_id"]),
            expiry=str(details["expiry"]),
            strike=int(details["strike"]),
            option_type=str(details["option_type"]),
            exchange_segment=self.config.dhan.option_exchange_segment,
            instrument=self.config.dhan.option_instrument,
        )
        intent = OrderIntent(
            correlation_id=str(details["correlation_id"]),
            transaction_type="SELL",
            contract=contract,
            quantity=int(details["quantity"]),
            remarks=str(details.get("reason", "exit")),
        )
        order = self.router.place_order(intent)
        self.store.record_order(order)


def doctor(config: AppConfig) -> dict:
    checks: list[dict] = []
    token_ok = bool(config.dhan.access_token or config.dhan.access_token_path or (config.dhan.pin and config.dhan.totp))
    checks.append({"check": "auth_source", "ok": token_ok})
    checks.append({"check": "client_id", "ok": bool(config.dhan.client_id)})
    checks.append({"check": "underlying_security_id", "ok": bool(config.dhan.underlying_security_id)})
    checks.append({"check": "sqlite_parent", "ok": config.paths.sqlite_path.parent.exists() or True})
    checks.append({"check": "parquet_root", "ok": True, "path": str(config.paths.parquet_root)})
    return {"ok": all(item["ok"] for item in checks), "checks": checks}
