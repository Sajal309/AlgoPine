# ChartInk Managed TradingView Alerts

The ChartInk worker can manage one TradingView strategy alert per stock in the two intraday watchlists:

- `intra-day-long` uses `Liquidity Sweep Confirm Stocks Long Live`
- `intra-day-short` uses `Liquidity Sweep Confirm Stocks Short Live`

Alert creation is gated by the TradingView Pine probe:

```text
/Users/sajal/Documents/AlgoPine/strategies/pinescript/live_dhan_alerts/algopine_nifty_vwap_regime_probe.pine
```

The worker will try to add `AlgoPine NIFTY VWAP Regime Probe` automatically if it is missing. It uses TradingView's native `ta.vwap()` on the latest completed 5-minute `NSE:NIFTY` candle. The worker reads the probe's data-window values before creating stock alerts:

- NIFTY close above VWAP: create/keep only long alerts.
- NIFTY close below VWAP: create/keep only short alerts.
- NIFTY close at VWAP: create no new alerts until the next completed 5-minute candle.
- Missing, unreadable, or stale probe values put managed alerts into degraded status and block new alert creation.

The stock Pine variants also include the same NIFTY VWAP filter as an execution-time guard.

The default config is code-backed. To change the script, capital per trade, timeframe, or webhook URL without changing code, create:

```json
{
  "enabled": true,
  "variants": {
    "intra-day-long": {
      "strategy_name": "Liquidity Sweep Confirm Stocks Long Live",
      "source_path": "/Users/sajal/Documents/AlgoPine/strategies/pinescript/live_dhan_alerts/liquidity_sweep_confirm_stocks_long_live.pine",
      "capital_per_trade": 10000,
      "timeframe": "1",
      "webhook_url": "https://your-dhan-webhook-url"
    },
    "intra-day-short": {
      "strategy_name": "Liquidity Sweep Confirm Stocks Short Live",
      "source_path": "/Users/sajal/Documents/AlgoPine/strategies/pinescript/live_dhan_alerts/liquidity_sweep_confirm_stocks_short_live.pine",
      "capital_per_trade": 10000,
      "timeframe": "1",
      "webhook_url": "https://your-dhan-webhook-url"
    }
  }
}
```

Save it at:

```text
/Users/sajal/Documents/AlgoPine/data/chartink_watchlists/managed_alert_config.json
```

You can also point to another file with `ALGOPINE_MANAGED_ALERT_CONFIG`. If `webhook_url` is omitted, the worker first reads `DHAN_WEBHOOK_URL`, then falls back to the existing TradingView strategy alerts on `NSE:NIFTY`, `NSE:BANKNIFTY`, or `BSE:SENSEX` and reuses that Dhan webhook.

Runtime endpoints:

- `GET /api/chartink/managed-alerts`
- `GET /api/chartink/managed-alerts/config`
- `POST /api/chartink/managed-alerts/reconcile`

During market hours, `scripts/chartink_tv_orchestrator_worker.py` is the only worker that should own TradingView. It serializes VWAP probe reads, watchlist mutation, strategy application, and alert create/delete work through one lock so the TradingView window is not driven by two independent loops.

Operational timing:

- The orchestrator may prewarm TradingView from 09:15 IST when `ALGOPINE_TRADINGVIEW_RUNTIME_AUTOSTART=1`.
- It does not mutate stock watchlists or alerts until a production ChartInk webhook is received at or after 09:20 IST.
- Each cycle reads the NIFTY VWAP regime once, then applies only the aligned side:
  - long regime: `intra-day-long`
  - short regime: `intra-day-short`
  - neutral, stale, or unavailable regime: no new watchlist symbols or alerts are added.

The old `chartink_watchlist_worker.py` and manual watchlist reconcile path now delegate to the unified orchestrator for compatibility.

Any strategy source edit changes the strategy hash. Existing managed alerts for that variant are then recreated, because TradingView strategy alerts run from a server-side copy of the script at alert creation time.
