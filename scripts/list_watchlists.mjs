import CDP from '/Users/sajal/tradingview-mcp-jackson/node_modules/chrome-remote-interface/index.js';

const PORT = 9222;

async function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function main() {
  const targets = await fetch(`http://127.0.0.1:${PORT}/json/list`).then(r => r.json());
  const chartTarget = targets.find(t => t.type === 'page' && /tradingview\.com\/chart/i.test(t.url || ''));
  if (!chartTarget) {
    console.log(JSON.stringify({ error: 'No chart target found' }, null, 2));
    process.exit(1);
  }

  const client = await CDP({ host: '127.0.0.1', port: PORT, target: chartTarget.id });
  try {
    await client.Runtime.enable();

    // 1. Open the watchlist menu if not open
    const openMenuResult = await client.Runtime.evaluate({
      expression: `
        (async function() {
          const btn = document.querySelector('[data-name="watchlists-button"]');
          if (!btn) return { error: 'No watchlists-button found' };
          const rect = btn.getBoundingClientRect();
          for (const type of ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click']) {
            btn.dispatchEvent(new MouseEvent(type, {
              bubbles: true,
              cancelable: true,
              view: window,
              clientX: rect.left + rect.width / 2,
              clientY: rect.top + rect.height / 2,
            }));
          }
          return { success: true };
        })()
      `,
      awaitPromise: true,
      returnByValue: true
    });

    console.error('Watchlist menu clicked:', openMenuResult.result?.value);
    await sleep(1500);

    // 2. Read the names in the watchlist menu
    const readNamesResult = await client.Runtime.evaluate({
      expression: `
        (function() {
          const menu = document.querySelector('.watchlistMenu-mQBvegEO, [class*="watchlistMenu"], [role="menu"]');
          const root = menu || document;
          const candidates = Array.from(root.querySelectorAll('button,div,span,[role="menuitem"],[role="button"]'));
          const names = candidates
            .map(node => (node.textContent || '').trim())
            .filter(text => text.length > 0 && !text.includes('Create new list') && !text.includes('Clear list') && !text.includes('Upload list') && !text.includes('Rename list') && !text.includes('Delete list') && !text.includes('Open list'));
          return Array.from(new Set(names));
        })()
      `,
      returnByValue: true
    });

    console.log(JSON.stringify({ watchlists: readNamesResult.result?.value }, null, 2));

    // 3. Close the menu
    await client.Runtime.evaluate({
      expression: `
        document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', code: 'Escape', keyCode: 27 }));
        document.dispatchEvent(new KeyboardEvent('keyup', { key: 'Escape', code: 'Escape', keyCode: 27 }));
      `
    });
  } catch (err) {
    console.log(JSON.stringify({ error: err.message }, null, 2));
  } finally {
    await client.close();
  }
}

main();
