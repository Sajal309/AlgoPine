import CDP from '/Users/sajal/tradingview-mcp-jackson/node_modules/chrome-remote-interface/index.js';

const PORT = 9222;

async function main() {
  const targets = await fetch(`http://127.0.0.1:${PORT}/json/list`).then(r => r.json());
  const chartTarget = targets.find(t => t.type === 'page' && /tradingview\.com\/chart/i.test(t.url || ''));
  const client = await CDP({ host: '127.0.0.1', port: PORT, target: chartTarget.id });
  try {
    await client.Runtime.enable();
    const result = await client.Runtime.evaluate({
      expression: `
        (function() {
          const dialogs = Array.from(document.querySelectorAll('[role="dialog"], [class*="dialog"], [class*="popup"], [class*="modal"]'));
          const visibleDialogs = dialogs.map(el => {
            const rect = el.getBoundingClientRect();
            return {
              className: el.className,
              tagName: el.tagName,
              rect: { width: rect.width, height: rect.height, top: rect.top, left: rect.left },
              text: (el.textContent || '').trim().substring(0, 300)
            };
          }).filter(d => d.rect.width > 0 && d.rect.height > 0);

          const bodyText = document.body ? (document.body.innerText || '') : '';
          const hasReplayError = /replay/i.test(bodyText) && (/not available/i.test(bodyText) || /error/i.test(bodyText) || /unavailable/i.test(bodyText));

          return {
            visibleDialogsCount: visibleDialogs.length,
            visibleDialogs,
            hasReplayError,
            bodyTextPreview: bodyText.substring(0, 500)
          };
        })()
      `,
      returnByValue: true
    });
    console.log(JSON.stringify(result.result?.value, null, 2));
  } catch (err) {
    console.log('Error:', err.message);
  } finally {
    await client.close();
  }
}

main();
