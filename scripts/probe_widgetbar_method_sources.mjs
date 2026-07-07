#!/usr/bin/env node

import { evaluate, disconnect } from 'file:///Users/sajal/tradingview-mcp-jackson/src/connection.js';

async function main() {
  const result = await evaluate(`
    (function() {
      const wb = window.widgetbar;
      if (!wb) return { available: false };
      return {
        available: true,
        visibleSource: typeof wb.visible === 'function' ? String(wb.visible).slice(0, 500) : null,
        isVisibleSource: typeof wb.isVisible === 'function' ? String(wb.isVisible).slice(0, 500) : null,
        setPageSource: typeof wb.setPage === 'function' ? String(wb.setPage).slice(0, 500) : null,
        loadFromTVSettingsSource: typeof wb.loadFromTVSettings === 'function' ? String(wb.loadFromTVSettings).slice(0, 500) : null,
        saveToTVSettingsSource: typeof wb.saveToTVSettings === 'function' ? String(wb.saveToTVSettings).slice(0, 500) : null,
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
