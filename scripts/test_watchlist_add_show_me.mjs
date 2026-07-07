#!/usr/bin/env node

import { getClient, evaluate, disconnect } from 'file:///Users/sajal/tradingview-mcp-jackson/src/connection.js';

async function main() {
  const client = await getClient();
  await evaluate(`
    (function() {
      const grid = window.widgetbar && window.widgetbar.chartPageGrid;
      if (grid && (!grid._persistedState.value().activePanels || !grid._persistedState.value().activePanels.includes('base'))) {
        grid.addNewPanel('base');
      }
      const btn = document.querySelector('[data-name="add-symbol-button"]');
      if (btn) btn.click();
      return true;
    })()
  `);
  await new Promise((resolve) => setTimeout(resolve, 400));
  await client.Input.insertText({ text: 'NSE:HDFCAMC' });
  await new Promise((resolve) => setTimeout(resolve, 600));

  await evaluate(`
    (function() {
      const candidates = Array.from(document.querySelectorAll('button, div, span, [role="button"], [role="menuitem"]'));
      const showMe = candidates.find((node) => (node.textContent || '').trim() === 'Show me');
      if (showMe) showMe.click();
      return !!showMe;
    })()
  `);
  await new Promise((resolve) => setTimeout(resolve, 600));

  const snapshot = await evaluate(`
    (function() {
      const entries = Array.from(document.querySelectorAll('button, div, span, [role="button"], [role="menuitem"]'))
        .map((node) => ({
          text: (node.textContent || '').trim().slice(0, 120),
          aria: node.getAttribute ? node.getAttribute('aria-label') : null,
          dataName: node.getAttribute ? node.getAttribute('data-name') : null,
        }))
        .filter((item) => item.text)
        .slice(0, 200);
      return {
        body: (document.body?.innerText || '').slice(0, 1500),
        entries,
      };
    })()
  `);

  console.log(JSON.stringify(snapshot, null, 2));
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
