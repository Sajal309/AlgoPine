#!/usr/bin/env node

import { evaluate, disconnect } from 'file:///Users/sajal/tradingview-mcp-jackson/src/connection.js';

async function main() {
  const result = await evaluate(`
    (function() {
      const el = document.querySelector('[aria-label="Watchlist, details, and news"]')
        || document.querySelector('[data-name="base"]')
        || document.querySelector('[data-name="base-watchlist-widget-button"]');
      if (!el) {
        return { found: false };
      }
      const chain = [];
      let current = el;
      for (let depth = 0; depth < 6 && current; depth += 1) {
        const rect = current.getBoundingClientRect ? current.getBoundingClientRect() : { width: 0, height: 0, x: 0, y: 0 };
        chain.push({
          tag: current.tagName,
          aria: current.getAttribute ? current.getAttribute('aria-label') : null,
          dataName: current.getAttribute ? current.getAttribute('data-name') : null,
          className: typeof current.className === 'string' ? current.className.slice(0, 200) : '',
          text: (current.textContent || '').trim().slice(0, 120),
          width: rect.width,
          height: rect.height,
          x: rect.x,
          y: rect.y,
        });
        current = current.parentElement;
      }
      return { found: true, chain };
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
