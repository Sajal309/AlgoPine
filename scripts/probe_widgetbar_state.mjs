#!/usr/bin/env node

import { evaluate, disconnect } from 'file:///Users/sajal/tradingview-mcp-jackson/src/connection.js';

async function main() {
  const result = await evaluate(`
    (function() {
      const wb = window.widgetbar;
      if (!wb) return { available: false };
      function safeCall(fnName) {
        try {
          if (typeof wb[fnName] !== 'function') return null;
          return wb[fnName]();
        } catch (error) {
          return '<error:' + error.message + '>';
        }
      }
      return {
        available: true,
        genericLayoutState: safeCall('getGenericLayoutState'),
        chartingPlatformLayoutState: safeCall('getChartingPlatformLayoutState'),
        layoutState: safeCall('getLayoutState'),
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
