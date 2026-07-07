#!/usr/bin/env node

import { mkdirSync, writeFileSync, existsSync, appendFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import CDP from '/Users/sajal/tradingview-mcp-jackson/node_modules/chrome-remote-interface/index.js';

const __dirname = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(__dirname, '..');
const PORT = 9222;

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// Helper to format timestamps for file naming
function stamp() {
  return new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19);
}

// Default Parameter Ranges for Option A
const DEFAULT_GRID = {
  pivotLength: [3, 5],
  atrLength: [5, 8],
  margin: [3, 4],
  slLength: [1, 2],
  slMultiplier: [4.0, 5.4],
  trailTriggerRR: [1.5, 2.0],
  secondarySlLength: [1, 2],
  secondarySlMultiplier: [4.0, 5.4]
};

// Target CSV path
const outDir = join(ROOT, 'data', 'nifty50_permutations_backtests');
mkdirSync(outDir, { recursive: true });
const csvPath = join(outDir, `backtest_results_${stamp()}.csv`);

// CSV Headers
const CSV_HEADERS = [
  'Timestamp',
  'Pivot Length',
  'ATR Length',
  'Margin',
  'ATR Trailing SL Length',
  'ATR Trailing SL Multiplier',
  'Breakeven / Trail Trigger RR',
  'Secondary ATR Length',
  'Secondary ATR Multiplier',
  'Trades Count',
  'Net Profit (INR)',
  'Net Profit (%)',
  'Win Rate (%)',
  'Profit Factor',
  'Max Drawdown (%)',
  'Max Drawdown (INR)',
  'Sharpe Ratio',
  'Sortino Ratio',
  'Status'
];

// Write initial CSV headers
writeFileSync(csvPath, CSV_HEADERS.join(',') + '\n', 'utf8');

async function getReport(client) {
  const evalResult = await client.Runtime.evaluate({
    expression: `
      (() => {
        try {
          const api = window.TradingViewApi;
          if (!api) return { error: "No window.TradingViewApi" };
          const activeWidget = api._activeChartWidgetWV && api._activeChartWidgetWV.value();
          if (!activeWidget) return { error: "No active chart widget value" };
          const model = activeWidget._chartWidget.model();
          const strategy = model.model().dataSources().find(d => {
            try {
              const name = d.metaInfo && d.metaInfo() && (d.metaInfo().description || d.metaInfo().shortDescription || '');
              const visible = d.properties().childs().visible ? d.properties().childs().visible.value() : false;
              return name.includes("Liquidity Sweep Confirm Nifty50 Live") && visible;
            } catch (_) { return false; }
          });
          if (!strategy) return { error: "No visible strategy found on chart" };
          const inputs = strategy.properties().childs().inputs.childs();
          const rd = strategy.reportData();
          const perf = rd && rd.performance || {};
          const allMetrics = perf.all || {};
          
          return {
            pivotLength: inputs.in_1.value(),
            atrLength: inputs.in_2.value(),
            margin: inputs.in_3.value(),
            slLength: inputs.in_28.value(),
            slMultiplier: inputs.in_29.value(),
            trailTriggerRR: inputs.in_30.value(),
            useSecondarySl: inputs.in_31.value(),
            secondarySlLength: inputs.in_33.value(),
            secondarySlMultiplier: inputs.in_34.value(),
            
            tradesCount: rd && rd.trades ? rd.trades.length : 0,
            netProfitInr: allMetrics.netProfit ?? null,
            netProfitPct: allMetrics.netProfitPercent ? allMetrics.netProfitPercent * 100 : 0,
            winRatePct: allMetrics.percentProfitable ? allMetrics.percentProfitable * 100 : 0,
            profitFactor: allMetrics.profitFactor ?? 0,
            maxDrawdownPct: perf.maxStrategyDrawDownPercent ? perf.maxStrategyDrawDownPercent * 100 : 0,
            maxDrawdownInr: perf.maxStrategyDrawDown ?? 0,
            sharpeRatio: perf.sharpeRatio ?? null,
            sortinoRatio: perf.sortinoRatio ?? null,
          };
        } catch (e) {
          return { error: e.message, stack: e.stack };
        }
      })()
    `,
    returnByValue: true
  });
  return evalResult.result.value;
}

