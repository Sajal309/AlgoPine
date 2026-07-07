import CDP from '/Users/sajal/tradingview-mcp-jackson/node_modules/chrome-remote-interface/index.js';

const PORT = 9222;

async function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function main() {
  const targets = await fetch(`http://127.0.0.1:${PORT}/json/list`).then(r => r.json());
  const chartTarget = targets.find(t => t.type === 'page' && /tradingview\.com\/chart/i.test(t.url || ''));
  if (!chartTarget) {
    console.log(JSON.stringify({ error: 'No chart target found' }, null, 2));
    process.exit(1);
  }

  const client = await CDP({ host: '127.0.0.1', port: PORT, target: chartTarget.id });
  try {
    await client.Runtime.enable();

    // 1. Set symbol to NSE:ABB
    const symbol = 'NSE:ABB';
    console.log(`Setting symbol to ${symbol}...`);
    await client.Runtime.evaluate({
      expression: `
        (function() {
          var chart = window.TradingViewApi._activeChartWidgetWV.value();
          chart.setSymbol('${symbol}', {});
        })()
      `
    });

    await sleep(4000); // Wait for chart and strategy to load

    // 2. Click "List of trades"
    console.log("Clicking List of trades...");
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

    await sleep(2000);

    // 3. Inspect _reportData
    console.log("Inspecting report data...");
    const inspectResult = await client.Runtime.evaluate({
      expression: `
        (function() {
          var cwc = window.TradingViewApi._chartWidgetCollection;
          var charts = cwc.getAll();
          var chart = charts[0];
          var model = chart.model();
          var mainSeries = model.mainSeries();
          var currentSymbol = mainSeries.symbol();

          var dataSources = model.dataSources();
          var reports = [];
          for (var i = 0; i < dataSources.length; i++) {
            var ds = dataSources[i];
            if (ds._reportData) {
              var rd = ds._reportData;
              reports.push({
                name: ds.name ? ds.name() : 'unknown',
                performance: rd.performance ? {
                  all: rd.performance.all || {},
                  long: rd.performance.long || {},
                  short: rd.performance.short || {}
                } : null,
                tradesCount: rd.trades ? rd.trades.length : 0,
                firstTrade: rd.trades && rd.trades[0] ? rd.trades[0] : null
              });
            }
          }

          return {
            currentSymbol,
            reportsCount: reports.length,
            reports
          };
        })()
      `,
      returnByValue: true
    });

    console.log(JSON.stringify(inspectResult.result?.value, null, 2));

  } catch (err) {
    console.log(JSON.stringify({ error: err.message }, null, 2));
  } finally {
    await client.close();
  }
}

main();
