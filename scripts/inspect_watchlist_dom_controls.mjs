#!/usr/bin/env node

import { evaluate, disconnect } from 'file:///Users/sajal/tradingview-mcp-jackson/src/connection.js';

async function main() {
  const result = await evaluate(`
    (function() {
      const selectors = [
        '[data-name="add-symbol-button"]',
        '[aria-label="Add symbol"]',
        '[aria-label*="Add symbol"]',
        'button[class*="addSymbol"]',
        'input',
        '[placeholder*="Symbol"]',
        '[placeholder*="symbol"]',
        '[data-symbol-full]',
      ];
      const found = [];
      for (const selector of selectors) {
        const nodes = Array.from(document.querySelectorAll(selector)).slice(0, 20);
        for (const node of nodes) {
          const rect = node.getBoundingClientRect();
          found.push({
            selector,
            tag: node.tagName,
            text: (node.textContent || '').trim().slice(0, 80),
            aria: node.getAttribute('aria-label'),
            dataName: node.getAttribute('data-name'),
            placeholder: node.getAttribute('placeholder'),
            symbol: node.getAttribute('data-symbol-full'),
            width: rect.width,
            height: rect.height,
          });
        }
      }
      return found;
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
