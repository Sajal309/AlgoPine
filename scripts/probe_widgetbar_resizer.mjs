#!/usr/bin/env node

import { evaluate, disconnect } from 'file:///Users/sajal/tradingview-mcp-jackson/src/connection.js';

async function main() {
  const result = await evaluate(`
    (function() {
      const bridge = window.widgetbar && window.widgetbar.resizerBridge;
      if (!bridge) return { available: false };
      function describe(value) {
        if (typeof value === 'undefined') return null;
        return {
          type: typeof value,
          ctor: value && value.constructor ? value.constructor.name : null,
          ownKeys: value && typeof value === 'object' ? Object.getOwnPropertyNames(value).slice(0, 50) : [],
          protoKeys: value && typeof value === 'object' ? Object.getOwnPropertyNames(Object.getPrototypeOf(value) || {}).slice(0, 50) : [],
          current: value && typeof value.value === 'function' ? value.value() : null,
        };
      }
      return {
        available: true,
        bridgeCtor: bridge.constructor ? bridge.constructor.name : null,
        bridgeKeys: Object.keys(bridge).slice(0, 100),
        bridgeFnKeys: Object.keys(bridge).filter((key) => typeof bridge[key] === 'function').slice(0, 100),
        visible: describe(bridge.visible),
        width: describe(bridge.width),
        height: describe(bridge.height),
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
