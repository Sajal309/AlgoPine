#!/usr/bin/env node

import { evaluate, disconnect } from 'file:///Users/sajal/tradingview-mcp-jackson/src/connection.js';

async function main() {
  const result = await evaluate(`
    (function() {
      const out = {};
      const tv = window.TradingView || {};
      const tva = window.TradingViewApi || {};

      function collect(prefix, obj) {
        try {
          return Object.keys(obj || {}).filter((key) => /widget|bar|right|panel|watch/i.test(key)).slice(0, 100).map((key) => ({
            key: prefix + key,
            type: typeof obj[key],
            ctor: obj[key] && obj[key].constructor ? obj[key].constructor.name : null,
          }));
        } catch (error) {
          return [{ key: prefix + '<error>', type: error.message, ctor: null }];
        }
      }

      out.window = collect('window.', window);
      out.tradingView = collect('TradingView.', tv);
      out.tradingViewApi = collect('TradingViewApi.', tva);
      out.bottomWidgetBarType = tv.bottomWidgetBar ? typeof tv.bottomWidgetBar : null;
      out.bottomWidgetBarKeys = tv.bottomWidgetBar ? Object.keys(tv.bottomWidgetBar).slice(0, 100) : [];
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
