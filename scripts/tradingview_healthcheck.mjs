#!/usr/bin/env node

import { execFileSync } from 'node:child_process';
import CDP from 'file:///Users/sajal/tradingview-mcp-jackson/node_modules/chrome-remote-interface/index.js';

const PORT = Number.parseInt(process.env.ALGOPINE_TRADINGVIEW_DEBUG_PORT || '9222', 10);
const TARGET_ID = process.env.ALGOPINE_TRADINGVIEW_TARGET_ID || '';
const REPAIR = process.argv.includes('--repair');
const LAUNCHER = '/Users/sajal/Documents/AlgoPine/scripts/ensure_tradingview_debug.sh';
const SELF_TIMEOUT_MS = Number.parseInt(
  process.env.ALGOPINE_TRADINGVIEW_HEALTHCHECK_TIMEOUT_MS || (REPAIR ? '150000' : '15000'),
  10,
);

const selfTimeout = setTimeout(() => {
  console.log(JSON.stringify({
    success: false,
    status: 'degraded',
    reason: 'healthcheck_timeout',
    detail: `TradingView healthcheck exceeded ${SELF_TIMEOUT_MS}ms.`,
  }, null, 2));
  process.exit(124);
}, SELF_TIMEOUT_MS);

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function withTimeout(promise, ms, label) {
  let timeout;
  const timeoutPromise = new Promise((_, reject) => {
    timeout = setTimeout(() => reject(new Error(`${label} timed out after ${ms}ms`)), ms);
  });
  return Promise.race([promise, timeoutPromise]).finally(() => clearTimeout(timeout));
}

async function listTargets() {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 3000);
  try {
    const response = await fetch(`http://127.0.0.1:${PORT}/json/list`, { signal: controller.signal });
    return await response.json();
  } finally {
    clearTimeout(timeout);
  }
}

function chartTargetFrom(targets) {
  if (TARGET_ID) {
    return targets.find((target) => target.id === TARGET_ID && target.type === 'page' && /tradingview\.com\/chart/i.test(target.url || ''));
  }
  return targets.find((target) => target.type === 'page' && /tradingview\.com\/chart/i.test(target.url || ''));
}

function newTabTargetFrom(targets) {
  return targets.find((target) => target.type === 'page' && /new-tab\/index\.html/i.test(target.url || ''));
}

async function inspectChartTarget(targetId) {
  const client = await CDP({ host: '127.0.0.1', port: PORT, target: targetId });
  try {
    await client.Runtime.enable();
    const result = await client.Runtime.evaluate({
      expression: `
        (function() {
          const body = document.body;
          const text = body ? (body.innerText || '').trim() : '';
          const visible = (node) => {
            if (!node || !node.getBoundingClientRect) return false;
            const rect = node.getBoundingClientRect();
            const style = window.getComputedStyle(node);
            return rect.width > 0 && rect.height > 0 && style.visibility !== 'hidden' && style.display !== 'none';
          };
          const shellSelectors = [
            '[data-name="base-watchlist-widget-button"]',
            '[data-name="watchlists-button"]',
            '[data-name="legend-source-item"]',
            '[class*="chart-container"]',
            '[class*="layout__area"]',
            'canvas',
          ];
          const hasShell = shellSelectors.some((selector) => Array.from(document.querySelectorAll(selector)).some(visible));
          const disconnected = /Session disconnected/i.test(text) && /Connect/i.test(text);
          const childCount = body ? body.children.length : 0;
          const canvasCount = document.querySelectorAll('canvas').length;
          const blank = document.readyState === 'complete' && !hasShell && text.length < 80 && childCount <= 6 && canvasCount === 0;
          return {
            href: location.href,
            title: document.title,
            readyState: document.readyState,
            bodyTextLength: text.length,
            childCount,
            canvasCount,
            hasShell,
            disconnected,
            blank,
          };
        })()
      `,
      returnByValue: true,
    });
    return result.result?.value ?? { blank: false, disconnected: false, hasShell: false };
  } finally {
    await client.close();
  }
}

