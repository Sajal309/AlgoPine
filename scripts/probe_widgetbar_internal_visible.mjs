#!/usr/bin/env node

import { evaluate, disconnect } from 'file:///Users/sajal/tradingview-mcp-jackson/src/connection.js';

async function main() {
  const result = await evaluate(`
    (function() {
      const wb = window.widgetbar;
      const visible = wb ? wb._visible : undefined;
      if (typeof visible === 'undefined') return { available: false };
      return {
        available: true,
        type: typeof visible,
        ctor: visible && visible.constructor ? visible.constructor.name : null,
        ownKeys: Object.getOwnPropertyNames(visible).slice(0, 100),
        protoKeys: Object.getOwnPropertyNames(Object.getPrototypeOf(visible) || {}).slice(0, 100),
        current: typeof visible.value === 'function' ? visible.value() : visible,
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
