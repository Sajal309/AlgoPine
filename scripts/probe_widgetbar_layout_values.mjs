#!/usr/bin/env node

import { evaluate, disconnect } from 'file:///Users/sajal/tradingview-mcp-jackson/src/connection.js';

async function main() {
  const result = await evaluate(`
    (function() {
      const wb = window.widgetbar;
      const layout = wb && wb.layout;
      if (!layout) return { available: false };
      function unwrap(value) {
        try {
          return value && typeof value.value === 'function' ? value.value() : value;
        } catch (error) {
          return '<error:' + error.message + '>';
        }
      }
      return {
        available: true,
        activeName: unwrap(layout.activeName),
        activeIndex: unwrap(layout.activeIndex),
        visible: unwrap(layout.visible),
        width: unwrap(layout.width),
        minimized: unwrap(layout.minimized),
        isMinimized: unwrap(layout.isMinimized),
        activePageIndex: unwrap(layout.activePageIndex),
        shouldHideWidgetBar: unwrap(layout._shouldHideWidgetBar),
        shouldHideWidgetBarTabs: unwrap(layout._shouldHideWidgetBarTabs),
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
