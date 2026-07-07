#!/usr/bin/env node

import { evaluate, disconnect } from 'file:///Users/sajal/tradingview-mcp-jackson/src/connection.js';

async function main() {
  const result = await evaluate(`
    (function() {
      const tv = window.TradingViewApi || {};
      const promise = tv._watchlistApiDeferredPromise;
      const watchKeys = Object.keys(tv).filter((key) => /watch/i.test(key)).slice(0, 50);
      return {
        hasPromise: !!promise,
        promiseType: typeof promise,
        promiseCtor: promise && promise.constructor ? promise.constructor.name : null,
        promiseOwnKeys: promise ? Object.getOwnPropertyNames(promise).slice(0, 50) : [],
        rejectionReason: tv._watchlistApiRejectionReason || null,
        watchKeys,
        watchValues: watchKeys.map((key) => ({
          key,
          type: typeof tv[key],
          ctor: tv[key] && tv[key].constructor ? tv[key].constructor.name : null,
        })),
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
