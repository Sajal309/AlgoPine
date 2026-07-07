#!/usr/bin/env node

import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import CDP from 'file:///Users/sajal/tradingview-mcp-jackson/node_modules/chrome-remote-interface/index.js';
import { disconnect, evaluate, evaluateAsync, getClient } from 'file:///Users/sajal/tradingview-mcp-jackson/src/connection.js';
import { add as addWatchlist } from 'file:///Users/sajal/tradingview-mcp-jackson/src/core/watchlist.js';
import { openPanel } from 'file:///Users/sajal/tradingview-mcp-jackson/src/core/ui.js';

class SyncError extends Error {}

const MAX_SYMBOL_MUTATIONS_PER_RUN = Number.parseInt(process.env.ALGOPINE_WATCHLIST_MAX_SYMBOL_MUTATIONS_PER_RUN || '15', 10);
const SELF_TIMEOUT_MS = Number.parseInt(process.env.ALGOPINE_WATCHLIST_SYNC_SELF_TIMEOUT_MS || '55000', 10);
const LOCK_DIR = path.join(os.tmpdir(), 'algopine-tradingview-watchlist-sync.lock');

let lockHeld = false;
const selfTimeout = setTimeout(() => {
  console.log(JSON.stringify({ success: false, error: `TradingView sync exceeded ${SELF_TIMEOUT_MS}ms self-timeout.` }, null, 2));
  process.exit(124);
}, SELF_TIMEOUT_MS);

function acquireProcessLock() {
  try {
    fs.mkdirSync(LOCK_DIR);
    lockHeld = true;
    fs.writeFileSync(path.join(LOCK_DIR, 'pid'), `${process.pid}\n`, 'utf8');
    return;
  } catch (error) {
    if (error?.code !== 'EEXIST') {
      throw error;
    }
  }

  let stale = false;
  try {
    const stat = fs.statSync(LOCK_DIR);
    stale = Date.now() - stat.mtimeMs > Math.max(SELF_TIMEOUT_MS * 2, 120000);
  } catch {
    stale = true;
  }
  if (stale) {
    fs.rmSync(LOCK_DIR, { recursive: true, force: true });
    fs.mkdirSync(LOCK_DIR);
    lockHeld = true;
    fs.writeFileSync(path.join(LOCK_DIR, 'pid'), `${process.pid}\n`, 'utf8');
    return;
  }
  throw new SyncError('Another TradingView watchlist sync is already running.');
}

function releaseProcessLock() {
  if (!lockHeld) return;
  try {
    fs.rmSync(LOCK_DIR, { recursive: true, force: true });
  } catch {}
  lockHeld = false;
}

process.on('exit', releaseProcessLock);
process.on('SIGINT', () => {
  releaseProcessLock();
  process.exit(130);
});
process.on('SIGTERM', () => {
  releaseProcessLock();
  process.exit(143);
});

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function parseArgs(argv) {
  const args = argv.slice(2);
  let name = '';
  let file = '';
  const symbols = [];
  for (let i = 0; i < args.length; i += 1) {
    const value = args[i];
    if (value === '--name') {
      name = args[i + 1] || '';
      i += 1;
      continue;
    }
    if (value === '--file') {
      file = args[i + 1] || '';
      i += 1;
      continue;
    }
    symbols.push(value);
  }
  if (!name) {
    throw new SyncError('Usage: sync_tradingview_watchlist.mjs --name <watchlist-name> [--file <watchlist.txt>] [symbols...]');
  }
  return { name, file, symbols };
}

async function listTargets() {
  const response = await fetch('http://127.0.0.1:9222/json/list');
  return response.json();
}

