#!/usr/bin/env node

import { evaluate, disconnect } from 'file:///Users/sajal/tradingview-mcp-jackson/src/connection.js';

async function main() {
  const result = await evaluate(`
    (function() {
      const wb = window.widgetbar;
      if (!wb || typeof wb.visible !== 'function') return { available: false };
      const value = wb.visible();
      return {
        available: true,
        type: typeof value,
        ctor: value && value.constructor ? value.constructor.name : null,
        ownKeys: value ? Object.getOwnPropertyNames(value).slice(0, 100) : [],
        protoKeys: value ? Object.getOwnPropertyNames(Object.getPrototypeOf(value) || {}).slice(0, 100) : [],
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
