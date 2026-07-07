import { writeFileSync } from 'node:fs';
import { join } from 'node:path';
import CDP from '/Users/sajal/tradingview-mcp-jackson/node_modules/chrome-remote-interface/index.js';

const PORT = 9222;

async function main() {
  const targets = await fetch(`http://127.0.0.1:${PORT}/json/list`).then(r => r.json());
  const chartTarget = targets.find(t => t.type === 'page' && /tradingview\.com\/chart/i.test(t.url || ''));
  const client = await CDP({ host: '127.0.0.1', port: PORT, target: chartTarget.id });
  try {
    await client.Page.enable();
    const screenshot = await client.Page.captureScreenshot({ format: 'png' });
    const buffer = Buffer.from(screenshot.data, 'base64');
    const outputPath = '/Users/sajal/Documents/AlgoPine/data/tradingview_screenshot.png';
    writeFileSync(outputPath, buffer);
    console.log(`Screenshot saved to ${outputPath}`);
  } catch (err) {
    console.log('Error:', err.message);
  } finally {
    await client.close();
  }
}

main();
