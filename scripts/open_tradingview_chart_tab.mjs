#!/usr/bin/env node

import CDP from 'file:///Users/sajal/tradingview-mcp-jackson/node_modules/chrome-remote-interface/index.js';

const PORT = process.env.ALGOPINE_TRADINGVIEW_DEBUG_PORT || process.argv[2] || '9222';

async function listTargets() {
  const response = await fetch(`http://127.0.0.1:${PORT}/json/list`);
  return response.json();
}

async function clickNewTabAction(targetId) {
  const client = await CDP({ host: '127.0.0.1', port: Number(PORT), target: targetId });
  try {
    await client.Runtime.enable();
    const result = await client.Runtime.evaluate({
      expression: `
        (function() {
          const candidates = Array.from(document.querySelectorAll('*'));
          
          // Try to click Nifty50 Live layout first
          const layoutName = 'Nifty50 Live';
          const layoutEl = candidates.find((node) => {
            const text = (node.textContent || '').trim();
            const rect = node.getBoundingClientRect ? node.getBoundingClientRect() : { width: 0, height: 0 };
            return text === layoutName && rect.width > 0 && rect.height > 0;
          });
          
          if (layoutEl) {
            // Find parent li or click element directly
            const clickTarget = layoutEl.closest('li') || layoutEl;
            clickTarget.click();
            return { clicked: true, label: layoutName };
          }
          
          const labels = ['Create new layout', 'Create layout'];
          for (const label of labels) {
            const el = candidates.find((node) => {
              const text = (node.textContent || '').trim();
              const rect = node.getBoundingClientRect ? node.getBoundingClientRect() : { width: 0, height: 0 };
              return text === label && rect.width > 0 && rect.height > 0;
            });
            if (el) {
              el.click();
              return { clicked: true, label };
            }
          }
          return { clicked: false };
        })()
      `,
      returnByValue: true,
    });
    return result.result?.value ?? { clicked: false };
  } finally {
    await client.close();
  }
}

async function main() {
  const before = await listTargets();
  const chartBefore = before.filter((target) => target.type === 'page' && /tradingview\.com\/chart/i.test(target.url));
  if (chartBefore.length) {
    console.log(JSON.stringify({ success: true, already_open: true, chart_targets: chartBefore }, null, 2));
    return;
  }

  const newTab = before.find((target) => target.type === 'page' && /new-tab\/index\.html/i.test(target.url));
  if (!newTab) {
    console.log(JSON.stringify({ success: false, error: 'No TradingView new-tab target found.' }, null, 2));
    process.exit(1);
  }

  const clickResult = await clickNewTabAction(newTab.id);
  if (!clickResult.clicked) {
    console.log(JSON.stringify({ success: false, error: 'Could not click Create new layout in the TradingView new-tab page.' }, null, 2));
    process.exit(1);
  }

  for (let attempt = 0; attempt < 20; attempt += 1) {
    await new Promise((resolve) => setTimeout(resolve, 500));
    const after = await listTargets();
    const chartTargets = after.filter((target) => target.type === 'page' && /tradingview\.com\/chart/i.test(target.url));
    if (chartTargets.length) {
      console.log(JSON.stringify({ success: true, action: 'opened_chart_tab', clickResult, chart_targets: chartTargets }, null, 2));
      return;
    }
  }

  const finalTargets = await listTargets();
  console.log(JSON.stringify({ success: false, error: 'No chart target appeared after clicking Create new layout.', clickResult, targets: finalTargets }, null, 2));
  process.exit(1);
}

main().catch((error) => {
  console.error(error?.message || String(error));
  process.exit(1);
});
