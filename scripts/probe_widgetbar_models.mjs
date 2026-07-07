#!/usr/bin/env node

import { evaluate, disconnect } from 'file:///Users/sajal/tradingview-mcp-jackson/src/connection.js';

async function main() {
  const result = await evaluate(`
    (function() {
      const wb = window.widgetbar;
      if (!wb) return { available: false };
      const models = wb._models || wb.models || null;
      const layout = wb.layout || null;
      function describe(value) {
        if (!value) return null;
        const keys = Object.keys(value).slice(0, 100);
        return {
          ctor: value.constructor ? value.constructor.name : null,
          keys,
          fnKeys: keys.filter((key) => typeof value[key] === 'function').slice(0, 100),
        };
      }
      return {
        available: true,
        widgetbarVisible: typeof wb.isVisible === 'function' ? wb.isVisible() : null,
        visibleValue: wb._visible ?? null,
        wrapClass: wb._wrap && wb._wrap.className ? String(wb._wrap.className) : null,
        models: describe(models),
        layout: describe(layout),
        modelNames: models ? Object.keys(models).slice(0, 100) : [],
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
