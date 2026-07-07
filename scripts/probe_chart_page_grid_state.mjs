#!/usr/bin/env node

import { evaluate, disconnect } from 'file:///Users/sajal/tradingview-mcp-jackson/src/connection.js';

async function main() {
  const result = await evaluate(`
    (function() {
      const grid = window.widgetbar && window.widgetbar.chartPageGrid;
      if (!grid) return { available: false };
      function unwrap(value) {
        try {
          return value && typeof value.value === 'function' ? value.value() : value;
        } catch (error) {
          return '<error:' + error.message + '>';
        }
      }
      return {
        available: true,
        persistedState: unwrap(grid._persistedState),
        maximizedPanel: unwrap(grid._maximizedPanel),
        splitpanelsWidth: unwrap(grid._splitpanelsWidth),
        chartFullscreen: unwrap(grid._chartFullscreen),
      };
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
