import CDP from '/Users/sajal/tradingview-mcp-jackson/node_modules/chrome-remote-interface/index.js';

const PORT = 9222;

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

    const evalResult = await client.Runtime.evaluate({
      expression: `
        (async function() {
          const btn = document.querySelector('[data-name="watchlists-button"]');
          const watchlistName = btn ? (btn.textContent || '').trim() : '';

          const container = document.querySelector('[data-name="symbol-list-wrap"]')
            || document.querySelector('[class*="layout__area--right"] [class*="scrollable"]')
            || document.querySelector('[class*="layout__area--right"]');
          if (!container) {
            return { watchlistName, error: 'no symbol list container found', symbols: [] };
          }

          const seen = new Set();
          const collect = () => {
            const root = document.querySelector('[data-name="symbol-list-wrap"]') || container;
            for (const el of Array.from(root.querySelectorAll('[data-symbol-full]'))) {
              const symbol = (el.getAttribute('data-symbol-full') || '').trim().toUpperCase();
              if (symbol) seen.add(symbol);
            }
          };
          
          collect();
          const maxScroll = Math.max(0, container.scrollHeight - container.clientHeight);
          const step = Math.max(80, Math.floor(container.clientHeight * 0.75) || 160);
          for (let y = 0; y <= maxScroll + step; y += step) {
            container.scrollTop = Math.min(y, maxScroll);
            container.dispatchEvent(new Event('scroll', { bubbles: true }));
            await new Promise((resolve) => setTimeout(resolve, 100));
            collect();
          }
          container.scrollTop = 0;
          container.dispatchEvent(new Event('scroll', { bubbles: true }));
          return {
            watchlistName,
            symbolCount: seen.size,
            symbols: Array.from(seen)
          };
        })()
      `,
      awaitPromise: true,
      returnByValue: true
    });

    console.log(JSON.stringify(evalResult.result.value, null, 2));
  } catch (err) {
    console.log(JSON.stringify({ error: err.message }, null, 2));
  } finally {
    await client.close();
  }
}

main();