async function createChartTabFromNewTab(targetId) {
  const client = await CDP({ host: '127.0.0.1', port: 9222, target: targetId });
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

async function ensureChartTarget() {
  for (let attempt = 0; attempt < 5; attempt += 1) {
    const targets = await listTargets();
    const chartTarget = targets.find((target) => target.type === 'page' && /tradingview\.com\/chart/i.test(target.url || ''));
    if (chartTarget) {
      if (await recoverBlankChartTarget(chartTarget.id)) {
        await sleep(1000);
        continue;
      }
      return chartTarget;
    }

    const newTabTarget = targets.find((target) => target.type === 'page' && /new-tab\/index\.html/i.test(target.url || ''));
    if (!newTabTarget) {
      await sleep(500);
      continue;
    }

    const created = await createChartTabFromNewTab(newTabTarget.id);
    if (!created?.clicked) {
      throw new SyncError('TradingView is open, but the debug session is on the New tab screen and could not open a chart layout automatically.');
    }

    for (let waitAttempt = 0; waitAttempt < 20; waitAttempt += 1) {
      await sleep(500);
      const refreshed = await listTargets();
      const refreshedChart = refreshed.find((target) => target.type === 'page' && /tradingview\.com\/chart/i.test(target.url || ''));
      if (refreshedChart) {
        if (await recoverBlankChartTarget(refreshedChart.id)) {
          await sleep(1000);
          continue;
        }
        return refreshedChart;
      }
    }
  }

  throw new SyncError('TradingView debug session has no chart target available.');
}

async function inspectChartTarget(targetId) {
  const client = await CDP({ host: '127.0.0.1', port: 9222, target: targetId });
  try {
    await client.Runtime.enable();
    const result = await client.Runtime.evaluate({
      expression: `
        (function() {
          const body = document.body;
          const bodyText = body ? (body.innerText || '').trim() : '';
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
            'canvas',
          ];
          const hasShell = shellSelectors.some((selector) => Array.from(document.querySelectorAll(selector)).some(visible));
          const bodyBg = body ? window.getComputedStyle(body).backgroundColor : '';
          const childCount = body ? body.children.length : 0;
          return {
            href: location.href,
            title: document.title,
            readyState: document.readyState,
            bodyTextLength: bodyText.length,
            childCount,
            hasShell,
            bodyBg,
            blank: document.readyState === 'complete' && !hasShell && bodyText.length < 30 && childCount <= 3,
          };
        })()
      `,
      returnByValue: true,
    });
    return result.result?.value ?? { blank: false };
  } finally {
    await client.close();
  }
}

async function recoverBlankChartTarget(targetId) {
  let state = await inspectChartTarget(targetId);
  if (!state?.blank) {
    return false;
  }

  try {
    try {
      await disconnect();
    } catch {}
    execFileSync('bash', ['/Users/sajal/Documents/AlgoPine/scripts/ensure_tradingview_debug.sh', '--force', '9222'], {
      stdio: 'ignore',
      timeout: 60000,
    });
    return true;
  } catch (error) {
    throw new SyncError(`TradingView chart target is blank/white and force restart failed: ${error.message || String(error)}`);
  }
}

async function reconnectSessionIfNeeded() {
  const disconnected = await evaluate(`
    (function() {
      const text = document.body ? document.body.innerText || '' : '';
      return /Session disconnected/i.test(text) && /Connect/i.test(text);
    })()
  `);
  if (!disconnected) {
    return;
  }

  const clicked = await evaluate(`
    (function() {
      const candidates = Array.from(document.querySelectorAll('button, [role="button"]'));
      const button = candidates.find((node) => {
        const text = (node.textContent || '').trim();
        const rect = node.getBoundingClientRect();
        return text === 'Connect' && rect.width > 0 && rect.height > 0;
      });
      if (!button) return false;
      button.click();
      return true;
    })()
  `);

  if (!clicked) {
    throw new SyncError('TradingView session is disconnected and the Connect button is not clickable.');
  }

  for (let attempt = 0; attempt < 30; attempt += 1) {
    await sleep(500);
    const stillDisconnected = await evaluate(`
      (function() {
        const text = document.body ? document.body.innerText || '' : '';
        return /Session disconnected/i.test(text);
      })()
    `);
    if (!stillDisconnected) {
      return;
    }
  }

  throw new SyncError('TradingView session is still disconnected after attempting to reconnect.');
}

function resizeTradingViewWindow() {
  try {
    execFileSync(
      'osascript',
      [
        '-e',
        'tell application "System Events"',
        '-e',
        'tell process "TradingView"',
        '-e',
        'set frontmost to true',
        '-e',
        'set position of window 1 to {40, 40}',
        '-e',
        'set size of window 1 to {1600, 1000}',
        '-e',
        'end tell',
        '-e',
        'end tell',
      ],
      { stdio: 'ignore' },
    );
  } catch {}
}

async function dismissWatchlistSearchDialog() {
  const dismissed = await evaluate(`
    (function() {
      const dialog = document.querySelector('[data-name="watchlist-symbol-search-dialog"]');
      if (!dialog) return false;
      const button = dialog.querySelector('button, [role="button"]');
      if (!button) return false;
      button.click();
      return true;
    })()
  `);
  if (dismissed) {
    await sleep(300);
  }
}

async function pressEscape() {
  await evaluate(`
    (function() {
      document.dispatchEvent(new KeyboardEvent('keydown', {
        key: 'Escape',
        code: 'Escape',
        keyCode: 27,
        which: 27,
        bubbles: true,
        cancelable: true,
      }));
      document.dispatchEvent(new KeyboardEvent('keyup', {
        key: 'Escape',
        code: 'Escape',
        keyCode: 27,
        which: 27,
        bubbles: true,
        cancelable: true,
      }));
      return true;
    })()
  `);
  await sleep(150);
}

async function ensureWatchlistPanel() {
  await ensureChartTarget();
  await reconnectSessionIfNeeded();
  resizeTradingViewWindow();

  const isReady = async () => {
    const result = await evaluate(`
      (function() {
        const wb = window.widgetbar;
        const rightArea = document.querySelector('[class*="layout__area--right"]');
        const areaWidth = rightArea ? rightArea.getBoundingClientRect().width : 0;
        const addButton = document.querySelector('[data-name="add-symbol-button"]');
        const addWidth = addButton ? addButton.getBoundingClientRect().width : 0;
        return {
          ready: Boolean(wb && areaWidth > 200 && addWidth > 20),
          areaWidth,
          addWidth,
          canOpen: wb?.layout?.canOpen ? wb.layout.canOpen() : false,
          minimized: wb?.layout?.minimized ?? null,
          activeName: wb?.layout?.activeName ?? null,
        };
      })()
    `);
    return result;
  };

  const initial = await isReady();
  if (initial?.ready) {
    return;
  }

  for (let attempt = 0; attempt < 10; attempt += 1) {
    const opened = await evaluate(`
      (function() {
        const wb = window.widgetbar;
        if (!wb) {
          return { opened: false, reason: 'no-widgetbar' };
        }
        const grid = wb.chartPageGrid;
        if (grid && !grid._persistedState.value().activePanels.includes('base')) {
          try {
            grid.addNewPanel('base');
          } catch {}
        }
        const layout = wb.layout;
        if (!layout) {
          return { opened: false, reason: 'no-layout' };
        }
        if (layout.activeName !== 'base' && typeof wb.setPage === 'function') {
          try {
            wb.setPage('base');
          } catch {}
        }
        if (layout.canOpen && layout.canOpen()) {
          try {
            layout.setMinimizedState(false);
          } catch {}
          try {
            layout.requestWidth(360);
          } catch {}
          try {
            layout.syncWidth();
          } catch {}
        }
        const rightArea = document.querySelector('[class*="layout__area--right"]');
        const addButton = document.querySelector('[data-name="add-symbol-button"]');
        return {
          opened: true,
          canOpen: layout.canOpen ? layout.canOpen() : false,
          minimized: layout.minimized,
          activeName: layout.activeName,
          areaWidth: rightArea ? rightArea.getBoundingClientRect().width : 0,
          addWidth: addButton ? addButton.getBoundingClientRect().width : 0,
        };
      })()
    `);
    await sleep(300);
    const state = await isReady();
    if (state?.ready) {
      await dismissWatchlistSearchDialog();
      return;
    }
    if (attempt === 0 && opened?.canOpen === false) {
      resizeTradingViewWindow();
    }
  }

  for (let attempt = 0; attempt < 3; attempt += 1) {
    try {
      await openPanel({ panel: 'watchlist', action: 'open' });
    } catch {}
    await sleep(400);
    const state = await isReady();
    if (state?.ready) {
      await dismissWatchlistSearchDialog();
      return;
    }
  }

  const finalState = await isReady();
  throw new SyncError(
    `TradingView watchlist widget is not available. areaWidth=${finalState?.areaWidth ?? 'n/a'} addWidth=${finalState?.addWidth ?? 'n/a'} canOpen=${finalState?.canOpen ?? 'n/a'} minimized=${finalState?.minimized ?? 'n/a'} activeName=${finalState?.activeName ?? 'n/a'}.`,
  );
}

async function activeWatchlistName() {
  const result = await evaluate(`
    (function() {
      const btn = document.querySelector('[data-name="watchlists-button"]');
      return btn ? (btn.textContent || '').trim() : '';
    })()
  `);
  return String(result || '').trim();
}

async function clickVisibleExactText(text) {
  const result = await evaluate(`
    (function() {
      const target = ${JSON.stringify(text)};
      const menu = document.querySelector('.watchlistMenu-mQBvegEO, [class*="watchlistMenu"], [role="menu"]');
      const root = menu || document;
      const candidates = Array.from(root.querySelectorAll('button,div,span,[role="menuitem"],[role="button"]'));
      const matches = candidates.filter((node) => {
        const label = (node.textContent || '').trim();
        const rect = node.getBoundingClientRect();
        const style = window.getComputedStyle(node);
        return label === target
          && rect.width > 0
          && rect.height > 0
          && style.visibility !== 'hidden'
          && style.display !== 'none';
      });
      matches.sort((a, b) => {
        const menuItemA = a.closest('[class*="item-"], [role="menuitem"]') ? 0 : 1;
        const menuItemB = b.closest('[class*="item-"], [role="menuitem"]') ? 0 : 1;
        if (menuItemA !== menuItemB) return menuItemA - menuItemB;
        const ar = a.getBoundingClientRect();
        const br = b.getBoundingClientRect();
        return (ar.width * ar.height) - (br.width * br.height);
      });
      const match = matches[0];
      if (!match) return { clicked: false };
      const el = match.closest('[class*="item-"], [role="menuitem"], button, [role="button"]') || match;
      const rect = el.getBoundingClientRect();
      for (const type of ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click']) {
        el.dispatchEvent(new MouseEvent(type, {
          bubbles: true,
          cancelable: true,
          view: window,
          clientX: rect.left + rect.width / 2,
          clientY: rect.top + rect.height / 2,
        }));
      }
      return {
        clicked: true,
        tag: el.tagName,
        text: (el.textContent || '').trim(),
        className: String(el.className || ''),
      };
    })()
  `);
  return Boolean(result?.clicked);
}

async function clickVisibleAnyText(texts) {
  for (const text of texts) {
    if (await clickVisibleExactText(text)) {
      return true;
    }
  }
  return false;
}

async function clearDialogVisible() {
  const result = await evaluate(`
    (function() {
      const dialogs = Array.from(document.querySelectorAll('[role="dialog"], [class*="dialog"], [class*="popupDialog"]'));
      return dialogs.some((el) => {
        const rect = el.getBoundingClientRect();
        const text = (el.textContent || '').trim();
        return rect.width > 0 && rect.height > 0 && /Clear all symbols\\?/i.test(text);
      });
    })()
  `);
  return Boolean(result);
}

async function confirmClearDialog() {
  const clicked = await evaluate(`
    (function() {
      const dialogs = Array.from(document.querySelectorAll('[role="dialog"], [class*="dialog"], [class*="popupDialog"]'));
      const dialog = dialogs.find((el) => {
        const rect = el.getBoundingClientRect();
        const text = (el.textContent || '').trim();
        return rect.width > 0 && rect.height > 0 && /Clear all symbols\\?/i.test(text);
      });
      if (!dialog) return { clicked: false, reason: 'no-dialog' };
      const button = Array.from(dialog.querySelectorAll('button, [role="button"]')).find((el) => {
        const rect = el.getBoundingClientRect();
        const label = (el.textContent || '').trim();
        const aria = (el.getAttribute('aria-label') || '').trim();
        return rect.width > 0 && rect.height > 0 && (label === 'Clear' || aria === 'Clear');
      });
      if (!button) {
        return {
          clicked: false,
          reason: 'no-clear-button',
          buttons: Array.from(dialog.querySelectorAll('button, [role="button"]')).map((el) => ({
            text: (el.textContent || '').trim(),
            aria: (el.getAttribute('aria-label') || '').trim(),
            width: el.getBoundingClientRect().width,
            height: el.getBoundingClientRect().height,
          })),
        };
      }
      button.click();
      return { clicked: true };
    })()
  `);
  return clicked;
}

async function watchlistMenuVisible() {
  const result = await evaluate(`
    (function() {
      const menus = Array.from(document.querySelectorAll('[class*="watchlistMenu"], [class*="menuWrap"], [role="menu"]'));
      return menus.some((el) => {
        const rect = el.getBoundingClientRect();
        const text = (el.textContent || '').trim();
        return rect.width > 0 && rect.height > 0 && /Create new list|Upload list|Open list/i.test(text);
      });
    })()
  `);
  return Boolean(result);
}

async function openWatchlistMenu() {
  await dismissWatchlistSearchDialog();
  await pressEscape();
  if (await watchlistMenuVisible()) {
    return;
  }
  const opened = await evaluate(`
    (function() {
      const el = document.querySelector('[data-name="watchlists-button"]');
      if (!el || el.getBoundingClientRect().width <= 0 || el.getBoundingClientRect().height <= 0) {
        return { opened: false };
      }
      const rect = el.getBoundingClientRect();
      for (const type of ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click']) {
        el.dispatchEvent(new MouseEvent(type, {
          bubbles: true,
          cancelable: true,
          view: window,
          clientX: rect.left + rect.width / 2,
          clientY: rect.top + rect.height / 2,
        }));
      }
      return { opened: true };
    })()
  `);
  if (!opened?.opened) {
    throw new SyncError('TradingView watchlist menu button is not available.');
  }
  for (let i = 0; i < 10; i += 1) {
    await sleep(200);
    if (await watchlistMenuVisible()) {
      return;
    }
    if (i === 3) {
      await pressEscape();
      await sleep(150);
      await evaluate(`
        (function() {
          const el = document.querySelector('[data-name="watchlists-button"]');
          if (!el) return false;
          const rect = el.getBoundingClientRect();
          for (const type of ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click']) {
            el.dispatchEvent(new MouseEvent(type, {
              bubbles: true,
              cancelable: true,
              view: window,
              clientX: rect.left + rect.width / 2,
              clientY: rect.top + rect.height / 2,
            }));
          }
          return true;
        })()
      `);
    }
  }
  throw new SyncError('TradingView watchlist menu did not open.');
}

async function selectWatchlist(name) {
  const current = await activeWatchlistName();
  if (current === name) {
    return;
  }
  await openWatchlistMenu();
  if (!(await clickVisibleExactText(name))) {
    throw new SyncError(`Watchlist "${name}" was not found in the TradingView watchlist menu.`);
  }
  for (let i = 0; i < 15; i += 1) {
    await sleep(300);
    if ((await activeWatchlistName()) === name) {
      await sleep(1000);
      return;
    }
  }
  throw new SyncError(`Failed to switch TradingView watchlist to "${name}".`);
}

async function clearActiveWatchlist() {
  const current = await readActiveWatchlistSymbols();
  if (!current.length) {
    return;
  }
  if (await clearDialogVisible()) {
    const confirmed = await confirmClearDialog();
    if (!confirmed?.clicked) {
      throw new SyncError(`TradingView left a Clear list confirmation dialog open, but the Clear button is not clickable. ${JSON.stringify(confirmed || {})}`);
    }
    for (let i = 0; i < 20; i += 1) {
      await sleep(500);
      const state = await readActiveWatchlistSymbols();
      if (!state.length) {
        return;
      }
    }
    throw new SyncError('TradingView did not clear the active watchlist after confirming the existing dialog.');
  }
  await openWatchlistMenu();
  if (!(await clickVisibleExactText('Clear list'))) {
    if (await clearDialogVisible()) {
      const confirmed = await confirmClearDialog();
      if (!confirmed?.clicked) {
        throw new SyncError(`TradingView showed the Clear list confirmation dialog, but the Clear button is not clickable. ${JSON.stringify(confirmed || {})}`);
      }
    } else {
      throw new SyncError('TradingView watchlist menu does not expose a Clear list action.');
    }
  } else {
    await sleep(400);
    if (await clearDialogVisible()) {
      const confirmed = await confirmClearDialog();
      if (!confirmed?.clicked) {
        throw new SyncError(`TradingView did not expose a clickable Clear confirmation button. ${JSON.stringify(confirmed || {})}`);
      }
    } else {
      const state = await readActiveWatchlistSymbols();
      if (!state.length) {
        return;
      }
    }
  }
  for (let i = 0; i < 20; i += 1) {
    await sleep(500);
    const state = await readActiveWatchlistSymbols();
    if (!state.length) {
      return;
    }
  }
  throw new SyncError('TradingView did not clear the active watchlist.');
}

async function addSymbols(symbols) {
  for (const symbol of symbols) {
    await addWatchlist({ symbol });
    await sleep(350);
  }
}

function uploadFilePathFor(name, symbols, sourceFile) {
  const normalized = normalizeSymbols(symbols);
  if (!normalized.length && sourceFile) {
    return path.resolve(sourceFile);
  }

  const dir = path.join(os.tmpdir(), 'algopine-tradingview-watchlist-uploads');
  fs.mkdirSync(dir, { recursive: true });
  const safeName = name.replace(/[^A-Za-z0-9._-]+/g, '_').replace(/^_+|_+$/g, '') || 'watchlist';
  const uploadPath = path.join(dir, `${safeName}.txt`);
  fs.writeFileSync(uploadPath, `${normalized.join('\n')}\n`, 'utf8');
  return uploadPath;
}

async function uploadWatchlistFile(name, symbols, sourceFile) {
  const expected = normalizeSymbols(symbols);
  const uploadPath = uploadFilePathFor(name, expected, sourceFile);
  if (!fs.existsSync(uploadPath)) {
    throw new SyncError(`Watchlist upload file does not exist: ${uploadPath}`);
  }

  await ensureWatchlistPanel();
  await openWatchlistMenu();

  const client = await getClient();
  await client.Page.enable();
  await client.DOM.enable();
  await client.Page.setInterceptFileChooserDialog({ enabled: true });

  const chooserPromise = new Promise((resolve, reject) => {
    const timeout = setTimeout(() => reject(new SyncError('TradingView did not open a file chooser for Upload list.')), 8000);
    client.Page.fileChooserOpened((event) => {
      clearTimeout(timeout);
      resolve(event);
    });
  });

  try {
    const clicked = await clickVisibleAnyText(['Upload list…', 'Upload list...', 'Upload list']);
    if (!clicked) {
      throw new SyncError('TradingView watchlist menu does not expose an Upload list action.');
    }

    const event = await chooserPromise;
    const params = { files: [uploadPath] };
    if (event?.backendNodeId) {
      params.backendNodeId = event.backendNodeId;
    } else {
      const documentNode = await client.DOM.getDocument({ depth: 1, pierce: true });
      const inputNode = await client.DOM.querySelector({
        nodeId: documentNode.root.nodeId,
        selector: 'input[type="file"]',
      });
      if (!inputNode?.nodeId) {
        throw new SyncError('TradingView opened a file chooser without exposing a file input node.');
      }
      params.nodeId = inputNode.nodeId;
    }
    await client.DOM.setFileInputFiles(params);
  } finally {
    try {
      await client.Page.setInterceptFileChooserDialog({ enabled: false });
    } catch {}
  }

  for (let i = 0; i < 30; i += 1) {
    await sleep(500);
    const finalSymbols = await readActiveWatchlistSymbols();
    if (!expected.length) {
      if (finalSymbols.length > 0) {
        return {
          success: true,
          watchlist_name: name,
          count: finalSymbols.length,
          symbols: finalSymbols,
          upload_file: uploadPath,
          mode: 'upload_file',
        };
      }
      continue;
    }
    const { missing, unexpected } = diffSymbols(expected, finalSymbols);
    if (!missing.length && !unexpected.length) {
      return {
        success: true,
        watchlist_name: name,
        count: finalSymbols.length,
        symbols: finalSymbols,
        upload_file: uploadPath,
        mode: 'upload_file',
      };
    }
  }

  const finalSymbols = await readActiveWatchlistSymbols();
  const { missing, unexpected } = diffSymbols(expected, finalSymbols);
  throw new SyncError(
    `TradingView uploaded the watchlist file but readback did not match. Missing: ${missing.join(', ') || 'none'}. Unexpected: ${unexpected.join(', ') || 'none'}. Active watchlist: "${await activeWatchlistName()}". Upload file: ${uploadPath}.`
  );
}

function normalizeRows(rows) {
  return (rows || [])
    .map((row) => (row && typeof row === 'object' ? String(row.symbol || '').trim().toUpperCase() : ''))
    .filter(Boolean);
}

function normalizeSymbols(symbols) {
  const seen = new Set();
  const normalized = [];
  for (const raw of symbols || []) {
    const symbol = String(raw || '').trim().toUpperCase();
    if (!symbol || seen.has(symbol)) continue;
    seen.add(symbol);
    normalized.push(symbol);
  }
  return normalized;
}

function diffSymbols(expected, actual) {
  const expectedSet = new Set(expected);
  const actualSet = new Set(actual);
  return {
    missing: expected.filter((symbol) => !actualSet.has(symbol)),
    unexpected: actual.filter((symbol) => !expectedSet.has(symbol)),
  };
}

async function readActiveWatchlistSymbols() {
  const result = await evaluateAsync(`
    (async function() {
      const container = document.querySelector('[data-name="symbol-list-wrap"]')
        || document.querySelector('[class*="layout__area--right"] [class*="scrollable"]')
        || document.querySelector('[class*="layout__area--right"]');
      if (!container) return [];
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
        await new Promise((resolve) => setTimeout(resolve, 90));
        collect();
      }
      container.scrollTop = 0;
      container.dispatchEvent(new Event('scroll', { bubbles: true }));
      return Array.from(seen);
    })()
  `);
  return Array.isArray(result) ? result.map((item) => String(item).trim().toUpperCase()).filter(Boolean) : [];
}

async function syncOnce(name, symbols) {
  await ensureWatchlistPanel();
  await selectWatchlist(name);
  const expected = normalizeSymbols(symbols);
  let currentSymbols = await readActiveWatchlistSymbols();
  let { missing } = diffSymbols(expected, currentSymbols);

  if (!missing.length) {
    return {
      success: true,
      watchlist_name: name,
      count: currentSymbols.length,
      symbols: currentSymbols,
      mode: 'unchanged',
    };
  }

  const syncMode = 'additive';
  let partial = false;
  let pendingSymbols = [];
  if (missing.length) {
    const chunk = missing.slice(0, MAX_SYMBOL_MUTATIONS_PER_RUN);
    await addSymbols(chunk);
    partial = missing.length > chunk.length;
    pendingSymbols = missing.slice(chunk.length);
  }

  let finalSymbols = await readActiveWatchlistSymbols();
  ({ missing } = diffSymbols(expected, finalSymbols));
  if (!partial && missing.length) {
    const chunk = missing.slice(0, MAX_SYMBOL_MUTATIONS_PER_RUN);
    await addSymbols(chunk);
    finalSymbols = await readActiveWatchlistSymbols();
    ({ missing } = diffSymbols(expected, finalSymbols));
    partial = missing.length > chunk.length;
    pendingSymbols = missing.slice(chunk.length);
  }

  if (partial) {
    return {
      success: true,
      partial: true,
      watchlist_name: name,
      count: finalSymbols.length,
      symbols: finalSymbols,
      pending_count: pendingSymbols.length,
      pending_symbols: pendingSymbols,
      mode: syncMode,
    };
  }

  if (missing.length) {
    throw new SyncError(
      `TradingView watchlist does not contain the requested symbol set. Missing: ${missing.join(', ') || 'none'}. Active watchlist: "${await activeWatchlistName()}".`
    );
  }
  return {
    success: true,
    watchlist_name: name,
    count: finalSymbols.length,
    symbols: finalSymbols,
    mode: syncMode,
  };
}

async function main() {
  const { name, file, symbols } = parseArgs(process.argv);
  try {
    acquireProcessLock();
    const result = file ? await uploadWatchlistFile(name, symbols, file) : await syncOnce(name, symbols);
    console.log(JSON.stringify(result, null, 2));
    await disconnect();
    releaseProcessLock();
    clearTimeout(selfTimeout);
    process.exit(0);
  } catch (error) {
    try {
      await disconnect();
    } catch {}
    releaseProcessLock();
    clearTimeout(selfTimeout);
    console.log(JSON.stringify({ success: false, error: error.message || String(error) }, null, 2));
    process.exit(1);
  }
}

await main();