async function setStrategyInputs(client, updates) {
  const evalResult = await client.Runtime.evaluate({
    expression: `
      (() => {
        try {
          const api = window.TradingViewApi;
          const activeWidget = api._activeChartWidgetWV.value();
          const model = activeWidget._chartWidget.model();
          const strategy = model.model().dataSources().find(d => {
            try {
              const name = d.metaInfo && d.metaInfo() && (d.metaInfo().description || d.metaInfo().shortDescription || '');
              const visible = d.properties().childs().visible ? d.properties().childs().visible.value() : false;
              return name.includes("Liquidity Sweep Confirm Nifty50 Live") && visible;
            } catch (_) { return false; }
          });
          if (!strategy) return { error: "No visible strategy found on chart" };
          const inputs = strategy.properties().childs().inputs.childs();
          const updates = ${JSON.stringify(updates)};
          
          if (updates.in_1 !== undefined) inputs.in_1.setValue(updates.in_1);
          if (updates.in_2 !== undefined) inputs.in_2.setValue(updates.in_2);
          if (updates.in_3 !== undefined) inputs.in_3.setValue(updates.in_3);
          if (updates.in_28 !== undefined) inputs.in_28.setValue(updates.in_28);
          if (updates.in_29 !== undefined) inputs.in_29.setValue(updates.in_29);
          if (updates.in_30 !== undefined) inputs.in_30.setValue(updates.in_30);
          if (updates.in_31 !== undefined) inputs.in_31.setValue(updates.in_31);
          if (updates.in_33 !== undefined) inputs.in_33.setValue(updates.in_33);
          if (updates.in_34 !== undefined) inputs.in_34.setValue(updates.in_34);
          
          return { success: true };
        } catch (e) {
          return { error: e.message };
        }
      })()
    `,
    returnByValue: true
  });
  return evalResult.result.value;
}

// Polls the state of the strategy and waits for updates to settle
async function waitForRecalculation(client, previousState, timeoutMs = 15000) {
  const startTime = Date.now();
  let lastHash = '';
  let stableCount = 0;
  
  while (Date.now() - startTime < timeoutMs) {
    await sleep(400);
    const currentState = await getReport(client);
    
    if (currentState && currentState.error) {
      continue;
    }
    
    // Create state fingerprint to determine stability
    const currentHash = JSON.stringify({
      pivotLength: currentState.pivotLength,
      atrLength: currentState.atrLength,
      margin: currentState.margin,
      slLength: currentState.slLength,
      slMultiplier: currentState.slMultiplier,
      trailTriggerRR: currentState.trailTriggerRR,
      secondarySlLength: currentState.secondarySlLength,
      secondarySlMultiplier: currentState.secondarySlMultiplier,
      tradesCount: currentState.tradesCount,
      netProfitInr: currentState.netProfitInr
    });
    
    if (currentHash === lastHash) {
      stableCount++;
      if (stableCount >= 3) {
        // Verification checks: did it change from previousState, or did we timeout waiting for it to change?
        if (previousState) {
          const hasChanged = currentState.tradesCount !== previousState.tradesCount || 
                             currentState.netProfitInr !== previousState.netProfitInr ||
                             currentState.pivotLength !== previousState.pivotLength ||
                             currentState.atrLength !== previousState.atrLength ||
                             currentState.margin !== previousState.margin ||
                             currentState.slLength !== previousState.slLength ||
                             currentState.slMultiplier !== previousState.slMultiplier ||
                             currentState.trailTriggerRR !== previousState.trailTriggerRR ||
                             currentState.secondarySlLength !== previousState.secondarySlLength ||
                             currentState.secondarySlMultiplier !== previousState.secondarySlMultiplier;
                             
          if (hasChanged || (Date.now() - startTime > 4000)) {
            return currentState;
          }
        } else {
          return currentState;
        }
      }
    } else {
      stableCount = 1;
      lastHash = currentHash;
    }
  }
  return getReport(client);
}

