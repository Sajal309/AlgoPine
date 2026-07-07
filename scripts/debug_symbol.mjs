import CDP from '/Users/sajal/tradingview-mcp-jackson/node_modules/chrome-remote-interface/index.js';

const PORT = 9222;

async function main() {
  const targets = await fetch(`http://127.0.0.1:${PORT}/json/list`).then(r => r.json());
  const chartTarget = targets.find(t => t.type === 'page' && /tradingview\.com\/chart/i.test(t.url || ''));
  const client = await CDP({ host: '127.0.0.1', port: PORT, target: chartTarget.id });
  try {
    await client.Runtime.enable();
    const symbol = 'NSE:AADHARHFC';

    console.log(`Setting symbol to ${symbol}...`);
    const setSymbolResult = await client.Runtime.evaluate({
      expression: `
        (function() {
          try {
            var chart = window.TradingViewApi._activeChartWidgetWV.value();
            chart.setSymbol('${symbol}', {});
            return { success: true };
          } catch (e) {
            return { success: false, error: e.message, stack: e.stack };
          }
        })()
      `,
      returnByValue: true
    });
    console.log('setSymbol result:', JSON.stringify(setSymbolResult.result?.value, null, 2));

  } catch (err) {
    console.log('Error:', err.message);
  } finally {
    await client.close();
  }
}

main();
