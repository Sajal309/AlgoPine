from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import math
from typing import Any

from .models import InputField
from .runtime_api import Bar, StrategyDefinition


ADVANCED_LIQUIDITY_MARKERS = (
    "type Liquidity",
    "buyZones",
    "sellZones",
    "strategy.exit(",
    "request.security(",
    "entryExpiryBars",
)


@dataclass
class LiquidityZone:
    side: str
    top: float
    bottom: float
    pivot_price: float
    start_index: int
    end_index: int
    broken: bool = False
    broken_top: bool = False
    broken_bottom: bool = False


@dataclass
class AggregateBar:
    timestamp: str
    open: float
    high: float
    low: float
    close: float
    volume: float
    start_index: int
    end_index: int


def is_advanced_liquidity_mtf_source(source: str) -> bool:
    score = sum(1 for marker in ADVANCED_LIQUIDITY_MARKERS if marker in source)
    return score >= 4 and "triggerTfMin" in source and "entryTfMin" in source


def build_advanced_liquidity_strategy(
    *,
    name: str,
    input_schema: list[InputField],
    defaults: dict[str, Any],
    source_hash: str | None = None,
) -> StrategyDefinition:
    def run(bars: list[Bar], params: dict[str, Any]) -> dict[str, Any]:
        merged = {**defaults, **params}
        return execute_advanced_liquidity_strategy(name=name, bars=bars, params=merged, source_hash=source_hash)

    return StrategyDefinition(
        name=name,
        description="Native advanced liquidity/MTF runtime for supported Pine strategy family.",
        input_schema=input_schema,
        run=run,
        metadata={"family": "advanced_liquidity_mtf", "source_hash": source_hash},
    )


