#!/usr/bin/env node

import { mkdirSync, writeFileSync, existsSync, appendFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import CDP from '/Users/sajal/tradingview-mcp-jackson/node_modules/chrome-remote-interface/index.js';

const __dirname = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(__dirname, '..');
const PORT = 9222;

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function stamp() {
  return new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19);
}

// Define the 2916 combination grid (approx. 3000 combinations)
const GRID = {
  pivotLength: [3, 5, 8],
  atrLength: [5, 8, 12],
  margin: [3, 4, 5],
  slLength: [1, 2, 3],
  slMultiplier: [4.0, 5.4, 7.0],
  trailTriggerRR: [1.5, 2.0, 2.5],
  secondarySlLength: [1, 2],
  secondarySlMultiplier: [4.0, 5.4]
};

// Setup directories and output paths
const outDir = join(ROOT, 'data', 'nifty50_permutations_backtests');
mkdirSync(outDir, { recursive: true });

const timestamp = stamp();
const csvPath = join(outDir, `permutation_3000_results_${timestamp}.csv`);
const summaryMdPath = join(outDir, `summary_3000_permutations_${timestamp}.md`);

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

// Initialize files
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

// Optimized recalculation waiting with 3.0s minimum wait when no change is detected
async function waitForRecalculation(client, previousState, timeoutMs = 15000) {
  const startTime = Date.now();
  let lastHash = '';
  let stableCount = 0;
  
  while (Date.now() - startTime < timeoutMs) {
    await sleep(300);
    const currentState = await getReport(client);
    
    if (currentState && currentState.error) {
      continue;
    }
    
    // Create state fingerprint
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
      if (stableCount >= 4) { // Stable for 1.2 seconds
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
                             
          if (hasChanged || (Date.now() - startTime > 3000)) { // 3.0s minimum wait to ensure changes propagate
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

function appendResultToCsv(file, state, status) {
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
  appendFileSync(file, row.join(',') + '\n', 'utf8');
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
    console.log('Baseline report details:', initialReport);

    const baseline = {
      pivotLength: initialReport.pivotLength,
      atrLength: initialReport.atrLength,
      margin: initialReport.margin,
      slLength: initialReport.slLength,
      slMultiplier: initialReport.slMultiplier,
      trailTriggerRR: initialReport.trailTriggerRR,
      secondarySlLength: initialReport.secondarySlLength,
      secondarySlMultiplier: initialReport.secondarySlMultiplier
    };

    // Ensure Secondary SL is enabled
    console.log('Forcing Use Secondary ATR Trailing SL (in_31 = true)...');
    await setStrategyInputs(client, { in_31: true });
    await sleep(2000);

    let lastReport = await getReport(client);

    // Generate full permutations list (2916 combinations)
    const permutations = cartesianProduct(GRID);
    console.log(`\n--- STARTING 3000-COMBINATION MATRIX SCAN (${permutations.length} Runs) ---`);

    const results = [];

    for (let idx = 0; idx < permutations.length; idx++) {
      const comb = permutations[idx];
      const progress = ((idx / permutations.length) * 100).toFixed(2);
      
      // Update inputs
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
        console.error(`  [${progress}%] (${idx + 1}/${permutations.length}) [Error] Failed to set parameters: ${setRes.error}`);
        continue;
      }

      // Wait for recalculation
      const resultReport = await waitForRecalculation(client, lastReport);
      
      if (resultReport.error) {
        console.error(`  [${progress}%] (${idx + 1}/${permutations.length}) [Error] Failed to extract metrics: ${resultReport.error}`);
      } else {
        if (idx % 10 === 0 || resultReport.netProfitInr > 20000) {
          console.log(`  [${progress}%] (${idx + 1}/${permutations.length}) Trades: ${resultReport.tradesCount} | Net Profit: INR ${resultReport.netProfitInr?.toFixed(2)} | PF: ${resultReport.profitFactor?.toFixed(2)}`);
        }
        appendResultToCsv(csvPath, resultReport, 'Success');
        results.push({
          comb,
          report: resultReport
        });
        lastReport = resultReport;
      }
    }

    // Revert inputs back to default values to leave chart clean
    console.log('\nRestoring default strategy settings on chart...');
    await setStrategyInputs(client, {
      in_1: baseline.pivotLength,
      in_2: baseline.atrLength,
      in_3: baseline.margin,
      in_28: baseline.slLength,
      in_29: baseline.slMultiplier,
      in_30: baseline.trailTriggerRR,
      in_31: initialReport.useSecondarySl,
      in_33: baseline.secondarySlLength,
      in_34: baseline.secondarySlMultiplier
    });

    // Generate final markdown summary report
    console.log('\nGenerating final optimization summary report...');
    
    // Sort all results by Net Profit (INR) descending
    results.sort((a, b) => {
      const p1 = a.report.netProfitInr || 0;
      const p2 = b.report.netProfitInr || 0;
      if (p2 !== p1) return p2 - p1;
      return (b.report.profitFactor || 0) - (a.report.profitFactor || 0);
    });

    // Write top 20 configurations
    const lines = [
      '# Nifty 50 Full 3000-Combination Optimization Report',
      '',
      `Run Date: ${new Date().toISOString()}`,
      `Chart: ${chartTarget.title}`,
      `Total Combinations Scanned: ${permutations.length}`,
      `Data File: [permutation_3000_results_${timestamp}.csv](file://${csvPath})`,
      '',
      '## Baseline Metrics (Pre-Optimization)',
      `- Pivot Length: ${baseline.pivotLength}`,
      `- ATR Length: ${baseline.atrLength}`,
      `- Margin: ${baseline.margin}`,
      `- ATR Trailing SL Length: ${baseline.slLength}`,
      `- ATR Trailing SL Multiplier: ${baseline.slMultiplier}`,
      `- Breakeven / Trail Trigger RR: ${baseline.trailTriggerRR}`,
      `- Secondary ATR Length: ${baseline.secondarySlLength}`,
      `- Secondary ATR Multiplier: ${baseline.secondarySlMultiplier}`,
      `- Trades Count: ${initialReport.tradesCount}`,
      `- Net Profit (INR): ${initialReport.netProfitInr?.toFixed(2)} (${initialReport.netProfitPct?.toFixed(2)}%)`,
      `- Profit Factor: ${initialReport.profitFactor?.toFixed(2)}`,
      `- Max Drawdown (%): ${initialReport.maxDrawdownPct?.toFixed(2)}%`,
      '',
      '## Top 15 Best Configurations found',
      '',
      '| Rank | Net Profit (INR) | Profit Factor | Trades | Drawdown (%) | Pivot | ATR | Margin | SL Len | SL Mult | Trail RR | Sec SL Len | Sec SL Mult |',
      '| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |'
    ];

    for (let r = 0; r < Math.min(15, results.length); r++) {
      const item = results[r];
      const c = item.comb;
      const rp = item.report;
      lines.push(`| ${r + 1} | **${rp.netProfitInr?.toFixed(2)}** | ${rp.profitFactor?.toFixed(2)} | ${rp.tradesCount} | ${rp.maxDrawdownPct?.toFixed(2)}% | ${c.pivotLength} | ${c.atrLength} | ${c.margin} | ${c.slLength} | ${c.slMultiplier} | ${c.trailTriggerRR} | ${c.secondarySlLength} | ${c.secondarySlMultiplier} |`);
    }

    writeFileSync(summaryMdPath, lines.join('\n') + '\n', 'utf8');
    console.log(`Summary report written to: ${summaryMdPath}`);

  } catch (err) {
    console.error('Scan Execution Error:', err);
  } finally {
    await client.close();
  }
}

main();
