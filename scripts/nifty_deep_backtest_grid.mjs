#!/usr/bin/env node

import { existsSync, mkdirSync, appendFileSync, writeFileSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { execSync } from 'node:child_process';
import { evaluate, disconnect } from '/Users/sajal/tradingview-mcp-jackson/src/connection.js';

// Lock connection target to Nifty 50 chart layout
process.env.ALGOPINE_CHART_URL_PART = 'jMU6s1Cy';

const STRATEGY_NAME = 'Liquidity Sweep Confirm Nifty50 Live';
const OUTPUT_DIR = '/Users/sajal/Documents/AlgoPine/data/nifty50_permutations_backtests';
let CSV_FILE = join(OUTPUT_DIR, 'nifty_sweep_365_days.csv');
const RESTART_INTERVAL = 100; // Restart TradingView every 100 runs

// Parameter lists for grid search (378 combinations)
const PIVOT_LENGTHS = Array.from({ length: 18 }, (_, i) => i + 3); // 3 to 20
const ATR_LENGTHS = Array.from({ length: 20 }, (_, i) => i + 1); // 1 to 20
const MARGINS = Array.from({ length: 11 }, (_, i) => 2.0 + i * 0.5); // 2.0 to 7.0 in 0.5 steps
const ATR_SL_LENGTHS = Array.from({ length: 5 }, (_, i) => i + 2); // 2 to 6
const ATR_SL_MULTIPLIERS = Array.from({ length: 11 }, (_, i) => 2.0 + i * 0.5); // 2.0 to 7.0 in 0.5 steps

async function sleep(ms) {
  return new Promise(r => setTimeout(r, ms));
}

function cleanNumber(str) {
  if (!str) return 0;
  const cleaned = str.replace(/−/g, '-').replace(/[^0-9.-]/g, '');
  return parseFloat(cleaned) || 0;
}

async function ensureTradingViewApiReady() {
  console.log('Waiting for TradingView API to be ready...');
  for (let attempt = 1; attempt <= 60; attempt++) {
    try {
      const ok = await evaluate(`
        (function() {
          try {
            const api = window.TradingViewApi && window.TradingViewApi._activeChartWidgetWV && window.TradingViewApi._activeChartWidgetWV.value();
            const chartWidget = api && api._chartWidget;
            return !!chartWidget;
          } catch (_) {
            return false;
          }
        })()
      `);
      if (ok) {
        console.log('  TradingView API is ready.');
        return true;
      }
    } catch (_) {}
    await sleep(1000);
  }
  throw new Error('TradingView API did not become ready after 60 seconds.');
}

async function ensureTesterPanelOpen() {
  await evaluate(`
    (function() {
      const bottom = document.querySelector('#bottom-area');
      const rect = bottom ? bottom.getBoundingClientRect() : { height: 0 };
      if (rect.height < 100) {
        const divs = Array.from(document.querySelectorAll('div, button'));
        const tab = divs.find(el => {
          const text = (el.textContent || '').trim();
          return (text === 'Strategy Tester' || text.includes('Liquidity Sweep Confirm Nifty50 Live')) && el.getBoundingClientRect().height > 0;
        });
        if (tab) {
          const tabRect = tab.getBoundingClientRect();
          const init = {
            bubbles: true, cancelable: true, composed: true,
            clientX: tabRect.left + tabRect.width / 2, clientY: tabRect.top + tabRect.height / 2,
            button: 0, pointerId: 1, pointerType: 'mouse'
          };
          tab.dispatchEvent(new PointerEvent('pointerdown', init));
          tab.dispatchEvent(new MouseEvent('mousedown', init));
          tab.dispatchEvent(new PointerEvent('pointerup', init));
          tab.dispatchEvent(new MouseEvent('mouseup', init));
          tab.dispatchEvent(new MouseEvent('click', init));
        }
      }
    })()
  `);
  await sleep(1500);
}

async function ensureDeepBacktestEnabled() {
  const isCurrentlyActive = await evaluate(`
    (function() {
      const btn = document.querySelector('[data-qa-id="date-range-menu"]');
      if (!btn) return false;
      const txt = (btn.textContent || '').trim();
      return txt.includes('Last 365 days') && txt.includes('Deep');
    })()
  `);
  
  if (isCurrentlyActive) {
    return true;
  }
  
  console.log('Ensuring Deep Backtest is enabled for "Last 365 days"...');
  
  for (let attempt = 1; attempt <= 3; attempt++) {
    const res = await evaluate(`
      (async function() {
        const btn = document.querySelector('[data-qa-id="date-range-menu"]');
        if (!btn) return 'not_found';
        
        btn.click();
        await new Promise(r => setTimeout(r, 800));
        
        const els = Array.from(document.querySelectorAll('*'))
          .filter(el => el.getBoundingClientRect().width > 0 && el.children.length === 0);
        const item = els.find(el => (el.textContent || '').trim() === 'Last 365 days');
        
        if (item) {
          item.click();
          return 'clicked';
        }
        return 'item_not_found';
      })()
    `, { awaitPromise: true });
    
    console.log(`  Deep Backtest menu click attempt ${attempt}:`, res);
    
    // Wait for the report to settle
    for (let waitSec = 0; waitSec < 15; waitSec++) {
      await sleep(1000);
      const active = await evaluate(`
        (function() {
          const btn = document.querySelector('[data-qa-id="date-range-menu"]');
          if (!btn) return false;
          const txt = (btn.textContent || '').trim();
          return txt.includes('Last 365 days') && txt.includes('Deep');
        })()
      `);
      if (active) {
        const metrics = await getMetrics();
        if (metrics && metrics.totalTrades > 0) {
          console.log(`  Deep Backtest successfully enabled and verified with ${metrics.totalTrades} trades.`);
          return true;
        }
      }
    }
    console.log(`  Attempt ${attempt} failed to verify Deep Backtest. Retrying...`);
  }
  
  throw new Error('Failed to enable Deep Backtest range after 3 attempts');
}

async function getMetrics() {
  return await evaluate(`
    (function() {
      const api = window.TradingViewApi && window.TradingViewApi._activeChartWidgetWV && window.TradingViewApi._activeChartWidgetWV.value();
      const chartWidget = api && api._chartWidget;
      if (!chartWidget) return null;
      const strategy = chartWidget.model().model().dataSources().find(s => {
        try {
          const meta = s.metaInfo && s.metaInfo();
          const name = String(meta && (meta.description || meta.shortDescription || ''));
          return name.includes("${STRATEGY_NAME}");
        } catch (_) { return false; }
      });
      if (!strategy) return null;
      const report = strategy.reportData();
      if (!report || !report.performance) return null;
      
      const perf = report.performance;
      const all = perf.all || {};
      
      return {
        netProfitInr: all.netProfit ?? 0,
        netProfitPct: (all.netProfitPercent ?? 0) * 100,
        maxDrawdownInr: perf.maxStrategyDrawDown ?? 0,
        maxDrawdownPct: (perf.maxStrategyDrawDownPercent ?? 0) * 100,
        totalTrades: all.totalTrades ?? 0,
        winRatePct: (all.percentProfitable ?? 0) * 100,
        profitFactor: all.profitFactor ?? 0,
        sharpeRatio: perf.sharpeRatio ?? null,
        sortinoRatio: perf.sortinoRatio ?? null,
        grossProfit: all.grossProfit ?? 0,
        grossLoss: all.grossLoss ?? 0,
        avgTradeInr: all.avgTrade ?? 0,
        avgWinInr: all.avgWinTrade ?? 0,
        avgLossInr: all.avgLosTrade ?? 0,
        ratioAvgWinAvgLoss: all.ratioAvgWinAvgLoss ?? 0,
        commissionPaid: all.commissionPaid ?? 0,
        avgBarsInTrade: all.avgBarsInTrade ?? 0
      };
    })()
  `);
}

async function closeDialogIfOpen() {
  await evaluate(`
    (function() {
      const dialog = document.querySelector('[role="dialog"]');
      if (dialog) {
        const cancelBtn = Array.from(dialog.querySelectorAll('button'))
          .find(b => (b.textContent || '').trim() === 'Cancel');
        if (cancelBtn) cancelBtn.click();
      }
    })()
  `);
  await sleep(500);
}

async function applyInputs(pivotLen, atrLen, margin, tsLength, tsMult) {
  const openRes = await evaluate(`
    (async function() {
      if (document.querySelector('[role="dialog"]')) return 'already_open';
      
      const api = window.TradingViewApi && window.TradingViewApi._activeChartWidgetWV && window.TradingViewApi._activeChartWidgetWV.value();
      const chartWidget = api && api._chartWidget;
      if (!chartWidget) throw new Error('No chartWidget found');
      
      const model = chartWidget.model();
      const sources = model.model().dataSources();
      const strategy = sources.find(s => {
        try {
          const meta = s.metaInfo && s.metaInfo();
          const name = String(meta && (meta.description || meta.shortDescription || ''));
          return name.includes("${STRATEGY_NAME}");
        } catch (_) {
          return false;
        }
      });
      if (!strategy) throw new Error('Strategy ${STRATEGY_NAME} not found in dataSources');
      
      if (typeof chartWidget.showSourceProperties === 'function') {
        chartWidget.showSourceProperties(strategy);
        return 'clicked';
      }
      throw new Error('showSourceProperties method not found on chartWidget');
    })()
  `, { awaitPromise: true });

  if (openRes !== 'already_open') {
    await sleep(1200);
  }

  const applyRes = await evaluate(`
    (async function() {
      const dialog = document.querySelector('[role="dialog"]');
      if (!dialog) throw new Error('Settings dialog not found');
      
      const tab = Array.from(dialog.querySelectorAll('[role="tab"]'))
        .find(el => (el.textContent || '').trim() === 'Inputs');
      if (tab) {
        tab.click();
        await new Promise(r => setTimeout(r, 200));
      }

      function setVal(labelText, wantedValue) {
        const labelCell = Array.from(dialog.querySelectorAll('.cell-RLntasnw.first-RLntasnw'))
          .find(el => (el.textContent || '').trim() === labelText);
        if (!labelCell) throw new Error('Label not found: ' + labelText);
        const inputCell = labelCell.nextElementSibling;
        const input = inputCell ? inputCell.querySelector('input') : null;
        if (!input) throw new Error('Input not found for: ' + labelText);
        
        const nativeSetter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')?.set;
        input.focus();
        if (nativeSetter) {
          nativeSetter.call(input, wantedValue);
        } else {
          input.value = wantedValue;
        }
        input.dispatchEvent(new Event('input', { bubbles: true }));
        input.dispatchEvent(new Event('change', { bubbles: true }));
        input.blur();
      }

      setVal('Pivot Length', '${pivotLen}');
      setVal('ATR Length', '${atrLen}');
      setVal('Margin', '${margin}');
      setVal('ATR Trailing SL Length', '${tsLength}');
      setVal('ATR Trailing SL Multiplier', '${tsMult}');

      const okBtn = Array.from(dialog.querySelectorAll('button'))
        .find(b => (b.textContent || '').trim() === 'Ok');
      if (okBtn) {
        okBtn.click();
        return 'OK';
      }
      return 'no_ok_btn';
    })()
  `, { awaitPromise: true });

  if (applyRes !== 'OK') {
    throw new Error('Failed to click Ok button: ' + applyRes);
  }
  await sleep(800);
}

async function clickUpdateReport() {
  const start = Date.now();
  while (Date.now() - start < 5000) {
    const clicked = await evaluate(`
      (function() {
        const btn = document.querySelector('[data-qa-id="ui-lib-snackbar-action-button"]')
          || document.querySelector('[class*="snackbarButton-"]')
          || Array.from(document.querySelectorAll('button')).find(b => (b.textContent || '').trim() === 'Update report');
        if (btn) {
          const rect = btn.getBoundingClientRect();
          const init = {
            bubbles: true, cancelable: true, composed: true,
            clientX: rect.left + rect.width / 2, clientY: rect.top + rect.height / 2,
            button: 0, pointerId: 1, pointerType: 'mouse'
          };
          btn.dispatchEvent(new PointerEvent('pointerdown', init));
          btn.dispatchEvent(new MouseEvent('mousedown', init));
          btn.dispatchEvent(new PointerEvent('pointerup', init));
          btn.dispatchEvent(new MouseEvent('mouseup', init));
          btn.dispatchEvent(new MouseEvent('click', init));
          return true;
        }
        return false;
      })()
    `);
    if (clicked) return true;
    await sleep(200);
  }
  return false;
}

async function waitForReportSettle(initialMetrics, p, a, m, maxWaitMs = 12000) {
  const start = Date.now();
  console.log('  Waiting for recalculation to start and settle...');
  
  // Force a minimum wait of 4.5 seconds
  await sleep(4500);
  
  // Poll for DOM metrics to change up to a total of 8.5 seconds
  let current = null;
  const deadline = start + 8500;
  while (Date.now() < deadline) {
    current = await getMetrics();
    if (current && initialMetrics) {
      const changed = current.netProfitInr !== initialMetrics.netProfitInr || 
                      current.totalTrades !== initialMetrics.totalTrades ||
                      current.profitFactor !== initialMetrics.profitFactor;
      if (changed) {
        break;
      }
    }
    await sleep(200);
  }
  
  // Final stability buffer
  await sleep(600);
  
  current = await getMetrics();
  if (!current) {
    throw new Error('Failed to read report metrics after settling.');
  }
  
  // Verify Trade Count Guardrails (refined to match specific margin baseline configurations):
  // Setup 1 (Pivot=5, ATR=8, Margin=4.0): Trade count between 35 and 55
  // Setup 2 (Pivot=5, ATR=13, Margin=4.2): Trade count between 35 and 55
  if (p === 5 && a === 8 && m === 4.0) {
    if (current.totalTrades < 35 || current.totalTrades > 55) {
      throw new Error(`Trade count guardrail violation: Pivot=5, ATR=8, Margin=4.0 had ${current.totalTrades} trades (Expected 35-55).`);
    }
  } else if (p === 5 && a === 13 && m === 4.2) {
    if (current.totalTrades < 35 || current.totalTrades > 55) {
      throw new Error(`Trade count guardrail violation: Pivot=5, ATR=13, Margin=4.2 had ${current.totalTrades} trades (Expected 35-55).`);
    }
  }
  
  return current;
}

// Function to query baseline properties currently set on the chart
async function getBaselineProperties() {
  return await evaluate(`
    (function() {
      const api = window.TradingViewApi && window.TradingViewApi._activeChartWidgetWV && window.TradingViewApi._activeChartWidgetWV.value();
      const chartWidget = api && api._chartWidget;
      if (!chartWidget) return null;
      const strategy = chartWidget.model().model().dataSources().find(s => {
        try {
          const meta = s.metaInfo && s.metaInfo();
          const name = String(meta && (meta.description || meta.shortDescription || ''));
          return name.includes("${STRATEGY_NAME}");
        } catch (_) { return false; }
      });
      if (!strategy) return null;
      const inputs = strategy.properties().childs().inputs.childs();
      return {
        pivotLen: inputs.in_1.value(),
        atrLen: inputs.in_2.value(),
        margin: inputs.in_3.value(),
        tsLength: inputs.in_28.value(),
        tsMult: inputs.in_29.value()
      };
    })()
  `);
}

async function main() {
  mkdirSync(OUTPUT_DIR, { recursive: true });
  
  // Generate all grid combinations (378 total)
  const combinations = [];
  for (const p of PIVOT_LENGTHS) {
    for (const a of ATR_LENGTHS) {
      for (const m of MARGINS) {
        for (const tsLen of ATR_SL_LENGTHS) {
          for (const tsMult of ATR_SL_MULTIPLIERS) {
            combinations.push({ p, a, m, tsLen, tsMult });
          }
        }
      }
    }
  }
  
  const args = process.argv.slice(2);
  const isDryRun = args.includes('--dry-run');

  let port = 9222;
  const portIdx = args.indexOf('--port');
  if (portIdx >= 0 && args[portIdx + 1]) {
    port = parseInt(args[portIdx + 1], 10);
  }
  process.env.ALGOPINE_TRADINGVIEW_DEBUG_PORT = String(port);

  let indexStart = 0;
  let indexEnd = combinations.length;
  const startIdx = args.indexOf('--index-start');
  if (startIdx >= 0 && args[startIdx + 1]) {
    indexStart = parseInt(args[startIdx + 1], 10);
  }
  const endIdx = args.indexOf('--index-end');
  if (endIdx >= 0 && args[endIdx + 1]) {
    indexEnd = parseInt(args[endIdx + 1], 10);
  }

  const csvFileName = port === 9222 ? 'nifty_sweep_365_days.csv' : `nifty_sweep_365_days_${port}.csv`;
  CSV_FILE = join(OUTPUT_DIR, csvFileName);
  
  console.log(`Connecting to TradingView desktop app on port ${port}...`);
  await ensureTradingViewApiReady();
  await closeDialogIfOpen();
  await ensureTesterPanelOpen();
  await ensureDeepBacktestEnabled();
  
  // Get original settings to restore at the end
  const baseline = await getBaselineProperties();
  if (baseline) {
    console.log(`Baseline settings captured:`, baseline);
  } else {
    console.warn(`Could not capture baseline settings. Default restore might be skipped.`);
  }
  
  // Setup CSV structure
  const existingSet = new Set();
  function makeKey(p, a, m, tsLen, tsMult) {
    return [p, a, m, tsLen, tsMult].map(x => Number(x).toFixed(2)).join(',');
  }
  
  if (existsSync(CSV_FILE)) {
    const content = readFileSync(CSV_FILE, 'utf8');
    const lines = content.trim().split('\n');
    for (let j = 1; j < lines.length; j++) {
      const parts = lines[j].split(',');
      if (parts.length >= 5) {
        existingSet.add(makeKey(parts[0], parts[1], parts[2], parts[3], parts[4]));
      }
    }
    console.log(`Resuming sweep. Found ${existingSet.size} already-completed combinations in results file.`);
  } else {
    const header = 'Pivot Length,ATR Length,Margin,ATR Trailing SL Length,ATR Trailing SL Multiplier,Net Profit (INR),Net Profit (%),Max Drawdown (INR),Max Drawdown (%),Total Trades,Win Rate (%),Profit Factor,Sharpe Ratio,Sortino Ratio,Gross Profit,Gross Loss,Avg Trade (INR),Avg Win (INR),Avg Loss (INR),Ratio Avg Win Avg Loss,Commission Paid,Avg Bars In Trade,Timestamp\n';
    writeFileSync(CSV_FILE, header, 'utf8');
    console.log(`Created new results CSV file at: ${CSV_FILE}`);
  }
  
  let previousMetrics = await getMetrics();
  if (!previousMetrics) {
    console.error('Preflight Check Failed: Could not fetch initial metrics. Ensure Strategy Tester is visible.');
    process.exit(1);
  }
  
  const searchStart = Date.now();
  let successCount = 0;
  let runCountSinceRestart = 0;
  let actualRunsInSession = 0;
  
  const activeCombinations = combinations.slice(indexStart, isDryRun ? Math.min(indexStart + 3, indexEnd) : indexEnd);
  console.log(`Starting sweep of ${activeCombinations.length} combinations.`);
  
  for (let i = 0; i < activeCombinations.length; i++) {
    const { p, a, m, tsLen, tsMult } = activeCombinations[i];
    const key = makeKey(p, a, m, tsLen, tsMult);
    if (existingSet.has(key)) {
      continue;
    }
    
    // Relaunch browser periodically
    if (runCountSinceRestart > 0 && runCountSinceRestart % RESTART_INTERVAL === 0) {
      console.log(`[RESTART] Completed ${runCountSinceRestart} runs. Restarting TradingView...`);
      try {
        await disconnect();
        execSync('bash /Users/sajal/Documents/AlgoPine/scripts/ensure_tradingview_debug.sh ' + port + ' --force');
        await sleep(5000);
        await ensureTradingViewApiReady();
        await ensureTesterPanelOpen();
        await ensureDeepBacktestEnabled();
        previousMetrics = await getMetrics();
        runCountSinceRestart = 0;
      } catch (err) {
        console.error('[RESTART ERROR] Failed to relaunch:', err.message);
        await sleep(5000);
      }
    }
    
    // Ensure deep backtest state
    await ensureDeepBacktestEnabled();
    
    const elapsed = Date.now() - searchStart;
    const avgTime = actualRunsInSession > 0 ? elapsed / actualRunsInSession : 0;
    const remaining = activeCombinations.length - i;
    const estRemainingMin = ((avgTime * remaining) / 60000).toFixed(1);
    const pct = ((i / activeCombinations.length) * 100).toFixed(1);
    
    console.log(`[${pct}%] (${i + 1}/${activeCombinations.length}) Testing: Pivot=${p}, ATR=${a}, Margin=${m.toFixed(1)} | SL Length=${tsLen}, Multiplier=${tsMult.toFixed(1)} | Est. remaining: ${estRemainingMin} min...`);
    
    let attempts = 0;
    let settled = null;
    let success = false;
    
    while (attempts < 3) {
      try {
        await applyInputs(p, a, m.toFixed(1), tsLen, tsMult.toFixed(1));
        const updateClicked = await clickUpdateReport();
        if (!updateClicked) {
          throw new Error('Update report button not found.');
        }
        settled = await waitForReportSettle(previousMetrics, p, a, m);
        success = true;
        break;
      } catch (err) {
        attempts++;
        console.error(`  [Attempt ${attempts}/3 Failed] Config: Pivot=${p}, ATR=${a}, Margin=${m.toFixed(1)}, SL=${tsLen}, Mult=${tsMult.toFixed(1)} | Error: ${err.message}`);
        await closeDialogIfOpen();
        if (attempts >= 3) {
          break;
        }
        // Force relaunch TV to recover from state error
        console.log(`  Relaunching TradingView to recover from error...`);
        try {
          await disconnect();
          execSync('bash /Users/sajal/Documents/AlgoPine/scripts/ensure_tradingview_debug.sh ' + port + ' --force');
          await sleep(5000);
          await ensureTradingViewApiReady();
          await ensureTesterPanelOpen();
          await ensureDeepBacktestEnabled();
          previousMetrics = await getMetrics();
        } catch (relaunchErr) {
          console.error(`  Relaunch failed: ${relaunchErr.message}`);
        }
      }
    }
    
    if (success && settled) {
      previousMetrics = settled;
      const csvRow = `${p},${a},${m.toFixed(1)},${tsLen},${tsMult.toFixed(1)},${settled.netProfitInr.toFixed(2)},${settled.netProfitPct.toFixed(2)}%,${settled.maxDrawdownInr.toFixed(2)},${settled.maxDrawdownPct.toFixed(2)}%,${settled.totalTrades},${settled.winRatePct.toFixed(2)}%,${settled.profitFactor.toFixed(3)},${settled.sharpeRatio !== null ? settled.sharpeRatio.toFixed(4) : ''},${settled.sortinoRatio !== null ? settled.sortinoRatio.toFixed(4) : ''},${settled.grossProfit.toFixed(2)},${settled.grossLoss.toFixed(2)},${settled.avgTradeInr.toFixed(2)},${settled.avgWinInr.toFixed(2)},${settled.avgLossInr.toFixed(2)},${settled.ratioAvgWinAvgLoss.toFixed(4)},${settled.commissionPaid.toFixed(2)},${settled.avgBarsInTrade.toFixed(2)},${new Date().toISOString()}\n`;
      appendFileSync(CSV_FILE, csvRow, 'utf8');
      
      const pnlSign = settled.netProfitInr < 0 ? '' : '+';
      console.log(`  [Success] Net profit: ${pnlSign}INR ${settled.netProfitInr.toFixed(2)} (${settled.netProfitPct.toFixed(2)}%) | PF: ${settled.profitFactor.toFixed(3)} | Trades: ${settled.totalTrades}`);
      
      successCount++;
      runCountSinceRestart++;
      actualRunsInSession++;
    } else {
      console.error(`  [Failure] Permutation abandoned after 3 failed attempts.`);
      const csvRow = `${p},${a},${m.toFixed(1)},${tsLen},${tsMult.toFixed(1)},0,0%,0,0%,0,0,0,,,,,,,,,,Failed\n`;
      appendFileSync(CSV_FILE, csvRow, 'utf8');
    }
  }
  
  // Revert settings to original baseline
  if (baseline) {
    console.log(`\nRestoring original baseline settings...`);
    try {
      await applyInputs(baseline.pivotLen, baseline.atrLen, baseline.margin, baseline.tsLength, baseline.tsMult);
      console.log(`Original settings restored successfully.`);
    } catch (restoreErr) {
      console.error(`Failed to restore baseline:`, restoreErr.message);
    }
  }
  
  console.log(`\nSweep operation complete. Successfully tested ${successCount} combinations. Results saved to: ${CSV_FILE}`);
  await disconnect();
}

main().catch(err => {
  console.error('Unhandled run-time crash in main loop:', err);
  process.exit(1);
});
