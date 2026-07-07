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
          const bodyText = document.body ? (document.body.innerText || '') : '';
          const lines = bodyText.split('\\n').filter(l => /replay/i.test(l) || /available/i.test(l) || /error/i.test(l) || /warning/i.test(l));
          return lines;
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
