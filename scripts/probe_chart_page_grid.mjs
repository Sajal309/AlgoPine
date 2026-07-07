#!/usr/bin/env node

import { evaluate, disconnect } from 'file:///Users/sajal/tradingview-mcp-jackson/src/connection.js';

async function main() {
  const result = await evaluate(`
    (function() {
      const grid = window.widgetbar && window.widgetbar.chartPageGrid;
      if (!grid) return { available: false };
      const keys = Object.keys(grid).slice(0, 150);
      return {
        available: true,
        ctor: grid.constructor ? grid.constructor.name : null,
        keys,
        fnKeys: keys.filter((key) => typeof grid[key] === 'function').slice(0, 150),
        protoKeys: Object.getOwnPropertyNames(Object.getPrototypeOf(grid) || {}).slice(0, 150),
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