async function clickNewTabAction(targetId) {
  const client = await CDP({ host: '127.0.0.1', port: PORT, target: targetId });
  try {
    await client.Runtime.enable();
    const result = await client.Runtime.evaluate({
      expression: `
        (function() {
          const labels = ['Create new layout', 'Create layout'];
          const candidates = Array.from(document.querySelectorAll('*'));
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

async function reconnectChartTarget(targetId) {
  const client = await CDP({ host: '127.0.0.1', port: PORT, target: targetId });
  try {
    await client.Runtime.enable();
    const clicked = await client.Runtime.evaluate({
      expression: `
        (function() {
          const candidates = Array.from(document.querySelectorAll('button, [role="button"]'));
          const button = candidates.find((node) => {
            const text = (node.textContent || '').trim();
            const rect = node.getBoundingClientRect ? node.getBoundingClientRect() : { width: 0, height: 0 };
            return text === 'Connect' && rect.width > 0 && rect.height > 0;
          });
          if (!button) return false;
          button.click();
          return true;
        })()
      `,
      returnByValue: true,
    });
    return Boolean(clicked.result?.value);
  } finally {
    await client.close();
  }
}

async function readHealth() {
  let targets;
  try {
    targets = await listTargets();
  } catch (error) {
    return {
      success: false,
      status: 'stopped',
      reason: 'cdp_unreachable',
      detail: `TradingView CDP is unreachable on port ${PORT}: ${error.message || String(error)}`,
    };
  }

  const chart = chartTargetFrom(targets);
  if (!chart) {
    return {
      success: false,
      status: 'degraded',
      reason: 'no_chart_target',
      detail: 'TradingView CDP is up but no chart target is available.',
      targets: targets.map((target) => ({ id: target.id, type: target.type, url: target.url, title: target.title })),
    };
  }

  let inspection;
  try {
    inspection = await withTimeout(inspectChartTarget(chart.id), 8000, 'chart inspection');
  } catch (error) {
    return {
      success: false,
      status: 'degraded',
      reason: 'inspect_failed',
      detail: `TradingView chart target could not be inspected: ${error.message || String(error)}`,
      target: { id: chart.id, url: chart.url, title: chart.title },
    };
  }

  if (inspection.blank) {
    return {
      success: false,
      status: 'degraded',
      reason: 'blank_chart',
      detail: 'TradingView chart target is blank/white and needs a force restart.',
      target: { id: chart.id, url: chart.url, title: chart.title },
      inspection,
    };
  }

  if (inspection.disconnected) {
    return {
      success: false,
      status: 'degraded',
      reason: 'session_disconnected',
      detail: 'TradingView chart shows Session disconnected.',
      target: { id: chart.id, url: chart.url, title: chart.title },
      inspection,
    };
  }

  if (!inspection.hasShell && inspection.readyState !== 'complete') {
    return {
      success: false,
      status: 'degraded',
      reason: 'chart_loading',
      detail: 'TradingView chart target exists but the usable chart shell is still loading.',
      target: { id: chart.id, url: chart.url, title: chart.title },
      inspection,
    };
  }

  if (!inspection.hasShell) {
    return {
      success: false,
      status: 'degraded',
      reason: 'shell_missing',
      detail: 'TradingView chart loaded without its usable chart/watchlist shell.',
      target: { id: chart.id, url: chart.url, title: chart.title },
      inspection,
    };
  }

  return {
    success: true,
    status: 'running',
    reason: 'healthy',
    detail: 'TradingView chart is reachable and the chart shell is usable through CDP.',
    window_title: inspection.title || chart.title || chart.url,
    target: { id: chart.id, url: chart.url, title: chart.title },
    inspection,
  };
}

async function createChartFromNewTab() {
  const targets = await listTargets();
  const newTab = newTabTargetFrom(targets);
  if (!newTab) return false;
  const clicked = await withTimeout(clickNewTabAction(newTab.id), 8000, 'new-tab chart creation');
  return Boolean(clicked?.clicked);
}

function forceRestart() {
  execFileSync('bash', [LAUNCHER, '--force', String(PORT)], {
    stdio: 'ignore',
    timeout: 70000,
  });
}

async function repairHealth() {
  let health = await readHealth();
  if (health.status === 'running') {
    return { ...health, repaired: false };
  }

  if (health.reason === 'session_disconnected' && health.target?.id) {
    await withTimeout(reconnectChartTarget(health.target.id), 8000, 'session reconnect');
    for (let attempt = 0; attempt < 20; attempt += 1) {
      await sleep(500);
      health = await readHealth();
      if (health.status === 'running') {
        return { ...health, repaired: true, repair_action: 'reconnected_session' };
      }
    }
  }

  if (health.reason === 'no_chart_target') {
    const clicked = await createChartFromNewTab();
    if (clicked) {
      for (let attempt = 0; attempt < 30; attempt += 1) {
        await sleep(500);
        health = await readHealth();
        if (health.status === 'running') {
          return { ...health, repaired: true, repair_action: 'opened_chart_target' };
        }
      }
    }
  }

  if (health.reason === 'chart_loading') {
    for (let attempt = 0; attempt < 40; attempt += 1) {
      await sleep(1000);
      health = await readHealth();
      if (health.status === 'running') {
        return { ...health, repaired: false, repair_action: 'waited_for_chart_load' };
      }
      if (health.reason !== 'chart_loading') {
        break;
      }
    }
  }

  forceRestart();
  for (let attempt = 0; attempt < 50; attempt += 1) {
    await sleep(1000);
    health = await readHealth();
    if (health.status === 'running') {
      return { ...health, repaired: true, repair_action: 'force_restarted_tradingview' };
    }
    if (health.reason === 'no_chart_target' && await createChartFromNewTab()) {
      await sleep(1000);
    }
  }

  return {
    ...health,
    repaired: false,
    detail: `TradingView repair did not produce a healthy chart target. Last state: ${health.detail}`,
  };
}

const payload = REPAIR ? await repairHealth() : await readHealth();
clearTimeout(selfTimeout);
console.log(JSON.stringify(payload, null, 2));
process.exit(payload.status === 'running' ? 0 : 1);
