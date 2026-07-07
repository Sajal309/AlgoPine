#!/usr/bin/env node

import { evaluate, disconnect } from 'file:///Users/sajal/tradingview-mcp-jackson/src/connection.js';

async function main() {
  const result = await evaluate(`
    (async function() {
      const wb = window.widgetbar;
      const bridge = wb && wb.resizerBridge;
      if (!wb || !bridge) return { available: false };
      const before = {
        isVisible: wb.isVisible(),
        visible: bridge.visible && typeof bridge.visible.value === 'function' ? bridge.visible.value() : null,
        width: bridge.width && typeof bridge.width.value === 'function' ? bridge.width.value() : null,
        height: bridge.height && typeof bridge.height.value === 'function' ? bridge.height.value() : null,
      };
      try {
        if (typeof bridge.attach === 'function') {
          bridge.attach();
        }
      } catch (error) {
        return { available: true, before, error: error.message };
      }
      await new Promise((resolve) => setTimeout(resolve, 500));
      return {
        available: true,
        before,
        after: {
          isVisible: wb.isVisible(),
          visible: bridge.visible && typeof bridge.visible.value === 'function' ? bridge.visible.value() : null,
          width: bridge.width && typeof bridge.width.value === 'function' ? bridge.width.value() : null,
          height: bridge.height && typeof bridge.height.value === 'function' ? bridge.height.value() : null,
        },
      };
    })()
  `, { awaitPromise: true });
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
