from __future__ import annotations

from datetime import date

from .backfill import load_daily_dataset, load_intraday_dataset
from .config import AppConfig
from .dhan_client import DhanClient
from .models import BacktestResult, ScanCandidate, SignalEvent
from .portfolio import PaperPortfolio
from .scanner import ema_series, previous_trading_date, scan_universe
from .signals import locate_entry, process_position_day
from .universe import benchmark_member, resolve_universe_members


def run_backtest(
    config: AppConfig,
    client: DhanClient | None,
    start: date,
    end: date,
) -> BacktestResult:
    members = resolve_universe_members(config, client or DhanClient(config))
    benchmark = benchmark_member(config)
    daily_bars_by_symbol, benchmark_bars = load_daily_dataset(config, client, members, benchmark, end)
    members_by_symbol = {member.symbol: member for member in members}
    trade_dates = [bar.trade_date for bar in benchmark_bars if start <= bar.trade_date <= end]
    intraday_bars: dict[str, dict[date, list]] = {}
    ema9_lookup = {
        symbol: ema_series(bars, 9)
        for symbol, bars in daily_bars_by_symbol.items()
    }
    portfolio = PaperPortfolio(config.risk.account_equity)
    signals: list[SignalEvent] = []
    trades = []
    candidates_out: list[dict] = []
    equity_curve: list[dict] = []
    daily_pnl: list[dict] = []

    def ensure_intraday(symbols: list[str], trade_date: date) -> None:
        missing = [symbol for symbol in symbols if trade_date not in intraday_bars.get(symbol, {})]
        if not missing:
            return
        loaded = load_intraday_dataset(config, client, members_by_symbol, missing, trade_date, trade_date)
        for symbol, grouped in loaded.items():
            intraday_bars.setdefault(symbol, {}).update(grouped)

    for current_date in sorted(set(trade_dates)):
        realized_before = portfolio.realized_pnl
        close_prices = {}
        open_symbols = list(portfolio.positions)
        ensure_intraday(open_symbols, current_date)
        for symbol in open_symbols:
            bars = intraday_bars.get(symbol, {}).get(current_date, [])
            if bars:
                close_prices[symbol] = bars[-1].close
            position = portfolio.positions[symbol]
            processed, day_signals, trade = process_position_day(
                config,
                position,
                bars,
                daily_ema9=ema9_lookup.get(symbol, {}).get(current_date),
                start_index=0,
                force_close=False,
            )
            signals.extend(day_signals)
            if trade:
                trades.append(trade)
                portfolio.close_position(symbol)
            else:
                portfolio.update_position(processed)

        scan_date = previous_trading_date(benchmark_bars, current_date)
        if scan_date is not None:
            _, candidates = scan_universe(config, members, daily_bars_by_symbol, benchmark_bars, scan_date, current_date)
            ensure_intraday([candidate.symbol for candidate in candidates], current_date)
            candidates_out.extend(
                {
                    "scan_date": candidate.scan_date.isoformat(),
                    "execution_date": candidate.execution_date.isoformat(),
                    "symbol": candidate.symbol,
                    "setup_type": candidate.setup_type,
                    "score": candidate.score,
                    "regime": candidate.regime,
                    "risk_multiplier": candidate.risk_multiplier,
                    "trigger_price": candidate.trigger_price,
                    "stop_price": candidate.structural_stop,
                }
                for candidate in candidates
            )
            new_entries = 0
            for candidate in candidates:
                if candidate.risk_multiplier <= 0:
                    continue
                if portfolio.open_positions_count() >= config.risk.max_positions:
                    break
                if portfolio.new_positions_today(current_date) >= config.risk.max_new_positions_per_day:
                    break
                if new_entries >= config.risk.max_new_positions_per_day:
                    break
                if portfolio.has_symbol(candidate.symbol):
                    continue
                bars = intraday_bars.get(candidate.symbol, {}).get(current_date, [])
                position, entry_signals, fill_index = locate_entry(config, portfolio, candidate, bars)
                signals.extend(entry_signals)
                if position is None or fill_index is None:
                    continue
                portfolio.add_position(position)
                new_entries += 1
                close_prices[candidate.symbol] = bars[-1].close if bars else position.entry_price
                processed, day_signals, trade = process_position_day(
                    config,
                    position,
                    bars,
                    daily_ema9=ema9_lookup.get(candidate.symbol, {}).get(current_date),
                    start_index=fill_index,
                    force_close=False,
                )
                signals.extend(day_signals)
                if trade:
                    trades.append(trade)
                    portfolio.close_position(candidate.symbol)
                else:
                    portfolio.update_position(processed)

        equity_curve.append(
            {
                "date": current_date.isoformat(),
                "cash_equity": round(portfolio.account_equity(), 4),
                "equity": round(portfolio.account_equity() + portfolio.mark_to_market_value(close_prices), 4),
                "open_positions": portfolio.open_positions_count(),
            }
        )
        daily_pnl.append(
            {
                "date": current_date.isoformat(),
                "realized_pnl": round(portfolio.realized_pnl - realized_before, 4),
                "cumulative_realized_pnl": round(portfolio.realized_pnl, 4),
            }
        )

    final_symbols = list(portfolio.positions)
    ensure_intraday(final_symbols, end)
    for symbol in final_symbols:
        position = portfolio.positions[symbol]
        final_bars = intraday_bars.get(symbol, {}).get(end, [])
        final_slice = final_bars[-1:] if final_bars else []
        processed, day_signals, trade = process_position_day(
            config,
            position,
            final_slice,
            daily_ema9=ema9_lookup.get(symbol, {}).get(end),
            start_index=0,
            force_close=True,
        )
        signals.extend(day_signals)
        if trade:
            trades.append(trade)
            portfolio.close_position(symbol)
        else:
            portfolio.update_position(processed)

    return BacktestResult(
        trades=trades,
        signals=signals,
        equity_curve=equity_curve,
        daily_pnl=daily_pnl,
        candidates=candidates_out,
        metadata={
            "from": start.isoformat(),
            "to": end.isoformat(),
            "trades": len(trades),
            "signals": len(signals),
            "candidates": len(candidates_out),
            "strategy": "india_momentum",
        },
    )
