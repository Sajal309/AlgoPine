import { existsSync, mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import CDP from '/Users/sajal/tradingview-mcp-jackson/node_modules/chrome-remote-interface/index.js';

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(__dirname, '..');
const PORT = 9222;

const BOLLINGER_SYMBOLS = [
  "NSE:ABB", "NSE:AADHARHFC", "NSE:AAVAS", "NSE:ADANIGREEN", "NSE:ABREL", "NSE:AMBER", "NSE:ANTHEM", "NSE:ASAHIINDIA", "NSE:ATHERENERG", "NSE:BAJAJHLDNG", "NSE:BAJAJHFL", "NSE:BDL", "NSE:GROWW", "NSE:BLUESTARCO", "NSE:BRIGADE", "NSE:MAPMYINDIA", "NSE:CGPOWER", "NSE:CRISIL", "NSE:CANFINHOME", "NSE:CARTRADE", "NSE:CDSL", "NSE:CHALET", "NSE:CHOLAHLDNG", "NSE:COHANCE", "NSE:CAMS", "NSE:CUMMINSIND", "NSE:DCMSHRIRAM", "NSE:ESCORTS", "NSE:GLAND", "NSE:GLAXO", "NSE:GODIGIT", "NSE:GODREJIND", "NSE:HDFCAMC", "NSE:HEXT", "NSE:HOMEFIRST", "NSE:HONASA", "NSE:HYUNDAI", "NSE:ICICIGI", "NSE:ICICIAMC", "NSE:INTELLECT", "NSE:JBCHEPHARM", "NSE:JKCEMENT", "NSE:JMFINANCIL", "NSE:JSWDULUX", "NSE:JUBLPHARMA", "NSE:KPRMILL", "NSE:KEI", "NSE:KPITTECH", "NSE:KPIL", "NSE:KAYNES", "NSE:KIRLOSENG", "NSE:LTM", "NSE:LICI", "NSE:MRPL", "NSE:MANKIND", "NSE:MFSL", "NSE:OLECTRA", "NSE:ONESOURCE", "NSE:POLICYBZR", "NSE:PGEL", "NSE:PTCIL", "NSE:PAGEIND", "NSE:PHOENIXLTD", "NSE:PIRAMALFIN", "NSE:PREMIERENE", "NSE:RADICO", "NSE:RKFORGE", "NSE:SAPPHIRE", "NSE:SCHAEFFLER", "NSE:ENRIN", "NSE:SIEMENS", "NSE:STARHEALTH", "NSE:SUNDARMFIN", "NSE:SWANCORP", "NSE:TATAELXSI", "NSE:TECHNOE", "NSE:TEJASNET", "NSE:THERMAX", "NSE:TIMKEN", "NSE:TITAGARH", "NSE:TRAVELFOOD", "NSE:TRITURBINE", "NSE:UNIONBANK", "NSE:URBANCO", "NSE:VTL", "NSE:VMM", "NSE:ZFCVINDIA", "NSE:ABBOTINDIA", "NSE:TORNTPOWER"
];

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function formatIST(ms) {
  if (!ms) return '';
  return new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Kolkata',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  }).format(new Date(ms)).replace(/, /, ' ');
}

function round2(num) {
  if (num === null || num === undefined || Number.isNaN(num)) return null;
  return Number(Number(num).toFixed(4)); // Keep high precision for sorting/calculations
}

const FLOAT_HEADERS = new Set([
  'Net Profit (%)', 'Net Profit (INR)', 'Win Rate (%)', 'Profit Factor', 'R:R Ratio',
  'Expectancy (INR)', 'Expectancy (R)', 'Max Drawdown (%)', 'Max Drawdown (INR)',
  'Sharpe Ratio', 'Sortino Ratio', 'Entry Price', 'Exit Price', 'Net PnL (INR)',
  'Net PnL (%)', 'Cumulative PnL (INR)', 'Cumulative PnL (%)'
]);

function writeCsv(filePath, headers, rows) {
  const csvLines = [
    headers.join(','),
    ...rows.map(row => headers.map(h => {
      const val = row[h];
      if (val === null || val === undefined || val === '') return '';
      let text = String(val);
      if (typeof val === 'number' && FLOAT_HEADERS.has(h)) {
        text = val.toFixed(2);
      }
      text = text.replace(/"/g, '""');
      return /[",\n]/.test(text) ? `"${text}"` : text;
    }).join(','))
  ];
  writeFileSync(filePath, csvLines.join('\n') + '\n', 'utf8');
}

async function main() {
  const args = process.argv.slice(2);
  let limit = null;
  const limitIdx = args.indexOf('--limit');
  if (limitIdx >= 0 && args[limitIdx + 1]) {
    limit = Number(args[limitIdx + 1]);
  }

  const outputDir = join(REPO_ROOT, 'data', 'bollinger_watchlist_backtest');
  mkdirSync(outputDir, { recursive: true });

  const targets = await fetch(`http://127.0.0.1:${PORT}/json/list`).then(r => r.json());
  const chartTarget = targets.find(t => t.type === 'page' && /tradingview\.com\/chart/i.test(t.url || ''));
  if (!chartTarget) {
    console.error('Error: No active TradingView chart tab found.');
    process.exit(1);
  }

  console.log(`Connecting to chart target: ${chartTarget.title} (${chartTarget.id})`);
  const client = await CDP({ host: '127.0.0.1', port: PORT, target: chartTarget.id });

  try {
    await client.Runtime.enable();

    const symbolsToScan = limit ? BOLLINGER_SYMBOLS.slice(0, limit) : BOLLINGER_SYMBOLS;
    console.log(`Starting scan of ${symbolsToScan.length} symbols...`);

    const summaryResults = [];
    const allTrades = [];
    const expectancyCurves = {};

    for (let idx = 0; idx < symbolsToScan.length; idx++) {
      const symbol = symbolsToScan[idx];
      const percent = ((idx / symbolsToScan.length) * 100).toFixed(1);
      console.log(`[${percent}%] (${idx + 1}/${symbolsToScan.length}) Processing ${symbol}...`);

      // 1. Change the symbol on the chart
      await client.Runtime.evaluate({
        expression: `
          (function() {
            var chart = window.TradingViewApi._activeChartWidgetWV.value();
            chart.setSymbol('${symbol}', {});
          })()
        `
      });

      // Wait up to 6 seconds for symbol to change in the chart API
      let symbolChanged = false;
      const changeStartTime = Date.now();
      while (Date.now() - changeStartTime < 6000) {
        const check = await client.Runtime.evaluate({
          expression: `
            (function() {
              var cwc = window.TradingViewApi._chartWidgetCollection;
              var chart = cwc.getAll()[0];
              var model = chart.model();
              var mainSeries = model.mainSeries();
              return mainSeries ? mainSeries.symbol() : null;
            })()
          `,
          returnByValue: true
        });
        if (check.result?.value === symbol) {
          symbolChanged = true;
          break;
        }
        await sleep(400);
      }

      if (!symbolChanged) {
        console.warn(`  [Info] Symbol ${symbol} could not be loaded (likely unavailable in replay mode). Skipping.`);
        summaryResults.push({
          Symbol: symbol,
          'Net Profit (%)': 0.0,
          'Net Profit (INR)': 0.0,
          'Total Trades': 0,
          'Win Rate (%)': 0.0,
          'Profit Factor': 0.0,
          'R:R Ratio': 0.0,
          'Expectancy (INR)': 0.0,
          'Expectancy (R)': 0.0,
          'Max Drawdown (%)': 0.0,
          'Max Drawdown (INR)': 0.0,
          'Sharpe Ratio': 0.0,
          'Sortino Ratio': 0.0,
          'Status': 'Unavailable'
        });
        continue;
      }

      // 2. Click "List of trades" to force refresh/calculations
      await client.Runtime.evaluate({
        expression: `
          (function() {
            var candidates = Array.from(document.querySelectorAll('*'));
            for (var i = 0; i < candidates.length; i++) {
              var text = (candidates[i].textContent || '').trim();
              if (text === 'List of trades' || text === 'List of Trades') {
                var rect = candidates[i].getBoundingClientRect();
                if (rect.width > 0 && rect.height > 0) {
                  candidates[i].click();
                  return { clicked: true };
                }
              }
            }
            return { clicked: false };
          })()
        `
      });

      await sleep(1500);

      let reportData = null;
      let isStable = false;
      let lastReportHash = '';
      let stableCount = 0;
      const startTime = Date.now();
      let isUnavailable = false;
      while (Date.now() - startTime < 15000 && !isStable && !isUnavailable) {
        const pollResult = await client.Runtime.evaluate({
          expression: `
            (function() {
              const bodyText = document.body ? (document.body.innerText || '') : '';
              const hasReplayError = /historical data for this symbol is unavailable/i.test(bodyText)
                || /data point unavailable/i.test(bodyText)
                || /replay is not available/i.test(bodyText);

              var cwc = window.TradingViewApi._chartWidgetCollection;
              var chart = cwc.getAll()[0];
              var model = chart.model();
              var mainSeries = model.mainSeries();
              var currentSymbol = mainSeries ? mainSeries.symbol() : null;

              var ds = model.dataSources().find(d => d._reportData);
              if (!ds) return { error: 'no_report_data_source', currentSymbol, hasReplayError };

              var rd = ds._reportData;
              return {
                currentSymbol,
                hasReplayError,
                performance: rd.performance || null,
                tradesCount: rd.trades ? rd.trades.length : 0,
                trades: rd.trades || []
              };
            })()
          `,
          returnByValue: true
        });

        const val = pollResult.result?.value;
        if (val) {
          if (val.hasReplayError && val.currentSymbol !== symbol) {
            isUnavailable = true;
            break;
          }
          if (!val.error && val.currentSymbol === symbol) {
            const currentHash = JSON.stringify({
              count: val.tradesCount,
              netPnl: val.performance?.all?.netProfit
            });

            if (currentHash === lastReportHash) {
              stableCount++;
              if (stableCount >= 3) {
                reportData = val;
                isStable = true;
              }
            } else {
              stableCount = 1;
              lastReportHash = currentHash;
            }
          } else {
            stableCount = 0;
          }
        } else {
          stableCount = 0;
        }

        await sleep(400);
      }

      if (isUnavailable) {
        console.warn(`  [Info] Symbol ${symbol} is unavailable in replay mode. Skipping.`);
        summaryResults.push({
          Symbol: symbol,
          'Net Profit (%)': 0.0,
          'Net Profit (INR)': 0.0,
          'Total Trades': 0,
          'Win Rate (%)': 0.0,
          'Profit Factor': 0.0,
          'R:R Ratio': 0.0,
          'Expectancy (INR)': 0.0,
          'Expectancy (R)': 0.0,
          'Max Drawdown (%)': 0.0,
          'Max Drawdown (INR)': 0.0,
          'Sharpe Ratio': 0.0,
          'Sortino Ratio': 0.0,
          'Status': 'Unavailable'
        });
        continue;
      }

      if (!isStable || !reportData) {
        console.warn(`  [Warning] Timeout or mismatch waiting for ${symbol}. Recording as failed/stale.`);
        summaryResults.push({
          Symbol: symbol,
          'Net Profit (%)': 0.0,
          'Net Profit (INR)': 0.0,
          'Total Trades': 0,
          'Win Rate (%)': 0.0,
          'Profit Factor': 0.0,
          'R:R Ratio': 0.0,
          'Expectancy (INR)': 0.0,
          'Expectancy (R)': 0.0,
          'Max Drawdown (%)': 0.0,
          'Max Drawdown (INR)': 0.0,
          'Sharpe Ratio': 0.0,
          'Sortino Ratio': 0.0,
          'Status': 'Extraction Failed'
        });
        continue;
      }

      // 4. Parse performance metrics
      const perf = reportData.performance;
      const allMetrics = perf?.all || {};
      
      const netProfitPct = round2((allMetrics.netProfitPercent || 0) * 100);
      const netProfitInr = round2(allMetrics.netProfit || 0);
      const totalTrades = allMetrics.totalTrades || 0;
      const winRatePct = round2((allMetrics.percentProfitable || 0) * 100);
      const profitFactor = round2(allMetrics.profitFactor || 0);
      const rrRatio = round2(allMetrics.ratioAvgWinAvgLoss || 0);
      const expectancyInr = round2(allMetrics.avgTrade || 0);
      
      // Calculate Expectancy (R)
      const pWin = allMetrics.percentProfitable || 0;
      const expectancyR = round2((pWin * (allMetrics.ratioAvgWinAvgLoss || 0)) - (1 - pWin));

      const maxDrawdownPct = round2((perf?.maxStrategyDrawDownPercent || 0) * 100);
      const maxDrawdownInr = round2(perf?.maxStrategyDrawDown || 0);
      const sharpe = round2(perf?.sharpeRatio || 0);
      const sortino = round2(perf?.sortinoRatio || 0);

      console.log(`  Net Profit: ${netProfitPct}% | Trades: ${totalTrades} | WinRate: ${winRatePct}% | PF: ${profitFactor} | Sharpe: ${sharpe}`);

      summaryResults.push({
        Symbol: symbol,
        'Net Profit (%)': netProfitPct,
        'Net Profit (INR)': netProfitInr,
        'Total Trades': totalTrades,
        'Win Rate (%)': winRatePct,
        'Profit Factor': profitFactor,
        'R:R Ratio': rrRatio,
        'Expectancy (INR)': expectancyInr,
        'Expectancy (R)': expectancyR,
        'Max Drawdown (%)': maxDrawdownPct,
        'Max Drawdown (INR)': maxDrawdownInr,
        'Sharpe Ratio': sharpe,
        'Sortino Ratio': sortino,
        'Status': 'Success'
      });

      // 5. Parse individual trades
      const tradesList = reportData.trades || [];
      const curve = [];
      
      for (let ti = 0; ti < tradesList.length; ti++) {
        const t = tradesList[ti];
        const entry = t.e || {};
        const exit = t.x || {};
        const profitObj = t.tp || {};
        const cumObj = t.cp || {};

        const side = String(entry.c || '').toLowerCase().includes('short') ? 'Short' : 'Long';
        const entryTime = formatIST(entry.tm);
        const exitTime = formatIST(exit.tm);
        const entryPrice = round2(entry.p || 0);
        const exitPrice = round2(exit.p || 0);
        const tradePnlInr = round2(profitObj.v || 0);
        const tradePnlPct = round2((profitObj.p || 0) * 100);
        const cumPnlInr = round2(cumObj.v || 0);
        const cumPnlPct = round2((cumObj.p || 0) * 100);

        allTrades.push({
          Symbol: symbol,
          'Trade Number': ti + 1,
          Side: side,
          'Entry Time': entryTime,
          'Exit Time': exitTime,
          'Entry Price': entryPrice,
          'Exit Price': exitPrice,
          'Qty': t.q || 0,
          'Net PnL (INR)': tradePnlInr,
          'Net PnL (%)': tradePnlPct,
          'Cumulative PnL (INR)': cumPnlInr,
          'Cumulative PnL (%)': cumPnlPct,
          'Exit Label': exit.c || ''
        });

        curve.push({
          tradeIndex: ti + 1,
          time: exitTime,
          cumPnlPct
        });
      }

      expectancyCurves[symbol] = curve;
    }

    // 6. Sort summary by Net Profit (%) descending
    summaryResults.sort((a, b) => b['Net Profit (%)'] - a['Net Profit (%)']);

    // 7. Write outputs
    const summaryPath = join(outputDir, 'backtest_summary.csv');
    const tradesPath = join(outputDir, 'all_trades.csv');
    const curvesPath = join(outputDir, 'expectancy_curves.json');

    const summaryHeaders = [
      'Symbol', 'Net Profit (%)', 'Net Profit (INR)', 'Total Trades', 'Win Rate (%)',
      'Profit Factor', 'R:R Ratio', 'Expectancy (INR)', 'Expectancy (R)',
      'Max Drawdown (%)', 'Max Drawdown (INR)', 'Sharpe Ratio', 'Sortino Ratio', 'Status'
    ];
    writeCsv(summaryPath, summaryHeaders, summaryResults);

    const tradeHeaders = [
      'Symbol', 'Trade Number', 'Side', 'Entry Time', 'Exit Time',
      'Entry Price', 'Exit Price', 'Qty', 'Net PnL (INR)', 'Net PnL (%)',
      'Cumulative PnL (INR)', 'Cumulative PnL (%)', 'Exit Label'
    ];
    writeCsv(tradesPath, tradeHeaders, allTrades);

    writeFileSync(curvesPath, JSON.stringify(expectancyCurves, null, 2), 'utf8');

    console.log(`\nScan Complete!`);
    console.log(`Summary sheet saved to: ${summaryPath}`);
    console.log(`Detailed trades saved to: ${tradesPath}`);
    console.log(`Expectancy curves saved to: ${curvesPath}`);

  } catch (err) {
    console.error('Scan Execution Error:', err);
    process.exit(1);
  } finally {
    await client.close();
  }
}

main();
