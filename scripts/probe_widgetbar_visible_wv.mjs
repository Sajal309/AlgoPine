#!/usr/bin/env node

import { evaluate, disconnect } from 'file:///Users/sajal/tradingview-mcp-jackson/src/connection.js';

async function main() {
  const result = await evaluate(`
    (function() {
      const visible = window.widgetbar && window.widgetbar.layout && window.widgetbar.layout.visible;
      if (typeof visible === 'undefined') return { available: false };
      return {
        available: true,
        type: typeof visible,
        ctor: visible && visible.constructor ? visible.constructor.name : null,
        ownKeys: Object.getOwnPropertyNames(visible).slice(0, 100),
        protoKeys: Object.getOwnPropertyNames(Object.getPrototypeOf(visible) || {}).slice(0, 100),
        value: typeof visible.value === 'function' ? visible.value() : null,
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
