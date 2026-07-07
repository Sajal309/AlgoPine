#!/usr/bin/env node

import { evaluate, disconnect } from 'file:///Users/sajal/tradingview-mcp-jackson/src/connection.js';

async function main() {
  const result = await evaluate(`
    (function() {
      const tv = window.TradingViewApi || {};
      const direct = tv._widgebarApi || null;
      const promise = tv._widgetbarApiDeferredPromise || null;

      function describe(obj) {
        if (!obj) return null;
        const keys = Object.keys(obj).slice(0, 200);
        const fnKeys = keys.filter((key) => typeof obj[key] === 'function');
        return {
          ctor: obj.constructor ? obj.constructor.name : null,
          keys,
          fnKeys,
        };
      }

      return {
        direct: describe(direct),
        promiseType: typeof promise,
        promiseCtor: promise && promise.constructor ? promise.constructor.name : null,
        promiseOwnKeys: promise ? Object.getOwnPropertyNames(promise).slice(0, 100) : [],
        promiseProtoKeys: promise ? Object.getOwnPropertyNames(Object.getPrototypeOf(promise) || {}).slice(0, 100) : [],
        rejectionReason: tv._widgetbarApiRejectionReason || null,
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
