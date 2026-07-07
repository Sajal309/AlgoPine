#!/usr/bin/env node

import { evaluate, disconnect } from 'file:///Users/sajal/tradingview-mcp-jackson/src/connection.js';

async function main() {
  const result = await evaluate(`
    (function() {
      const layout = window.widgetbar && window.widgetbar.layout;
      if (!layout) return { available: false };
      function describe(value) {
        if (!value) return null;
        const keys = Object.keys(value).slice(0, 100);
        return {
          ctor: value.constructor ? value.constructor.name : null,
          keys,
          fnKeys: keys.filter((key) => typeof value[key] === 'function').slice(0, 100),
          protoKeys: Object.getOwnPropertyNames(Object.getPrototypeOf(value) || {}).slice(0, 100),
        };
      }
      return {
        available: true,
        hider: describe(layout._hider),
        rightToolbar: describe(layout._rightToolbar),
        tabs: describe(layout._tabs),
        pagescontent: describe(layout._pagescontent),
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
