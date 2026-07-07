import CDP from '/Users/sajal/tradingview-mcp-jackson/node_modules/chrome-remote-interface/index.js';

const PORT = 9222;

async function main() {
  const targets = await fetch(`http://127.0.0.1:${PORT}/json/list`).then(r => r.json());
  const chartTarget = targets.find(t => t.type === 'page' && /tradingview\.com\/chart/i.test(t.url || ''));
  const client = await CDP({ host: '127.0.0.1', port: PORT, target: chartTarget.id });
  try {
    await client.Runtime.enable();
    const result = await client.Runtime.evaluate({
      expression: `
        (function() {
          var cwc = window.TradingViewApi._chartWidgetCollection;
          var chart = cwc.getAll()[0];
          var ds = chart.model().dataSources().find(d => d._reportData);
          if (!ds) return { error: 'No report data source' };
          var rd = ds._reportData;
          return {
            rdKeys: Object.keys(rd),
            performanceKeys: rd.performance ? Object.keys(rd.performance) : null,
            allKeys: rd.performance && rd.performance.all ? Object.keys(rd.performance.all) : null,
            performance: rd.performance
          };
        })()
      `,
      returnByValue: true
    });
    console.log(JSON.stringify(result.result?.value, null, 2));
  } catch (err) {
    console.log(JSON.stringify({ error: err.message }, null, 2));
  } finally {
    await client.close();
  }
}

main();
