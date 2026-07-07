#!/usr/bin/env node

import { evaluate, disconnect } from 'file:///Users/sajal/tradingview-mcp-jackson/src/connection.js';

async function main() {
  const result = await evaluate(`
    (function() {
      const grid = window.widgetbar && window.widgetbar.chartPageGrid;
      if (!grid) return { available: false };
      const areas = grid._areas || [];
      return {
        available: true,
        areaCount: areas.length,
        areas: areas.map((area, index) => ({
          index,
          ctor: area && area.constructor ? area.constructor.name : null,
          keys: area ? Object.keys(area).slice(0, 60) : [],
          fnKeys: area ? Object.keys(area).filter((key) => typeof area[key] === 'function').slice(0, 60) : [],
        })),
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
