#!/usr/bin/env node

import { evaluate, disconnect } from 'file:///Users/sajal/tradingview-mcp-jackson/src/connection.js';

async function main() {
  const result = await evaluate(`
    (function() {
      const grid = window.widgetbar && window.widgetbar.chartPageGrid;
      if (!grid) return { available: false };
      const names = ['addNewPanel', 'replacePanel', 'removePanel', '_createArea', '_updateLayout', '_getValidPersistedState'];
      const out = { available: true };
      for (const name of names) {
        out[name] = typeof grid[name] === 'function' ? String(grid[name]).slice(0, 900) : null;
      }
      return out;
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