def execute_advanced_liquidity_strategy(*, name: str, bars: list[Bar], params: dict[str, Any], source_hash: str | None) -> dict[str, Any]:
    if not bars:
        return {
            "indicator_series": [],
            "closed_trades": [],
            "annotations": [],
            "custom_markers": [],
            "custom_spans": [],
            "stop_target_markers": [],
            "chart_mode": "algopine_local_chart",
        }

    rows = [
        {
            "timestamp": bar.timestamp,
            "open": float(bar.open),
            "high": float(bar.high),
            "low": float(bar.low),
            "close": float(bar.close),
            "volume": float(getattr(bar, "volume", 0.0) or 0.0),
        }
        for bar in bars
    ]
    timestamps = [datetime.fromisoformat(row["timestamp"]) for row in rows]
    base_minutes = infer_base_minutes(timestamps)

    data_mode = str(params.get("dataMode", "Historical"))
    pivot_len = max(int(params.get("pivotLen", 5)), 1)
    liq_atr_len = max(int(params.get("liqAtrLen", 10)), 1)
    margin_input = max(float(params.get("marginInput", 4.2)), 0.1)
    min_cluster = max(int(params.get("minCluster", 3)), 2)
    visible_liq = max(int(params.get("visLiq", 10)), 1)
    trigger_tf_min = max(int(params.get("triggerTfMin", 1)), base_minutes)
    entry_tf_min = max(int(params.get("entryTfMin", 1)), base_minutes)
    entry_expiry_bars = max(int(params.get("entryExpiryBars", 1)), 1)
    init_atr_len = max(int(params.get("initAtrLen", 10)), 1)
    init_atr_mult = float(params.get("initAtrMult", 8.0))
    rr_ratio = float(params.get("rrRatio", 7.0))
    step1_trigger_pct = float(params.get("step1TriggerPct", 20.0))
    step1_move_to_risk_pct = float(params.get("step1MoveToRiskPct", 50.0))
    step2_trigger_pct = float(params.get("step2TriggerPct", 40.0))
    step2_move_to_risk_pct = float(params.get("step2MoveToRiskPct", 0.0))
    step3_trigger_pct = float(params.get("step3TriggerPct", 70.0))
    step3_move_to_target_pct = float(params.get("step3MoveToTargetPct", 50.0))
    use_rr_exit = bool(params.get("useRRExit", True))
    use_liquidity_sl = bool(params.get("useLiquiditySL", True))
    use_atr_init_sl = bool(params.get("useAtrInitSL", True))
    enable_long = bool(params.get("enableLong", True))
    enable_short = bool(params.get("enableShort", True))
    enable_morning = bool(params.get("enableMorning", True))
    enable_afternoon = bool(params.get("enableAfternoon", True))
    morning_session = str(params.get("morningSession", "0915-1515"))
    afternoon_session = str(params.get("afternoonSession", "0915-1515"))
    max_morning_trades = max(int(params.get("maxMorningTrades", 1)), 0)
    max_afternoon_trades = max(int(params.get("maxAfternoonTrades", 1)), 0)
    enable_eod_exit = bool(params.get("enableEodExit", True))
    eod_hour = int(params.get("eodHour", 15))
    eod_minute = int(params.get("eodMinute", 15))
    use_buy_liq_time_filter = bool(params.get("useBuyLiqTimeFilter", True))
    use_sell_liq_time_filter = bool(params.get("useSellLiqTimeFilter", True))
    buy_liq_session = str(params.get("buyLiqSession", "0915-1515"))
    sell_liq_session = str(params.get("sellLiqSession", "0915-1515"))
    show_buy_liq = bool(params.get("showBuyLiq", True))
    show_sell_liq = bool(params.get("showSellLiq", True))
    buy_color = normalize_color(params.get("buyColor", "#fa451c"), "#fa451c")
    sell_color = normalize_color(params.get("sellColor", "#1ce4fa"), "#1ce4fa")
    initial_capital = float(params.get("__initial_capital", 1_000_000.0))
    order_size_pct = float(params.get("__order_size_pct", 100.0))

    today_key = timestamps[-1].year * 10000 + timestamps[-1].month * 100 + timestamps[-1].day
    highs = [row["high"] for row in rows]
    lows = [row["low"] for row in rows]
    closes = [row["close"] for row in rows]
    liq_atr = atr_values(rows, liq_atr_len)
    band_series = [(value / (10.0 / margin_input)) if value is not None else None for value in liq_atr]
    ph_series = pivot_high_series(highs, pivot_len, 1)
    pl_series = pivot_low_series(lows, pivot_len, 1)

    trigger_bars = aggregate_bars(rows, trigger_tf_min)
    entry_bars = aggregate_bars(rows, entry_tf_min)
    trigger_by_start = {bar.start_index: idx for idx, bar in enumerate(trigger_bars)}
    entry_by_start = {bar.start_index: idx for idx, bar in enumerate(entry_bars)}
    entry_atr = atr_values_from_aggregate(entry_bars, init_atr_len)

    zz_dir: list[int] = []
    zz_bar: list[int] = []
    zz_price: list[float] = []
    buy_zones: list[LiquidityZone] = []
    sell_zones: list[LiquidityZone] = []

    morning_trades = 0
    afternoon_trades = 0
    eod_done_today = False
    entry_bar_counter = 0

    short_state = 0
    short_zone_top: float | None = None
    short_zone_bottom: float | None = None
    short_sweep_high: float | None = None
    short_confirm_entry_bar: int | None = None

    long_state = 0
    long_zone_top: float | None = None
    long_zone_bottom: float | None = None
    long_sweep_low: float | None = None
    long_confirm_entry_bar: int | None = None

    position: dict[str, Any] | None = None
    closed_trades: list[dict[str, Any]] = []
    cumulative_pnl = 0.0

    active_stop_series: list[float | None] = [None] * len(rows)
    active_target_series: list[float | None] = [None] * len(rows)
    long_step1_series: list[float | None] = [None] * len(rows)
    long_step2_series: list[float | None] = [None] * len(rows)
    long_step3_series: list[float | None] = [None] * len(rows)
    short_step1_series: list[float | None] = [None] * len(rows)
    short_step2_series: list[float | None] = [None] * len(rows)
    short_step3_series: list[float | None] = [None] * len(rows)

    custom_markers: list[dict[str, Any]] = []
    stop_target_markers: list[dict[str, Any]] = []

    for index, row in enumerate(rows):
        ts = timestamps[index]
        bar_day_key = ts.year * 10000 + ts.month * 100 + ts.day
        scope_ok = data_mode == "Historical" or bar_day_key == today_key
        band = band_series[index] or 0.0

        new_day = index == 0 or timestamps[index - 1].date() != ts.date()
        if new_day:
            morning_trades = 0
            afternoon_trades = 0
            eod_done_today = False

        if index in entry_by_start:
            entry_bar_counter += 1

        in_morning = enable_morning and in_session(ts, morning_session)
        in_afternoon = enable_afternoon and in_session(ts, afternoon_session)
        use_session_filter = enable_morning or enable_afternoon

        session_type = 0
        if in_morning and morning_trades < max_morning_trades:
            session_type = 1
        elif in_afternoon and afternoon_trades < max_afternoon_trades:
            session_type = 2
        session_allowed = (not use_session_filter) or session_type != 0

        if ph_series[index] is not None:
            x2 = index - 1
            y2 = highs[x2]
            last_dir = zz_dir[0] if zz_dir else 0
            if last_dir < 1:
                push_pivot(zz_dir, zz_bar, zz_price, 1, x2, y2)
            elif last_dir == 1 and zz_price and y2 > zz_price[0]:
                zz_bar[0] = x2
                zz_price[0] = y2
            buy_time_ok = (not use_buy_liq_time_filter) or in_session(ts, buy_liq_session)
            if scope_ok and buy_time_ok and zz_dir:
                zone = cluster_zone(
                    direction=1,
                    pivot_price=ph_series[index],
                    band=band,
                    min_cluster=min_cluster,
                    zz_dir=zz_dir,
                    zz_bar=zz_bar,
                    zz_price=zz_price,
                    side="buy",
                )
                if zone:
                    if buy_zones and buy_zones[0].start_index == zone.start_index:
                        buy_zones[0] = zone
                    else:
                        buy_zones.insert(0, zone)
                    if len(buy_zones) > visible_liq:
                        buy_zones = buy_zones[:visible_liq]

        if pl_series[index] is not None:
            x2 = index - 1
            y2 = lows[x2]
            last_dir = zz_dir[0] if zz_dir else 0
            if last_dir > -1:
                push_pivot(zz_dir, zz_bar, zz_price, -1, x2, y2)
            elif last_dir == -1 and zz_price and y2 < zz_price[0]:
                zz_bar[0] = x2
                zz_price[0] = y2
            sell_time_ok = (not use_sell_liq_time_filter) or in_session(ts, sell_liq_session)
            if scope_ok and sell_time_ok and zz_dir:
                zone = cluster_zone(
                    direction=-1,
                    pivot_price=pl_series[index],
                    band=band,
                    min_cluster=min_cluster,
                    zz_dir=zz_dir,
                    zz_bar=zz_bar,
                    zz_price=zz_price,
                    side="sell",
                )
                if zone:
                    if sell_zones and sell_zones[0].start_index == zone.start_index:
                        sell_zones[0] = zone
                    else:
                        sell_zones.insert(0, zone)
                    if len(sell_zones) > visible_liq:
                        sell_zones = sell_zones[:visible_liq]

        update_zone_status(buy_zones, row["close"], index)
        update_zone_status(sell_zones, row["close"], index)

        latest_buy = buy_zones[0] if buy_zones else None
        latest_sell = sell_zones[0] if sell_zones else None

        if index in trigger_by_start and trigger_by_start[index] > 0 and position is None and scope_ok:
            prev_trigger = trigger_bars[trigger_by_start[index] - 1]
            if enable_short and latest_buy:
                if short_state == 0 and prev_trigger.close > latest_buy.top:
                    short_state = 1
                    short_zone_top = latest_buy.top
                    short_zone_bottom = latest_buy.bottom
                    short_sweep_high = prev_trigger.high
                elif short_state == 1:
                    short_sweep_high = max(short_sweep_high or prev_trigger.high, prev_trigger.high)
                    if short_zone_bottom is not None and prev_trigger.close < short_zone_bottom:
                        short_state = 2
                        short_confirm_entry_bar = entry_bar_counter
                        custom_markers.append(
                            {
                                "id": f"short-setup-{index}",
                                "time": prev_trigger.timestamp,
                                "position": "aboveBar",
                                "shape": "arrowDown",
                                "color": "#f23645",
                                "text": "Short setup",
                            }
                        )
            if enable_long and latest_sell:
                if long_state == 0 and prev_trigger.close < latest_sell.bottom:
                    long_state = 1
                    long_zone_top = latest_sell.top
                    long_zone_bottom = latest_sell.bottom
                    long_sweep_low = prev_trigger.low
                elif long_state == 1:
                    long_sweep_low = min(long_sweep_low or prev_trigger.low, prev_trigger.low)
                    if long_zone_top is not None and prev_trigger.close > long_zone_top:
                        long_state = 2
                        long_confirm_entry_bar = entry_bar_counter
                        custom_markers.append(
                            {
                                "id": f"long-setup-{index}",
                                "time": prev_trigger.timestamp,
                                "position": "belowBar",
                                "shape": "arrowUp",
                                "color": "#22ab94",
                                "text": "Long setup",
                            }
                        )

        if short_state == 2 and short_confirm_entry_bar is not None and (entry_bar_counter - short_confirm_entry_bar) > entry_expiry_bars:
            short_state = 0
            short_zone_top = None
            short_zone_bottom = None
            short_sweep_high = None
            short_confirm_entry_bar = None
        if long_state == 2 and long_confirm_entry_bar is not None and (entry_bar_counter - long_confirm_entry_bar) > entry_expiry_bars:
            long_state = 0
            long_zone_top = None
            long_zone_bottom = None
            long_sweep_low = None
            long_confirm_entry_bar = None

        if position and index in entry_by_start and entry_by_start[index] > 0 and use_rr_exit:
            prev_entry = entry_bars[entry_by_start[index] - 1]
            if position["side"] == "long" and position.get("risk", 0.0) > 0 and position.get("target_price") is not None:
                target_dist = position["target_price"] - position["entry_price"]
                if target_dist > 0:
                    trigger1 = position["entry_price"] + target_dist * (step1_trigger_pct / 100.0)
                    trigger2 = position["entry_price"] + target_dist * (step2_trigger_pct / 100.0)
                    trigger3 = position["entry_price"] + target_dist * (step3_trigger_pct / 100.0)
                    move1 = position["entry_price"] - position["risk"] * (step1_move_to_risk_pct / 100.0)
                    move2 = position["entry_price"] - position["risk"] * (step2_move_to_risk_pct / 100.0)
                    move3 = position["entry_price"] + target_dist * (step3_move_to_target_pct / 100.0)
                    if prev_entry.high >= trigger1:
                        position["stop_price"] = max(position["stop_price"], move1)
                    if prev_entry.high >= trigger2:
                        position["stop_price"] = max(position["stop_price"], move2)
                    if prev_entry.high >= trigger3:
                        position["stop_price"] = max(position["stop_price"], move3)
            elif position["side"] == "short" and position.get("risk", 0.0) > 0 and position.get("target_price") is not None:
                target_dist = position["entry_price"] - position["target_price"]
                if target_dist > 0:
                    trigger1 = position["entry_price"] - target_dist * (step1_trigger_pct / 100.0)
                    trigger2 = position["entry_price"] - target_dist * (step2_trigger_pct / 100.0)
                    trigger3 = position["entry_price"] - target_dist * (step3_trigger_pct / 100.0)
                    move1 = position["entry_price"] + position["risk"] * (step1_move_to_risk_pct / 100.0)
                    move2 = position["entry_price"] + position["risk"] * (step2_move_to_risk_pct / 100.0)
                    move3 = position["entry_price"] - target_dist * (step3_move_to_target_pct / 100.0)
                    if prev_entry.low <= trigger1:
                        position["stop_price"] = min(position["stop_price"], move1)
                    if prev_entry.low <= trigger2:
                        position["stop_price"] = min(position["stop_price"], move2)
                    if prev_entry.low <= trigger3:
                        position["stop_price"] = min(position["stop_price"], move3)

        if position and enable_eod_exit and not eod_done_today:
            current_minutes = ts.hour * 60 + ts.minute
            eod_minutes = eod_hour * 60 + eod_minute
            if current_minutes >= eod_minutes:
                trade, cumulative_pnl = close_position(
                    position=position,
                    exit_timestamp=row["timestamp"],
                    exit_price=row["close"],
                    exit_reason="EOD Exit",
                    exit_index=index,
                    trade_no=len(closed_trades) + 1,
                    cumulative_pnl=cumulative_pnl,
                )
                closed_trades.append(trade)
                stop_target_markers.append({"time": row["timestamp"], "value": row["close"], "label": "EOD Exit", "color": "#f97315"})
                position = None
                eod_done_today = True

        if position is not None:
            update_excursions(position, row)
            exit_hit = resolve_exit(position, row)
            if exit_hit:
                trade, cumulative_pnl = close_position(
                    position=position,
                    exit_timestamp=row["timestamp"],
                    exit_price=exit_hit["price"],
                    exit_reason=exit_hit["reason"],
                    exit_index=index,
                    trade_no=len(closed_trades) + 1,
                    cumulative_pnl=cumulative_pnl,
                )
                closed_trades.append(trade)
                stop_target_markers.append({"time": row["timestamp"], "value": exit_hit["price"], "label": exit_hit["reason"], "color": "#f23645" if "Stop" in exit_hit["reason"] else "#22ab94"})
                position = None

        if position is None and index in entry_by_start and entry_by_start[index] > 0 and scope_ok and session_allowed:
            prev_entry = entry_bars[entry_by_start[index] - 1]
            prev_entry_atr = entry_atr[entry_by_start[index] - 1]
            short_entry_signal = False
            long_entry_signal = False
            short_init_stop: float | None = None
            long_init_stop: float | None = None

            if enable_short and short_state == 2 and short_zone_top is not None and short_zone_bottom is not None:
                short_touch = prev_entry.high >= short_zone_bottom and prev_entry.low <= short_zone_top
                if short_touch:
                    liq_stop_short = short_sweep_high if use_liquidity_sl else None
                    atr_stop_short = (prev_entry.close + (prev_entry_atr or 0.0) * init_atr_mult) if use_atr_init_sl else None
                    short_init_stop = combine_short_stop(liq_stop_short, atr_stop_short, short_sweep_high)
                    if short_init_stop is not None and short_init_stop > prev_entry.close:
                        short_entry_signal = True

            if enable_long and long_state == 2 and not short_entry_signal and long_zone_top is not None and long_zone_bottom is not None:
                long_touch = prev_entry.low <= long_zone_top and prev_entry.high >= long_zone_bottom
                if long_touch:
                    liq_stop_long = long_sweep_low if use_liquidity_sl else None
                    atr_stop_long = (prev_entry.close - (prev_entry_atr or 0.0) * init_atr_mult) if use_atr_init_sl else None
                    long_init_stop = combine_long_stop(liq_stop_long, atr_stop_long, long_sweep_low)
                    if long_init_stop is not None and long_init_stop < prev_entry.close:
                        long_entry_signal = True

            if short_entry_signal:
                quantity = max(1, int(math.floor((initial_capital * (order_size_pct / 100.0)) / max(row["open"], 1.0))))
                risk = short_init_stop - row["open"] if short_init_stop is not None else 0.0
                target = row["open"] - (risk * rr_ratio) if use_rr_exit and risk > 0 else None
                position = open_position(
                    side="short",
                    entry_index=index,
                    entry_timestamp=row["timestamp"],
                    entry_price=row["open"],
                    quantity=quantity,
                    stop_price=short_init_stop,
                    target_price=target,
                    entry_signal="Short",
                )
                if session_type == 1:
                    morning_trades += 1
                elif session_type == 2:
                    afternoon_trades += 1
                short_state = 0
                short_zone_top = None
                short_zone_bottom = None
                short_sweep_high = None
                short_confirm_entry_bar = None
                custom_markers.append(
                    {"id": f"short-entry-{index}", "time": row["timestamp"], "position": "aboveBar", "shape": "arrowDown", "color": "#f23645", "text": "Short"}
                )
            elif long_entry_signal:
                quantity = max(1, int(math.floor((initial_capital * (order_size_pct / 100.0)) / max(row["open"], 1.0))))
                risk = row["open"] - long_init_stop if long_init_stop is not None else 0.0
                target = row["open"] + (risk * rr_ratio) if use_rr_exit and risk > 0 else None
                position = open_position(
                    side="long",
                    entry_index=index,
                    entry_timestamp=row["timestamp"],
                    entry_price=row["open"],
                    quantity=quantity,
                    stop_price=long_init_stop,
                    target_price=target,
                    entry_signal="Long",
                )
                if session_type == 1:
                    morning_trades += 1
                elif session_type == 2:
                    afternoon_trades += 1
                long_state = 0
                long_zone_top = None
                long_zone_bottom = None
                long_sweep_low = None
                long_confirm_entry_bar = None
                custom_markers.append(
                    {"id": f"long-entry-{index}", "time": row["timestamp"], "position": "belowBar", "shape": "arrowUp", "color": "#22ab94", "text": "Long"}
                )

        if position is not None:
            active_stop_series[index] = position.get("stop_price")
            active_target_series[index] = position.get("target_price")
            if position["side"] == "long" and position.get("risk", 0.0) > 0 and position.get("target_price") is not None:
                target_dist = position["target_price"] - position["entry_price"]
                long_step1_series[index] = position["entry_price"] - position["risk"] * (step1_move_to_risk_pct / 100.0)
                long_step2_series[index] = position["entry_price"] - position["risk"] * (step2_move_to_risk_pct / 100.0)
                long_step3_series[index] = position["entry_price"] + target_dist * (step3_move_to_target_pct / 100.0)
            if position["side"] == "short" and position.get("risk", 0.0) > 0 and position.get("target_price") is not None:
                target_dist = position["entry_price"] - position["target_price"]
                short_step1_series[index] = position["entry_price"] + position["risk"] * (step1_move_to_risk_pct / 100.0)
                short_step2_series[index] = position["entry_price"] + position["risk"] * (step2_move_to_risk_pct / 100.0)
                short_step3_series[index] = position["entry_price"] - target_dist * (step3_move_to_target_pct / 100.0)

    if position is not None:
        trade, cumulative_pnl = close_position(
            position=position,
            exit_timestamp=rows[-1]["timestamp"],
            exit_price=rows[-1]["close"],
            exit_reason="Forced Exit",
            exit_index=len(rows) - 1,
            trade_no=len(closed_trades) + 1,
            cumulative_pnl=cumulative_pnl,
        )
        closed_trades.append(trade)

    zone_annotations = [
        {
            "label": "Buyside liquidity",
            "top": zone.top,
            "bottom": zone.bottom,
            "start_time": rows[zone.start_index]["timestamp"],
            "end_time": rows[min(zone.end_index, len(rows) - 1)]["timestamp"],
            "color": buy_color,
            "visible": show_buy_liq,
        }
        for zone in buy_zones
    ] + [
        {
            "label": "Sellside liquidity",
            "top": zone.top,
            "bottom": zone.bottom,
            "start_time": rows[zone.start_index]["timestamp"],
            "end_time": rows[min(zone.end_index, len(rows) - 1)]["timestamp"],
            "color": sell_color,
            "visible": show_sell_liq,
        }
        for zone in sell_zones
    ]

    indicator_series = [
        {"id": "active-stop", "label": "Active Stop", "color": "#f23645", "values": active_stop_series},
        {"id": "active-target", "label": "Target", "color": "#22ab94", "values": active_target_series},
        {"id": "long-step-1", "label": "Long Trail 1", "color": "#f97315", "values": long_step1_series},
        {"id": "long-step-2", "label": "Long Trail 2", "color": "#facc15", "values": long_step2_series},
        {"id": "long-step-3", "label": "Long Trail 3", "color": "#22d3ee", "values": long_step3_series},
        {"id": "short-step-1", "label": "Short Trail 1", "color": "#f97315", "values": short_step1_series},
        {"id": "short-step-2", "label": "Short Trail 2", "color": "#facc15", "values": short_step2_series},
        {"id": "short-step-3", "label": "Short Trail 3", "color": "#22d3ee", "values": short_step3_series},
    ]

    return {
        "indicator_series": indicator_series,
        "annotations": [],
        "zone_annotations": zone_annotations,
        "closed_trades": closed_trades,
        "custom_markers": custom_markers,
        "custom_spans": [
            {"trade_no": trade["trade_no"], "side": trade["side"], "start": trade["entry_timestamp"], "end": trade["exit_timestamp"]}
            for trade in closed_trades
        ],
        "stop_target_markers": stop_target_markers,
        "metadata": {
            "family": "advanced_liquidity_mtf",
            "source_hash": source_hash,
            "base_timeframe_minutes": base_minutes,
            "name": name,
        },
    }


