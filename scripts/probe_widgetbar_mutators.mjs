#!/usr/bin/env node

import { evaluate, disconnect } from 'file:///Users/sajal/tradingview-mcp-jackson/src/connection.js';

async function main() {
  const result = await evaluate(`
    (function() {
      const wb = window.widgetbar;
      if (!wb) return { available: false };
      return {
        available: true,
        hasVisibleMethod: typeof wb.visible === 'function',
        hasSetPage: typeof wb.setPage === 'function',
        hasLoadWidgets: typeof wb.loadWidgets === 'function',
        hasGetLayoutState: typeof wb.getLayoutState === 'function',
        visibleMethodArity: typeof wb.visible === 'function' ? wb.visible.length : null,
        setPageArity: typeof wb.setPage === 'function' ? wb.setPage.length : null,
        isVisible: typeof wb.isVisible === 'function' ? wb.isVisible() : null,
        activeName: wb.layout ? wb.layout.activeName : null,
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
