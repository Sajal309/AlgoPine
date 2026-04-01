# TradingView Backtest Comparison Report

Strategy: `fib gap edit - banknifty vwap stretch toggles gap`
Source: Active TradingView tab in Microsoft Edge

## Baseline

- Total P&L: +1,445.30 INR (+0.14%)
- Max drawdown: 3,405.95 INR (0.34%)
- Total trades: 9
- Profitable trades: 66.67%
- Profit factor: 1.465

Current settings captured from the strategy Inputs dialog:

```json
{
  "pivot_profile": {
    "Enable Fib S1": false,
    "Enable Fib S2": false,
    "Enable Fib S3": true,
    "Enable Fib Center": false,
    "Enable Fib R1": true,
    "Enable Fib R2": true,
    "Enable Fib R3": false
  },
  "named_inputs": {
    "morning_session_start": "09:30",
    "morning_session_end": "12:00",
    "afternoon_session_start": "13:00",
    "afternoon_session_end": "15:30",
    "eod_hour": "15",
    "eod_minute": "15",
    "min_price_vwap_distance_pct": "0.6",
    "max_price_vwap_distance_pct": "1.5",
    "atr_length": "10",
    "initial_atr_multiplier": "1",
    "trailing_atr_multiplier": "1",
    "max_trades_per_session": "1",
    "min_fib_gap_points": "100",
    "max_fib_gap_points": "275",
    "underlying_symbol": "BANKNIFTY",
    "dhan_secret": "X5qIP",
    "option_exchange": "NSE",
    "product_type": "I",
    "order_type": "MKT",
    "instrument_type": "OPT",
    "expiry_date": "2026-03-30",
    "order_quantity": "1",
    "atm_strike_step": "100"
  }
}
```

## Matrix Summary