def infer_base_minutes(timestamps: list[datetime]) -> int:
    for left, right in zip(timestamps, timestamps[1:], strict=False):
        delta = int((right - left).total_seconds() // 60)
        if delta > 0:
            return delta
    return 1


def normalize_color(value: Any, fallback: str) -> str:
    if isinstance(value, str) and value:
        return value
    return fallback


def parse_session_bounds(session: str) -> tuple[int, int]:
    clean = session.split(",")[0].strip()
    if "-" not in clean or len(clean) < 9:
        return 0, 24 * 60
    start_raw, end_raw = clean.split("-", 1)
    return int(start_raw[:2]) * 60 + int(start_raw[2:4]), int(end_raw[:2]) * 60 + int(end_raw[2:4])


def in_session(ts: datetime, session: str) -> bool:
    start_minutes, end_minutes = parse_session_bounds(session)
    current_minutes = ts.hour * 60 + ts.minute
    return start_minutes <= current_minutes <= end_minutes


def push_pivot(zz_dir: list[int], zz_bar: list[int], zz_price: list[float], direction: int, pivot_bar: int, pivot_price: float) -> None:
    zz_dir.insert(0, direction)
    zz_bar.insert(0, pivot_bar)
    zz_price.insert(0, pivot_price)
    if len(zz_dir) > 50:
        zz_dir.pop()
        zz_bar.pop()
        zz_price.pop()


def cluster_zone(
    *,
    direction: int,
    pivot_price: float,
    band: float,
    min_cluster: int,
    zz_dir: list[int],
    zz_bar: list[int],
    zz_price: list[float],
    side: str,
) -> LiquidityZone | None:
    count = 0
    start_price = 0.0
    start_bar = 0
    min_price = 0.0
    max_price = 10e6
    size = min(len(zz_dir), 50)
    for index in range(size):
        if zz_dir[index] != direction:
            continue
        price = zz_price[index]
        if direction == 1 and price > pivot_price + band:
            break
        if direction == -1 and price < pivot_price - band:
            break
        if pivot_price - band < price < pivot_price + band:
            count += 1
            start_bar = zz_bar[index]
            start_price = price
            min_price = price if count == 1 else min(min_price, price)
            max_price = price if count == 1 else max(max_price, price)
    if count < min_cluster:
        return None
    zone_mid = (min_price + max_price) / 2.0
    return LiquidityZone(
        side=side,
        top=zone_mid + band,
        bottom=zone_mid - band,
        pivot_price=start_price,
        start_index=start_bar,
        end_index=start_bar,
    )


def update_zone_status(zones: list[LiquidityZone], close_price: float, index: int) -> None:
    for zone in zones:
        if zone.broken:
            continue
        zone.end_index = index
        if zone.side == "buy":
            if not zone.broken_top and close_price > zone.top:
                zone.broken_top = True
            if not zone.broken_bottom and close_price > zone.bottom:
                zone.broken_bottom = True
            if zone.broken_top and zone.broken_bottom:
                zone.broken = True
        else:
            if not zone.broken_top and close_price < zone.top:
                zone.broken_top = True
            if not zone.broken_bottom and close_price < zone.bottom:
                zone.broken_bottom = True
            if zone.broken_top and zone.broken_bottom:
                zone.broken = True


def pivot_high_series(values: list[float], left: int, right: int) -> list[float | None]:
    result: list[float | None] = [None] * len(values)
    for index in range(len(values)):
        candidate = index - right
        if candidate < left or candidate + right >= len(values):
            continue
        pivot = values[candidate]
        left_values = values[candidate - left : candidate]
        right_values = values[candidate + 1 : candidate + right + 1]
        if all(pivot > item for item in left_values) and all(pivot >= item for item in right_values):
            result[index] = pivot
    return result


def pivot_low_series(values: list[float], left: int, right: int) -> list[float | None]:
    result: list[float | None] = [None] * len(values)
    for index in range(len(values)):
        candidate = index - right
        if candidate < left or candidate + right >= len(values):
            continue
        pivot = values[candidate]
        left_values = values[candidate - left : candidate]
        right_values = values[candidate + 1 : candidate + right + 1]
        if all(pivot < item for item in left_values) and all(pivot <= item for item in right_values):
            result[index] = pivot
    return result


def true_range_values(rows: list[dict[str, Any]]) -> list[float]:
    results: list[float] = []
    previous_close: float | None = None
    for row in rows:
        high = float(row["high"])
        low = float(row["low"])
        close = float(row["close"])
        if previous_close is None:
            results.append(high - low)
        else:
            results.append(max(high - low, abs(high - previous_close), abs(low - previous_close)))
        previous_close = close
    return results


def ema_values(values: list[float], length: int) -> list[float | None]:
    size = max(int(length), 1)
    multiplier = 2 / (size + 1)
    current: float | None = None
    result: list[float | None] = []
    for value in values:
        current = value if current is None else current + (value - current) * multiplier
        result.append(current)
    return result


def atr_values(rows: list[dict[str, Any]], length: int) -> list[float | None]:
    return ema_values(true_range_values(rows), length)


def atr_values_from_aggregate(rows: list[AggregateBar], length: int) -> list[float | None]:
    normalized = [
        {"high": row.high, "low": row.low, "close": row.close}
        for row in rows
    ]
    return atr_values(normalized, length)


def aggregate_bars(rows: list[dict[str, Any]], minutes: int) -> list[AggregateBar]:
    minutes = max(minutes, 1)
    buckets: list[AggregateBar] = []
    current: AggregateBar | None = None
    current_bucket_key: tuple[int, int, int, int, int] | None = None
    for index, row in enumerate(rows):
        ts = datetime.fromisoformat(row["timestamp"])
        bucket_key = (ts.year, ts.month, ts.day, ts.hour, (ts.minute // minutes) * minutes)
        if current is None or bucket_key != current_bucket_key:
            if current is not None:
                buckets.append(current)
            current_bucket_key = bucket_key
            current = AggregateBar(
                timestamp=row["timestamp"],
                open=float(row["open"]),
                high=float(row["high"]),
                low=float(row["low"]),
                close=float(row["close"]),
                volume=float(row.get("volume", 0.0)),
                start_index=index,
                end_index=index,
            )
            continue
        current.high = max(current.high, float(row["high"]))
        current.low = min(current.low, float(row["low"]))
        current.close = float(row["close"])
        current.volume += float(row.get("volume", 0.0))
        current.end_index = index
    if current is not None:
        buckets.append(current)
    return buckets


def combine_short_stop(liquidity_stop: float | None, atr_stop: float | None, fallback: float | None) -> float | None:
    if liquidity_stop is not None and atr_stop is not None:
        return min(liquidity_stop, atr_stop)
    if liquidity_stop is not None:
        return liquidity_stop
    if atr_stop is not None:
        return atr_stop
    return fallback


def combine_long_stop(liquidity_stop: float | None, atr_stop: float | None, fallback: float | None) -> float | None:
    if liquidity_stop is not None and atr_stop is not None:
        return max(liquidity_stop, atr_stop)
    if liquidity_stop is not None:
        return liquidity_stop
    if atr_stop is not None:
        return atr_stop
    return fallback


def open_position(
    *,
    side: str,
    entry_index: int,
    entry_timestamp: str,
    entry_price: float,
    quantity: int,
    stop_price: float | None,
    target_price: float | None,
    entry_signal: str,
) -> dict[str, Any]:
    risk = 0.0
    if stop_price is not None:
        risk = (entry_price - stop_price) if side == "long" else (stop_price - entry_price)
    return {
        "side": side,
        "entry_index": entry_index,
        "entry_timestamp": entry_timestamp,
        "entry_price": float(entry_price),
        "quantity": int(quantity),
        "position_size": float(entry_price) * int(quantity),
        "stop_price": stop_price,
        "target_price": target_price,
        "entry_signal": entry_signal,
        "risk": max(risk, 0.0),
        "max_high": float(entry_price),
        "min_low": float(entry_price),
    }


def update_excursions(position: dict[str, Any], row: dict[str, Any]) -> None:
    position["max_high"] = max(float(position["max_high"]), float(row["high"]))
    position["min_low"] = min(float(position["min_low"]), float(row["low"]))


def resolve_exit(position: dict[str, Any], row: dict[str, Any]) -> dict[str, Any] | None:
    stop_price = position.get("stop_price")
    target_price = position.get("target_price")
    is_green_bar = float(row["close"]) >= float(row["open"])
    if position["side"] == "long":
        hit_stop = stop_price is not None and float(row["low"]) <= float(stop_price)
        hit_target = target_price is not None and float(row["high"]) >= float(target_price)
        if hit_target and hit_stop:
            if is_green_bar:
                return {"price": float(target_price), "reason": "Target Exit"}
            return {"price": float(stop_price), "reason": "Stop Exit"}
        if hit_target:
            return {"price": float(target_price), "reason": "Target Exit"}
        if hit_stop:
            return {"price": float(stop_price), "reason": "Stop Exit"}
        return None
    hit_stop = stop_price is not None and float(row["high"]) >= float(stop_price)
    hit_target = target_price is not None and float(row["low"]) <= float(target_price)
    if hit_target and hit_stop:
        if is_green_bar:
            return {"price": float(stop_price), "reason": "Stop Exit"}
        return {"price": float(target_price), "reason": "Target Exit"}
    if hit_target:
        return {"price": float(target_price), "reason": "Target Exit"}
    if hit_stop:
        return {"price": float(stop_price), "reason": "Stop Exit"}
    return None


def close_position(
    *,
    position: dict[str, Any],
    exit_timestamp: str,
    exit_price: float,
    exit_reason: str,
    exit_index: int,
    trade_no: int,
    cumulative_pnl: float,
) -> tuple[dict[str, Any], float]:
    entry_price = float(position["entry_price"])
    quantity = int(position["quantity"])
    price_diff = float(exit_price) - entry_price
    if position["side"] == "short":
        price_diff = -price_diff
    gross_pnl = price_diff * quantity
    position_size = float(position["position_size"])
    favorable = ((float(position["max_high"]) - entry_price) * quantity) if position["side"] == "long" else ((entry_price - float(position["min_low"])) * quantity)
    adverse = max((entry_price - float(position["min_low"])) * quantity, 0.0) if position["side"] == "long" else max((float(position["max_high"]) - entry_price) * quantity, 0.0)
    turnover = (entry_price * quantity) + (float(exit_price) * quantity)
    cumulative_next = cumulative_pnl + gross_pnl
    trade = {
        "trade_no": trade_no,
        "side": position["side"],
        "entry_timestamp": position["entry_timestamp"],
        "exit_timestamp": exit_timestamp,
        "entry_signal": position["entry_signal"],
        "exit_signal": exit_reason,
        "entry_price": round(entry_price, 2),
        "exit_price": round(float(exit_price), 2),
        "position_size": round(position_size, 2),
        "quantity": quantity,
        "gross_pnl_amount": round(gross_pnl, 2),
        "favorable_excursion_amount": round(favorable, 2),
        "adverse_excursion_amount": round(adverse, 2),
        "bars_held": max(1, int(exit_index) - int(position.get("entry_index", 0)) + 1),
        "turnover_amount": round(turnover, 2),
        "per_leg": [],
        "cumulative_pnl_amount": round(cumulative_next, 2),
    }
    return trade, cumulative_next
