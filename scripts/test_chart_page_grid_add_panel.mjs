#!/usr/bin/env node

import { evaluate, disconnect } from 'file:///Users/sajal/tradingview-mcp-jackson/src/connection.js';

async function main() {
  const result = await evaluate(`
    (function() {
      const grid = window.widgetbar && window.widgetbar.chartPageGrid;
      if (!grid) return { available: false };
      const candidates = ['base', 'watchlist', 'details', 'news', 'object_tree', 'alerts', 'screener', 'calendar'];
      const attempts = [];
      for (const candidate of candidates) {
        try {
          grid.addNewPanel(candidate);
          attempts.push({
            candidate,
            success: true,
            activePanels: grid._persistedState.value().activePanels,
            splitpanelsWidth: grid._splitpanelsWidth.value(),
          });
          break;
        } catch (error) {
          attempts.push({ candidate, success: false, error: error.message });
        }
      }
      return {
        available: true,
        attempts,
        finalActivePanels: grid._persistedState.value().activePanels,
        splitpanelsWidth: grid._splitpanelsWidth.value(),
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
