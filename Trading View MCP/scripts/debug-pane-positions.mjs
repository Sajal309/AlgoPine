#!/usr/bin/env node
import CDP from 'file:///Users/sajal/tradingview-mcp-jackson/node_modules/chrome-remote-interface/index.js';
const targets = await (await fetch('http://127.0.0.1:9222/json/list')).json();
const chart = targets.find(t => t.type === 'page' && /tradingview\.com\/chart/i.test(t.url));
const client = await CDP({ target: chart.id });
await client.Runtime.enable();
const result = await client.Runtime.evaluate({
  expression: `
    (function() {
      var cwc = window.TradingViewApi._chartWidgetCollection;
      var charts = cwc.getAll();
      var out = [];
      for (var i = 0; i < charts.length; i++) {
        try {
          var c = charts[i];
          var rect = c._mainDiv ? c._mainDiv.getBoundingClientRect() : null;
          var model = c.model ? c.model() : null;
          var series = model ? model.mainSeries() : null;
          out.push({
            paneIndex: i,
            symbol: series ? series.symbol() : '?',
            left: rect ? Math.round(rect.left) : null,
            top: rect ? Math.round(rect.top) : null,
            width: rect ? Math.round(rect.width) : null,
            height: rect ? Math.round(rect.height) : null,
          });
        } catch(e) { out.push({paneIndex: i, error: e.message}); }
      }
      return out;
    })()
  `,
  returnByValue: true,
});
console.log(JSON.stringify(result.result?.value, null, 2));
await client.close();
process.exit(0);
