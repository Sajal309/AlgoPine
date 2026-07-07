#!/usr/bin/env node

import { evaluate, disconnect } from 'file:///Users/sajal/tradingview-mcp-jackson/src/connection.js';

async function main() {
  const result = await evaluate(`
    (function() {
      function sampleKeys(obj) {
        try {
          return Object.keys(obj || {}).filter((key) => /watch|list/i.test(key)).slice(0, 100);
        } catch (error) {
          return ['<error:' + error.message + '>'];
        }
      }

      const tradingViewApi = window.TradingViewApi || {};
      const tradingView = window.TradingView || {};

      return {
        windowKeys: sampleKeys(window),
        tradingViewApiKeys: sampleKeys(tradingViewApi),
        tradingViewKeys: sampleKeys(tradingView),
        activeChartKeys: sampleKeys(tradingViewApi._activeChartWidgetWV?.value?.() || {}),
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
