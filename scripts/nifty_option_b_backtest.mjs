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

// 1. Define isolated scan values for each parameter
const ISOLATED_RANGES = {
  pivotLength: [3, 4, 5, 7, 10],
  atrLength: [5, 8, 10, 14, 20],
  margin: [2, 3, 4, 5, 6],
  slLength: [1, 2, 3, 4, 5],
  slMultiplier: [3.0, 4.0, 5.0, 6.0, 7.0],
  trailTriggerRR: [1.0, 1.5, 2.0, 2.5, 3.0],
  secondarySlLength: [1, 2, 3, 4, 5],
  secondarySlMultiplier: [3.0, 4.0, 5.0, 6.0, 7.0]
};

// Setup directories and output paths
const outDir = join(ROOT, 'data', 'nifty50_permutations_backtests');
mkdirSync(outDir, { recursive: true });

const timestamp = stamp();
const isolatedCsvPath = join(outDir, `isolated_scans_${timestamp}.csv`);
const permutationCsvPath = join(outDir, `permutation_scans_${timestamp}.csv`);
const summaryMdPath = join(outDir, `summary_option_b_${timestamp}.md`);

// CSV Headers
const CSV_HEADERS = [
  'Timestamp',
  'Scan Type',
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
writeFileSync(isolatedCsvPath, CSV_HEADERS.join(',') + '\n', 'utf8');
writeFileSync(permutationCsvPath, CSV_HEADERS.join(',') + '\n', 'utf8');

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
async function waitForRecalculation(client, previousState, timeoutMs = 25000) {
  const startTime = Date.now();
  let lastHash = '';
  let stableCount = 0;
  
  while (Date.now() - startTime < timeoutMs) {
    await sleep(400);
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
      if (stableCount >= 4) { // More stable checks to prevent false positives in overnight run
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
                             
          if (hasChanged || (Date.now() - startTime > 6000)) { // Minimum 6 seconds wait, maximum 25s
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

function appendResultToCsv(file, type, state, status) {
  const row = [
    new Date().toISOString(),
    type,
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
    
    // 1. Fetch initial report and establish baselines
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
    await sleep(2500);

    let lastReport = await getReport(client);

    // 2. Isolated scans phase
    console.log('\n--- STARTING STAGE 1: Isolated Parameter Scans ---');
    const paramKeys = Object.keys(ISOLATED_RANGES);
    const isolatedResults = [];

    for (const paramKey of paramKeys) {
      const scanValues = ISOLATED_RANGES[paramKey];
      console.log(`\nScanning parameter: "${paramKey}" across values: [${scanValues.join(', ')}]`);
      
      for (const val of scanValues) {
        // Construct inputs updates: set active scan param, others to baseline
        const updates = {
          in_1: baseline.pivotLength,
          in_2: baseline.atrLength,
          in_3: baseline.margin,
          in_28: baseline.slLength,
          in_29: baseline.slMultiplier,
          in_30: baseline.trailTriggerRR,
          in_33: baseline.secondarySlLength,
          in_34: baseline.secondarySlMultiplier
        };

        // Override scan parameter
        if (paramKey === 'pivotLength') updates.in_1 = val;
        else if (paramKey === 'atrLength') updates.in_2 = val;
        else if (paramKey === 'margin') updates.in_3 = val;
        else if (paramKey === 'slLength') updates.in_28 = val;
        else if (paramKey === 'slMultiplier') updates.in_29 = val;
        else if (paramKey === 'trailTriggerRR') updates.in_30 = val;
        else if (paramKey === 'secondarySlLength') updates.in_33 = val;
        else if (paramKey === 'secondarySlMultiplier') updates.in_34 = val;

        console.log(`  Testing "${paramKey}" = ${val}...`);
        
        const setRes = await setStrategyInputs(client, updates);
        if (setRes.error) {
          console.error(`  [Error] Failed to set parameter: ${setRes.error}`);
          continue;
        }

        const resultReport = await waitForRecalculation(client, lastReport);
        if (resultReport.error) {
          console.error(`  [Error] Failed to read metrics: ${resultReport.error}`);
        } else {
          console.log(`    -> Success. Trades: ${resultReport.tradesCount} | Net Profit: INR ${resultReport.netProfitInr?.toFixed(2)} | PF: ${resultReport.profitFactor?.toFixed(2)}`);
          appendResultToCsv(isolatedCsvPath, `Isolated:${paramKey}`, resultReport, 'Success');
          isolatedResults.push({
            parameter: paramKey,
            value: val,
            tradesCount: resultReport.tradesCount,
            netProfitInr: resultReport.netProfitInr || 0,
            profitFactor: resultReport.profitFactor || 0,
            report: resultReport
          });
          lastReport = resultReport;
        }
      }
    }

    // 3. Analyze Isolated results to select the top 2 values for each parameter
    console.log('\n--- STAGE 2: Analysis & Selection of Top 2 Values ---');
    const selectedGrid = {};

    for (const paramKey of paramKeys) {
      const resultsForParam = isolatedResults.filter(r => r.parameter === paramKey);
      
      // Sort primarily by Net Profit (INR) descending, secondarily by Profit Factor descending
      resultsForParam.sort((a, b) => {
        if (b.netProfitInr !== a.netProfitInr) return b.netProfitInr - a.netProfitInr;
        return b.profitFactor - a.profitFactor;
      });

      const top2 = resultsForParam.slice(0, 2).map(r => r.value);
      
      // Safety check: if we somehow don't have 2 runs, fallback to baseline and a default alternative
      while (top2.length < 2) {
        const fallbackValue = baseline[paramKey];
        if (!top2.includes(fallbackValue)) {
          top2.push(fallbackValue);
        } else {
          // Add first value from range that isn't already there
          const rangeVals = ISOLATED_RANGES[paramKey];
          const nextVal = rangeVals.find(v => !top2.includes(v)) ?? rangeVals[0];
          top2.push(nextVal);
        }
      }

      selectedGrid[paramKey] = top2;
      console.log(`Top 2 for "${paramKey}": [${top2.join(', ')}]`);
    }

    // 4. Generate permutations of selected top 2 parameters
    const permutations = cartesianProduct(selectedGrid);
    console.log(`\n--- STAGE 3: Running Permutations Matrix (${permutations.length} Combinations) ---`);

    const permutationResults = [];

    for (let idx = 0; idx < permutations.length; idx++) {
      const comb = permutations[idx];
      const progress = ((idx / permutations.length) * 100).toFixed(1);
      console.log(`\n[${progress}%] (${idx + 1}/${permutations.length}) Permutation:`);
      console.log(`  Pivot Len: ${comb.pivotLength}, ATR Len: ${comb.atrLength}, Margin: ${comb.margin}`);
      console.log(`  Trail SL Len: ${comb.slLength}, Multiplier: ${comb.slMultiplier}, Trigger RR: ${comb.trailTriggerRR}`);
      console.log(`  Sec SL Len: ${comb.secondarySlLength}, Multiplier: ${comb.secondarySlMultiplier}`);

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
        continue;
      }

      const resultReport = await waitForRecalculation(client, lastReport);
      if (resultReport.error) {
        console.error(`  [Error] Failed to extract metrics: ${resultReport.error}`);
      } else {
        console.log(`    -> Success. Trades: ${resultReport.tradesCount} | Net profit: INR ${resultReport.netProfitInr?.toFixed(2)} | PF: ${resultReport.profitFactor?.toFixed(2)}`);
        appendResultToCsv(permutationCsvPath, 'Permutation', resultReport, 'Success');
        permutationResults.push({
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

    // 5. Generate final markdown summary report
    console.log('\nGenerating summary report...');
    
    // Find best run from permutations
    permutationResults.sort((a, b) => {
      const p1 = a.report.netProfitInr || 0;
      const p2 = b.report.netProfitInr || 0;
      if (p2 !== p1) return p2 - p1;
      return (b.report.profitFactor || 0) - (a.report.profitFactor || 0);
    });

    const best = permutationResults[0];

    const lines = [
      '# Nifty 50 Optimization Report (Option B)',
      '',
      `Run Date: ${new Date().toISOString()}`,
      `Chart: ${chartTarget.title}`,
      `Data Files:`,
      `- Isolated Scans: [isolated_scans_${timestamp}.csv](file://${isolatedCsvPath})`,
      `- Permutation Scans: [permutation_scans_${timestamp}.csv](file://${permutationCsvPath})`,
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
      '## Selected Parameters (Top 2 from Isolated Scans)',
    ];

    for (const [k, v] of Object.entries(selectedGrid)) {
      lines.push(`- **${k}**: [ ${v.join(', ')} ]`);
    }

    lines.push('');
    lines.push('## Best Optimized Configuration');
    if (best) {
      const c = best.comb;
      const r = best.report;
      lines.push(`- **Pivot Length**: ${c.pivotLength}`);
      lines.push(`- **ATR Length**: ${c.atrLength}`);
      lines.push(`- **Margin**: ${c.margin}`);
      lines.push(`- **ATR Trailing SL Length**: ${c.slLength}`);
      lines.push(`- **ATR Trailing SL Multiplier**: ${c.slMultiplier}`);
      lines.push(`- **Breakeven / Trail Trigger RR**: ${c.trailTriggerRR}`);
      lines.push(`- **Secondary ATR Length**: ${c.secondarySlLength}`);
      lines.push(`- **Secondary ATR Multiplier**: ${c.secondarySlMultiplier}`);
      lines.push(`- **Trades Count**: ${r.tradesCount}`);
      lines.push(`- **Net Profit (INR)**: **${r.netProfitInr?.toFixed(2)}** (Change: **+${(r.netProfitInr - initialReport.netProfitInr).toFixed(2)}** INR)`);
      lines.push(`- **Net Profit (%)**: ${r.netProfitPct?.toFixed(2)}%`);
      lines.push(`- **Win Rate (%)**: ${r.winRatePct?.toFixed(2)}%`);
      lines.push(`- **Profit Factor**: ${r.profitFactor?.toFixed(2)}`);
      lines.push(`- **Max Drawdown (%)**: ${r.maxDrawdownPct?.toFixed(2)}%`);
      lines.push(`- **Sharpe / Sortino**: ${r.sharpeRatio?.toFixed(2)} / ${r.sortinoRatio?.toFixed(2)}`);
    } else {
      lines.push('No permutation runs completed successfully.');
    }

    writeFileSync(summaryMdPath, lines.join('\n') + '\n', 'utf8');
    console.log(`Summary report written to: ${summaryMdPath}`);

  } catch (err) {
    console.error('Execution Error:', err);
  } finally {
    await client.close();
  }
}

main();
