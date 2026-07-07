#!/usr/bin/env node

import { evaluate, disconnect } from 'file:///Users/sajal/tradingview-mcp-jackson/src/connection.js';

async function main() {
  const result = await evaluate(`
    (function() {
      const layout = window.widgetbar && window.widgetbar.layout;
      if (!layout) return { available: false };
      const names = ['setMinimizedState', 'switchPage', 'marshal', 'demarshal', 'show', 'hide', 'setVisibleState'];
      const output = { available: true };
      for (const name of names) {
        output[name] = typeof layout[name] === 'function' ? String(layout[name]).slice(0, 700) : null;
      }
      return output;
    })()
  `);
  console.log(JSON.stringify(result, null, 2));
}

main()
  .catch((error) => {
    console.error(error?.message || String(error));
    process.exitCode = 1;
  })
  .finally(async () => {
    try {
      await disconnect();
    } catch {}
  });
