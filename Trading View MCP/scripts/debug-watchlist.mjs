#!/usr/bin/env node
import CDP from 'file:///Users/sajal/tradingview-mcp-jackson/node_modules/chrome-remote-interface/index.js';
const targets = await (await fetch('http://127.0.0.1:9222/json/list')).json();
const chart = targets.find(t => t.type === 'page' && /tradingview\.com\/chart/i.test(t.url));
const client = await CDP({ target: chart.id });
await client.Runtime.enable();

const r = await client.Runtime.evaluate({
  expression: `
    (function() {
      var c = document.querySelector('[data-name="symbol-list-wrap"]');
      if (!c) return 'no container';
      return {
        scrollHeight: c.scrollHeight,
        clientHeight: c.clientHeight,
        scrollTop: c.scrollTop,
        estimatedItems: Math.round(c.scrollHeight / 28),
        renderedItems: document.querySelectorAll('[data-symbol-full]').length,
      };
    })()
  `,
  returnByValue: true,
});
console.log(JSON.stringify(r.result?.value, null, 2));

await client.close();
process.exit(0);
