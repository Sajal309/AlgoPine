#!/usr/bin/env node

import { getClient, evaluate, disconnect } from 'file:///Users/sajal/tradingview-mcp-jackson/src/connection.js';
import { setSymbol } from 'file:///Users/sajal/tradingview-mcp-jackson/src/core/chart.js';

async function main() {
  const client = await getClient();
  await setSymbol({ symbol: 'NSE:NIFTY' });
  await new Promise((resolve) => setTimeout(resolve, 1200));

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
  await client.Input.dispatchKeyEvent({ type: 'keyDown', key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13 });
  await client.Input.dispatchKeyEvent({ type: 'keyUp', key: 'Enter', code: 'Enter' });
  await new Promise((resolve) => setTimeout(resolve, 1200));

  const after = await evaluate(`
    (function() {
      return {
        body: (document.body?.innerText || '').slice(0, 700),
        symbols: Array.from(document.querySelectorAll('[data-symbol-full]')).map((el) => el.getAttribute('data-symbol-full')).filter(Boolean).slice(0, 20),
      };
    })()
  `);

  console.log(JSON.stringify(after, null, 2));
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
