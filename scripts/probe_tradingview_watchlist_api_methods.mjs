#!/usr/bin/env node

import { evaluateAsync, disconnect } from 'file:///Users/sajal/tradingview-mcp-jackson/src/connection.js';

async function main() {
  const result = await evaluateAsync(`
    (async function() {
      const promise = window.TradingViewApi && window.TradingViewApi._watchlistApiDeferredPromise;
      if (!promise || typeof promise.then !== 'function') {
        return { available: false, reason: 'watchlist deferred promise missing' };
      }
      try {
        const api = await Promise.race([
          promise,
          new Promise((_, reject) => setTimeout(() => reject(new Error('watchlist API promise timed out')), 5000)),
        ]);
        const keys = Object.keys(api || {}).sort();
        const functionKeys = keys.filter((key) => typeof api[key] === 'function');
        return {
          available: true,
          keys: keys.slice(0, 200),
          functionKeys: functionKeys.slice(0, 200),
        };
      } catch (error) {
        return { available: false, reason: error.message };
      }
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
