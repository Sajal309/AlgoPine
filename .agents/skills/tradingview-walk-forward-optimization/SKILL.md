---
name: tradingview-walk-forward-optimization
description: Workflow for simulating, evaluating, and optimizing walk-forward watchlists over historical trade datasets. Use when analyzing walk-forward performance, testing symbol ranking metrics, or applying portfolio regime filters.
---

# TradingView Walk-Forward Watchlist Optimization

Use this workflow to design, simulate, and optimize walk-forward stock watchlists and filters. This skill helps transition static backtest watchlists into out-of-sample live trade execution systems with positive expectancies.

## Workflow

1. **Clean mapping and Trade Data:**
   - Load symbol-sector mappings (e.g., `symbol_sector_mapping_clean.csv`) and the historical trades database.
   - Parse timestamps and segment trades chronologically by quarters.

2. **Generate Walk-Forward Candidate Pools:**
   - For a target quarter $q$, extract trades from all quarters preceding $q$.
   - **Structural Candidates:** Select symbols that repeatedly appeared in the retrospective Top 100 lists in past quarters.
   - **Sectoral Candidates:** Select sectors where overall historical sector performance matches the performance of the sector's retrospective winners (correlation $\ge 0.60$).

3. **Rank and Select Watchlist (Deterministic):**
   - Apply a ranking metric to the union candidate pool using past quarters' performance.
   - **Recommended Ranking Metrics:** Use `expectancy_log_trades` ($Expectancy \times \log(Trades + 1)$) or `pnl_pf` ($Net\ P\&L \times Profit\ Factor$) instead of raw cumulative Net P&L.
   - **Ties Break Rule:** Sort candidates by `(score DESC, symbol ASC)` to ensure watchlist selection is fully deterministic and invariant to Python's hash seed randomization.

4. **Apply Execution Filters:**
   - **Trade Side Restriction:** Mean-reversion strategies on stocks typically perform significantly better on the short side. Evaluate restricting execution to `short_only` or `long_only` depending on the system's character.
   - **Portfolio Regime Filter:** Track the outcomes of the last $N$ closed trades. Skip new entries if the win rate of those $N$ trades falls below a threshold $T$ (e.g., 30%).

5. **Verify and Track Metrics:**
   - Verify changes in Expectancy (INR per trade), Win Rate, and Profit Factor.
   - Compare optimized walk-forward equity curves against retrospective ceilings and market benchmarks.

## Guardrails

- **Hash Seed Invariance:** Never convert a set of candidates to a list without sorting. Set elements are unordered, and Python randomizes hash seeds on every launch, which leads to unstable, non-reproducible watchlists if tie-breakers aren't deterministic.
- **Transaction Cost Expectation:** An expectancy below 50 INR per trade is highly sensitive to transaction fees, slippage, and brokerage. Do not declare a strategy "tradeable" if expectancy cannot be optimized above slippage levels.
- **Overlap & Chronology:** When evaluating rolling portfolio regime filters, sort closed trades by actual `exit_time` rather than `entry_time` to check what was known at the exact moment of each new entry.

## Validation

- **Reproducibility Test:** Run the optimization script multiple times and verify that the trade counts, Net P&L, and win rates match exactly.
- **Expectancy Check:** Ensure the optimized expectancy is significantly higher than the baseline.
- **Trade-off Analysis:** Document the number of trades skipped by filters to ensure the system still generates enough trade volume.
