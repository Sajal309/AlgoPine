from datetime import datetime
from algopine_platform.models import InputField
from algopine_platform.runtime_api import StrategyDefinition

def build_strategy():
    schema = [
        # Bollinger Bands settings
        InputField(name="bb_length", label="BB Length", type="int", default=20),
        InputField(name="bb_mult", label="BB Multiplier", type="float", default=2.0),
        InputField(name="min_outside_closes", label="Min Outside Closes", type="int", default=2),
        
        # Trade settings
        InputField(name="enable_long", label="Enable Long Trades", type="bool", default=True),
        InputField(name="enable_short", label="Enable Short Trades", type="bool", default=True),
        InputField(name="entry_buffer_ticks", label="Entry Buffer (ticks)", type="int", default=1),
        InputField(name="mintick", label="Min Tick Size", type="float", default=0.05),
        
        # Take Profit and Stop Loss controls
        InputField(name="use_fixed_rr", label="Use Fixed RR Target", type="bool", default=True),
        InputField(name="target_rr", label="Target RR Ratio", type="float", default=2.5),
        InputField(name="move_sl_to_cost", label="Move SL to Cost at RR", type="float", default=2.0),
        
        # Supertrend settings
        InputField(name="supertrend_factor", label="Supertrend Factor", type="float", default=3.0),
        InputField(name="supertrend_atr_len", label="Supertrend ATR Length", type="int", default=10),
        
        # End of Day settings
        InputField(name="enable_eod_exit", label="Enable EOD Exit", type="bool", default=True),
        InputField(name="eod_hour", label="EOD Exit Hour", type="int", default=15),
        InputField(name="eod_minute", label="EOD Exit Minute", type="int", default=15),
    ]

    def run(bars, params):
        # 1. Parse parameters
        bb_length = int(params.get("bb_length", 20))
        bb_mult = float(params.get("bb_mult", 2.0))
        min_outside_closes = int(params.get("min_outside_closes", 2))
        enable_long = bool(params.get("enable_long", True))
        enable_short = bool(params.get("enable_short", True))
        entry_buffer_ticks = int(params.get("entry_buffer_ticks", 1))
        mintick = float(params.get("mintick", 0.05))
        use_fixed_rr = bool(params.get("use_fixed_rr", True))
        target_rr = float(params.get("target_rr", 2.5))
        move_sl_to_cost = float(params.get("move_sl_to_cost", 2.0))
        st_factor = float(params.get("supertrend_factor", 3.0))
        st_atr_len = int(params.get("supertrend_atr_len", 10))
        enable_eod_exit = bool(params.get("enable_eod_exit", True))
        eod_hour = int(params.get("eod_hour", 15))
        eod_minute = int(params.get("eod_minute", 15))

        closes = [bar.close for bar in bars]
        highs = [bar.high for bar in bars]
        lows = [bar.low for bar in bars]
        n = len(bars)

        # 2. Calculate Bollinger Bands
        bb_uppers = [None] * n
        bb_lowers = [None] * n
        bb_basis = [None] * n

        for i in range(n):
            if i < bb_length - 1:
                continue
            window = closes[i - bb_length + 1 : i + 1]
            avg = sum(window) / bb_length
            bb_basis[i] = avg
            variance = sum((x - avg) ** 2 for x in window) / (bb_length - 1) if bb_length > 1 else 0.0
            sd = variance ** 0.5
            bb_uppers[i] = avg + bb_mult * sd
            bb_lowers[i] = avg - bb_mult * sd

        # 3. Calculate Supertrend (RMA ATR based)
        tr = [0.0] * n
        tr[0] = highs[0] - lows[0]
        for i in range(1, n):
            tr[i] = max(
                highs[i] - lows[i],
                abs(highs[i] - closes[i - 1]),
                abs(lows[i] - closes[i - 1])
            )

        atr = [None] * n
        if n >= st_atr_len:
            atr[st_atr_len] = sum(tr[1:st_atr_len+1]) / st_atr_len
            for i in range(st_atr_len + 1, n):
                atr[i] = (atr[i - 1] * (st_atr_len - 1) + tr[i]) / st_atr_len

        supertrends = [None] * n
        st_directions = [1] * n
        final_ub = [0.0] * n
        final_lb = [0.0] * n

        for i in range(n):
            if atr[i] is None:
                continue
            hl2 = (highs[i] + lows[i]) / 2.0
            basic_ub = hl2 + st_factor * atr[i]
            basic_lb = hl2 - st_factor * atr[i]

            prev_final_ub = final_ub[i - 1] if i > 0 and supertrends[i - 1] is not None else basic_ub
            prev_final_lb = final_lb[i - 1] if i > 0 and supertrends[i - 1] is not None else basic_lb
            prev_close = closes[i - 1] if i > 0 else closes[0]

            if basic_ub < prev_final_ub or prev_close > prev_final_ub:
                final_ub[i] = basic_ub
            else:
                final_ub[i] = prev_final_ub

            if basic_lb > prev_final_lb or prev_close < prev_final_lb:
                final_lb[i] = basic_lb
            else:
                final_lb[i] = prev_final_lb

            prev_st = supertrends[i - 1] if i > 0 else None
            if prev_st is None:
                supertrends[i] = final_ub[i]
                st_directions[i] = -1
            elif prev_st == prev_final_ub:
                if closes[i] > final_ub[i]:
                    supertrends[i] = final_lb[i]
                    st_directions[i] = 1
                else:
                    supertrends[i] = final_ub[i]
                    st_directions[i] = -1
            else:
                if closes[i] < final_lb[i]:
                    supertrends[i] = final_ub[i]
                    st_directions[i] = -1
                else:
                    supertrends[i] = final_lb[i]
                    st_directions[i] = 1

        # 4. Entry Exit State Machine Simulation
        long_entries = [False] * n
        long_exits = [False] * n
        short_entries = [False] * n
        short_exits = [False] * n
        trailing_sl = [None] * n

        position = None
        outside_lower_count = 0
        outside_upper_count = 0
        setup_dir = 0
        setup_bar = -1
        setup_price = 0.0
        entry_buffer = entry_buffer_ticks * mintick

        # Trade variables
        entry_price = 0.0
        initial_stop = 0.0
        active_stop = 0.0
        risk = 0.0
        target_price = 0.0
        moved_to_cost = False

        for i in range(n):
            if bb_lowers[i] is None or supertrends[i] is None:
                continue

            bar = bars[i]
            close = closes[i]
            high = highs[i]
            low = lows[i]

            # Parse timestamp to handle EOD Exit
            eod_exit_triggered = False
            if enable_eod_exit:
                try:
                    dt = datetime.fromisoformat(bar.timestamp.replace("Z", ""))
                    is_utc = dt.hour < 12
                    local_hour = dt.hour + 5 if is_utc else dt.hour
                    local_minute = dt.minute + 30 if is_utc else dt.minute
                    if local_minute >= 60:
                        local_hour += 1
                        local_minute -= 60
                    if local_hour > eod_hour or (local_hour == eod_hour and local_minute >= eod_minute):
                        eod_exit_triggered = True
                except Exception:
                    pass

            # Track outside band counts
            if close < bb_lowers[i]:
                outside_lower_count += 1
                outside_upper_count = 0
            elif close > bb_uppers[i]:
                outside_upper_count += 1
                outside_lower_count = 0
            else:
                if position is None and setup_dir == 0 and not eod_exit_triggered:
                    if outside_lower_count >= min_outside_closes:
                        setup_dir = 1
                        setup_bar = i
                        setup_price = high + entry_buffer
                    elif outside_upper_count >= min_outside_closes:
                        setup_dir = -1
                        setup_bar = i
                        setup_price = low - entry_buffer
                outside_lower_count = 0
                outside_upper_count = 0

            # Check setup execution
            if setup_dir != 0:
                if i == setup_bar + 1:
                    if setup_dir == 1 and enable_long:
                        if high >= setup_price:
                            long_entries[i] = True
                            position = 'long'
                            entry_price = max(bar.open, setup_price)
                            initial_stop = lows[setup_bar]
                            active_stop = initial_stop
                            risk = max(entry_price - initial_stop, mintick)
                            target_price = entry_price + risk * target_rr
                            moved_to_cost = False
                            setup_dir = 0
                    elif setup_dir == -1 and enable_short:
                        if low <= setup_price:
                            short_entries[i] = True
                            position = 'short'
                            entry_price = min(bar.open, setup_price)
                            initial_stop = highs[setup_bar]
                            active_stop = initial_stop
                            risk = max(initial_stop - entry_price, mintick)
                            target_price = entry_price - risk * target_rr
                            moved_to_cost = False
                            setup_dir = 0
                    if setup_dir != 0:
                        setup_dir = 0
                elif i > setup_bar + 1:
                    setup_dir = 0

            # Exits & Trailing Stops
            if position == 'long':
                # Move to cost if 2R (or configurable target) hit
                if not moved_to_cost and high >= (entry_price + risk * move_sl_to_cost):
                    moved_to_cost = True
                    active_stop = entry_price
                
                # Trail stop using Supertrend
                active_stop = max(active_stop, supertrends[i])
                trailing_sl[i] = active_stop

                # Check Stop Loss, Take Profit, and EOD
                if low <= active_stop:
                    long_exits[i] = True
                    position = None
                elif use_fixed_rr and high >= target_price:
                    long_exits[i] = True
                    position = None
                elif eod_exit_triggered:
                    long_exits[i] = True
                    position = None

            elif position == 'short':
                # Move to cost
                if not moved_to_cost and low <= (entry_price - risk * move_sl_to_cost):
                    moved_to_cost = True
                    active_stop = entry_price
                
                # Trail stop using Supertrend
                active_stop = min(active_stop, supertrends[i])
                trailing_sl[i] = active_stop

                # Check Stop Loss, Take Profit, and EOD
                if high >= active_stop:
                    short_exits[i] = True
                    position = None
                elif use_fixed_rr and low <= target_price:
                    short_exits[i] = True
                    position = None
                elif eod_exit_triggered:
                    short_exits[i] = True
                    position = None

        return {
            "indicator_series": [
                {"id": "bb_basis", "label": "BB Basis", "color": "#dd7a28", "values": bb_basis},
                {"id": "bb_upper", "label": "BB Upper", "color": "#d1495b", "values": bb_uppers},
                {"id": "bb_lower", "label": "BB Lower", "color": "#2e6f95", "values": bb_lowers},
                {"id": "supertrend", "label": "Supertrend", "color": "#7a28dd", "values": supertrends},
                {"id": "trailing_sl", "label": "Trailing SL Level", "color": "#ec4899", "values": trailing_sl},
            ],
            "long_entries": long_entries,
            "long_exits": long_exits,
            "short_entries": short_entries,
            "short_exits": short_exits,
            "annotations": [],
        }

    return StrategyDefinition(
        name="Bollinger Band Reversal with Supertrend SL",
        description="Reversal strategy entering when price closes outside bands and breaks setup candle high/low, using Supertrend as the trailing stop loss.",
        input_schema=schema,
        run=run,
    )