function appendResultToCsv(state, status) {
  const row = [
    new Date().toISOString(),
    state.pivotLength,
    state.atrLength,
    state.margin,
    state.slLength,
    state.slMultiplier,
    state.trailTriggerRR,
    state.secondarySlLength,
    state.secondarySlMultiplier,
    state.tradesCount,
    state.netProfitInr !== null ? state.netProfitInr.toFixed(2) : '',
    state.netProfitPct !== null ? state.netProfitPct.toFixed(2) : '',
    state.winRatePct !== null ? state.winRatePct.toFixed(2) : '',
    state.profitFactor !== null ? state.profitFactor.toFixed(2) : '',
    state.maxDrawdownPct !== null ? state.maxDrawdownPct.toFixed(2) : '',
    state.maxDrawdownInr !== null ? state.maxDrawdownInr.toFixed(2) : '',
    state.sharpeRatio !== null ? state.sharpeRatio.toFixed(3) : '',
    state.sortinoRatio !== null ? state.sortinoRatio.toFixed(3) : '',
    status
  ];
  appendFileSync(csvPath, row.join(',') + '\n', 'utf8');
}

// Generate combination permutations
function cartesianProduct(dict) {
  const keys = Object.keys(dict);
  const result = [];
  
  function helper(comb, index) {
    if (index === keys.length) {
      result.push({ ...comb });
      return;
    }
    const key = keys[index];
    const vals = dict[key];
    for (const val of vals) {
      comb[key] = val;
      helper(comb, index + 1);
    }
  }
  
  helper({}, 0);
  return result;
}

