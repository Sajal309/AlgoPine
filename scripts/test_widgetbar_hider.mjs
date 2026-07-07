#!/usr/bin/env node

import { evaluate, disconnect } from 'file:///Users/sajal/tradingview-mcp-jackson/src/connection.js';

async function main() {
  const result = await evaluate(`
    (async function() {
      const wb = window.widgetbar;
      const layout = wb && wb.layout;
      if (!wb || !layout || !layout._hider) return { available: false };
      const before = {
        isVisible: typeof wb.isVisible === 'function' ? wb.isVisible() : null,
        hiderRect: layout._hider.getBoundingClientRect ? {
          width: layout._hider.getBoundingClientRect().width,
          height: layout._hider.getBoundingClientRect().height,
          x: layout._hider.getBoundingClientRect().x,
          y: layout._hider.getBoundingClientRect().y,
        } : null,
        hiderClass: layout._hider.className || '',
      };
      layout._hider.click();
      await new Promise((resolve) => setTimeout(resolve, 400));
      return {
        available: true,
        before,
        after: {
          isVisible: typeof wb.isVisible === 'function' ? wb.isVisible() : null,
          rightAreaWidth: (() => {
            const el = document.querySelector('[class*="layout__area--right"]');
            return el ? el.getBoundingClientRect().width : null;
          })(),
        },
      };
    })()
  `, { awaitPromise: true });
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
