#!/usr/bin/env node

import { evaluate, disconnect } from 'file:///Users/sajal/tradingview-mcp-jackson/src/connection.js';

async function main() {
  const result = await evaluate(`
    (function() {
      const wb = window.widgetbar || null;
      if (!wb) {
        return { available: false };
      }
      const keys = Object.keys(wb).slice(0, 200);
      const fnKeys = keys.filter((key) => typeof wb[key] === 'function');
      const protoKeys = Object.getOwnPropertyNames(Object.getPrototypeOf(wb) || {}).slice(0, 200);
      return {
        available: true,
        ctor: wb.constructor ? wb.constructor.name : null,
        keys,
        fnKeys,
        protoKeys,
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