async function main() {
  const args = process.argv.slice(2);
  const isDryRun = args.includes('--dry-run');
  const limitIdx = args.indexOf('--limit');
  let limit = null;
  if (limitIdx >= 0 && args[limitIdx + 1]) {
    limit = parseInt(args[limitIdx + 1], 10);
  }

  console.log(`Connecting to TradingView via CDP on port ${PORT}...`);
  const targets = await fetch(`http://127.0.0.1:${PORT}/json/list`).then(r => r.json());
  const chartTarget = targets.find(t => t.type === 'page' && /tradingview\.com\/chart/i.test(t.url || ''));
  if (!chartTarget) {
    console.error('Error: No active TradingView chart tab found.');
    process.exit(1);
  }

  console.log(`Connected to: ${chartTarget.title}`);
  const client = await CDP({ host: '127.0.0.1', port: PORT, target: chartTarget.id });
  
  try {
    await client.Runtime.enable();
    
    // Fetch initial report
    const initialReport = await getReport(client);
    if (initialReport.error) {
      throw new Error(`Failed to read initial report: ${initialReport.error}`);
    }
    console.log('Initial visible strategy report details:', initialReport);

    // Build permutations list
    let combinations = cartesianProduct(DEFAULT_GRID);
    console.log(`Generated ${combinations.length} possible combinations.`);

    if (isDryRun) {
      console.log('Dry Run mode: testing 3 combinations.');
      combinations = combinations.slice(0, 3);
    } else if (limit !== null) {
      console.log(`Limit mode: testing first ${limit} combinations.`);
      combinations = combinations.slice(0, limit);
    }

    // Force Enable Secondary SL (in_31 = true)
    console.log('Enabling Use Secondary ATR Trailing SL (in_31 = true)...');
    await setStrategyInputs(client, { in_31: true });
    await sleep(2000); // Give it some time to update once initially

    let lastReport = await getReport(client);

    for (let idx = 0; idx < combinations.length; idx++) {
      const comb = combinations[idx];
      const progress = ((idx / combinations.length) * 100).toFixed(1);
      console.log(`\n[${progress}%] (${idx + 1}/${combinations.length}) Testing Combination:`);
      console.log(`  Pivot Len: ${comb.pivotLength}, ATR Len: ${comb.atrLength}, Margin: ${comb.margin}`);
      console.log(`  Trail SL Len: ${comb.slLength}, Multiplier: ${comb.slMultiplier}, Trigger RR: ${comb.trailTriggerRR}`);
      console.log(`  Sec SL Len: ${comb.secondarySlLength}, Multiplier: ${comb.secondarySlMultiplier}`);

      // Apply changes via API
      const setRes = await setStrategyInputs(client, {
        in_1: comb.pivotLength,
        in_2: comb.atrLength,
        in_3: comb.margin,
        in_28: comb.slLength,
        in_29: comb.slMultiplier,
        in_30: comb.trailTriggerRR,
        in_33: comb.secondarySlLength,
        in_34: comb.secondarySlMultiplier
      });

      if (setRes.error) {
        console.error(`  [Error] Failed to set parameters: ${setRes.error}`);
        appendResultToCsv({
          pivotLength: comb.pivotLength,
          atrLength: comb.atrLength,
          margin: comb.margin,
          slLength: comb.slLength,
          slMultiplier: comb.slMultiplier,
          trailTriggerRR: comb.trailTriggerRR,
          secondarySlLength: comb.secondarySlLength,
          secondarySlMultiplier: comb.secondarySlMultiplier,
          tradesCount: 0,
          netProfitInr: null,
          netProfitPct: null,
          winRatePct: null,
          profitFactor: null,
          maxDrawdownPct: null,
          maxDrawdownInr: null,
          sharpeRatio: null,
          sortinoRatio: null
        }, 'Set Input Failed');
        continue;
      }

      // Wait for settling and read results
      const resultReport = await waitForRecalculation(client, lastReport);
      
      if (resultReport.error) {
        console.error(`  [Error] Failed to extract report metrics: ${resultReport.error}`);
        appendResultToCsv({
          pivotLength: comb.pivotLength,
          atrLength: comb.atrLength,
          margin: comb.margin,
          slLength: comb.slLength,
          slMultiplier: comb.slMultiplier,
          trailTriggerRR: comb.trailTriggerRR,
          secondarySlLength: comb.secondarySlLength,
          secondarySlMultiplier: comb.secondarySlMultiplier,
          tradesCount: 0,
          netProfitInr: null,
          netProfitPct: null,
          winRatePct: null,
          profitFactor: null,
          maxDrawdownPct: null,
          maxDrawdownInr: null,
          sharpeRatio: null,
          sortinoRatio: null
        }, 'Read Metrics Failed');
      } else {
        console.log(`  [Success] Trades: ${resultReport.tradesCount} | Net Profit: INR ${resultReport.netProfitInr?.toFixed(2)} (${resultReport.netProfitPct?.toFixed(2)}%) | PF: ${resultReport.profitFactor?.toFixed(2)}`);
        appendResultToCsv(resultReport, 'Success');
        lastReport = resultReport;
      }
    }

    // Revert inputs back to default values to leave chart clean
    console.log('\nRestoring default strategy input settings...');
    await setStrategyInputs(client, {
      in_1: initialReport.pivotLength,
      in_2: initialReport.atrLength,
      in_3: initialReport.margin,
      in_28: initialReport.slLength,
      in_29: initialReport.slMultiplier,
      in_30: initialReport.trailTriggerRR,
      in_31: initialReport.useSecondarySl,
      in_33: initialReport.secondarySlLength,
      in_34: initialReport.secondarySlMultiplier
    });
    
    console.log(`\nBacktesting Complete! Results sheet saved to: ${csvPath}`);

  } catch (err) {
    console.error('Scan Execution Error:', err);
  } finally {
    await client.close();
  }
}

main();
