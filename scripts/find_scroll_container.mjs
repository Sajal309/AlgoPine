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

    const result = await client.Runtime.evaluate({
      expression: `
        (async function() {
          // Find scroll container
          const allElements = Array.from(document.querySelectorAll('*'));
          const scrollContainers = [];
          for (const el of allElements) {
            const style = window.getComputedStyle(el);
            const isScrollable = (style.overflowY === 'auto' || style.overflowY === 'scroll' || el.scrollHeight > el.clientHeight);
            if (isScrollable && el.clientHeight > 100 && el.closest('[class*="layout__area--right"]')) {
              scrollContainers.push({
                tagName: el.tagName,
                className: el.className,
                id: el.id,
                scrollHeight: el.scrollHeight,
                clientHeight: el.clientHeight,
                scrollTop: el.scrollTop,
                rowsCount: el.querySelectorAll('[data-symbol-full]').length
              });
            }
          }

          // Let's do a proper scroll to collect all symbols
          // We will find the element under [class*="layout__area--right"] with greatest scrollHeight
          let container = null;
          let maxScroll = 0;
          for (const el of allElements) {
            if (el.closest('[class*="layout__area--right"]') && el.scrollHeight > el.clientHeight && el.scrollHeight > maxScroll) {
              container = el;
              maxScroll = el.scrollHeight;
            }
          }

          if (!container) {
            return { error: 'No scroll container found', scrollContainers };
          }

          const containerInfo = {
            tagName: container.tagName,
            className: container.className,
            scrollHeight: container.scrollHeight,
            clientHeight: container.clientHeight
          };

          // Now let's scroll and collect
          const seen = new Set();
          const collect = () => {
            for (const el of Array.from(document.querySelectorAll('[data-symbol-full]'))) {
              const symbol = (el.getAttribute('data-symbol-full') || '').trim().toUpperCase();
              if (symbol) seen.add(symbol);
            }
          };

          // Scroll to top first
          container.scrollTop = 0;
          container.dispatchEvent(new Event('scroll', { bubbles: true }));
          await new Promise(r => setTimeout(r, 500));
          collect();

          const totalHeight = container.scrollHeight;
          const clientHeight = container.clientHeight;
          let lastSeenSize = 0;
          let noNewCount = 0;

          // Scroll down incrementally
          for (let y = 0; y <= totalHeight + 500; y += Math.floor(clientHeight * 0.5)) {
            container.scrollTop = Math.min(y, totalHeight - clientHeight);
            container.dispatchEvent(new Event('scroll', { bubbles: true }));
            await new Promise(r => setTimeout(r, 200)); // wait for rendering
            collect();

            if (seen.size === lastSeenSize) {
              noNewCount++;
              if (noNewCount > 10) break; // if no new symbols for 5 scroll steps, we might be at the end
            } else {
              noNewCount = 0;
              lastSeenSize = seen.size;
            }
          }

          // Scroll back to top
          container.scrollTop = 0;
          container.dispatchEvent(new Event('scroll', { bubbles: true }));

          return {
            containerInfo,
            scrollContainers,
            symbolCount: seen.size,
            symbols: Array.from(seen)
          };
        })()
      `,
      awaitPromise: true,
      returnByValue: true
    });

    console.log(JSON.stringify(result.result?.value, null, 2));
  } catch (err) {
    console.log(JSON.stringify({ error: err.message }, null, 2));
  } finally {
    await client.close();
  }
}

main();