| Pivot Profile | Min VWAP Distance % | Total P&L (INR) | Drawdown (INR) | Trades | Win % | Profit Factor |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| current | 0.2 | +8,257.30 | 9,370.55 | 60 | 46.67% | 1.404 |
| current | 0.3 | −89.45 | 11,110.30 | 45 | 46.67% | 0.995 |
| current | 0.4 | −2,816.35 | 9,242.40 | 27 | 33.33% | 0.767 |
| current | 0.5 | −2,840.00 | 6,243.80 | 17 | 35.29% | 0.616 |
| current | 0.6 | +1,445.30 | 3,405.95 | 9 | 66.67% | 1.465 |
| center_only | 0.2 | −2,766.30 | 6,639.90 | 30 | 33.33% | 0.763 |
| center_only | 0.3 | +2,847.45 | 1,517.25 | 11 | 45.45% | 2.539 |
| center_only | 0.4 | +2,371.20 | 956.40 | 4 | 50.00% | 7.642 |
| center_only | 0.5 | +2,728.20 | 722.40 | 2 | 100.00% |  |
| center_only | 0.6 | 0 | 0 | 0 |  |  |
| s1_only | 0.2 | +22,360.30 | 3,285.00 | 32 | 50.00% | 3.356 |
| s1_only | 0.3 | +8,179.80 | 2,142.75 | 11 | 45.45% | 3.034 |
| s1_only | 0.4 | +3,885.00 | 3,213.75 | 4 | 50.00% | 2.3 |
| s1_only | 0.5 | +4,064.25 | 224.25 | 1 | 100.00% |  |
| s1_only | 0.6 | +4,064.25 | 224.25 | 1 | 100.00% |  |
| r1_only | 0.2 | +8,051.60 | 4,533.75 | 35 | 48.57% | 1.818 |
| r1_only | 0.3 | +2,121.65 | 3,318.00 | 23 | 47.83% | 1.296 |
| r1_only | 0.4 | −1,425.85 | 6,803.45 | 14 | 28.57% | 0.727 |
| r1_only | 0.5 | −67.25 | 4,488.85 | 9 | 33.33% | 0.977 |
| r1_only | 0.6 | +2,837.30 | 2,049.60 | 3 | 100.00% |  |
| s1_center | 0.2 | +12,255.35 | 5,528.25 | 48 | 39.58% | 1.682 |
| s1_center | 0.3 | +2,188.15 | 4,754.60 | 18 | 33.33% | 1.374 |
| s1_center | 0.4 | +1,816.95 | 3,570.75 | 6 | 33.33% | 1.543 |
| s1_center | 0.5 | +6,792.45 | 722.40 | 3 | 100.00% |  |
| s1_center | 0.6 | +4,064.25 | 224.25 | 1 | 100.00% |  |
| center_r1 | 0.2 | +5,869.30 | 6,245.25 | 57 | 42.11% | 1.302 |
| center_r1 | 0.3 | +4,676.60 | 3,344.25 | 33 | 45.45% | 1.518 |
| center_r1 | 0.4 | +652.85 | 4,935.25 | 17 | 29.41% | 1.117 |
| center_r1 | 0.5 | +2,660.95 | 2,716.75 | 11 | 45.45% | 1.916 |
| center_r1 | 0.6 | +2,837.30 | 2,049.60 | 3 | 100.00% |  |
| s1_center_r1 | 0.2 | +19,375.75 | 4,496.25 | 73 | 42.47% | 1.745 |
| s1_center_r1 | 0.3 | +3,999.65 | 4,636.50 | 40 | 40.00% | 1.307 |
| s1_center_r1 | 0.4 | +98.60 | 8,030.50 | 19 | 26.32% | 1.012 |
| s1_center_r1 | 0.5 | +6,725.20 | 2,716.75 | 12 | 50.00% | 3.315 |
| s1_center_r1 | 0.6 | +6,901.55 | 2,049.60 | 4 | 100.00% |  |
| supports_plus_center | 0.2 | +4,040.85 | 6,986.85 | 71 | 33.80% | 1.135 |
| supports_plus_center | 0.3 | −2,133.00 | 6,457.25 | 38 | 36.84% | 0.869 |
| supports_plus_center | 0.4 | +434.70 | 6,921.90 | 20 | 40.00% | 1.041 |
| supports_plus_center | 0.5 | +2,665.70 | 6,666.40 | 10 | 50.00% | 1.427 |
| supports_plus_center | 0.6 | +4,538.65 | 2,583.25 | 5 | 80.00% | 3.592 |
| center_plus_resistances | 0.2 | +5,251.30 | 4,006.65 | 72 | 48.61% | 1.247 |
| center_plus_resistances | 0.3 | +4,902.30 | 3,475.10 | 45 | 48.89% | 1.422 |
| center_plus_resistances | 0.4 | +2,614.45 | 2,473.60 | 21 | 33.33% | 1.476 |
| center_plus_resistances | 0.5 | +2,413.80 | 2,049.60 | 14 | 42.86% | 1.851 |
| center_plus_resistances | 0.6 | +970.90 | 2,049.60 | 5 | 60.00% | 1.716 |
| all_fibs | 0.2 | +13,793.80 | 9,871.75 | 110 | 43.64% | 1.356 |
| all_fibs | 0.3 | −141.30 | 9,511.20 | 72 | 43.06% | 0.995 |
| all_fibs | 0.4 | +677.95 | 7,577.50 | 37 | 35.14% | 1.043 |
| all_fibs | 0.5 | +2,351.30 | 7,038.40 | 22 | 40.91% | 1.259 |
| all_fibs | 0.6 | +5,509.55 | 3,405.95 | 10 | 70.00% | 2.773 |

## Best Runs

- Best P&L: `s1_only` at `0.2%` -> +22,360.30 INR, PF 3.356, 32 trades.
- Best Profit Factor: `center_only` at `0.4%` -> PF 7.642, P&L +2,371.20 INR.
- Most Trades: `all_fibs` at `0.2%` -> 110 trades.

## Trade Validity Audit

- Parsed trades from List of trades: 9
- Entries outside configured sessions: 0
- Overnight trades: 0
- Direction/signal mismatches: 0
