#!/usr/bin/env node

import { evaluate, disconnect } from 'file:///Users/sajal/tradingview-mcp-jackson/src/connection.js';

async function main() {
  const result = await evaluate(`
    (function() {
      const bridge = window.widgetbar && window.widgetbar.resizerBridge;
      if (!bridge || !bridge._owner || typeof bridge._owner.value !== 'function') return { available: false };
      const owner = bridge._owner.value();
      if (!owner) return { available: true, owner: null };
      const keys = Object.keys(owner).slice(0, 150);
      return {
        available: true,
        owner: {
          ctor: owner.constructor ? owner.constructor.name : null,
          keys,
          fnKeys: keys.filter((key) => typeof owner[key] === 'function').slice(0, 150),
        }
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
