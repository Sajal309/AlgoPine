from __future__ import annotations

from collections import defaultdict
from datetime import date
from statistics import median
from typing import Iterable

from .config import AppConfig
from .models import Candle, MarketRegime, ScanCandidate, SetupType, UniverseMember


def classify_regime(benchmark_bars: list[Candle], scan_date: date) -> MarketRegime:
    closes = [bar.close for bar in benchmark_bars if bar.trade_date <= scan_date]
    if len(closes) < 50:
        raise ValueError(f"Need at least 50 benchmark bars through {scan_date.isoformat()} to classify regime.")
    dma20 = sum(closes[-20:]) / 20.0
    dma50 = sum(closes[-50:]) / 50.0
    latest_close = closes[-1]
    if latest_close > dma50 and dma20 > dma50:
        return MarketRegime("strong", 1.0, latest_close, dma20, dma50)
    if latest_close > dma50:
        return MarketRegime("neutral", 0.5, latest_close, dma20, dma50)
    return MarketRegime("weak", 0.0, latest_close, dma20, dma50)


def scan_universe(
    config: AppConfig,
    members: list[UniverseMember],
    daily_bars_by_symbol: dict[str, list[Candle]],
    benchmark_bars: list[Candle],
    scan_date: date,
    execution_date: date,
) -> tuple[MarketRegime, list[ScanCandidate]]:
    regime = classify_regime(benchmark_bars, scan_date)
    tradable: list[tuple[UniverseMember, list[Candle], dict[str, float]]] = []
    raw_rs20: dict[str, float] = {}
    raw_rs60: dict[str, float] = {}
    raw_rel_volume: dict[str, float] = {}

    for member in members:
        history = [bar for bar in daily_bars_by_symbol.get(member.symbol, []) if bar.trade_date <= scan_date]
        if len(history) < max(config.scanner.rs_long_lookback + 1, 70):
            continue
        if member.symbol in {symbol.upper() for symbol in config.universe.exclusions}:
            continue
        latest = history[-1]
        traded_values = [bar.close * bar.volume for bar in history[-20:]]
        if latest.close < config.universe.min_close:
            continue
        if median(traded_values) < config.universe.min_median_traded_value:
            continue
        rs20 = latest.close / history[-(config.scanner.rs_short_lookback + 1)].close - 1.0
        rs60 = latest.close / history[-(config.scanner.rs_long_lookback + 1)].close - 1.0
        average_volume = _average([bar.volume for bar in history[-config.scanner.relative_volume_window - 1 : -1]])
        relative_volume = latest.volume / average_volume if average_volume else 0.0
        raw_rs20[member.symbol] = rs20
        raw_rs60[member.symbol] = rs60
        raw_rel_volume[member.symbol] = relative_volume
        tradable.append((member, history, {"rs20": rs20, "rs60": rs60, "relative_volume": relative_volume}))

    rs20_percentiles = percentile_ranks(raw_rs20)
    rs60_percentiles = percentile_ranks(raw_rs60)
    relvol_percentiles = percentile_ranks(raw_rel_volume)

    ranked: list[tuple[UniverseMember, list[Candle], dict[str, float]]] = []
    for member, history, metrics in tradable:
        symbol = member.symbol
        score = (
            0.45 * rs20_percentiles[symbol]
            + 0.35 * rs60_percentiles[symbol]
            + 0.20 * relvol_percentiles[symbol]
        )
        ranked.append((member, history, {**metrics, "score": score}))
    ranked.sort(key=lambda item: (item[2]["score"], item[0].symbol), reverse=True)

    candidates: list[ScanCandidate] = []
    for member, history, metrics in ranked[: config.scanner.top_n]:
        setup_type = detect_setup(config, history)
        if setup_type is None:
            continue
        latest = history[-1]
        candidates.append(
            ScanCandidate(
                scan_date=scan_date,
                execution_date=execution_date,
                symbol=member.symbol,
                company_name=member.company_name,
                industry=member.industry,
                security_id=member.security_id,
                exchange_segment=member.exchange_segment,
                instrument=member.instrument,
                setup_type=setup_type,
                score=round(metrics["score"], 6),
                rs20=round(metrics["rs20"], 6),
                rs60=round(metrics["rs60"], 6),
                relative_volume=round(metrics["relative_volume"], 6),
                trigger_price=latest.high,
                structural_stop=latest.low,
                previous_high=latest.high,
                previous_low=latest.low,
                setup_close=latest.close,
                regime=regime.label,
                risk_multiplier=regime.risk_multiplier,
                notes={"rank_score": round(metrics["score"], 6)},
            )
        )
    return regime, candidates


def detect_setup(config: AppConfig, history: list[Candle]) -> SetupType | None:
    latest = history[-1]
    previous = history[-2]
    prior = history[-3]
    closes = [bar.close for bar in history]
    recent_high = max(bar.high for bar in history[-20:])
    close_near_high = latest.close >= recent_high * (1.0 - config.scanner.price_near_high_pct)
    average_volume = _average([bar.volume for bar in history[-config.scanner.relative_volume_window - 1 : -1]])
    close_location = (
        (latest.close - latest.low) / (latest.high - latest.low)
        if latest.high != latest.low
        else 0.0
    )
    daily_return = latest.close / previous.close - 1.0
    ema9 = ema(closes, 9)
    ema21 = ema(closes, 21)
    if (
        average_volume
        and daily_return >= config.scanner.potent_day_return
        and close_location >= config.scanner.potent_day_close_location
        and latest.volume >= average_volume * config.scanner.potent_day_volume_multiple
    ):
        return "potent_day"
    if latest.high <= previous.high and latest.low >= previous.low and close_near_high:
        return "inside_day"
    if (
        ema9 is not None
        and ema21 is not None
        and latest.close > 0
        and abs(ema9 - ema21) / latest.close <= config.scanner.ema_compression_pct
        and close_near_high
    ):
        return "ema_compression"
    return None


def ema(values: list[float], period: int) -> float | None:
    if len(values) < period:
        return None
    multiplier = 2.0 / (period + 1)
    current = sum(values[:period]) / period
    for value in values[period:]:
        current = (value - current) * multiplier + current
    return current


def ema_series(bars: list[Candle], period: int) -> dict[date, float]:
    closes = [bar.close for bar in bars]
    if len(closes) < period:
        return {}
    multiplier = 2.0 / (period + 1)
    current = sum(closes[:period]) / period
    result: dict[date, float] = {bars[period - 1].trade_date: current}
    for index, value in enumerate(closes[period:], start=period):
        current = (value - current) * multiplier + current
        result[bars[index].trade_date] = current
    return result


def percentile_ranks(values_by_symbol: dict[str, float]) -> dict[str, float]:
    if not values_by_symbol:
        return {}
    ranked = sorted(values_by_symbol.items(), key=lambda item: item[1])
    if len(ranked) == 1:
        return {ranked[0][0]: 1.0}
    result: dict[str, float] = {}
    for index, (symbol, _) in enumerate(ranked):
        result[symbol] = index / (len(ranked) - 1)
    return result


def next_trading_date(benchmark_bars: list[Candle], scan_date: date) -> date | None:
    future = sorted({bar.trade_date for bar in benchmark_bars if bar.trade_date > scan_date})
    return future[0] if future else None


def trading_dates(benchmark_bars: list[Candle]) -> list[date]:
    return sorted({bar.trade_date for bar in benchmark_bars})


def previous_trading_date(benchmark_bars: list[Candle], current_date: date) -> date | None:
    previous = [trade_date for trade_date in trading_dates(benchmark_bars) if trade_date < current_date]
    return previous[-1] if previous else None


def _average(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0
