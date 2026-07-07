#!/usr/bin/env node

import CDP from 'file:///Users/sajal/tradingview-mcp-jackson/node_modules/chrome-remote-interface/index.js';

async function main() {
  const target = process.argv[2];
  if (!target) {
    throw new Error('Usage: inspect_tradingview_target.mjs <target-id>');
  }
  const client = await CDP({ host: '127.0.0.1', port: 9222, target });
  try {
    await client.Runtime.enable();
    const result = await client.Runtime.evaluate({
      expression: `
        (function() {
          const nodes = Array.from(document.querySelectorAll('button, a, [role="button"], [role="menuitem"], [data-name]'));
          const entries = nodes.map((el) => ({
            text: (el.textContent || '').trim().slice(0, 120),
            aria: el.getAttribute('aria-label'),
            dataName: el.getAttribute('data-name'),
            className: typeof el.className === 'string' ? el.className.slice(0, 160) : '',
          })).filter((item) => item.text || item.aria || item.dataName);
          return {
            title: document.title,
            url: location.href,
            bodyText: (document.body?.innerText || '').slice(0, 2000),
            selectors: [
              '[data-name="watchlists-button"]',
              '[data-name="base-watchlist-widget-button"]',
              '[aria-label="Watchlist"]',
              '[aria-label="Watchlist, details, and news"]',
              '[class*="layout__area--right"]',
            ].map((selector) => {
              const el = document.querySelector(selector);
              if (!el) return { selector, found: false };
              const rect = el.getBoundingClientRect();
              return {
                selector,
                found: true,
                width: rect.width,
                height: rect.height,
                text: (el.textContent || '').trim().slice(0, 120),
                aria: el.getAttribute('aria-label'),
                dataName: el.getAttribute('data-name'),
              };
            }),
            entries: entries.slice(0, 150),
          };
        })()
      `,
      returnByValue: true,
    });
    console.log(JSON.stringify(result.result?.value ?? null, null, 2));
  } finally {
    await client.close();
  }
}

main().catch((error) => {
  console.error(error?.message || String(error));
  process.exit(1);
});
