#!/usr/bin/env node

import { evaluate, disconnect } from 'file:///Users/sajal/tradingview-mcp-jackson/src/connection.js';

async function main() {
  const result = await evaluate(`
    (function() {
      const bridge = window.widgetbar && window.widgetbar.resizerBridge;
      if (!bridge) return { available: false };
      const names = ['attach', 'detach', 'negotiateWidth', 'negotiateHeight', 'requestFullscreen', 'exitFullscreen'];
      const out = { available: true };
      for (const name of names) {
        out[name] = typeof bridge[name] === 'function' ? String(bridge[name]).slice(0, 700) : null;
      }
      return out;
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
