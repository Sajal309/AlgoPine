#!/usr/bin/env node

import { execFileSync } from 'node:child_process';
import {
  existsSync,
  mkdirSync,
  readdirSync,
  readFileSync,
  unlinkSync,
  writeFileSync,
} from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  QUADRANT_CONFIG,
  istDate,
  formatISTTimestamp,
  normalizeUnixTime,
  calculateMovePct,
  normalizeEvents,
  pairTrades,
  classifyWinLoss,
  hasRealNetPnlInr,
  hasMfeMaeData,
  buildTradeRow,
  buildStatusRow,
  buildRawReportPayload,
  parseTradeTableText,
  listTradesToEvents,
  mergeListOfTradesMFE,
  writeCsv,
  readJson,
  buildOutputsFromResults,
  buildSummary,
  certifyQuadrantResult,
  buildRunCertification,
  validateStrictRun,
  hashString,
  hashReportPayload,
} from './tv-quadrant-scan-utils.mjs';

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(__dirname, '../..');
const HEALTHCHECK_SCRIPT = '/Users/sajal/Documents/AlgoPine/scripts/tradingview_healthcheck.mjs';
const DEFAULT_CDP_PORT = process.env.ALGOPINE_TRADINGVIEW_DEBUG_PORT || '9222';

const OUTPUT_ROOT = join(REPO_ROOT, 'data', 'tradingview_quadrant_scans');
const TARGET_LOCK_DIR = join(OUTPUT_ROOT, '.target_locks');
const DEFAULT_DATE = new Intl.DateTimeFormat('en-CA', {
  timeZone: 'Asia/Kolkata',
}).format(new Date());

const PANE_SYNC_TIMEOUT_MS = 25000;
const REPORT_READY_TIMEOUT_MS = 20000;
const EMPTY_CONFIRM_TIMEOUT_MS = 6000;
const REPORT_UPDATE_TIMEOUT_MS = Number(process.env.ALGOPINE_TV_REPORT_UPDATE_TIMEOUT_MS || 90000);
const REPORT_UPDATE_POLL_MS = 350;
const PER_SYMBOL_HARD_TIMEOUT_MS = 90000;
const CDP_RECONNECT_MAX_RETRIES = 3;
let selectedCDPTargetId = process.env.ALGOPINE_TRADINGVIEW_TARGET_ID || '';
let selectedCDPPort = process.env.ALGOPINE_TRADINGVIEW_DEBUG_PORT || '';
let acquiredTargetLockPath = '';

const WATCHLIST_CONTAINER_JS = `
function __tvScanWatchlistContainer() {
  var rightArea = document.querySelector('[class*="layout__area--right"]') || document.body;
  var candidates = Array.prototype.slice.call(rightArea.querySelectorAll('*')).filter(function(el) {
    return el && el.querySelectorAll && el.querySelectorAll('[data-symbol-full]').length > 0;
  });
  var best = null;
  var bestScore = -1;
  for (var i = 0; i < candidates.length; i++) {
    var el = candidates[i];
    var rows = el.querySelectorAll('[data-symbol-full]').length;
    var scrollRange = Math.max(0, (el.scrollHeight || 0) - (el.clientHeight || 0));
    var className = String(el.className || '');
    var score = scrollRange * 1000 + rows;
    if (/listContainer/i.test(className)) score += 1000000;
    if (scrollRange > 0) score += 500000;
    if (score > bestScore) {
      best = el;
      bestScore = score;
    }
  }
  return best
    || document.querySelector('[data-name="symbol-list-wrap"]')
    || document.querySelector('[class*="layout__area--right"] [class*="scrollable"]')
    || document.querySelector('[class*="layout__area--right"]');
}
`;

// ─── Utilities ───────────────────────────────────────────────────────────────

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function fail(message) {
  throw new Error(message);
}

function normalizeDateArg(value, label) {
  if (!value) return value;
  const raw = String(value).trim();
  const match = raw.match(/^(\d{4})-(\d{1,2})-(\d{1,2})$/);
  if (!match) fail(`Invalid ${label} "${value}". Use YYYY-MM-DD.`);
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const dt = new Date(Date.UTC(year, month - 1, day));
  if (
    dt.getUTCFullYear() !== year ||
    dt.getUTCMonth() !== month - 1 ||
    dt.getUTCDate() !== day
  ) {
    fail(`Invalid ${label} "${value}". Use a real calendar date.`);
  }
  return `${String(year).padStart(4, '0')}-${String(month).padStart(2, '0')}-${String(day).padStart(2, '0')}`;
}

function normalizeOptionalSymbol(value) {
  return value ? String(value).trim().toUpperCase() : null;
}

function symbolMatchesExpected(actual, expected) {
  const a = normalizeOptionalSymbol(actual);
  const e = normalizeOptionalSymbol(expected);
  if (!a || !e) return false;
  if (a === e) return true;
  if (!e.includes(':')) return a.split(':').pop() === e;
  return false;
}

function validateSymbolBoundaries(symbols, expectedFirstSymbol, expectedLastSymbol) {
  const list = Array.isArray(symbols) ? symbols : [];
  const first = normalizeOptionalSymbol(expectedFirstSymbol);
  const last = normalizeOptionalSymbol(expectedLastSymbol);
  if (first && !symbolMatchesExpected(list[0] || '', first)) {
    return { valid: false, reason: `inventory first symbol ${list[0] || 'N/A'} != expected ${first}` };
  }
  if (last) {
    const lastIndex = list.findIndex((sym) => symbolMatchesExpected(sym, last));
    if (lastIndex < 0) {
      return { valid: false, reason: `inventory expected last symbol ${last} was not collected` };
    }
    if (lastIndex !== list.length - 1) {
      return { valid: false, reason: `inventory collected ${list.length - lastIndex - 1} symbol(s) after expected last ${list[lastIndex]}` };
    }
  }
  return { valid: true, reason: '' };
}

function withTimeout(promise, ms, label) {
  let t;
  const timeout = new Promise((_, reject) => {
    t = setTimeout(() => reject(new Error(`${label} timed out after ${ms}ms`)), ms);
  });
  return Promise.race([promise, timeout]).finally(() => clearTimeout(t));
}

function now() {
  return Date.now();
}

function elapsed(start) {
  return Date.now() - start;
}

function scanDateInRange(dateStr, startDate, endDate) {
  if (!dateStr) return false;
  if (startDate && dateStr < startDate) return false;
  if (endDate && dateStr > endDate) return false;
  return true;
}

function normalizedEventInTargetRange(event, startDate, endDate) {
  if (!event?.time) return false;
  const unixSeconds = normalizeUnixTime(event.time);
  const eventDate = istDate(new Date(unixSeconds * 1000));
  return endDate
    ? scanDateInRange(eventDate, startDate, endDate)
    : (!startDate || eventDate === startDate);
}

function reportEventsOutsideTargetRange(normalizedEvents, startDate, endDate) {
  const timedEvents = (normalizedEvents || []).filter((event) => event?.time);
  if (timedEvents.length === 0) return false;
  return !timedEvents.some((event) => normalizedEventInTargetRange(event, startDate, endDate));
}

function serializeRawEvents(symbol, q, normalizedEvents) {
  return (normalizedEvents || []).map((ne) => ({
    symbol,
    quadrant: q.quadrant,
    pane: q.pane,
    ...ne,
    raw_event: JSON.stringify(ne.raw_event),
  }));
}

function listTradesRawReportPayload(strategyName, listTrades) {
  return {
    studyName: strategyName || '',
    tradeCount: listTrades.length,
    filledOrderCount: 0,
    trades: listTrades.map((trade) => ({
      tn: trade.tradeNumber,
      entryPrice: trade.entryPrice,
      entryTime: trade.entryTimestamp ? trade.entryTimestamp * 1000 : null,
      exitPrice: trade.exitPrice,
      exitTime: trade.exitTimestamp ? trade.exitTimestamp * 1000 : null,
      profitAbs: trade.netPnl,
      profitPct: trade.netPnlPct,
      mfeAbs: trade.favorableExcursion,
      mfePct: trade.favorableExcursionPct,
      maeAbs: trade.adverseExcursion,
      maePct: trade.adverseExcursionPct,
      size: trade.size,
      notional: trade.notional,
      side: String(trade.side || '').toLowerCase(),
      entrySignal: trade.entrySignal,
      exitSignal: trade.exitSignal,
      source: 'list_of_trades',
    })),
    filledOrders: [],
    source: 'list_of_trades',
  };
}

function isProcessAlive(pid) {
  const n = Number(pid);
  if (!Number.isFinite(n) || n <= 0) return false;
  try {
    process.kill(n, 0);
    return true;
  } catch {
    return false;
  }
}

function lockPathForTarget(targetId, port = selectedCDPPort || DEFAULT_CDP_PORT) {
  return join(TARGET_LOCK_DIR, `port_${port}_${targetId}.json`);
}

function releaseTargetLock() {
  if (!acquiredTargetLockPath || !existsSync(acquiredTargetLockPath)) return;
  try {
    const lock = JSON.parse(readFileSync(acquiredTargetLockPath, 'utf8'));
    if (Number(lock.pid) === process.pid) unlinkSync(acquiredTargetLockPath);
  } catch {}
  acquiredTargetLockPath = '';
}

function registerTargetLockCleanup() {
  process.once('exit', releaseTargetLock);
  for (const signal of ['SIGINT', 'SIGTERM']) {
    process.once(signal, () => {
      releaseTargetLock();
      process.exit(signal === 'SIGINT' ? 130 : 143);
    });
  }
}

function readLiveTargetLock(targetId, port = selectedCDPPort || DEFAULT_CDP_PORT) {
  const lockPath = lockPathForTarget(targetId, port);
  if (!existsSync(lockPath)) return null;
  try {
    const lock = JSON.parse(readFileSync(lockPath, 'utf8'));
    if (isProcessAlive(lock.pid)) return { ...lock, lockPath };
  } catch {}
  try { unlinkSync(lockPath); } catch {}
  return null;
}

function acquireTargetLock(targetId, runDir, targetMeta = {}) {
  mkdirSync(TARGET_LOCK_DIR, { recursive: true });
  const port = selectedCDPPort || DEFAULT_CDP_PORT;
  const lockPath = lockPathForTarget(targetId, port);
  const liveLock = readLiveTargetLock(targetId, port);
  if (liveLock) {
    throw new Error(`TradingView target ${targetId} on port ${port} is already locked by pid ${liveLock.pid} (${liveLock.runDir || 'unknown run'}).`);
  }
  writeFileSync(lockPath, JSON.stringify({
    pid: process.pid,
    port,
    targetId,
    runDir,
    createdAt: new Date().toISOString(),
    ...targetMeta,
  }, null, 2) + '\n', { flag: 'wx' });
  acquiredTargetLockPath = lockPath;
}

function chartTargetsFrom(targets) {
  return targets.filter((t) => t.type === 'page' && /tradingview\.com\/chart/i.test(t.url || ''));
}

function isWeekendDate(dateStr) {
  // Parse as IST date (e.g. '2026-05-17') - create in local timezone
  // since the system is in IST, but be explicit about the date components
  const parts = dateStr.split('-');
  if (parts.length !== 3) return null;
  const year = Number(parts[0]);
  const month = Number(parts[1]) - 1; // JS months are 0-indexed
  const day = Number(parts[2]);
  if (Number.isNaN(year) || Number.isNaN(month) || Number.isNaN(day)) return null;
  const d = new Date(year, month, day);
  if (Number.isNaN(d.getTime())) return null;
  const dayOfWeek = d.getDay();
  return dayOfWeek === 0 || dayOfWeek === 6;
}

function isTradingHolidayLikely(dateStr) {
  // Simple heuristics: weekend = non-trading
  const weekend = isWeekendDate(dateStr);
  if (weekend === true) return 'weekend';
  if (weekend === null) return 'invalid_date';
  return null;
}

// ─── CLI Argument Parsing ────────────────────────────────────────────────────

function parseArgs(args) {
  const options = {
    date: null,
    startDate: null,
    endDate: null,
    watchlist: null,
    symbols: null,
    startIndex: 0,
    startSymbol: null,
    limit: null,
    expectedCount: null,
    expectedFirstSymbol: null,
    expectedLastSymbol: null,
    resume: false,
    repair: false,
    noScreenshots: true,
    debugScreenshots: false,
    stayOpen: true,
    noAnalyze: false,
    inrPnlMode: 'direct',
    outputRoot: null,
    runDir: null,
    navigationMode: 'auto',
    singlePane: false,
    paneIndex: 0,
    scanLabel: 'MAIN',
    strategyName: null,
  };

  for (let i = 0; i < args.length; i += 1) {
    const v = args[i];
    if (v === '--date' && args[i + 1]) { options.date = args[i + 1]; i += 1; }
    else if (v === '--start-date' && args[i + 1]) { options.startDate = args[i + 1]; i += 1; }
    else if (v === '--end-date' && args[i + 1]) { options.endDate = args[i + 1]; i += 1; }
    else if (v === '--watchlist' && args[i + 1]) { options.watchlist = args[i + 1]; i += 1; }
    else if (v === '--symbols' && args[i + 1]) { options.symbols = args[i + 1]; i += 1; }
    else if (v === '--start-index' && args[i + 1]) { options.startIndex = Number(args[i + 1]); i += 1; }
    else if (v === '--start-symbol' && args[i + 1]) { options.startSymbol = args[i + 1]; i += 1; }
    else if (v === '--limit' && args[i + 1]) { options.limit = Number(args[i + 1]); i += 1; }
    else if (v === '--expected-count' && args[i + 1]) { options.expectedCount = Number(args[i + 1]); i += 1; }
    else if (v === '--expected-first-symbol' && args[i + 1]) { options.expectedFirstSymbol = args[i + 1]; i += 1; }
    else if (v === '--expected-last-symbol' && args[i + 1]) { options.expectedLastSymbol = args[i + 1]; i += 1; }
    else if (v === '--navigation-mode' && args[i + 1]) { options.navigationMode = args[i + 1]; i += 1; }
    else if (v === '--single-pane') { options.singlePane = true; }
    else if (v === '--pane-index' && args[i + 1]) { options.paneIndex = Number(args[i + 1]); i += 1; }
    else if (v === '--scan-label' && args[i + 1]) { options.scanLabel = args[i + 1]; i += 1; }
    else if ((v === '--strategy-name' || v === '--study-name') && args[i + 1]) { options.strategyName = args[i + 1]; i += 1; }
    else if (v === '--resume') { options.resume = true; }
    else if (v === '--repair') { options.repair = true; }
    else if (v === '--no-screenshots') { options.noScreenshots = true; }
    else if (v === '--debug-screenshots') { options.debugScreenshots = true; }
    else if (v === '--stay-open') { options.stayOpen = true; }
    else if (v === '--no-analyze') { options.noAnalyze = true; }
    else if (v === '--inr-pnl-mode' && args[i + 1]) { options.inrPnlMode = args[i + 1]; i += 1; }
    else if (v === '--output-root' && args[i + 1]) { options.outputRoot = args[i + 1]; i += 1; }
    else if (v === '--run-dir' && args[i + 1]) { options.runDir = args[i + 1]; i += 1; }
  }

  if (!options.watchlist && !options.symbols && !options.resume && !options.runDir) {
    fail('Either --watchlist, --symbols, --resume, or --run-dir is required.');
  }

  options.date = normalizeDateArg(options.date, '--date');
  options.startDate = normalizeDateArg(options.startDate, '--start-date');
  options.endDate = normalizeDateArg(options.endDate, '--end-date');
  options.expectedFirstSymbol = normalizeOptionalSymbol(options.expectedFirstSymbol);
  options.expectedLastSymbol = normalizeOptionalSymbol(options.expectedLastSymbol);

  if (options.startDate && options.endDate && options.startDate > options.endDate) {
    fail(`Invalid date range: --start-date ${options.startDate} is after --end-date ${options.endDate}.`);
  }

  const ALLOWED_MODES = new Set(['auto', 'symbol-api', 'row']);
  if (!ALLOWED_MODES.has(options.navigationMode)) {
    fail(`Invalid --navigation-mode "${options.navigationMode}". Allowed: auto, symbol-api, row`);
  }

  const ALLOWED_INR_PNL_MODES = new Set(['direct', 'table', 'skip']);
  if (!ALLOWED_INR_PNL_MODES.has(options.inrPnlMode)) {
    fail(`Invalid --inr-pnl-mode "${options.inrPnlMode}". Allowed: direct, table, skip`);
  }

  return options;
}

// ─── Healthcheck ─────────────────────────────────────────────────────────────

async function runHealthcheck() {
  try {
    const out = execFileSync('node', [HEALTHCHECK_SCRIPT], {
      encoding: 'utf8',
      maxBuffer: 10 * 1024 * 1024,
      timeout: 30000,
      env: {
        ...process.env,
        ALGOPINE_TRADINGVIEW_DEBUG_PORT: String(selectedCDPPort || DEFAULT_CDP_PORT),
        ALGOPINE_TRADINGVIEW_TARGET_ID: selectedCDPTargetId || '',
      },
    });
    return JSON.parse(out);
  } catch (error) {
    return { success: false, status: 'stopped', reason: 'healthcheck_failed', detail: error.message };
  }
}

async function runHealthcheckRepair() {
  try {
    const out = execFileSync('node', [HEALTHCHECK_SCRIPT, '--repair'], {
      encoding: 'utf8',
      maxBuffer: 10 * 1024 * 1024,
      timeout: 180000,
      env: {
        ...process.env,
        ALGOPINE_TRADINGVIEW_DEBUG_PORT: String(selectedCDPPort || DEFAULT_CDP_PORT),
        ALGOPINE_TRADINGVIEW_TARGET_ID: selectedCDPTargetId || '',
      },
    });
    return JSON.parse(out);
  } catch (error) {
    return { success: false, status: 'stopped', reason: 'repair_failed', detail: error.message };
  }
}

// ─── CDP Connection ──────────────────────────────────────────────────────────

async function cdping(url, timeoutMs = 3000) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const resp = await fetch(url, { signal: controller.signal });
    return resp.json();
  } finally {
    clearTimeout(timeout);
  }
}

function importCDP() {
  return import('file:///Users/sajal/tradingview-mcp-jackson/node_modules/chrome-remote-interface/index.js');
}

function candidateCDPPorts() {
  const explicitPorts = process.env.ALGOPINE_TRADINGVIEW_DEBUG_PORTS || '';
  const ports = explicitPorts
    ? explicitPorts.split(',').map((p) => p.trim()).filter(Boolean)
    : selectedCDPPort
      ? [String(selectedCDPPort)]
      : Array.from({ length: 12 }, (_, i) => String(9222 + i));
  if (!ports.includes(String(DEFAULT_CDP_PORT))) ports.unshift(String(DEFAULT_CDP_PORT));
  return Array.from(new Set(ports));
}

async function listTargetsOnPort(port, timeoutMs = 900) {
  return await cdping(`http://127.0.0.1:${port}/json/list`, timeoutMs);
}

async function inspectTargetSummary(targetId, port = selectedCDPPort || DEFAULT_CDP_PORT) {
  const CDP = (await importCDP()).default;
  const client = await CDP({ host: '127.0.0.1', port: Number(port), target: targetId });
  try {
    await client.Runtime.enable();
    const result = await client.Runtime.evaluate({
      returnByValue: true,
      expression: `
        (() => {
          const widgets = window.TradingViewApi?._chartWidgetCollection?.getAll?.() || [];
          const studyNames = [];
          const panes = widgets.map((w, index) => {
            let symbol = '';
            let resolution = '';
            try { symbol = w.model().mainSeries().symbol(); } catch {}
            try { resolution = w.model().mainSeries().interval(); } catch {}
            try {
              const sources = w.model().dataSources();
              for (let i = 0; i < sources.length; i++) {
                const name = sources[i]?.name ? sources[i].name() : '';
                if (name) studyNames.push(String(name));
              }
            } catch {}
            return { index, symbol, resolution };
          });
          const rightArea = document.querySelector('[class*="layout__area--right"]');
          const addButton = document.querySelector('[data-name="add-symbol-button"]');
          const watchlistButton = document.querySelector('[data-name="watchlists-button"], [data-name="base-watchlist-widget-button"]');
          return {
            title: document.title,
            href: location.href,
            paneCount: panes.length,
            panes,
            studyNames: Array.from(new Set(studyNames)),
            studyText: studyNames.join(' | '),
            hasWidgetbar: !!window.widgetbar,
            hasWatchlistButton: !!watchlistButton,
            hasAddSymbolButton: !!addButton,
            rightAreaWidth: rightArea ? rightArea.getBoundingClientRect().width : 0,
          };
        })()
      `,
    });
    return result.result?.value || {};
  } finally {
    await client.close();
  }
}

function tokensFromScanLabel(label) {
  const text = String(label || '').toLowerCase();
  if (!text || text === 'main') return [];
  return text.split(/[^a-z0-9]+/).filter((t) => t && !['q1', 'q2', 'q3', 'q4'].includes(t));
}

function targetScore(summary, selection = {}) {
  const expectedPaneCount = selection.expectedPaneCount || 0;
  if (expectedPaneCount && (summary?.paneCount || 0) < expectedPaneCount) {
    return { ok: false, score: 0, reason: `pane_count_${summary?.paneCount || 0}_lt_${expectedPaneCount}` };
  }

  const requiredTokens = tokensFromScanLabel(selection.scanLabel);
  const studyText = String(summary?.studyText || summary?.studyNames?.join(' ') || '').toLowerCase();
  const missingTokens = requiredTokens.filter((token) => !studyText.includes(token));
  if (missingTokens.length > 0) {
    return { ok: false, score: 0, reason: `missing_study_tokens:${missingTokens.join(',')}` };
  }

  if (selection.requireWatchlist && !summary?.hasWidgetbar && !summary?.hasWatchlistButton && !summary?.hasAddSymbolButton) {
    return { ok: false, score: 0, reason: 'no_watchlist_ui' };
  }

  let score = 0;
  score += requiredTokens.length ? 100 : 0;
  score += summary?.hasAddSymbolButton ? 25 : 0;
  score += summary?.hasWatchlistButton ? 15 : 0;
  score += summary?.hasWidgetbar ? 10 : 0;
  score += Math.min(10, Number(summary?.paneCount || 0));
  return { ok: true, score, reason: '' };
}

async function selectCDPTargetForRun(runDir, selection = {}) {
  const ports = candidateCDPPorts();
  const candidates = [];
  const reachablePorts = [];

  for (const port of ports) {
    let targets;
    try {
      targets = await listTargetsOnPort(port);
      reachablePorts.push(port);
    } catch {
      continue;
    }

    const charts = chartTargetsFrom(targets);
    if (selectedCDPTargetId) {
      const target = charts.find((t) => t.id === selectedCDPTargetId);
      if (!target) continue;
      selectedCDPPort = String(port);
      process.env.ALGOPINE_TRADINGVIEW_DEBUG_PORT = selectedCDPPort;
      const summary = await inspectTargetSummary(selectedCDPTargetId, selectedCDPPort).catch(() => ({}));
      const compatibility = targetScore(summary, selection);
      if (!compatibility.ok) {
        console.error(`[target] warning: explicit target compatibility check failed (${compatibility.reason}); continuing because target was explicit`);
      }
      acquireTargetLock(selectedCDPTargetId, runDir, { mode: 'explicit', summary });
      process.env.ALGOPINE_TRADINGVIEW_TARGET_ID = selectedCDPTargetId;
      console.error(`[target] using explicit TradingView target ${selectedCDPTargetId} on port ${selectedCDPPort} (${summary.panes?.[0]?.symbol || 'unknown'})`);
      return { id: selectedCDPTargetId, port: selectedCDPPort, mode: 'explicit', summary };
    }

    for (const target of charts) {
      const liveLock = readLiveTargetLock(target.id, port);
      if (liveLock) {
        console.error(`[target] skipping locked TradingView target ${target.id} on port ${port} (pid ${liveLock.pid})`);
        continue;
      }
      const summary = await inspectTargetSummary(target.id, port).catch(() => ({}));
      const compatibility = targetScore(summary, selection);
      if (!compatibility.ok) {
        console.error(`[target] skipping incompatible TradingView target ${target.id} on port ${port} (${compatibility.reason})`);
        continue;
      }
      candidates.push({ port: String(port), target, summary, score: compatibility.score });
    }
  }

  if (selectedCDPTargetId) {
    fail(`Requested TradingView target ${selectedCDPTargetId} is not available on scanned CDP ports: ${ports.join(', ')}`);
  }
  if (!candidates.length) {
    if (!reachablePorts.length) fail(`No TradingView CDP ports reachable. Scanned: ${ports.join(', ')}`);
    fail(`All TradingView chart targets are locked or unavailable on reachable CDP ports: ${reachablePorts.join(', ')}`);
  }

  candidates.sort((a, b) => b.score - a.score);
  while (candidates.length > 0) {
    const chosen = candidates.shift();
    selectedCDPPort = chosen.port;
    selectedCDPTargetId = chosen.target.id;
    process.env.ALGOPINE_TRADINGVIEW_DEBUG_PORT = selectedCDPPort;
    process.env.ALGOPINE_TRADINGVIEW_TARGET_ID = selectedCDPTargetId;
    try {
      acquireTargetLock(selectedCDPTargetId, runDir, { mode: 'auto', summary: chosen.summary });
      console.error(`[target] auto-selected TradingView target ${selectedCDPTargetId} on port ${selectedCDPPort} (${chosen.summary.panes?.[0]?.symbol || 'unknown'})`);
      return { id: selectedCDPTargetId, port: selectedCDPPort, mode: 'auto', summary: chosen.summary };
    } catch (error) {
      console.error(`[target] candidate lock failed for ${selectedCDPTargetId} on port ${selectedCDPPort}: ${error.message}`);
    }
  }

  fail(`All TradingView chart targets became locked during selection on reachable CDP ports: ${reachablePorts.join(', ')}`);
}

async function getCDPClient() {
  const CDP = (await importCDP()).default;
  const port = selectedCDPPort || DEFAULT_CDP_PORT;
  const targets = await cdping(`http://127.0.0.1:${port}/json/list`);
  const activeTargetId = selectedCDPTargetId || process.env.ALGOPINE_TRADINGVIEW_TARGET_ID || '';
  const chart = activeTargetId
    ? targets.find((t) => t.id === activeTargetId && t.type === 'page' && /tradingview\.com\/chart/i.test(t.url || ''))
    : targets.find((t) => t.type === 'page' && /tradingview\.com\/chart/i.test(t.url || ''));
  if (!chart) {
    throw new Error(activeTargetId
      ? `TradingView chart target ${activeTargetId} is not available via CDP port ${port}.`
      : 'No TradingView chart target available via CDP.');
  }
  const client = await CDP({ host: '127.0.0.1', port: Number(port), target: chart.id });
  await client.Runtime.enable();
  await client.Page.enable();
  return client;
}

async function closeCDPClient(client) {
  try { await client.close(); } catch {}
}

async function cdpEvaluate(client, expression, opts = {}) {
  const result = await client.Runtime.evaluate({
    expression,
    returnByValue: true,
    ...opts,
  });
  if (result.exceptionDetails) {
    throw new Error(
      result.exceptionDetails.exception?.description ||
      result.exceptionDetails.text ||
      'CDP evaluation error',
    );
  }
  return result.result?.value;
}

// ─── Layout Verification ─────────────────────────────────────────────────────

async function verifyLayout(client, expectedPaneCount = 4) {
  const layout = await cdpEvaluate(client, `
    (function() {
      var cwc = window.TradingViewApi && window.TradingViewApi._chartWidgetCollection;
      if (!cwc) return { error: 'no_chart_collection', panes: null, layout: null };
      var layoutType = cwc._layoutType;
      if (typeof layoutType === 'object' && layoutType && typeof layoutType.value === 'function') {
        layoutType = layoutType.value();
      }
      var count = cwc.inlineChartsCount;
      if (typeof count === 'object' && count && typeof count.value === 'function') {
        count = count.value();
      }
      var all = cwc.getAll();
      var panes = [];
      for (var i = 0; i < all.length; i++) {
        try {
          var model = all[i].model ? all[i].model() : null;
          var mainSeries = model ? model.mainSeries() : null;
          panes.push({
            index: i,
            symbol: mainSeries ? mainSeries.symbol() : 'unknown',
            resolution: mainSeries ? mainSeries.interval() : null,
          });
        } catch(e) { panes.push({ index: i, error: e.message }); }
      }
      return {
        layout: layoutType,
        chart_count: count,
        panes: panes,
      };
    })()
  `);

  if (layout?.error) {
    return { valid: false, reason: layout.error, ...layout };
  }

  const expectedCount = (layout?.chart_count || 0);
  if (expectedPaneCount === 4 && layout?.layout !== '4' && expectedCount !== 4) {
    return {
      valid: false,
      reason: `Expected 4-pane (2x2) layout, got layout=${layout?.layout} charts=${layout?.chart_count}`,
      ...layout,
    };
  }

  if ((layout?.panes || []).length < expectedPaneCount) {
    return {
      valid: false,
      reason: `Expected at least ${expectedPaneCount} pane(s), got ${(layout?.panes || []).length}`,
      ...layout,
    };
  }

  return { valid: true, ...layout };
}

// ─── Watchlist Operations ────────────────────────────────────────────────────

async function _focusWatchlistContainer(client) {
  await cdpEvaluate(client, `
    (function() {
      ${WATCHLIST_CONTAINER_JS}
      var container = __tvScanWatchlistContainer();
      if (!container) return false;
      if (!container.hasAttribute('tabindex')) container.setAttribute('tabindex', '0');
      container.focus();
      var rect = container.getBoundingClientRect();
      var x = rect.left + Math.min(rect.width / 2, 24);
      var y = rect.top + Math.min(rect.height / 2, 24);
      ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click'].forEach(function(type) {
        container.dispatchEvent(new MouseEvent(type, {
          bubbles: true,
          cancelable: true,
          view: window,
          clientX: x,
          clientY: y,
        }));
      });
      return true;
    })()
  `);
}

async function _dispatchWatchlistKey(client, key, code, windowsVirtualKeyCode) {
  await client.Input.dispatchKeyEvent({ type: 'keyDown', key, code, windowsVirtualKeyCode });
  await client.Input.dispatchKeyEvent({ type: 'keyUp', key, code, windowsVirtualKeyCode });
}

async function _readWatchlistWindowSnapshot(client) {
  return await cdpEvaluate(client, `
    (function() {
      ${WATCHLIST_CONTAINER_JS}
      var container = __tvScanWatchlistContainer();
      if (!container) return { ok: false, reason: 'no_container' };
      var rows = container.querySelectorAll('[data-symbol-full]');
      var syms = [];
      for (var i = 0; i < rows.length; i++) {
        syms.push((rows[i].getAttribute('data-symbol-full') || '').trim().toUpperCase());
      }
      return {
        ok: true,
        symbols: syms,
        rowCount: syms.length,
        scrollTop: container.scrollTop,
        scrollHeight: container.scrollHeight,
        clientHeight: container.clientHeight,
        scrollRange: Math.max(0, container.scrollHeight - container.clientHeight),
        atStart: container.scrollTop <= 2,
        atEnd: container.scrollHeight > container.clientHeight
          ? (container.scrollTop + container.clientHeight >= container.scrollHeight - 3)
          : syms.length > 0,
        containerClass: String(container.className || ''),
        first: syms[0] || '',
        last: syms[syms.length - 1] || '',
      };
    })()
  `);
}

function _watchlistWindowChanged(before, after) {
  if (!before || !after) return false;
  return before.first !== after.first || before.last !== after.last || before.rowCount !== after.rowCount;
}

async function _activateRenderedWatchlistRow(client, rowIndex) {
  const clickInfo = await _doubleClickRow(client, rowIndex, null);
  if (!clickInfo?.clicked) {
    return { activated: false, reason: clickInfo?.reason || 'row_not_clickable' };
  }
  const { x, y, symbol } = clickInfo;
  await client.Input.dispatchMouseEvent({ type: 'mousePressed', x, y, button: 'left', clickCount: 1 });
  await client.Input.dispatchMouseEvent({ type: 'mouseReleased', x, y, button: 'left', clickCount: 1 });
  await sleep(80);
  await client.Input.dispatchMouseEvent({ type: 'mousePressed', x, y, button: 'left', clickCount: 2 });
  await client.Input.dispatchMouseEvent({ type: 'mouseReleased', x, y, button: 'left', clickCount: 2 });
  await sleep(1200);
  const activeSymbol = await getActiveWatchlistSymbol(client);
  return { activated: activeSymbol === symbol, targetSymbol: symbol, activeSymbol, reason: activeSymbol === symbol ? '' : 'active_symbol_not_updated' };
}

async function _dispatchWatchlistWheel(client, deltaY) {
  await cdpEvaluate(client, `
    (function() {
      ${WATCHLIST_CONTAINER_JS}
      var container = __tvScanWatchlistContainer();
      if (!container) return false;
      var rect = container.getBoundingClientRect();
      container.dispatchEvent(new WheelEvent('wheel', {
        bubbles: true,
        cancelable: true,
        view: window,
        clientX: rect.left + Math.min(rect.width / 2, 24),
        clientY: rect.top + Math.min(rect.height / 2, 24),
        deltaY: ${deltaY},
      }));
      return true;
    })()
  `);
}

async function _scrollWatchlistContainerPage(client, pageFactor = 0.85) {
  return await cdpEvaluate(client, `
    (function() {
      ${WATCHLIST_CONTAINER_JS}
      var container = __tvScanWatchlistContainer();
      if (!container) return { ok: false, reason: 'no_container' };
      var before = container.scrollTop || 0;
      var delta = Math.max(160, Math.floor((container.clientHeight || 800) * ${pageFactor}));
      container.scrollTop = Math.min(container.scrollHeight, before + delta);
      container.dispatchEvent(new Event('scroll', { bubbles: true }));
      return {
        ok: true,
        before: before,
        after: container.scrollTop || 0,
        scrollHeight: container.scrollHeight || 0,
        clientHeight: container.clientHeight || 0,
      };
    })()
  `);
}

async function _advanceInventoryWindow(client, before) {
  const activeBefore = await getActiveWatchlistSymbol(client);
  await _focusWatchlistContainer(client);
  let activation = { activated: false, reason: 'not_attempted', targetSymbol: before?.last || '', activeSymbol: activeBefore || '' };
  if (before?.rowCount > 0) {
    activation = await _activateRenderedWatchlistRow(client, before.rowCount - 1);
  }

  const scrollResult = await _scrollWatchlistContainerPage(client);
  await sleep(1200);
  const scrollSnapshot = await _readWatchlistWindowSnapshot(client);
  const activeAfterScroll = await getActiveWatchlistSymbol(client);
  const scrollWindowChanged = scrollSnapshot?.ok ? _watchlistWindowChanged(before, scrollSnapshot) : false;
  const scrollActiveChanged = !!(activeAfterScroll && activeAfterScroll !== activeBefore);
  if (scrollSnapshot?.ok && (scrollWindowChanged || scrollActiveChanged)) {
    return {
      method: 'scrollTop_page',
      windowChanged: scrollWindowChanged,
      activeChanged: scrollActiveChanged,
      activeBefore,
      activeAfter: activeAfterScroll,
      activation,
      snapshot: scrollSnapshot,
      scrollResult,
    };
  }

  await _dispatchWatchlistKey(client, 'PageDown', 'PageDown', 34);
  await sleep(1200);
  const pageDownSnapshot = await _readWatchlistWindowSnapshot(client);
  const activeAfterPageDown = await getActiveWatchlistSymbol(client);
  const pageDownWindowChanged = pageDownSnapshot?.ok ? _watchlistWindowChanged(before, pageDownSnapshot) : false;
  const pageDownActiveChanged = !!(activeAfterPageDown && activeAfterPageDown !== activeBefore);
  if (pageDownSnapshot?.ok && (pageDownWindowChanged || pageDownActiveChanged)) {
    return {
      method: 'PageDown',
      windowChanged: pageDownWindowChanged,
      activeChanged: pageDownActiveChanged,
      activeBefore,
      activeAfter: activeAfterPageDown,
      activation,
      snapshot: pageDownSnapshot,
    };
  }

  const shiftResult = await _shiftWatchlistWindowForward(client);
  await sleep(1200);
  const shiftedSnapshot = await _readWatchlistWindowSnapshot(client);
  const activeAfterShift = await getActiveWatchlistSymbol(client);
  const shiftWindowChanged = shiftedSnapshot?.ok ? _watchlistWindowChanged(before, shiftedSnapshot) : false;
  const shiftActiveChanged = !!(activeAfterShift && activeAfterShift !== activeBefore);
  if (shiftedSnapshot?.ok && (shiftWindowChanged || shiftActiveChanged)) {
    return {
      method: shiftResult?.shifted ? 'ArrowDown_from_last_row' : 'ArrowDown_from_last_row_active_only',
      windowChanged: shiftWindowChanged,
      activeChanged: shiftActiveChanged,
      activeBefore,
      activeAfter: activeAfterShift,
      activation,
      snapshot: shiftedSnapshot,
      shiftResult,
    };
  }

  await _focusWatchlistContainer(client);
  for (let i = 0; i < 5; i += 1) {
    await _dispatchWatchlistKey(client, 'ArrowDown', 'ArrowDown', 40);
    await sleep(150);
  }
  await sleep(800);
  const arrowBatchSnapshot = await _readWatchlistWindowSnapshot(client);
  const activeAfterBatch = await getActiveWatchlistSymbol(client);
  const arrowBatchWindowChanged = arrowBatchSnapshot?.ok ? _watchlistWindowChanged(before, arrowBatchSnapshot) : false;
  const arrowBatchActiveChanged = !!(activeAfterBatch && activeAfterBatch !== activeBefore);
  if (arrowBatchSnapshot?.ok && (arrowBatchWindowChanged || arrowBatchActiveChanged)) {
    return {
      method: 'ArrowDown_x5',
      windowChanged: arrowBatchWindowChanged,
      activeChanged: arrowBatchActiveChanged,
      activeBefore,
      activeAfter: activeAfterBatch,
      activation,
      snapshot: arrowBatchSnapshot,
    };
  }

  await cdpEvaluate(client, `
    (function() {
      ${WATCHLIST_CONTAINER_JS}
      var container = __tvScanWatchlistContainer();
      if (!container) return false;
      var rows = container.querySelectorAll('[data-symbol-full]');
      if (!rows.length) return false;
      rows[rows.length - 1].scrollIntoView({ block: 'end' });
      return true;
    })()
  `);
  await sleep(300);
  await _dispatchWatchlistKey(client, 'ArrowDown', 'ArrowDown', 40);
  await sleep(1000);
  const scrollIntoViewSnapshot = await _readWatchlistWindowSnapshot(client);
  const activeAfterScrollIntoView = await getActiveWatchlistSymbol(client);
  const scrollIntoViewWindowChanged = scrollIntoViewSnapshot?.ok ? _watchlistWindowChanged(before, scrollIntoViewSnapshot) : false;
  const scrollIntoViewActiveChanged = !!(activeAfterScrollIntoView && activeAfterScrollIntoView !== activeBefore);
  if (scrollIntoViewSnapshot?.ok && (scrollIntoViewWindowChanged || scrollIntoViewActiveChanged)) {
    return {
      method: 'scrollIntoView_then_ArrowDown',
      windowChanged: scrollIntoViewWindowChanged,
      activeChanged: scrollIntoViewActiveChanged,
      activeBefore,
      activeAfter: activeAfterScrollIntoView,
      activation,
      snapshot: scrollIntoViewSnapshot,
    };
  }

  await _focusWatchlistContainer(client);
  await _dispatchWatchlistWheel(client, 900);
  await sleep(1000);
  const wheelSnapshot = await _readWatchlistWindowSnapshot(client);
  const activeAfterWheel = await getActiveWatchlistSymbol(client);
  const wheelWindowChanged = wheelSnapshot?.ok ? _watchlistWindowChanged(before, wheelSnapshot) : false;
  const wheelActiveChanged = !!(activeAfterWheel && activeAfterWheel !== activeBefore);
  return {
    method: wheelWindowChanged || wheelActiveChanged ? 'wheel' : (shiftResult?.shifted ? 'ArrowDown_from_last_row' : 'stuck'),
    windowChanged: wheelWindowChanged,
    activeChanged: wheelActiveChanged,
    activeBefore,
    activeAfter: activeAfterWheel,
    activation,
    snapshot: wheelSnapshot?.ok ? wheelSnapshot : shiftedSnapshot,
    shiftResult,
  };
}

async function inventoryWatchlistSymbols(client, expectedCount, runDir, options = {}) {
  const expectedWatchlistName = options.expectedWatchlistName || '';
  const expectedFirstSymbol = normalizeOptionalSymbol(options.expectedFirstSymbol);
  const expectedLastSymbol = normalizeOptionalSymbol(options.expectedLastSymbol);
  console.error(`[inventory] scanning watchlist symbols via rendered-window advancement...`);
  const symbols = [];
  const seen = new Set();
  let stuckCount = 0;
  const MAX_STUCK_WINDOWS = 3;
  let totalPasses = 0;
  let firstSymbol = null;
  let lastSymbol = null;
  const windowSnapshots = [];
  let previousSnapshot = null;
  let stopReason = 'unknown';
  let watchlistChanged = false;
  let currentWatchlistName = '';

  await _focusWatchlistContainer(client);
  await cdpEvaluate(client, `
    (function() {
      ${WATCHLIST_CONTAINER_JS}
      var container = __tvScanWatchlistContainer();
      if (container) container.scrollTop = 0;
    })()
  `);
  for (let i = 0; i < 3; i += 1) {
    try {
      await _dispatchWatchlistKey(client, 'Home', 'Home', 36);
      await sleep(250);
    } catch {}
  }
  await sleep(1200);

  while (true) {
    totalPasses += 1;
    if (expectedWatchlistName) {
      currentWatchlistName = await readCurrentWatchlistName(client);
      if (currentWatchlistName && currentWatchlistName !== expectedWatchlistName) {
        watchlistChanged = true;
        stopReason = 'watchlist_changed_during_inventory';
        console.error(`[inventory] FAIL: watchlist changed from "${expectedWatchlistName}" to "${currentWatchlistName}"`);
        break;
      }
    }
    const snapshot = await _readWatchlistWindowSnapshot(client);

    if (!snapshot?.ok) {
      console.error(`[inventory] failed to read watchlist DOM: ${snapshot?.reason}`);
      stopReason = `read_failed:${snapshot?.reason || 'unknown'}`;
      break;
    }

    windowSnapshots.push(snapshot);
    let newCount = 0;
    for (const sym of snapshot.symbols) {
      if (!seen.has(sym)) {
        seen.add(sym);
        symbols.push(sym);
        newCount += 1;
      }
    }

    if (firstSymbol === null) firstSymbol = snapshot.first;
    lastSymbol = snapshot.last;

    console.error(`[inventory] pass ${totalPasses}: ${snapshot.rowCount} rows rendered, ${newCount} new, ${symbols.length} total unique (${snapshot.first}..${snapshot.last})`);

    if (expectedCount && symbols.length === expectedCount) {
      stopReason = 'expected_count_reached';
      windowSnapshots.push({
        pass: totalPasses,
        first: snapshot.first,
        last: snapshot.last,
        rowCount: snapshot.rowCount,
        newCount,
        totalUnique: symbols.length,
        advanceMethod: 'complete',
        windowChanged: previousSnapshot ? _watchlistWindowChanged(previousSnapshot, snapshot) : true,
        activeSymbol: await getActiveWatchlistSymbol(client),
      });
      break;
    }

    if (
      !expectedCount &&
      expectedLastSymbol &&
      snapshot.atEnd &&
      symbolMatchesExpected(snapshot.last, expectedLastSymbol)
    ) {
      stopReason = 'expected_last_end_reached';
      windowSnapshots.push({
        pass: totalPasses,
        first: snapshot.first,
        last: snapshot.last,
        rowCount: snapshot.rowCount,
        newCount,
        totalUnique: symbols.length,
        advanceMethod: 'expected_last_end',
        windowChanged: previousSnapshot ? _watchlistWindowChanged(previousSnapshot, snapshot) : true,
        activeSymbol: await getActiveWatchlistSymbol(client),
      });
      break;
    }

    if (newCount === 0) {
      stuckCount += 1;
      console.error(`[inventory] no new symbols (stuck count ${stuckCount}/${MAX_STUCK_WINDOWS})`);
      if (stuckCount >= MAX_STUCK_WINDOWS) {
        stopReason = snapshot.atEnd
          ? 'end_reached'
          : (expectedCount ? 'inventory_stuck_before_end' : 'stable_window_exhausted');
        console.error(`[inventory] ${MAX_STUCK_WINDOWS} consecutive stuck windows, stopping (${stopReason})`);
        break;
      }
    } else {
      stuckCount = 0;
    }

    const advance = await _advanceInventoryWindow(client, snapshot);
    windowSnapshots.push({
      pass: totalPasses,
      first: snapshot.first,
      last: snapshot.last,
      rowCount: snapshot.rowCount,
      newCount,
      totalUnique: symbols.length,
      advanceMethod: advance.method,
      windowChanged: !!advance.windowChanged,
      activeBefore: advance.activeBefore || '',
      activeAfter: advance.activeAfter || '',
      activeChanged: !!advance.activeChanged,
      activation: advance.activation || null,
    });
    previousSnapshot = advance.snapshot?.ok ? advance.snapshot : snapshot;
    if (!advance.windowChanged) {
      console.error(`[inventory] rendered window did not change after ${advance.method}`);
    }

    // Safety: don't run forever
    if (totalPasses > 100) {
      console.error(`[inventory] reached pass limit (100), stopping`);
      stopReason = 'pass_limit';
      break;
    }
  }

  const expectedFirstMismatch = expectedFirstSymbol
    ? !symbolMatchesExpected(symbols[0] || '', expectedFirstSymbol)
    : false;
  const expectedLastIndex = expectedLastSymbol
    ? symbols.findIndex((sym) => symbolMatchesExpected(sym, expectedLastSymbol))
    : -1;
  const expectedLastMissing = !!expectedLastSymbol && expectedLastIndex < 0;
  const symbolsAfterExpectedLast = !!expectedLastSymbol && expectedLastIndex >= 0 && expectedLastIndex !== symbols.length - 1;
  const boundaryFailure = watchlistChanged || expectedFirstMismatch || expectedLastMissing || symbolsAfterExpectedLast;

  const baseComplete = expectedCount
    ? symbols.length === expectedCount
    : symbols.length > 0 && ['end_reached', 'stable_window_exhausted', 'expected_last_end_reached'].includes(stopReason);
  const complete = baseComplete && !boundaryFailure;
  let failureReason = '';
  if (!complete) {
    if (watchlistChanged) {
      failureReason = `watchlist changed during inventory: expected "${expectedWatchlistName}", found "${currentWatchlistName || 'unknown'}"`;
    } else if (expectedFirstMismatch) {
      failureReason = `inventory first symbol ${symbols[0] || 'N/A'} != expected ${expectedFirstSymbol}`;
    } else if (expectedLastMissing) {
      failureReason = `inventory expected last symbol ${expectedLastSymbol} was not collected`;
    } else if (symbolsAfterExpectedLast) {
      failureReason = `inventory collected ${symbols.length - expectedLastIndex - 1} symbol(s) after expected last ${symbols[expectedLastIndex]}`;
    } else if (expectedCount) {
      failureReason = `inventory count ${symbols.length} != expected ${expectedCount}`;
    } else {
      failureReason = `inventory did not prove end-of-list (${stopReason}); collected ${symbols.length} symbols`;
    }
  }
  console.error(`[inventory] collected ${symbols.length} unique symbols (${totalPasses} passes, ${windowSnapshots.length} windows)`);

  if (!complete) {
    console.error(`[inventory] FAIL: ${failureReason}`);
  } else {
    const symbolsPath = join(runDir, 'watchlist_symbols.txt');
    writeFileSync(symbolsPath, symbols.join('\n') + '\n');
    console.error(`[inventory] wrote ${symbols.length} symbols to watchlist_symbols.txt`);
  }

  return {
    symbols,
    count: symbols.length,
    passes: totalPasses,
    windows: windowSnapshots,
    firstSymbol,
    lastSymbol,
    expectedCount,
    expectedFirstSymbol,
    expectedLastSymbol,
    expectedLastIndex,
    symbolsAfterExpectedLast,
    expectedWatchlistName,
    currentWatchlistName,
    stopReason,
    complete,
    failureReason,
  };
}

async function openWatchlistPanel(client) {
  const result = await cdpEvaluate(client, `
    (function() {
      var wb = window.widgetbar;
      if (!wb) return { ready: false, reason: 'no-widgetbar' };
      var rightArea = document.querySelector('[class*="layout__area--right"]');
      var areaWidth = rightArea ? rightArea.getBoundingClientRect().width : 0;
      var addButton = document.querySelector('[data-name="add-symbol-button"]');
      var addWidth = addButton ? addButton.getBoundingClientRect().width : 0;
      return {
        ready: !!(wb && areaWidth > 200 && addWidth > 20),
        areaWidth: areaWidth,
        addWidth: addWidth,
      };
    })()
  `);

  if (result?.ready) return;

  for (let attempt = 0; attempt < 10; attempt += 1) {
    await cdpEvaluate(client, `
      (function() {
        var buttons = [
          document.querySelector('[data-name="base-watchlist-widget-button"]'),
          document.querySelector('[data-name="watchlists-button"]')
        ].filter(Boolean);
        for (var i = 0; i < buttons.length; i++) {
          try { buttons[i].click(); } catch(e) {}
        }
      })()
    `);
    await sleep(250);

    await cdpEvaluate(client, `
      (function() {
        var wb = window.widgetbar;
        if (!wb) return;
        var layout = wb.layout;
        if (!layout) return;
        if (layout.canOpen && layout.canOpen()) {
          try { layout.setMinimizedState(false); } catch(e) {}
          try { layout.requestWidth(360); } catch(e) {}
          try { layout.syncWidth(); } catch(e) {}
        }
      })()
    `);
    await sleep(400);

    const state = await cdpEvaluate(client, `
      (function() {
        var wb = window.widgetbar;
        if (!wb) return { ready: false };
        var rightArea = document.querySelector('[class*="layout__area--right"]');
        var areaWidth = rightArea ? rightArea.getBoundingClientRect().width : 0;
        var addButton = document.querySelector('[data-name="add-symbol-button"]');
        var addWidth = addButton ? addButton.getBoundingClientRect().width : 0;
        return { ready: !!(areaWidth > 200 && addWidth > 20), areaWidth: areaWidth };
      })()
    `);
    if (state?.ready) {
      await cdpEvaluate(client, `
        (function() {
          var dialog = document.querySelector('[data-name="watchlist-symbol-search-dialog"]');
          if (dialog) {
            var btn = dialog.querySelector('button, [role="button"]');
            if (btn) btn.click();
          }
        })()
      `);
      return;
    }
  }

  fail('Could not open TradingView watchlist panel.');
}

async function switchWatchlist(client, name) {
  const current = await readCurrentWatchlistName(client);

  if (current === name) {
    return { success: true, wasAlready: true, watchlist: name };
  }

  await cdpEvaluate(client, `
    (function() {
      var el = document.querySelector('[data-name="watchlists-button"]');
      if (!el || el.getBoundingClientRect().width <= 0) return false;
      var rect = el.getBoundingClientRect();
      for (var i = 0; i < ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click'].length; i++) {
        el.dispatchEvent(new MouseEvent(['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click'][i], {
          bubbles: true, cancelable: true, view: window,
          clientX: rect.left + rect.width / 2,
          clientY: rect.top + rect.height / 2,
        }));
      }
      return true;
    })()
  `);
  await sleep(400);

  const clicked = await cdpEvaluate(client, `
    (function() {
      var target = ${JSON.stringify(name)};
      var menu = document.querySelector('[class*="watchlistMenu"], [role="menu"]');
      var root = menu || document;
      var matches = Array.from(root.querySelectorAll('button,div,span,[role="menuitem"],[role="button"]'))
        .filter(function(n) {
          var label = (n.textContent || '').trim();
          var rect = n.getBoundingClientRect();
          var style = window.getComputedStyle(n);
          return label === target && rect.width > 0 && rect.height > 0 &&
            style.visibility !== 'hidden' && style.display !== 'none';
        });
      matches.sort(function(a, b) {
        return (a.getBoundingClientRect().width * a.getBoundingClientRect().height) -
          (b.getBoundingClientRect().width * b.getBoundingClientRect().height);
      });
      if (!matches[0]) return { clicked: false };
      var el = matches[0].closest('[class*="item-"], [role="menuitem"], button, [role="button"]') || matches[0];
      var rect = el.getBoundingClientRect();
      for (var i = 0; i < ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click'].length; i++) {
        el.dispatchEvent(new MouseEvent(['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click'][i], {
          bubbles: true, cancelable: true, view: window,
          clientX: rect.left + rect.width / 2,
          clientY: rect.top + rect.height / 2,
        }));
      }
      return { clicked: true, tag: el.tagName, text: (el.textContent || '').trim() };
    })()
  `);

  if (!clicked?.clicked) {
    fail(`Watchlist "${name}" not found in TradingView watchlist menu.`);
  }

  for (let attempt = 0; attempt < 15; attempt += 1) {
    await sleep(500);
    const updated = await readCurrentWatchlistName(client);
    if (updated === name) {
      await sleep(1000);
      return { success: true, watchlist: name };
    }
  }

  fail(`Failed to switch watchlist to "${name}".`);
}

async function readCurrentWatchlistName(client) {
  return await cdpEvaluate(client, `
    (function() {
      var btn = document.querySelector('[data-name="watchlists-button"]');
      return btn ? (btn.textContent || '').trim() : '';
    })()
  `);
}

// ─── Watchlist Row Navigation ────────────────────────────────────────────────

async function getActiveWatchlistSymbol(client) {
  return await cdpEvaluate(client, `
    (function() {
      var cwc = window.TradingViewApi && window.TradingViewApi._chartWidgetCollection;
      if (!cwc) return null;
      try {
        var all = cwc.getAll();
        if (all.length < 1) return null;
        var model = all[0].model ? all[0].model() : null;
        var mainSeries = model ? model.mainSeries() : null;
        return mainSeries ? mainSeries.symbol() : null;
      } catch(e) { return null; }
    })()
  `);
}

async function getAllPaneSymbols(client) {
  return await cdpEvaluate(client, `
    (function() {
      var cwc = window.TradingViewApi && window.TradingViewApi._chartWidgetCollection;
      if (!cwc) return [];
      var all = cwc.getAll();
      var symbols = [];
      for (var i = 0; i < all.length; i++) {
        try {
          var model = all[i].model ? all[i].model() : null;
          var mainSeries = model ? model.mainSeries() : null;
          symbols.push(mainSeries ? mainSeries.symbol() : 'unknown');
        } catch(e) { symbols.push('error'); }
      }
      return symbols;
    })()
  `);
}

async function getWatchlistRowCount(client) {
  return await cdpEvaluate(client, `
    (function() {
      ${WATCHLIST_CONTAINER_JS}
      var container = __tvScanWatchlistContainer();
      if (!container) return -1;
      return container.querySelectorAll('[data-symbol-full]').length;
    })()
  `);
}

async function hasNextWatchlistRow(client) {
  // With TradingView's virtualized watchlist DOM, we cannot reliably
  // detect end-of-list from scroll position alone. Always return true;
  // the real end detection happens when _shiftWatchlistWindowForward
  // returns stuck in selectNextWatchlistRow.
  const rowCount = await getWatchlistRowCount(client);
  if (rowCount < 0) return { hasNext: false, reason: 'no_watchlist_container' };
  return { hasNext: true, rowCount };
}

// ─── Rendered Window Info ─────────────────────────────────────────────────────

async function _getRenderedWindowInfo(client) {
  return await cdpEvaluate(client, `
    (function() {
      ${WATCHLIST_CONTAINER_JS}
      var container = __tvScanWatchlistContainer();
      if (!container) return { first: null, last: null, rowCount: 0 };
      var rows = container.querySelectorAll('[data-symbol-full]');
      return {
        first: rows.length ? (rows[0].getAttribute('data-symbol-full') || '').trim().toUpperCase() : null,
        last: rows.length ? (rows[rows.length - 1].getAttribute('data-symbol-full') || '').trim().toUpperCase() : null,
        rowCount: rows.length,
      };
    })()
  `);
}

// ─── Boundary Recovery for Row Navigation ─────────────────────────────────────

async function _attemptBoundaryRecovery(client, targetSymbol, currentSymbol) {
  console.error(`[nav:boundary] attempting boundary recovery for target "${targetSymbol}" (current: "${currentSymbol}")`);

  // Step 1: Focus current active row
  const activeRow = await _getActiveRowIndex(client, currentSymbol);
  if (activeRow.index >= 0 && activeRow.index >= activeRow.rowCount - 2) {
    console.error(`[nav:boundary] active row ${activeRow.index}/${activeRow.rowCount} is near bottom`);
  }

  // Step 2: Try single ArrowDown
  try {
    await client.Input.dispatchKeyEvent({ type: 'keyDown', key: 'ArrowDown', code: 'ArrowDown', windowsVirtualKeyCode: 40 });
    await client.Input.dispatchKeyEvent({ type: 'keyUp', key: 'ArrowDown', code: 'ArrowDown', windowsVirtualKeyCode: 40 });
    await sleep(1500);
    const newActive1 = await getActiveWatchlistSymbol(client);
    if (newActive1 !== currentSymbol && newActive1) {
      console.error(`[nav:boundary] ArrowDown advanced to "${newActive1}"`);
      return { recovered: true, method: 'ArrowDown', newSymbol: newActive1 };
    }
  } catch {}

  // Step 3: Try PageDown
  try {
    await client.Input.dispatchKeyEvent({ type: 'keyDown', key: 'PageDown', code: 'PageDown', windowsVirtualKeyCode: 34 });
    await client.Input.dispatchKeyEvent({ type: 'keyUp', key: 'PageDown', code: 'PageDown', windowsVirtualKeyCode: 34 });
    await sleep(1500);
    const newActive2 = await getActiveWatchlistSymbol(client);
    if (newActive2 !== currentSymbol && newActive2) {
      console.error(`[nav:boundary] PageDown advanced to "${newActive2}"`);
      return { recovered: true, method: 'PageDown', newSymbol: newActive2 };
    }
  } catch {}

  // Step 4: Try ArrowDown x5
  for (let ai = 0; ai < 5; ai += 1) {
    try {
      await client.Input.dispatchKeyEvent({ type: 'keyDown', key: 'ArrowDown', code: 'ArrowDown', windowsVirtualKeyCode: 40 });
      await client.Input.dispatchKeyEvent({ type: 'keyUp', key: 'ArrowDown', code: 'ArrowDown', windowsVirtualKeyCode: 40 });
      await sleep(400);
    } catch {}
  }
  await sleep(1000);
  const newActive3 = await getActiveWatchlistSymbol(client);
  if (newActive3 !== currentSymbol && newActive3) {
    console.error(`[nav:boundary] ArrowDown x5 advanced to "${newActive3}"`);
    return { recovered: true, method: 'ArrowDown_x5', newSymbol: newActive3 };
  }

  // Step 5: Direct DOM scroll
  try {
    await cdpEvaluate(client, `
      (function() {
        ${WATCHLIST_CONTAINER_JS}
        var container = __tvScanWatchlistContainer();
        if (container) {
          container.scrollTop = container.scrollHeight;
        }
      })()
    `);
    await sleep(2000);
    const newActive4 = await getActiveWatchlistSymbol(client);
    if (newActive4 !== currentSymbol && newActive4) {
      console.error(`[nav:boundary] DOM scroll advanced to "${newActive4}"`);
      return { recovered: true, method: 'DOM_scroll', newSymbol: newActive4 };
    }
  } catch {}

  // Failed: record window info
  const winInfo = await _getRenderedWindowInfo(client);
  console.error(`[nav:boundary] recovery exhausted. Rendered window: ${winInfo.first}..${winInfo.last} (${winInfo.rowCount} rows)`);

  return {
    recovered: false,
    method: 'none',
    newSymbol: null,
    renderedFirst: winInfo.first,
    renderedLast: winInfo.last,
    renderedRowCount: winInfo.rowCount,
  };
}

// Find the index and symbol of the row matching the active pane symbol.
// Returns { index, symbol, rowCount } or { index: -1 } if not found.
async function _getActiveRowIndex(client, currentSymbol) {
  return await cdpEvaluate(client, `
    (function() {
      var target = ${JSON.stringify(currentSymbol)};
      ${WATCHLIST_CONTAINER_JS}
      var container = __tvScanWatchlistContainer();
      if (!container) return { index: -1, reason: 'no_container' };

      var rows = container.querySelectorAll('[data-symbol-full]');
      for (var i = 0; i < rows.length; i++) {
        var sym = (rows[i].getAttribute('data-symbol-full') || '').trim().toUpperCase();
        if (sym === target) {
          return { index: i, symbol: sym, rowCount: rows.length };
        }
      }
      return { index: -1, reason: 'symbol_not_in_dom', target: target, rowCount: rows.length };
    })()
  `);
}

// Double-click a specific row element via CDP Input.dispatchMouseEvent.
// Returns { clicked: true, x, y } or { clicked: false, reason }.
async function _doubleClickRow(client, rowIndex, targetSymbol) {
  return await cdpEvaluate(client, `
    (function() {
      ${WATCHLIST_CONTAINER_JS}
      var container = __tvScanWatchlistContainer();
      if (!container) return { clicked: false, reason: 'no_container' };

      var rows = container.querySelectorAll('[data-symbol-full]');
      if (${rowIndex} >= rows.length) return { clicked: false, reason: 'index_out_of_range', index: ${rowIndex}, rowCount: rows.length };

      var row = rows[${rowIndex}];
      var sym = (row.getAttribute('data-symbol-full') || '').trim().toUpperCase();
      var containerRect = container.getBoundingClientRect();
      var rowRect = row.getBoundingClientRect();

      // Check if row is in viewport
      if (rowRect.top < 0 || rowRect.bottom > containerRect.bottom) {
        row.scrollIntoView({ block: 'center' });
        // Re-read rect after scroll
        rowRect = row.getBoundingClientRect();
      }

      var x = rowRect.left + rowRect.width / 2;
      var y = rowRect.top + rowRect.height / 2;

      // Verify row is now clickable (visible within container)
      if (y < containerRect.top || y > containerRect.bottom || x < containerRect.left || x > containerRect.right) {
        return { clicked: false, reason: 'watchlist_row_not_clickable', symbol: sym, index: ${rowIndex}, rowRect: rowRect, containerRect: containerRect };
      }

      // Store coords for CDP dispatch
      window.__TV_SCAN_CLICK = { x: x, y: y, symbol: sym, index: ${rowIndex} };
      return { clicked: true, x: x, y: y, symbol: sym, index: ${rowIndex}, rowCount: rows.length };
    })()
  `);
}

// Shift TradingView's virtual watchlist window forward by one page.
// Double-clicks the last rendered row, then dispatches ArrowDown.
// Use when the target row is not in the currently rendered DOM.
// Returns { shifted: true/false, reason: ... }
async function _shiftWatchlistWindowForward(client) {
  const before = await cdpEvaluate(client, `
    (function() {
      ${WATCHLIST_CONTAINER_JS}
      var container = __tvScanWatchlistContainer();
      if (!container) return { ok: false, reason: 'no_container' };
      var rows = container.querySelectorAll('[data-symbol-full]');
      if (rows.length === 0) return { ok: false, reason: 'no_rows' };
      var last = rows[rows.length - 1];
      var lastSym = (last.getAttribute('data-symbol-full') || '').trim().toUpperCase();
      var rect = last.getBoundingClientRect();
      window.__TV_SHIFT_BEFORE = { lastSymbol: lastSym, rowCount: rows.length };
      return { ok: true, lastSymbol: lastSym, rowCount: rows.length };
    })()
  `);

  if (!before?.ok) return { shifted: false, reason: before?.reason || 'unknown' };

  const lastSymbol = before.lastSymbol;
  console.error(`[nav:shift] last rendered row: ${lastSymbol} (${before.rowCount} rows)`);

  // Step 1: Ensure focus is on the last row by double-clicking it
  const activeSymbol = await getActiveWatchlistSymbol(client);
  if (activeSymbol !== lastSymbol) {
    const clickInfo = await _doubleClickRow(client, before.rowCount - 1, null);
    if (clickInfo?.clicked) {
      const { x, y } = clickInfo;
      await client.Input.dispatchMouseEvent({ type: 'mousePressed', x, y, button: 'left', clickCount: 1 });
      await client.Input.dispatchMouseEvent({ type: 'mouseReleased', x, y, button: 'left', clickCount: 1 });
      await sleep(80);
      await client.Input.dispatchMouseEvent({ type: 'mousePressed', x, y, button: 'left', clickCount: 2 });
      await client.Input.dispatchMouseEvent({ type: 'mouseReleased', x, y, button: 'left', clickCount: 2 });
      await sleep(1500);
    }
  }

  // Step 2: Dispatch ArrowDown to push the virtual window forward
  try {
    await client.Input.dispatchKeyEvent({
      type: 'keyDown', key: 'ArrowDown', code: 'ArrowDown', windowsVirtualKeyCode: 40,
    });
    await client.Input.dispatchKeyEvent({
      type: 'keyUp', key: 'ArrowDown', code: 'ArrowDown', windowsVirtualKeyCode: 40,
    });
  } catch {}
  await sleep(2000);

  // Step 3: Check if the DOM refreshed with new rows
  const after = await cdpEvaluate(client, `
    (function() {
      ${WATCHLIST_CONTAINER_JS}
      var container = __tvScanWatchlistContainer();
      if (!container) return { ok: false, reason: 'no_container' };
      var rows = container.querySelectorAll('[data-symbol-full]');
      if (rows.length === 0) return { ok: false, reason: 'no_rows' };
      var first = (rows[0].getAttribute('data-symbol-full') || '').trim().toUpperCase();
      var last = (rows[rows.length - 1].getAttribute('data-symbol-full') || '').trim().toUpperCase();
      return { ok: true, firstSymbol: first, lastSymbol: last, rowCount: rows.length,
        prevLastSymbol: window.__TV_SHIFT_BEFORE ? window.__TV_SHIFT_BEFORE.lastSymbol : null };
    })()
  `);

  if (!after?.ok) return { shifted: false, reason: after?.reason || 'unknown' };

  if (after.lastSymbol !== before.lastSymbol) {
    console.error(`[nav:shift] window advanced: ${before.rowCount}→${after.rowCount} rows, last now ${after.lastSymbol}`);
    return { shifted: true, oldLast: before.lastSymbol, newLast: after.lastSymbol };
  }

  console.error(`[nav:shift] window stuck: last row still ${after.lastSymbol}`);
  return { shifted: false, reason: 'stuck', lastSymbol: after.lastSymbol };
}

async function selectNextWatchlistRow(client) {
  const currentSymbol = await getActiveWatchlistSymbol(client);
  if (!currentSymbol) {
    throw new Error('Cannot advance: no active watchlist symbol on pane 0');
  }

  // ── Find active row in rendered DOM (may fail if scrolled out) ──
  let activeInfo = await _getActiveRowIndex(client, currentSymbol);

  // Recovery: active symbol scrolled out of the virtual window
  if (activeInfo.index < 0) {
    console.error(`[nav] active symbol "${currentSymbol}" not in rendered DOM, shifting window forward...`);
    // Don't try to recover the old row — just shift the virtual window
    // forward and accept whatever symbol we land on.
    const shiftResult = await _shiftWatchlistWindowForward(client);
    if (!shiftResult.shifted) {
      throw new Error(`watchlist_end_reached: active symbol "${currentSymbol}" offscreen, window stuck at "${shiftResult.lastSymbol}"`);
    }

    // After shift, check what's now active on pane 0
    await sleep(1000);
    const newActive = await getActiveWatchlistSymbol(client);
    if (newActive === currentSymbol) {
      throw new Error(`advance_failed: active symbol "${currentSymbol}" still active after window shift`);
    }

    // Validate all panes synced to the new symbol
    const allSymbols = await getAllPaneSymbols(client);
    if (!allSymbols.every((s) => s === newActive)) {
      console.error(`[nav] warning: not all panes synced to "${newActive}": ${JSON.stringify(allSymbols)}`);
    }

    console.error(`[nav] advanced past offscreen "${currentSymbol}" → "${newActive}"`);
    return;
  }

  // ── Determine target row ──
  const targetIdx = activeInfo.index + 1;
  const RENDERED_COUNT = activeInfo.rowCount;
  console.error(`[nav] advancing from row ${activeInfo.index}/${RENDERED_COUNT} (${currentSymbol}) → row ${targetIdx}`);

  // ── Primary: target IS rendered → standard CDP double-click ──
  if (targetIdx < RENDERED_COUNT) {
    return _activateAndSyncRow(client, targetIdx, currentSymbol);
  }

  // ── Target is offscreen: shift virtual window forward ──
  const MAX_SHIFTS = 5;
  for (let attempt = 1; attempt <= MAX_SHIFTS; attempt += 1) {
    console.error(`[nav] target row ${targetIdx} offscreen, shifting window (attempt ${attempt}/${MAX_SHIFTS})...`);
    const shiftResult = await _shiftWatchlistWindowForward(client);

    if (!shiftResult.shifted) {
      // Window won't advance — real end of watchlist
      console.error(`[nav] watchlist window stuck at "${shiftResult.lastSymbol}"`);
      throw new Error(`watchlist_end_reached: virtual window stuck at "${shiftResult.lastSymbol}" after ${attempt} shift attempts`);
    }

    // Re-read rendered rows
    const recheck = await cdpEvaluate(client, `
      (function() {
        ${WATCHLIST_CONTAINER_JS}
        var container = __tvScanWatchlistContainer();
        if (!container) return { rowCount: 0 };
        var rows = container.querySelectorAll('[data-symbol-full]');
        return { rowCount: rows.length,
          first: rows.length ? (rows[0].getAttribute('data-symbol-full') || '').trim().toUpperCase() : '',
          last: rows.length ? (rows[rows.length - 1].getAttribute('data-symbol-full') || '').trim().toUpperCase() : '' };
      })()
    `);

    // Did targetIdx move into the rendered window?
    // Re-find active symbol's new index in the shifted window
    activeInfo = await _getActiveRowIndex(client, currentSymbol);
    if (activeInfo.index >= 0 && (activeInfo.index + 1) < recheck.rowCount) {
      const newTargetIdx = activeInfo.index + 1;
      console.error(`[nav] target row ${newTargetIdx}/${recheck.rowCount} now rendered after shift`);
      return _activateAndSyncRow(client, newTargetIdx, currentSymbol);
    }

    console.error(`[nav] target still offscreen (rendered: ${recheck.first}..${recheck.last}, ${recheck.rowCount} rows)`);
  }

  // ── Exhausted shifts: try boundary recovery ──
  const recovery = await _attemptBoundaryRecovery(client, null, currentSymbol);
  if (recovery.recovered) {
    console.error(`[nav] boundary recovery advanced to "${recovery.newSymbol}" via ${recovery.method}`);
    return;
  }

  const winInfo = await _getRenderedWindowInfo(client);
  throw new Error(
    `watchlist_boundary_stuck: virtual_window_stuck after ${MAX_SHIFTS} shifts. ` +
    `Current symbol "${currentSymbol}", rendered: ${winInfo.first}..${winInfo.last} (${winInfo.rowCount} rows)`
  );
}

// Activate a rendered row via CDP double-click and wait for pane sync.
// Throws advance_failed if sync fails (ArrowDown fallback with guard).
async function _activateAndSyncRow(client, rowIndex, currentSymbol) {
  const clickInfo = await _doubleClickRow(client, rowIndex, null);
  if (!clickInfo?.clicked) {
    throw new Error(`advance_failed: row ${rowIndex} not clickable (${clickInfo?.reason})`);
  }

  const { x, y } = clickInfo;
  const targetSymbol = clickInfo.symbol;

  await client.Input.dispatchMouseEvent({ type: 'mousePressed', x, y, button: 'left', clickCount: 1 });
  await client.Input.dispatchMouseEvent({ type: 'mouseReleased', x, y, button: 'left', clickCount: 1 });
  await sleep(80);
  await client.Input.dispatchMouseEvent({ type: 'mousePressed', x, y, button: 'left', clickCount: 2 });
  await client.Input.dispatchMouseEvent({ type: 'mouseReleased', x, y, button: 'left', clickCount: 2 });
  await sleep(200);

  // ── Poll for pane sync ──
  let synced = false;
  for (let poll = 0; poll < 30; poll += 1) {
    await sleep(500);
    const newActive = await getActiveWatchlistSymbol(client);
    const allSymbols = await getAllPaneSymbols(client);

    if (newActive === targetSymbol && allSymbols.every((s) => s === targetSymbol)) {
      synced = true;
      console.error(`[nav] panes synced to ${targetSymbol} after ${(poll + 1) * 500}ms`);
      break;
    }
  }

  if (!synced) {
    // ── Fallback 1: DOM click directly on the row element ──
    console.error(`[nav] CDP double-click did not sync panes, trying DOM click on row element...`);
    try {
      await cdpEvaluate(client, `
        (function() {
          var idx = ${rowIndex};
          ${WATCHLIST_CONTAINER_JS}
          var container = __tvScanWatchlistContainer();
          if (!container) return false;
          var rows = container.querySelectorAll('[data-symbol-full]');
          if (idx >= rows.length) return false;
          var row = rows[idx];
          row.scrollIntoView({ block: 'center' });
          var rect = row.getBoundingClientRect();
          // Full mouse+click event sequence
          var events = ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click'];
          for (var i = 0; i < events.length; i++) {
            row.dispatchEvent(new MouseEvent(events[i], {
              bubbles: true, cancelable: true, view: window,
              clientX: rect.left + rect.width / 2,
              clientY: rect.top + rect.height / 2,
            }));
          }
          return true;
        })()
      `);
      await sleep(3000);

      for (let poll = 0; poll < 20; poll += 1) {
        await sleep(500);
        const newActive = await getActiveWatchlistSymbol(client);
        const allSymbols = await getAllPaneSymbols(client);
        if (newActive === targetSymbol && allSymbols.every((s) => s === targetSymbol)) {
          synced = true;
          console.error(`[nav] DOM click fallback synced to ${targetSymbol}`);
          break;
        }
      }
    } catch {}

    if (!synced) {
      // ── Fallback 2: Shift virtual window forward and retry double-click ──
      console.error(`[nav] DOM click also failed, shifting window and retrying...`);
      for (let retry = 0; retry < 3 && !synced; retry += 1) {
        const shiftResult = await _shiftWatchlistWindowForward(client);
        if (!shiftResult.shifted) {
          console.error(`[nav] window stuck during retry, giving up`);
          break;
        }
        await sleep(1000);

        // Re-find the target symbol in the new DOM
        const found = await cdpEvaluate(client, `
          (function() {
            var target = ${JSON.stringify(targetSymbol)};
            ${WATCHLIST_CONTAINER_JS}
            var container = __tvScanWatchlistContainer();
            if (!container) return { index: -1 };
            var rows = container.querySelectorAll('[data-symbol-full]');
            for (var i = 0; i < rows.length; i++) {
              var sym = (rows[i].getAttribute('data-symbol-full') || '').trim().toUpperCase();
              if (sym === target) {
                var rect = rows[i].getBoundingClientRect();
                return { index: i, x: rect.left + rect.width / 2, y: rect.top + rect.height / 2 };
              }
            }
            return { index: -1 };
          })()
        `);

        if (found && found.index >= 0) {
          console.error(`[nav] retry: found ${targetSymbol} at DOM index ${found.index}, double-clicking...`);
          await client.Input.dispatchMouseEvent({ type: 'mousePressed', x: found.x, y: found.y, button: 'left', clickCount: 1 });
          await client.Input.dispatchMouseEvent({ type: 'mouseReleased', x: found.x, y: found.y, button: 'left', clickCount: 1 });
          await sleep(80);
          await client.Input.dispatchMouseEvent({ type: 'mousePressed', x: found.x, y: found.y, button: 'left', clickCount: 2 });
          await client.Input.dispatchMouseEvent({ type: 'mouseReleased', x: found.x, y: found.y, button: 'left', clickCount: 2 });
          await sleep(200);

          for (let poll = 0; poll < 20; poll += 1) {
            await sleep(500);
            const newActive = await getActiveWatchlistSymbol(client);
            const allSymbols = await getAllPaneSymbols(client);
            if (newActive === targetSymbol && allSymbols.every((s) => s === targetSymbol)) {
              synced = true;
              console.error(`[nav] shift+retry synced to ${targetSymbol}`);
              break;
            }
          }
        }
      }
    }

    if (!synced) {
      // ── Fallback 3: ArrowDown as last resort ──
      console.error(`[nav] shift+retry also failed, trying ArrowDown...`);
      try {
        await client.Input.dispatchKeyEvent({ type: 'keyDown', key: 'ArrowDown', code: 'ArrowDown', windowsVirtualKeyCode: 40 });
        await client.Input.dispatchKeyEvent({ type: 'keyUp', key: 'ArrowDown', code: 'ArrowDown', windowsVirtualKeyCode: 40 });
        await sleep(1500);

        for (let poll = 0; poll < 10; poll += 1) {
          await sleep(500);
          const newActive = await getActiveWatchlistSymbol(client);
          const allSymbols = await getAllPaneSymbols(client);
          if (newActive === targetSymbol && allSymbols.every((s) => s === targetSymbol)) {
            synced = true;
            console.error(`[nav] ArrowDown synced to ${targetSymbol}`);
            break;
          }
        }
      } catch {}
    }

    if (!synced) {
      // ── Boundary Recovery: try all recovery methods ──
      const recovery = await _attemptBoundaryRecovery(client, targetSymbol, await getActiveWatchlistSymbol(client));
      if (recovery.recovered) {
        console.error(`[nav] boundary recovery synced to "${recovery.newSymbol}" via ${recovery.method}`);
        synced = true;
      }
    }

    if (!synced) {
      const activeSym = await getActiveWatchlistSymbol(client);
      throw new Error(
        `watchlist_boundary_stuck: could not activate row ${rowIndex} (${targetSymbol}). ` +
        `Pane 0 still shows "${activeSym}"`
      );
    }
  }
}

async function selectWatchlistRowBySymbol(client, targetSymbol) {
  // Try to find the target in the currently rendered DOM
  let result = await cdpEvaluate(client, `
    (function() {
      var target = ${JSON.stringify(targetSymbol)};
      ${WATCHLIST_CONTAINER_JS}
      var container = __tvScanWatchlistContainer();
      if (!container) return { success: false, reason: 'no_container' };

      var rows = container.querySelectorAll('[data-symbol-full]');
      for (var i = 0; i < rows.length; i++) {
        var row = rows[i];
        var sym = (row.getAttribute('data-symbol-full') || '').trim().toUpperCase();
        if (sym === target) {
          var containerRect = container.getBoundingClientRect();
          var rect = row.getBoundingClientRect();
          if (rect.top < 0 || rect.bottom > containerRect.bottom) {
            row.scrollIntoView({ block: 'center' });
            rect = row.getBoundingClientRect();
          }
          window.__TV_SCAN_CLICK = {
            x: rect.left + rect.width / 2,
            y: rect.top + rect.height / 2,
            symbol: sym,
            index: i,
          };
          return { success: true, symbol: sym, index: i, rowCount: rows.length };
        }
      }
      return { success: false, reason: 'symbol_not_in_rendered_dom', target: target, rowCount: rows.length };
    })()
  `);

  // If not found in current DOM, shift the virtual window forward
  const MAX_SHIFTS = 10;
  for (let attempt = 0; attempt < MAX_SHIFTS && !result?.success; attempt += 1) {
    console.error(`[nav:select] "${targetSymbol}" not in DOM, shifting window (attempt ${attempt + 1}/${MAX_SHIFTS})...`);
    const shiftResult = await _shiftWatchlistWindowForward(client);
    if (!shiftResult.shifted) {
      console.error(`[nav:select] watchlist window stuck at "${shiftResult.lastSymbol}"`);
      break;
    }

    // Re-search the refreshed DOM
    result = await cdpEvaluate(client, `
      (function() {
        var target = ${JSON.stringify(targetSymbol)};
        ${WATCHLIST_CONTAINER_JS}
        var container = __tvScanWatchlistContainer();
        if (!container) return { success: false, reason: 'no_container' };

        var rows = container.querySelectorAll('[data-symbol-full]');
        for (var i = 0; i < rows.length; i++) {
          var row = rows[i];
          var sym = (row.getAttribute('data-symbol-full') || '').trim().toUpperCase();
          if (sym === target) {
            var containerRect = container.getBoundingClientRect();
            var rect = row.getBoundingClientRect();
            if (rect.top < 0 || rect.bottom > containerRect.bottom) {
              row.scrollIntoView({ block: 'center' });
              rect = row.getBoundingClientRect();
            }
            window.__TV_SCAN_CLICK = {
              x: rect.left + rect.width / 2,
              y: rect.top + rect.height / 2,
              symbol: sym,
              index: i,
            };
            return { success: true, symbol: sym, index: i, rowCount: rows.length };
          }
        }
        return { success: false, reason: 'symbol_not_in_rendered_dom', target: target, rowCount: rows.length };
      })()
    `);
  }

  if (!result?.success) {
    throw new Error(`symbol_not_found_in_dom: "${targetSymbol}" not reachable from current watchlist position after ${MAX_SHIFTS} shift attempts`);
  }

  // Double-click the found row
  const coords = await cdpEvaluate(client, 'window.__TV_SCAN_CLICK || null');
  if (coords) {
    const { x, y } = coords;
    await client.Input.dispatchMouseEvent({ type: 'mousePressed', x, y, button: 'left', clickCount: 1 });
    await client.Input.dispatchMouseEvent({ type: 'mouseReleased', x, y, button: 'left', clickCount: 1 });
    await sleep(80);
    await client.Input.dispatchMouseEvent({ type: 'mousePressed', x, y, button: 'left', clickCount: 2 });
    await client.Input.dispatchMouseEvent({ type: 'mouseReleased', x, y, button: 'left', clickCount: 2 });
    await sleep(200);
  }

  // Wait for sync
  for (let poll = 0; poll < 30; poll += 1) {
    await sleep(500);
    const active = await getActiveWatchlistSymbol(client);
    if (active === targetSymbol) return result;
  }

  throw new Error(`Symbol "${targetSymbol}" did not sync to pane 0 after double-click`);
}

// ─── Pane Readiness Polling ──────────────────────────────────────────────────

async function readPaneReadiness(client, paneIndex, expectedSymbol) {
  return await cdpEvaluate(client, `
    (function() {
      var cwc = window.TradingViewApi && window.TradingViewApi._chartWidgetCollection;
      if (!cwc) return { ready: false, reason: 'no_chart_collection' };

      var all = cwc.getAll();
      var idx = ${paneIndex};
      if (idx >= all.length) return { ready: false, reason: 'pane_out_of_range', paneCount: all.length };

      try {
        var chart = all[idx];
        var model = chart.model ? chart.model() : null;
        if (!model) return { ready: false, reason: 'no_model' };

        var mainSeries = model.mainSeries();
        if (!mainSeries) return { ready: false, reason: 'no_series' };

        var symbol = mainSeries.symbol();
        var bars = mainSeries.bars();
        if (!bars) return { ready: false, reason: 'no_bars' };

        // Check symbol matches expected
        var symbolOk = !${JSON.stringify(expectedSymbol)} || symbol === ${JSON.stringify(expectedSymbol)};

        // Check strategy data sources
        var dataSources = model.dataSources();
        var studyCount = 0;
        var hasReportData = false;
        var hasTrades = false;
        var hasFilledOrders = false;
        var totalTrades = 0;
        var totalOrders = 0;
        var sourceDetails = [];

        for (var i = 0; i < dataSources.length; i++) {
          try {
            var ds = dataSources[i];
            if (ds._reportData) {
              studyCount += 1;
              hasReportData = true;
              var name = ds.name ? ds.name() : null;
              if (Array.isArray(ds._reportData.trades) && ds._reportData.trades.length > 0) {
                hasTrades = true;
                totalTrades += ds._reportData.trades.length;
              }
              if (Array.isArray(ds._reportData.filledOrders) && ds._reportData.filledOrders.length > 0) {
                hasFilledOrders = true;
                totalOrders += ds._reportData.filledOrders.length;
              }
              sourceDetails.push({
                name: name,
                hasTrades: Array.isArray(ds._reportData.trades) ? ds._reportData.trades.length : 0,
                hasFilledOrders: Array.isArray(ds._reportData.filledOrders) ? ds._reportData.filledOrders.length : 0,
              });
            }
          } catch(e) {}
        }

        var barCount = bars.lastIndex() - bars.firstIndex();

        return {
          ready: symbolOk && studyCount > 0,
          symbol: symbol,
          symbolOk: symbolOk,
          studyCount: studyCount,
          hasReportData: hasReportData,
          hasTrades: hasTrades,
          hasFilledOrders: hasFilledOrders,
          totalTrades: totalTrades,
          totalOrders: totalOrders,
          barCount: barCount,
          sourceDetails: sourceDetails,
        };
      } catch(e) {
        return { ready: false, reason: e.message || 'unknown_error' };
      }
    })()
  `);
}

// ─── Direct Report Snapshot ─────────────────────────────────────────────────

export async function readPaneReportSnapshot(client, paneIndex, expectedSymbol) {
  return await cdpEvaluate(client, `
    (function() {
      var cwc = window.TradingViewApi && window.TradingViewApi._chartWidgetCollection;
      if (!cwc) return { error: 'no_chart_collection' };

      var all = cwc.getAll();
      var idx = ${paneIndex};
      if (idx >= all.length) return { error: 'pane_out_of_range', paneCount: all.length };

      try {
        var chart = all[idx];
        var model = chart.model ? chart.model() : null;
        if (!model) return { error: 'no_model' };

        var mainSeries = model.mainSeries();
        if (!mainSeries) return { error: 'no_series' };

        var symbol = mainSeries.symbol();
        var symbolOk = !${JSON.stringify(expectedSymbol)} || symbol === ${JSON.stringify(expectedSymbol)};

        var dataSources = model.dataSources();
        var hasReportData = false;
        var tradeCount = 0;
        var filledOrderCount = 0;
        var studyNames = [];
        var reportPayload = { trades: [], filledOrders: [] };

        for (var i = 0; i < dataSources.length; i++) {
          try {
            var ds = dataSources[i];
            if (!ds._reportData) continue;
            hasReportData = true;

            var name = ds.name ? ds.name() : null;
            if (name) studyNames.push(name);

            var rd = ds._reportData;
            if (Array.isArray(rd.trades)) {
              tradeCount = rd.trades.length;
              for (var ti = 0; ti < rd.trades.length; ti++) {
                try {
                  var t = rd.trades[ti];
                  reportPayload.trades.push({
                    n: (typeof t.n === 'number' ? t.n : null) || (ti + 1),
                    side: String(t.side || t.direction || t.d || ''),
                  });
                } catch(e) {}
              }
            }
            if (Array.isArray(rd.filledOrders)) {
              filledOrderCount = rd.filledOrders.length;
              for (var oi = 0; oi < rd.filledOrders.length; oi++) {
                try {
                  var o = rd.filledOrders[oi];
                  reportPayload.filledOrders.push({
                    label: String(o.c || o.comment || o.label || o.id || ''),
                  });
                } catch(e) {}
              }
            }
          } catch(e) {}
        }

        var studyFingerprint = studyNames.join('|');

        return {
          symbol: symbol,
          symbolOk: symbolOk,
          studyFingerprint: studyFingerprint,
          hasReportData: hasReportData,
          tradeCount: tradeCount,
          filledOrderCount: filledOrderCount,
          reportPayload: reportPayload,
        };
      } catch(e) {
        return { error: e.message || 'unknown_error' };
      }
    })()
  `);
}

// ─── Canonical Report Hash (Node-side) ──────────────────────────────────────

function canonicalReportHash(snapshot) {
  const payload = {
    symbol: snapshot.symbol || '',
    studyFingerprint: snapshot.studyFingerprint || '',
    tradeCount: snapshot.tradeCount || 0,
    filledOrderCount: snapshot.filledOrderCount || 0,
    trades: snapshot.reportPayload?.trades || [],
    filledOrders: snapshot.reportPayload?.filledOrders || [],
  };
  return hashReportPayload(payload);
}

// ─── Empty Report Stability Poll ─────────────────────────────────────────────

export async function pollEmptyReportStability(client, paneIndex, expectedSymbol, firstReportHash) {
  const POLL_COUNT = 3;
  const POLL_INTERVAL_MS = 250;
  const snapshots = [];

  for (let i = 0; i < POLL_COUNT; i++) {
    if (i > 0) await sleep(POLL_INTERVAL_MS);
    const snap = await readPaneReportSnapshot(client, paneIndex, expectedSymbol);
    snapshots.push(snap);
  }

  const first = snapshots[0];
  if (first.error) {
    return {
      stable: false,
      reason: 'read_error',
      detail: first.error,
      method: 'snapshot_poll',
      tradeCount: 0,
      filledOrderCount: 0,
    };
  }

  if (!first.hasReportData) {
    return {
      stable: false,
      reason: 'missing_report',
      detail: '_reportData missing from all data sources',
      method: 'snapshot_poll',
      tradeCount: 0,
      filledOrderCount: 0,
    };
  }

  if (!first.symbolOk) {
    return {
      stable: false,
      reason: 'stale_report_data',
      detail: `symbol mismatch: expected ${expectedSymbol}, got ${first.symbol}`,
      method: 'snapshot_poll',
      tradeCount: first.tradeCount,
      filledOrderCount: first.filledOrderCount,
    };
  }

  if (!first.studyFingerprint) {
    return {
      stable: false,
      reason: 'missing_fingerprint',
      detail: 'no study/strategy fingerprint found',
      method: 'snapshot_poll',
      tradeCount: first.tradeCount,
      filledOrderCount: first.filledOrderCount,
    };
  }

  // Compare report-source fingerprint across snapshots only (not against full-pane fingerprint).
  // The full-pane fingerprint includes non-report studies and was already checked by verifyPaneParams.

  if (first.tradeCount !== 0) {
    return {
      stable: false,
      reason: 'trade_appeared',
      detail: `trade count is ${first.tradeCount}, not 0`,
      method: 'snapshot_poll',
      tradeCount: first.tradeCount,
      filledOrderCount: first.filledOrderCount,
    };
  }

  if (first.filledOrderCount !== 0) {
    return {
      stable: false,
      reason: 'filled_order_appeared',
      detail: `filled order count is ${first.filledOrderCount}, not 0`,
      method: 'snapshot_poll',
      tradeCount: first.tradeCount,
      filledOrderCount: first.filledOrderCount,
    };
  }

  const firstCanonicalHash = canonicalReportHash(first);

  // Compare first extraction hash against snapshot canonical hash (same payload shape)
  if (firstReportHash && firstCanonicalHash !== firstReportHash) {
    return {
      stable: false,
      reason: 'stale_report_data',
      detail: `first extraction hash ${firstReportHash.slice(0,16)} != snapshot canonical hash ${firstCanonicalHash.slice(0,16)}`,
      method: 'snapshot_poll',
      tradeCount: first.tradeCount,
      filledOrderCount: first.filledOrderCount,
    };
  }

  for (let i = 1; i < snapshots.length; i++) {
    const s = snapshots[i];
    if (s.error) {
      return {
        stable: false,
        reason: 'read_error',
        detail: `snapshot ${i} error: ${s.error}`,
        method: 'snapshot_poll',
        tradeCount: 0,
        filledOrderCount: 0,
      };
    }
    if (!s.hasReportData) {
      return {
        stable: false,
        reason: 'stale_report_data',
        detail: `_reportData disappeared on snapshot ${i}`,
        method: 'snapshot_poll',
        tradeCount: s.tradeCount,
        filledOrderCount: s.filledOrderCount,
      };
    }
    if (!s.symbolOk) {
      return {
        stable: false,
        reason: 'stale_report_data',
        detail: `symbol mismatch on snapshot ${i}: expected ${expectedSymbol}, got ${s.symbol}`,
        method: 'snapshot_poll',
        tradeCount: s.tradeCount,
        filledOrderCount: s.filledOrderCount,
      };
    }
    if (s.tradeCount !== 0) {
      return {
        stable: false,
        reason: 'trade_appeared',
        detail: `trade count changed from 0 to ${s.tradeCount} on snapshot ${i}`,
        method: 'snapshot_poll',
        tradeCount: s.tradeCount,
        filledOrderCount: s.filledOrderCount,
      };
    }
    if (s.filledOrderCount !== 0) {
      return {
        stable: false,
        reason: 'filled_order_appeared',
        detail: `filled order count changed from 0 to ${s.filledOrderCount} on snapshot ${i}`,
        method: 'snapshot_poll',
        tradeCount: s.tradeCount,
        filledOrderCount: s.filledOrderCount,
      };
    }

    const sHash = canonicalReportHash(s);
    if (sHash !== firstCanonicalHash) {
      return {
        stable: false,
        reason: 'stale_report_data',
        detail: `canonical report hash changed from ${firstCanonicalHash.slice(0,16)} to ${sHash.slice(0,16)} on snapshot ${i}`,
        method: 'snapshot_poll',
        tradeCount: s.tradeCount,
        filledOrderCount: s.filledOrderCount,
      };
    }
    if (s.studyFingerprint !== first.studyFingerprint) {
      return {
        stable: false,
        reason: 'stale_report_data',
        detail: `report-source fingerprint changed on snapshot ${i}`,
        method: 'snapshot_poll',
        tradeCount: s.tradeCount,
        filledOrderCount: s.filledOrderCount,
      };
    }
  }

  return {
    stable: true,
    reason: '',
    detail: 'all 3 snapshots agree: symbol ok, _reportData present, 0 trades, 0 filled orders, canonical hash stable',
    method: 'snapshot_poll',
    symbol: first.symbol,
    studyFingerprint: first.studyFingerprint,
    reportHash: firstCanonicalHash,
    tradeCount: first.tradeCount,
    filledOrderCount: first.filledOrderCount,
  };
}

async function waitForAllPanesReady(client, expectedSymbol, timeoutMs = PANE_SYNC_TIMEOUT_MS, paneConfig = QUADRANT_CONFIG) {
  const started = now();
  const paneStatus = {};
  for (const q of paneConfig) {
    paneStatus[q.quadrant] = { ready: false, reason: 'pending', sourceCount: 0 };
  }

  while (elapsed(started) < timeoutMs) {
    let allReady = true;

    for (const q of paneConfig) {
      if (paneStatus[q.quadrant].ready) continue;
      const state = await readPaneReadiness(client, q.pane, expectedSymbol);
      if (state?.ready) {
        paneStatus[q.quadrant] = {
          ready: true,
          sourceCount: state.studyCount || 0,
          hasTrades: state.hasTrades,
          hasFilledOrders: state.hasFilledOrders,
        };
      } else {
        paneStatus[q.quadrant] = {
          ready: false,
          reason: state?.reason || 'unknown',
          sourceCount: state?.studyCount || 0,
          symbol: state?.symbol,
          symbolOk: state?.symbolOk,
        };
        allReady = false;
      }
    }

    if (allReady) return { allReady: true, paneStatus, elapsed: elapsed(started) };
    await sleep(500);
  }

  return { allReady: false, paneStatus, elapsed: elapsed(started) };
}

async function probeSymbolLoadForScan(client, expectedSymbol, paneConfig = QUADRANT_CONFIG, timeoutMs = 8000) {
  const started = now();
  let lastStates = [];

  while (elapsed(started) < timeoutMs) {
    lastStates = [];
    let allReady = true;
    for (const q of paneConfig) {
      const state = await readPaneReadiness(client, q.pane, expectedSymbol).catch((e) => ({ ready: false, reason: e.message }));
      lastStates.push({ quadrant: q.quadrant, pane: q.pane, ...state });
      if (!state?.ready) allReady = false;
    }
    if (allReady) return { ok: true, skip: false, states: lastStates, elapsed: elapsed(started) };
    await sleep(500);
  }

  const symbolMatched = lastStates.some((s) => s.symbolOk === true);
  const noBars = lastStates.some((s) => s.reason === 'no_bars' || (s.symbolOk === true && Number.isFinite(s.barCount) && s.barCount <= 0));
  const noReportButHasBars = lastStates.some((s) => s.symbolOk === true && (s.barCount || 0) > 0 && !s.hasReportData);

  if (!symbolMatched) {
    return { ok: false, skip: true, reason: 'symbol_not_loaded', detail: JSON.stringify(lastStates), states: lastStates, elapsed: elapsed(started) };
  }
  if (noBars) {
    return { ok: false, skip: true, reason: 'no_price_data', detail: JSON.stringify(lastStates), states: lastStates, elapsed: elapsed(started) };
  }
  if (!noReportButHasBars) {
    return { ok: false, skip: true, reason: 'no_loadable_data', detail: JSON.stringify(lastStates), states: lastStates, elapsed: elapsed(started) };
  }
  return { ok: false, skip: false, reason: 'not_ready', detail: JSON.stringify(lastStates), states: lastStates, elapsed: elapsed(started) };
}

// ─── Strategy Tester Management ──────────────────────────────────────────────

async function openStrategyTester(client) {
  await cdpEvaluate(client, `
    (function() {
      var bwb = window.TradingView && window.TradingView.bottomWidgetBar;
      if (bwb && typeof bwb.showWidget === 'function') {
        bwb.showWidget('backtesting');
      }
    })()
  `);
  await sleep(600);
}

async function closeStrategyTester(client) {
  await cdpEvaluate(client, `
    (function() {
      var bwb = window.TradingView && window.TradingView.bottomWidgetBar;
      if (bwb && typeof bwb.hideWidget === 'function') {
        bwb.hideWidget('backtesting');
      }
    })()
  `);
  await sleep(400);
}

async function isStrategyTesterOpen(client) {
  return await cdpEvaluate(client, `
    (function() {
      var bwb = window.TradingView && window.TradingView.bottomWidgetBar;
      if (!bwb) return false;
      try {
        var state = bwb._widgetState ? bwb._widgetState.value() : null;
        if (state && state.activeWidget === 'backtesting') return true;
      } catch(e) {}
      var tab = document.querySelector('[data-tab-name="backtesting"], [data-name="backtesting"]');
      if (tab) {
        var rect = tab.getBoundingClientRect();
        if (rect.width > 0 && rect.height > 0) return true;
      }
      return false;
    })()
  `);
}

async function triggerReportComputation(client) {
  // Open Strategy Tester if not already open
  const isOpen = await isStrategyTesterOpen(client);
  if (!isOpen) {
    await openStrategyTester(client);
  }

  // Click the "List of trades" sub-tab to trigger report computation
  await cdpEvaluate(client, `
    (function() {
      var candidates = Array.from(document.querySelectorAll('*'));
      for (var i = 0; i < candidates.length; i++) {
        var text = (candidates[i].textContent || '').trim();
        if (text === 'List of trades' || text === 'List of Trades') {
          var rect = candidates[i].getBoundingClientRect();
          if (rect.width > 0 && rect.height > 0) {
            candidates[i].click();
            return { clicked: true, tag: candidates[i].tagName };
          }
        }
      }
      return { clicked: false, textFound: false };
    })()
  `);
  await sleep(800);
}

async function getStrategyReportRefreshState(client) {
  return await cdpEvaluate(client, `
    (function() {
      function isVisible(el) {
        if (!el || !el.getBoundingClientRect) return false;
        var rect = el.getBoundingClientRect();
        if (!rect || rect.width <= 0 || rect.height <= 0) return false;
        var style = window.getComputedStyle ? window.getComputedStyle(el) : null;
        if (style && (style.display === 'none' || style.visibility === 'hidden' || Number(style.opacity) === 0)) return false;
        if (rect.bottom < 0 || rect.right < 0 || rect.top > window.innerHeight || rect.left > window.innerWidth) return false;
        return true;
      }

      function cleanText(value) {
        return String(value || '').replace(/\\s+/g, ' ').trim();
      }

      function labelFor(el) {
        return cleanText([
          el.innerText || el.textContent || '',
          (el.getAttribute && el.getAttribute('aria-label')) || '',
          (el.getAttribute && el.getAttribute('title')) || ''
        ].join(' '));
      }

      var bodyText = cleanText((document.body && document.body.innerText) || '');
      var candidates = Array.from(document.querySelectorAll('button,[role="button"],span,div'));
      var matches = [];
      for (var i = 0; i < candidates.length; i += 1) {
        var el = candidates[i];
        if (!isVisible(el)) continue;
        var label = labelFor(el);
        if (!/\\bUpdate report\\b/i.test(label) || /\\bUpdating report\\b/i.test(label)) continue;
        var rect = el.getBoundingClientRect();
        if (rect.width < 8 || rect.height < 8 || rect.width > 700 || rect.height > 220) continue;
        var tag = String(el.tagName || '').toUpperCase();
        var role = (el.getAttribute && el.getAttribute('role')) || '';
        var score = rect.width * rect.height;
        if (tag === 'BUTTON' || role === 'button') score -= 100000;
        if (/^Update report$/i.test(label)) score -= 10000;
        matches.push({
          x: rect.left,
          y: rect.top,
          w: rect.width,
          h: rect.height,
          label: label.slice(0, 120),
          tag: tag,
          score: score
        });
      }
      matches.sort(function(a, b) { return a.score - b.score; });
      var rect = matches.length ? matches[0] : null;
      var rangeMatch = bodyText.match(/[A-Z][a-z]{2}\\s+\\d{1,2},\\s+\\d{4}\\s+[—-]\\s+[A-Z][a-z]{2}\\s+\\d{1,2},\\s+\\d{4}/);
      return {
        stale: /report is outdated/i.test(bodyText),
        update: !!rect,
        updating: /\\bUpdating report\\b/i.test(bodyText),
        rect: rect,
        range: rangeMatch ? rangeMatch[0] : '',
        textLength: bodyText.length
      };
    })()
  `);
}

async function clickStrategyReportUpdate(client) {
  const initialState = await getStrategyReportRefreshState(client);
  if (!initialState?.update || !initialState.rect) {
    return { clicked: false, initialState };
  }

  const x = initialState.rect.x + (initialState.rect.w / 2);
  const y = initialState.rect.y + (initialState.rect.h / 2);
  await client.Input.dispatchMouseEvent({ type: 'mouseMoved', x, y });
  await client.Input.dispatchMouseEvent({ type: 'mousePressed', x, y, button: 'left', clickCount: 1 });
  await client.Input.dispatchMouseEvent({ type: 'mouseReleased', x, y, button: 'left', clickCount: 1 });
  return { clicked: true, initialState };
}

async function refreshStrategyReport(client) {
  const started = now();
  const click = await clickStrategyReportUpdate(client);
  let sawUpdating = false;
  let finalState = click.initialState || null;

  if (!click.clicked) {
    finalState = await getStrategyReportRefreshState(client);
    if (finalState?.updating) {
      sawUpdating = true;
      const deadline = Date.now() + REPORT_UPDATE_TIMEOUT_MS;
      while (Date.now() < deadline) {
        finalState = await getStrategyReportRefreshState(client);
        if (finalState?.updating) sawUpdating = true;
        if (finalState && !finalState.stale && !finalState.update && !finalState.updating) {
          return {
            mouse_clicked: false,
            saw_updating: sawUpdating,
            not_needed: false,
            final_state: finalState,
            update_elapsed_ms: elapsed(started),
          };
        }
        await sleep(REPORT_UPDATE_POLL_MS);
      }
      return {
        mouse_clicked: false,
        saw_updating: sawUpdating,
        not_needed: false,
        final_state: finalState,
        update_elapsed_ms: elapsed(started),
        error: 'update_not_clear',
      };
    }
    const notNeeded = !finalState?.stale && !finalState?.update && !finalState?.updating;
    return {
      mouse_clicked: false,
      saw_updating: false,
      not_needed: notNeeded,
      final_state: finalState,
      update_elapsed_ms: elapsed(started),
      ...(notNeeded ? {} : { error: 'update_button_missing' }),
    };
  }

  const deadline = Date.now() + REPORT_UPDATE_TIMEOUT_MS;
  while (Date.now() < deadline) {
    finalState = await getStrategyReportRefreshState(client);
    if (finalState?.updating) sawUpdating = true;
    if (finalState && !finalState.stale && !finalState.update && !finalState.updating) {
      return {
        mouse_clicked: true,
        saw_updating: sawUpdating,
        not_needed: false,
        final_state: finalState,
        update_elapsed_ms: elapsed(started),
      };
    }
    await sleep(REPORT_UPDATE_POLL_MS);
  }

  return {
    mouse_clicked: true,
    saw_updating: sawUpdating,
    not_needed: false,
    final_state: finalState,
    update_elapsed_ms: elapsed(started),
    error: 'update_not_clear',
  };
}

// ─── Report Extraction ───────────────────────────────────────────────────────

// ─── Pane Params Verification ─────────────────────────────────────────────

async function verifyPaneParams(client, paneIndex, expectedSymbol, expectedQuadrant, expectedKeywords) {
  return await cdpEvaluate(client, `
    (function() {
      var cwc = window.TradingViewApi._chartWidgetCollection;
      var charts = cwc.getAll();
      var idx = ${paneIndex};
      if (idx >= charts.length) return { valid: false, error: 'pane_not_found', paneCount: charts.length };

      try {
        var chart = charts[idx];
        var model = chart.model ? chart.model() : null;
        if (!model) return { valid: false, error: 'no_model' };

        var mainSeries = model.mainSeries();
        if (!mainSeries) return { valid: false, error: 'no_series' };

        var symbol = mainSeries.symbol();
        var resolution = mainSeries.interval();
        var expectedSymbol = ${JSON.stringify(expectedSymbol)};

        if (expectedSymbol && symbol !== expectedSymbol) {
          return { valid: false, error: 'symbol_mismatch', expected: expectedSymbol, actual: symbol };
        }

        // Collect strategy data source fingerprints
        var dataSources = model.dataSources();
        var studyNames = [];
        var studyCodes = [];
        for (var i = 0; i < dataSources.length; i++) {
          try {
            var ds = dataSources[i];
            var name = ds.name ? ds.name() : null;
            if (name) {
              studyNames.push(name);
              // Extract code fingerprint if available
              try {
                if (ds._studyId || ds._id) studyCodes.push(String(ds._studyId || ds._id).slice(0, 16));
              } catch(e) {}
            }
          } catch(e) {}
        }

        var hasReportData = false;
        for (var i = 0; i < dataSources.length; i++) {
          if (dataSources[i]._reportData) { hasReportData = true; break; }
        }

        return {
          valid: hasReportData && studyNames.length > 0,
          symbol: symbol,
          resolution: resolution,
          studyNames: studyNames,
          studyCodes: studyCodes,
          hasReportData: hasReportData,
          paneIndex: idx,
          fingerprint: studyNames.join('|'),
          error: !hasReportData ? 'missing_report_data_source' : (studyNames.length === 0 ? 'no_study_fingerprint' : ''),
        };
      } catch(e) {
        return { valid: false, error: e.message || 'unknown' };
      }
    })()
  `);
}

// ─── Report Extraction ───────────────────────────────────────────────────────

async function extractPaneChartEvents(client, paneIndex, expectedSymbol, targetStrategyName = null) {
  // Focus this specific pane and trigger its strategy report computation.
  // The Strategy Tester panel is already open (--stay-open); we just need
  // to click "List of trades" for this pane so TradingView populates
  // _reportData.trades / _reportData.filledOrders in the chart model.
  await cdpEvaluate(client, `
    (function() {
      var cwc = window.TradingViewApi._chartWidgetCollection;
      var charts = cwc.getAll();
      if (charts[${paneIndex}] && charts[${paneIndex}]._mainDiv) {
        charts[${paneIndex}]._mainDiv.click();
      }
    })()
  `);
  await sleep(400);

  const updateReport = await refreshStrategyReport(client);
  if (updateReport.mouse_clicked) {
    console.error(`  [pane${paneIndex}] Update report clicked (${updateReport.update_elapsed_ms}ms, updating=${updateReport.saw_updating})`);
  }
  if (updateReport.error) {
    return {
      events: [],
      error: updateReport.error,
      detail: JSON.stringify(updateReport.final_state || updateReport.initial_state || {}),
      updateReport,
    };
  }

  // Click "List of trades" to trigger computation for this pane
  await cdpEvaluate(client, `
    (function() {
      var candidates = Array.from(document.querySelectorAll('*'));
      for (var i = 0; i < candidates.length; i++) {
        var text = (candidates[i].textContent || '').trim();
        if (text === 'List of trades' || text === 'List of Trades') {
          var rect = candidates[i].getBoundingClientRect();
          if (rect.width > 0 && rect.height > 0) {
            candidates[i].click();
            return { clicked: true };
          }
        }
      }
      return { clicked: false };
    })()
  `);
  await sleep(1200);

  const result = await cdpEvaluate(client, `
    (function() {
      var cwc = window.TradingViewApi._chartWidgetCollection;
      var charts = cwc.getAll();
      var idx = ${paneIndex};
      var expectedSymbol = ${JSON.stringify(expectedSymbol)};
      var targetStrategyName = ${JSON.stringify(targetStrategyName)};
      if (idx >= charts.length) return { events: [], error: 'Pane index out of range' };

      var events = [];
      var rawReportPayloads = [];
      var strategyName = null;
      var hasMfeMae = false;
      try {
        var chart = charts[idx];
        var model = chart.model ? chart.model() : null;
        if (!model) return { events: [], error: 'No model' };

        var mainSeries = model.mainSeries();
        var currentSymbol = mainSeries ? mainSeries.symbol() : null;
        if (expectedSymbol && currentSymbol !== expectedSymbol) {
          return { events: [], error: 'symbol_mismatch', expected: expectedSymbol, actual: currentSymbol };
        }

        var dataSources = model.dataSources();
        if (!dataSources || !dataSources.length) return { events: [], error: 'No data sources' };

        function resolveProp(obj, names, fallback) {
          for (var i = 0; i < names.length; i++) {
            if (obj[names[i]] !== undefined && obj[names[i]] !== null) return obj[names[i]];
          }
          return fallback;
        }

        function safeNumber(v) { return v !== null && v !== undefined ? Number(v) : null; }
        function normName(v) { return String(v || '').trim().toLowerCase(); }

        var foundReportData = false;
        var availableReportSources = [];
        var selectedReportSources = [];
        var targetNorm = normName(targetStrategyName);

        for (var scanIdx = 0; scanIdx < dataSources.length; scanIdx += 1) {
          try {
            var scanDs = dataSources[scanIdx];
            if (!scanDs._reportData) continue;
            var scanName = scanDs.name ? scanDs.name() : '';
            availableReportSources.push(String(scanName || ''));
            if (!targetNorm || normName(scanName) === targetNorm) selectedReportSources.push(scanDs);
          } catch(e) {}
        }

        if (targetNorm && selectedReportSources.length === 0) {
          return {
            events: [],
            error: 'strategy_report_not_found',
            detail: 'target=' + targetStrategyName + '; available=' + availableReportSources.join('|'),
            foundReportData: availableReportSources.length > 0,
            strategyName: targetStrategyName,
            rawReportPayloads: [],
            hasMfeMae: false,
          };
        }

        for (var dsIdx = 0; dsIdx < selectedReportSources.length; dsIdx += 1) {
          try {
            var ds = selectedReportSources[dsIdx];
            var dsName = ds.name ? ds.name() : null;
            if (!ds._reportData) continue;
            foundReportData = true;
            if (!strategyName) strategyName = dsName;

            var rd = ds._reportData;

            // Build lightweight raw payload for JSONL archive — include actual trade data
            try {
              var rawTrades = [];
              if (rd.trades && Array.isArray(rd.trades) && rd.trades.length > 0) {
                for (var rti = 0; rti < rd.trades.length; rti += 1) {
                  try {
                    var rt = rd.trades[rti];
                    var rtEntry = rt.e || rt.entry || rt.entryOrder || null;
                    var rtExit = rt.x || rt.exit || rt.exitOrder || null;
                    var rtProfit = rt.tp || rt.profit || null;
                    rawTrades.push({
                      tn: rti + 1,
                      entryPrice: rtEntry ? resolveProp(rtEntry, ['p','price','executionPrice','avgPrice'], null) : null,
                      entryTime: rtEntry ? resolveProp(rtEntry, ['tm','t','time','timestamp'], null) : null,
                      exitPrice: rtExit ? resolveProp(rtExit, ['p','price','executionPrice','avgPrice'], null) : null,
                      exitTime: rtExit ? resolveProp(rtExit, ['tm','t','time','timestamp'], null) : null,
                      profitAbs: rtProfit ? resolveProp(rtProfit, ['v','a','abs','absolute','value','amount'], null) : null,
                      profitPct: rtProfit ? resolveProp(rtProfit, ['p','pct','percent','percentage'], null) : null,
                      mfeAbs: (rt.mfe||rt.mfeInfo) ? resolveProp(rt.mfe||rt.mfeInfo, ['a','abs'], null) : null,
                      maeAbs: (rt.mae||rt.maeInfo) ? resolveProp(rt.mae||rt.maeInfo, ['a','abs'], null) : null,
                      size: resolveProp(rt, ['q','s','size','contracts'], null),
                      notional: String(resolveProp(rt, ['notional','notionalValue','nv'], '') || ''),
                      side: String(resolveProp(rt, ['side','direction','d'], '')).toLowerCase() || 'unknown',
                    });
                  } catch(e) {}
                }
              }
              var rawOrders = [];
              if (rd.filledOrders && Array.isArray(rd.filledOrders) && rd.filledOrders.length > 0) {
                for (var roi = 0; roi < rd.filledOrders.length; roi += 1) {
                  try {
                    var ro = rd.filledOrders[roi];
                    rawOrders.push({
                      time: resolveProp(ro, ['time','timestamp','tm'], null),
                      price: resolveProp(ro, ['p','price','executionPrice'], null),
                      side: String(resolveProp(ro, ['b','side'], 'unknown')),
                      label: String(resolveProp(ro, ['c','comment','label','text','id'], '')),
                      type: String(resolveProp(ro, ['tp','type'], '')),
                    });
                  } catch(e) {}
                }
              }
              var payload = {
                studyName: dsName,
                hasTrades: rawTrades.length > 0,
                hasFilledOrders: rawOrders.length > 0,
                tradeCount: rawTrades.length,
                filledOrderCount: rawOrders.length,
                trades: rawTrades,
                filledOrders: rawOrders,
              };
              rawReportPayloads.push(payload);
            } catch(e) {}

            var trades = rd.trades;
            if (trades && Array.isArray(trades) && trades.length > 0) {
              for (var ti = 0; ti < trades.length; ti += 1) {
                try {
                  var t = trades[ti];
                  var entry = t.e || t.entry || t.entryOrder || null;
                  var exit = t.x || t.exit || t.exitOrder || null;
                  var profit = t.tp || t.profit || null;

                  // Rich trade detail extraction
                  var tradeNumber = safeNumber(resolveProp(t, ['n', 'tradeNumber', 'id'], null)) || (ti + 1);
                  var sideStr = String(resolveProp(t, ['side', 'direction', 'd'], '')).toLowerCase();
                  if (!sideStr || sideStr === 'unknown') sideStr = 'unknown';

                  var netPnlInr = profit ? safeNumber(resolveProp(profit, ['v', 'a', 'abs', 'absolute', 'value', 'amount'], null)) : null;
                  var netPnlPct = profit ? safeNumber(resolveProp(profit, ['p', 'pct', 'percent', 'percentage'], null)) : null;

                  var mfeObj = t.mfe || t.mfeInfo || t.maxFavorableExcursion || null;
                  var maeObj = t.mae || t.maeInfo || t.maxAdverseExcursion || null;
                  var mfe = mfeObj ? safeNumber(resolveProp(mfeObj, ['a', 'abs', 'absolute', 'value', 'amount'], null)) : null;
                  var mfePct = mfeObj ? safeNumber(resolveProp(mfeObj, ['p', 'pct', 'percent', 'percentage'], null)) : null;
                  var mae = maeObj ? safeNumber(resolveProp(maeObj, ['a', 'abs', 'absolute', 'value', 'amount'], null)) : null;
                  var maePct = maeObj ? safeNumber(resolveProp(maeObj, ['p', 'pct', 'percent', 'percentage'], null)) : null;
                  if (mfe !== null || mae !== null) hasMfeMae = true;

                  var size = safeNumber(resolveProp(t, ['q', 's', 'size', 'contracts', 'volume', 'qty', 'quantity'], null));
                  var notional = String(resolveProp(t, ['notional', 'notionalValue', 'nv', 'turnover'], '') || '');

                  var cumPnlObj = t.cp || t.cumulativeProfit || t.cumulativePnl || null;
                  var cumulativePnlInr = cumPnlObj ? safeNumber(resolveProp(cumPnlObj, ['v', 'a', 'abs', 'absolute', 'value', 'amount'], null)) : null;
                  var cumulativePnlPct = cumPnlObj ? safeNumber(resolveProp(cumPnlObj, ['p', 'pct', 'percent', 'percentage'], null)) : null;

                  function buildTradeContext() {
                    return {
                      tradeNumber: tradeNumber,
                      side: sideStr,
                      netPnlInr: netPnlInr,
                      netPnlPct: netPnlPct,
                      mfe: mfe,
                      mfePct: mfePct,
                      mae: mae,
                      maePct: maePct,
                      size: size,
                      notional: notional,
                      cumulativePnlInr: cumulativePnlInr,
                      cumulativePnlPct: cumulativePnlPct,
                      strategyName: dsName,
                      hasMfeMae: (mfe !== null || mae !== null),
                    };
                  }

                  var ctx = buildTradeContext();

                  if (entry) {
                    var ePrice = resolveProp(entry, ['p', 'price', 'executionPrice', 'avgPrice'], null);
                    var eTime = resolveProp(entry, ['tm', 't', 'time', 'timestamp'], null);
                    var eLabel = resolveProp(entry, ['c', 'comment', 'label', 'id'], '');
                    var eType = resolveProp(entry, ['tp', 'type'], '');
                    if (ePrice !== null && eTime !== null) {
                      events.push({
                        time: Number(eTime), price: Number(ePrice),
                        side: sideStr !== 'unknown' ? sideStr : 'unknown',
                        label: String(eLabel),
                        isEntry: true, isExit: false,
                        source: 'trades',
                        studyName: dsName,
                        movePct: netPnlPct !== null ? netPnlPct : (profit && profit.p !== undefined ? Number(profit.p) : null),
                        _sourceHash: dsName + '_trades_' + ti,
                        _tradeContext: ctx,
                      });
                    }
                  }

                  if (exit) {
                    var xPrice = resolveProp(exit, ['p', 'price', 'executionPrice', 'avgPrice'], null);
                    var xTime = resolveProp(exit, ['tm', 't', 'time', 'timestamp'], null);
                    var xLabel = resolveProp(exit, ['c', 'comment', 'label', 'id'], '');
                    var xType = resolveProp(exit, ['tp', 'type'], '');
                    if (xPrice !== null && xTime !== null) {
                      events.push({
                        time: Number(xTime), price: Number(xPrice),
                        side: sideStr !== 'unknown' ? sideStr : 'unknown',
                        label: String(xLabel),
                        isEntry: false, isExit: true,
                        source: 'trades',
                        studyName: dsName,
                        movePct: netPnlPct !== null ? netPnlPct : (profit && profit.p !== undefined ? Number(profit.p) : null),
                        _sourceHash: dsName + '_trades_' + ti,
                        _tradeContext: ctx,
                      });
                    }
                  }
                } catch(e) {}
              }
            }

            // SECONDARY: filledOrders
            if (events.length === 0) {
              var filledOrders = rd.filledOrders;
              if (filledOrders && Array.isArray(filledOrders) && filledOrders.length > 0) {
                for (var oi = 0; oi < filledOrders.length; oi += 1) {
                  try {
                    var order = filledOrders[oi];
                    var time = resolveProp(order, ['time', 'timestamp', 'tm'], null);
                    var price = resolveProp(order, ['p', 'price', 'executionPrice', 'avgPrice'], null);
                    var side = String(resolveProp(order, ['b', 'side'], 'unknown'));
                    if (side === 'true') side = 'buy';
                    else if (side === 'false') side = 'sell';
                    side = side.toLowerCase();
                    var label = resolveProp(order, ['c', 'comment', 'label', 'text', 'id'], '');
                    var orderType = String(resolveProp(order, ['tp', 'type'], '')).toLowerCase();

                    var isEntry = orderType.includes('entry') || order.e === true;
                    var isExit = orderType.includes('exit') || orderType.includes('close') || orderType.includes('stop') || order.e === false;

                    if (price !== null) {
                      events.push({
                        time: time !== null ? Number(time) : null,
                        price: Number(price),
                        side: side,
                        label: String(label),
                        isEntry: isEntry,
                        isExit: isExit,
                        source: 'filledOrders',
                        studyName: dsName,
                        _sourceHash: dsName + '_filledOrders_' + oi,
                      });
                    }
                  } catch(e) {}
                }
              }
            }
          } catch(e) {}
        }

        // Label-based classification pass
        var entryPatterns = ['Long', 'Short', 'long', 'short'];
        var exitPatterns = ['Exit', 'exit', 'EOD', 'eod'];
        for (var ei = 0; ei < events.length; ei += 1) {
          var e = events[ei], l = e.label;
          if (!e.isEntry && !e.isExit) {
            for (var p = 0; p < entryPatterns.length; p++) {
              if (l.indexOf(entryPatterns[p]) >= 0 && !(/exit/i.test(l) || /eod/i.test(l))) {
                e.isEntry = true; break;
              }
            }
            for (var q = 0; q < exitPatterns.length; q++) {
              if (l.indexOf(exitPatterns[q]) >= 0) { e.isExit = true; break; }
            }
          }
          // Propagate side from _tradeContext if side is still unknown
          if (e.side === 'unknown' && e._tradeContext && e._tradeContext.side && e._tradeContext.side !== 'unknown') {
            e.side = e._tradeContext.side;
          }
        }

        if (events.length === 0 && foundReportData) {
          events.push({
            time: Date.now() / 1000, price: 0, side: 'unknown',
            label: 'no_events_found', isEntry: false, isExit: false, source: 'no_data',
          });
        }

        return { events: events, foundReportData: foundReportData, strategyName: strategyName, rawReportPayloads: rawReportPayloads, hasMfeMae: hasMfeMae };
      } catch(error) {
        return { events: [], error: error.message };
      }
    })()
  `);

  if (result?.error && result.error.includes('symbol_mismatch')) {
    return { events: [], error: 'stale_report_data', detail: result.error, updateReport };
  }

  if (result?.error) {
    return {
      events: [],
      error: result.error,
      detail: result.detail || result.error,
      strategyName: result.strategyName || null,
      rawReportPayloads: result.rawReportPayloads || [],
      hasMfeMae: result.hasMfeMae || false,
      updateReport,
    };
  }

  if (!result?.foundReportData && (!result?.events || result.events.length === 0)) {
    return { events: [], error: 'no_report_data', detail: 'No _reportData found on any data source', updateReport };
  }

  return {
    events: (result?.events || []).filter((e) => e.isEntry || e.isExit || e.label === 'no_events_found'),
    strategyName: result?.strategyName || null,
    rawReportPayloads: result?.rawReportPayloads || [],
    hasMfeMae: result?.hasMfeMae || false,
    updateReport,
  };
}


// ─── List-of-Trades MFE/MAE Fallback (pane-specific) ─────────────────────────

async function extractListOfTradesSnapshot(client, paneIndex) {
  try {
    // Focus the target pane first
    await cdpEvaluate(client, `
      (function() {
        var cwc = window.TradingViewApi._chartWidgetCollection;
        var charts = cwc.getAll();
        if (charts[${paneIndex}] && charts[${paneIndex}]._mainDiv) {
          charts[${paneIndex}]._mainDiv.click();
        }
      })()
    `);
    await sleep(500);

    // Open Strategy Tester for this pane
    await cdpEvaluate(client, `
      (function() {
        var bwb = window.TradingView && window.TradingView.bottomWidgetBar;
        if (bwb && typeof bwb.showWidget === 'function') bwb.showWidget('backtesting');
      })()
    `);
    await sleep(1500);

    // Click "List of trades" tab
    await cdpEvaluate(client, `
      (function() {
        var els = Array.from(document.querySelectorAll('*'));
        for (var i = 0; i < els.length; i++) {
          var t = (els[i].textContent || '').trim();
          if (t === 'List of trades' || t === 'List of Trades') {
            var r = els[i].getBoundingClientRect();
            if (r.width > 0 && r.height > 0) {
              els[i].click();
              return true;
            }
          }
        }
        return false;
      })()
    `);
    await sleep(3000);

    // Read trade table text across scroll positions. TradingView virtualizes this
    // table, so a single body.innerText read can miss older rows.
    const bodyTexts = await cdpEvaluate(client, `
      (async function() {
        function sleep(ms) { return new Promise(function(resolve) { setTimeout(resolve, ms); }); }
        function visible(el) {
          var r = el.getBoundingClientRect();
          return r.width > 0 && r.height > 0 && r.bottom > 0 && r.right > 0;
        }
        var texts = [];
        function capture() {
          var text = document.body && document.body.innerText;
          if (text && texts.indexOf(text) < 0) texts.push(text);
        }
        capture();

        var candidates = Array.from(document.querySelectorAll('*'))
          .filter(function(el) {
            if (!visible(el)) return false;
            if ((el.scrollHeight || 0) <= (el.clientHeight || 0) + 80) return false;
            var text = (el.innerText || '').trim();
            return /List of trades|Net P&L|Cumulative P&L|Favorable excursion|Adverse excursion/i.test(text);
          })
          .sort(function(a, b) {
            return ((b.scrollHeight || 0) - (b.clientHeight || 0)) - ((a.scrollHeight || 0) - (a.clientHeight || 0));
          })
          .slice(0, 6);

        for (var ci = 0; ci < candidates.length; ci += 1) {
          var el = candidates[ci];
          var originalTop = el.scrollTop;
          var maxTop = Math.max(0, (el.scrollHeight || 0) - (el.clientHeight || 0));
          var steps = Math.min(20, Math.max(3, Math.ceil(maxTop / Math.max(1, el.clientHeight || 1))));
          for (var step = 0; step <= steps; step += 1) {
            el.scrollTop = Math.round(maxTop * step / steps);
            el.dispatchEvent(new Event('scroll', { bubbles: true }));
            await sleep(80);
            capture();
          }
          el.scrollTop = originalTop;
        }
        capture();
        return texts;
      })()
    `, { awaitPromise: true, returnByValue: true });

    const texts = Array.isArray(bodyTexts) ? bodyTexts : [bodyTexts].filter(Boolean);
    const byKey = new Map();
    let sawListHeader = false;
    let hasTradeLikeText = false;
    for (const text of texts) {
      if (!text || typeof text !== 'string') continue;
      if (/List of trades/i.test(text)) sawListHeader = true;
      if (/(Entry Candle|Initial SL|Trailing SL|EOD Exit|\\d+\\s*(long|short))/i.test(text)) {
        hasTradeLikeText = true;
      }
      for (const trade of parseTradeTableText(text)) {
        const key = [
          trade.tradeNumber,
          trade.entryTimeLocal || trade.entryTimestamp || '',
          trade.exitTimeLocal || trade.exitTimestamp || '',
          trade.entryPrice,
          trade.exitPrice,
        ].join('|');
        byKey.set(key, trade);
      }
    }

    return {
      trades: Array.from(byKey.values()).sort((a, b) => (a.tradeNumber || 0) - (b.tradeNumber || 0)),
      textSamples: texts.length,
      sawListHeader,
      hasTradeLikeText,
      tableHash: hashString(texts.join('\n---snapshot---\n')),
    };
  } catch (e) {
    return { trades: [], textSamples: 0, sawListHeader: false, hasTradeLikeText: false, error: e.message };
  }
}

async function extractListOfTradesMFE(client, paneIndex) {
  const snapshot = await extractListOfTradesSnapshot(client, paneIndex);
  return snapshot && !snapshot.error ? snapshot.trades : null;
}

// ─── CDP Recovery ────────────────────────────────────────────────────────────

// ─── Screenshots ─────────────────────────────────────────────────────────────

async function capturePaneScreenshotCDP(client, outputDir, outputStem) {
  try {
    mkdirSync(outputDir, { recursive: true });
    const { data } = await client.Page.captureScreenshot({ format: 'png' });
    const filePath = join(outputDir, `${outputStem}.png`);
    writeFileSync(filePath, Buffer.from(data, 'base64'));
    return filePath;
  } catch {
    return null;
  }
}

// ─── Checkpoint ──────────────────────────────────────────────────────────────

function loadCheckpoint(checkpointPath) {
  if (!existsSync(checkpointPath)) return null;
  return JSON.parse(readFileSync(checkpointPath, 'utf8'));
}

function saveCheckpoint(checkpointPath, data) {
  writeFileSync(checkpointPath, JSON.stringify(data, null, 2) + '\n');
}

// ─── CDP Recovery ────────────────────────────────────────────────────────────

async function isCDPHealthy(client) {
  try {
    await cdpEvaluate(client, '1 + 1');
    return true;
  } catch {
    return false;
  }
}

async function attemptCDPReconnect(health, options) {
  console.error(`[recovery] CDP disconnected, attempting reconnect...`);

  // Run healthcheck first
  let hc = await runHealthcheck();
  if (hc.status !== 'running') {
    if (options.repair) {
      console.error(`[recovery] TV not healthy, running repair...`);
      hc = await runHealthcheckRepair();
      if (hc.status !== 'running') {
        throw new Error(`CDP recovery failed: TV health check failed after repair`);
      }
    } else {
      throw new Error(`CDP recovery failed: TV not healthy (${hc.status})`);
    }
  }

  await sleep(2000);

  const client = await getCDPClient();
  console.error(`[recovery] reconnected to CDP`);

  // Re-verify layout
  const layoutInfo = await verifyLayout(client);
  if (!layoutInfo.valid) {
    await closeCDPClient(client);
    throw new Error(`CDP recovery failed: layout invalid after reconnect (${layoutInfo.reason})`);
  }
  console.error(`[recovery] layout verified after reconnect`);

  return { client, health: hc, layoutInfo };
}

// ─── Main ────────────────────────────────────────────────────────────────────

async function main() {
  registerTargetLockCleanup();
  const args = parseArgs(process.argv.slice(2));
  const dateExplicitlyPassed = process.argv.includes('--date');
  let targetDate = args.date || DEFAULT_DATE;
  const targetStartDate = args.startDate || targetDate;
  const targetEndDate = args.endDate || null;
  const watchlistName = args.watchlist || null;
  const outputRoot = args.outputRoot || OUTPUT_ROOT;
  let dateDir = join(outputRoot, targetDate);
  const scanConfig = args.singlePane
    ? [{
        quadrant: args.scanLabel || 'MAIN',
        pane: Number(args.paneIndex || 0),
        label: args.scanLabel || 'MAIN',
        strategy_keywords: [],
        strategy_name: args.strategyName || null,
      }]
    : QUADRANT_CONFIG;
  const expectedResultsPerSymbol = scanConfig.length;

  function resolveLatestRunDir(dateDir) {
    if (!existsSync(dateDir)) return null;
    const entries = readdirSync(dateDir, { withFileTypes: true });
    const runDirs = entries
      .filter((e) => e.isDirectory() && e.name.startsWith('run_'))
      .map((e) => join(dateDir, e.name))
      .sort()
      .reverse();
    for (const dir of runDirs) {
      if (existsSync(join(dir, 'checkpoint.json'))) return dir;
    }
    return runDirs[0] || null;
  }

  let runDir;
  if (args.runDir) {
    runDir = args.runDir;
    if (!existsSync(runDir)) {
      fail(`--run-dir does not exist: ${runDir}`);
    }
  } else if (args.resume) {
    runDir = resolveLatestRunDir(dateDir);
    if (!runDir) {
      fail(`--resume specified but no prior run found under ${dateDir}. Use --run-dir to point to a specific run.`);
    }
    console.error(`[resume] using latest run: ${runDir}`);

    // Restore original date from manifest unless --date was explicitly given
    if (!dateExplicitlyPassed) {
      const manifestPath = join(runDir, 'run_manifest.json');
      if (existsSync(manifestPath)) {
        try {
          const manifest = JSON.parse(readFileSync(manifestPath, 'utf8'));
          if (manifest.args?.date) {
            targetDate = manifest.args.date;
            dateDir = join(outputRoot, targetDate);
            console.error(`[resume] restored date from manifest: ${targetDate}`);
          }
        } catch {
          console.error(`[resume] could not read manifest, using default date: ${targetDate}`);
        }
      }
    }
  } else {
    const runTs = new Date().toISOString().replace(/[:.]/g, '-');
    runDir = join(dateDir, `run_${runTs}`);
  }
  mkdirSync(runDir, { recursive: true });

  const screenshotsDir = join(runDir, 'screenshots');
  mkdirSync(screenshotsDir, { recursive: true });

  const checkpointPath = join(runDir, 'checkpoint.json');
  const manifestPath = join(runDir, 'run_manifest.json');
  const healthPath = join(runDir, 'scan_health.json');

  const cdpTarget = await selectCDPTargetForRun(runDir, {
    expectedPaneCount: args.singlePane ? 1 : 4,
    scanLabel: args.singlePane ? args.scanLabel : '',
    requireWatchlist: !!args.watchlist,
  });

  console.error(`[preflight] checking TradingView health...`);

  let health = await runHealthcheck();
  if (health.status !== 'running') {
    if (args.repair) {
      console.error(`[preflight] TV not healthy (${health.reason}), running repair...`);
      health = await runHealthcheckRepair();
      if (health.status !== 'running') {
        fail(`TradingView health check failed after repair: ${JSON.stringify(health)}`);
      }
    } else {
      fail(`TradingView is not healthy: ${JSON.stringify(health)}. Use --repair to auto-fix.`);
    }
  }
  console.error(`[preflight] TV health: OK`);

  let client;
  try {
    client = await getCDPClient();
  } catch (error) {
    if (args.repair) {
      console.error(`[preflight] CDP connection failed, running repair...`);
      await runHealthcheckRepair();
      await sleep(3000);
      client = await getCDPClient();
    } else {
      fail(`Cannot connect to TradingView CDP: ${error.message}. Use --repair to auto-fix.`);
    }
  }

  console.error(`[preflight] verifying ${args.singlePane ? 'single-pane' : '4-pane'} layout...`);
  const layoutInfo = await verifyLayout(client, args.singlePane ? 1 : 4);
  if (!layoutInfo.valid) {
    fail(`${args.singlePane ? 'single-pane' : '4-pane'} layout not verified: ${layoutInfo.reason}`);
  }
  console.error(`[preflight] layout: ${layoutInfo.layout} (${layoutInfo.chart_count} panes)`);

  // ─── Load or initialize checkpoint ──────────────────────────────────────────

  let checkpoint = loadCheckpoint(checkpointPath);
  let allResults = [];
  let failures = [];
  let allRawEvents = [];
  let visitedSymbols = [];
  let scanSymbols = [];
  let completedSymbols = new Set();
  let skippedSymbols = [];
  let skippedSymbolSet = new Set();
  let currentScanIndex = 0;
  let plannedSymbols = [];
  let navigationMode = args.navigationMode;

  // Determine effective navigation mode
  if (args.symbols) {
    // --symbols override always uses chart.setSymbol
    navigationMode = 'symbol-api';
  } else if (args.watchlist) {
    if (navigationMode === 'auto') {
      navigationMode = 'symbol-api'; // strict default: symbol-api after watchlist inventory
    }
  } else {
    // Strict default: without explicit --watchlist or --symbols, still use symbol-api
    navigationMode = 'symbol-api';
  }

  if (args.resume && checkpoint) {
    console.error(`[resume] continuing from checkpoint: ${checkpoint.completedSymbols?.length || 0} symbols completed, ${checkpoint.allResults?.length || 0} quadrant results`);
    allResults = [...(checkpoint.allResults || [])];
    failures = [...(checkpoint.failures || [])];
    visitedSymbols = [...(checkpoint.visitedSymbols || [])];
    completedSymbols = new Set(checkpoint.completedSymbols || []);
    skippedSymbols = [...(checkpoint.skippedSymbols || [])];
    skippedSymbolSet = new Set(skippedSymbols.map((s) => s.symbol));
    currentScanIndex = checkpoint.nextScanIndex || 0;

    // Rebuild plannedSymbols from checkpoint, else from live inventory or watchlist_symbols.txt
    if (checkpoint.plannedSymbols && checkpoint.plannedSymbols.length > 0) {
      plannedSymbols = [...checkpoint.plannedSymbols];
      console.error(`[resume] loaded ${plannedSymbols.length} planned symbols from checkpoint`);
    } else if (navigationMode !== 'row') {
      const symbolsPath = join(runDir, 'watchlist_symbols.txt');
      if (existsSync(symbolsPath)) {
        const content = readFileSync(symbolsPath, 'utf8').trim();
        plannedSymbols = content ? content.split('\n').map((s) => s.trim().toUpperCase()).filter(Boolean) : [];
        console.error(`[resume] rebuilt ${plannedSymbols.length} planned symbols from watchlist_symbols.txt`);
      }
    }

    const inventoryStopReason = checkpoint.inventoryDiagnostics?.stopReason || '';
    const dynamicInventoryProven = ['end_reached', 'stable_window_exhausted', 'expected_last_end_reached'].includes(inventoryStopReason);
    const incompleteExpectedPlan = args.expectedCount && plannedSymbols.length > 0 && plannedSymbols.length < args.expectedCount;
    const unprovenDynamicPlan = !args.expectedCount && args.watchlist && navigationMode !== 'row' &&
      plannedSymbols.length > 0 && !dynamicInventoryProven;
    const boundaryValidation = validateSymbolBoundaries(plannedSymbols, args.expectedFirstSymbol, args.expectedLastSymbol);
    const boundaryInvalidPlan = plannedSymbols.length > 0 && !boundaryValidation.valid;
    if (incompleteExpectedPlan || unprovenDynamicPlan || boundaryInvalidPlan) {
      const detail = args.expectedCount
        ? `${plannedSymbols.length}/${args.expectedCount}`
        : boundaryInvalidPlan
          ? boundaryValidation.reason
          : `${plannedSymbols.length} symbols, stopReason=${inventoryStopReason || 'unknown'}`;
      console.error(`[resume] planned symbol set incomplete/unproven (${detail}), re-running live inventory...`);
      plannedSymbols = [];
    }

    if (plannedSymbols.length === 0 && args.watchlist) {
      console.error(`[resume] no complete plannedSymbols available, running live inventory...`);
      await openWatchlistPanel(client);
      const switchResult = await switchWatchlist(client, watchlistName);
      console.error(`[resume] switched to "${switchResult.watchlist}"`);
      const inventory = await inventoryWatchlistSymbols(client, args.expectedCount, runDir, {
        expectedWatchlistName: watchlistName,
        expectedFirstSymbol: args.expectedFirstSymbol,
        expectedLastSymbol: args.expectedLastSymbol,
      });
      if (!inventory.complete) fail(inventory.failureReason);
      plannedSymbols = inventory.symbols;
      checkpoint.plannedSymbols = plannedSymbols;
      checkpoint.inventoryDiagnostics = {
        passes: inventory.passes,
        windows: inventory.windows,
        firstSymbol: inventory.firstSymbol,
        lastSymbol: inventory.lastSymbol,
        expectedCount: inventory.expectedCount,
        expectedFirstSymbol: inventory.expectedFirstSymbol,
        expectedLastSymbol: inventory.expectedLastSymbol,
        expectedLastIndex: inventory.expectedLastIndex,
        symbolsAfterExpectedLast: inventory.symbolsAfterExpectedLast,
        expectedWatchlistName: inventory.expectedWatchlistName,
        count: inventory.count,
        stopReason: inventory.stopReason,
      };
    }

    // Find first incomplete symbol
    if (plannedSymbols.length > 0) {
      let newIndex = 0;
      for (let si = 0; si < plannedSymbols.length; si += 1) {
        if (!completedSymbols.has(plannedSymbols[si])) {
          newIndex = si;
          break;
        }
      }
      currentScanIndex = newIndex;
      console.error(`[resume] first incomplete symbol at index ${currentScanIndex}: ${plannedSymbols[currentScanIndex] || 'N/A'}`);
    }

    // Rebuild CSV/JSONL outputs from checkpoint data
    buildOutputsFromResults(runDir, allResults);
    // Rebuild raw_strategy_reports.jsonl from checkpoint archive (truncate first)
    if (checkpoint.rawReportArchive && checkpoint.rawReportArchive.length > 0) {
      const rawReportsPath = join(runDir, 'raw_strategy_reports.jsonl');
      // Truncate first to avoid duplicates from previous rebuilds
      writeFileSync(rawReportsPath, '');
      for (const entry of checkpoint.rawReportArchive) {
        writeFileSync(rawReportsPath, JSON.stringify(entry) + '\n', { flag: 'a' });
      }
      console.error(`[resume] rebuilt raw_strategy_reports.jsonl from ${checkpoint.rawReportArchive.length} archive entries`);
    }
    console.error(`[resume] rebuilt CSV/JSONL outputs from checkpoint`);
  } else if (!args.symbols) {
    // Initialize fresh checkpoint
    checkpoint = {
      completedSymbols: [],
      allResults: [],
      failures: [],
      visitedSymbols: [],
      skippedSymbols: [],
      plannedSymbols: [],
      rawReportArchive: [],
      nextScanIndex: 0,
      startTime: new Date().toISOString(),
    };

    // Open watchlist panel and switch to named watchlist
    await openWatchlistPanel(client);
    console.error(`[watchlist] switching to "${watchlistName}"...`);
    const switchResult = await switchWatchlist(client, watchlistName);
    console.error(`[watchlist] switched to "${switchResult.watchlist}"`);

    if (navigationMode === 'row') {
      // Row mode: discover symbols as we go
      const rowCount = await getWatchlistRowCount(client);
      console.error(`[watchlist] initial row count: ${rowCount}`);
      writeFileSync(join(runDir, 'watchlist_symbols.txt'), '');
    } else {
      // symbol-api mode: run inventory pass to collect all symbols
        const inventory = await inventoryWatchlistSymbols(client, args.expectedCount, runDir, {
          expectedWatchlistName: watchlistName,
          expectedFirstSymbol: args.expectedFirstSymbol,
          expectedLastSymbol: args.expectedLastSymbol,
        });
        if (!inventory.complete) fail(inventory.failureReason);
        plannedSymbols = inventory.symbols;
        checkpoint.plannedSymbols = plannedSymbols;
        checkpoint.inventoryDiagnostics = {
          passes: inventory.passes,
          windows: inventory.windows,
          firstSymbol: inventory.firstSymbol,
          lastSymbol: inventory.lastSymbol,
          expectedCount: inventory.expectedCount,
          expectedFirstSymbol: inventory.expectedFirstSymbol,
          expectedLastSymbol: inventory.expectedLastSymbol,
          expectedLastIndex: inventory.expectedLastIndex,
          symbolsAfterExpectedLast: inventory.symbolsAfterExpectedLast,
          expectedWatchlistName: inventory.expectedWatchlistName,
          count: inventory.count,
          stopReason: inventory.stopReason,
        };
        console.error(`[watchlist] inventory complete: ${plannedSymbols.length} symbols planned`);
      }
  } else {
    // --symbols override: use static list
    scanSymbols = args.symbols.split(',').map((s) => s.trim().toUpperCase()).filter(Boolean);
    console.error(`[symbols] using --symbols override: ${scanSymbols.length} symbols`);
    writeFileSync(join(runDir, 'watchlist_symbols.txt'), scanSymbols.join('\n') + '\n');
    plannedSymbols = [...scanSymbols];

    checkpoint = {
      completedSymbols: [],
      allResults: [],
      failures: [],
      visitedSymbols: [],
      skippedSymbols: [],
      plannedSymbols,
      rawReportArchive: [],
      nextScanIndex: 0,
      startTime: new Date().toISOString(),
    };
  }

  // ─── Run manifest ───────────────────────────────────────────────────────────

  const manifest = {
    args: {
      date: targetDate,
      startDate: targetStartDate,
      endDate: targetEndDate,
      watchlist: watchlistName,
      symbols: args.symbols || null,
      startIndex: args.startIndex,
      startSymbol: args.startSymbol || null,
      limit: args.limit,
      expectedCount: args.expectedCount,
      expectedFirstSymbol: args.expectedFirstSymbol || null,
      expectedLastSymbol: args.expectedLastSymbol || null,
      navigationMode: args.navigationMode,
      effectiveNavigationMode: navigationMode,
      singlePane: args.singlePane,
      paneIndex: args.paneIndex,
      scanLabel: args.scanLabel,
      strategyName: args.strategyName,
      resume: args.resume,
      repair: args.repair,
      noScreenshots: args.noScreenshots,
      debugScreenshots: args.debugScreenshots,
      stayOpen: args.stayOpen,
      noAnalyze: args.noAnalyze,
      inrPnlMode: args.inrPnlMode,
      outputRoot,
      cdpPort: selectedCDPPort || DEFAULT_CDP_PORT,
      cdpTargetId: cdpTarget.id,
      cdpTargetSelection: cdpTarget.mode,
    },
    paneMap: scanConfig.map((q) => ({ quadrant: q.quadrant, pane: q.pane, label: q.label, strategyName: q.strategy_name || null })),
    health: health,
    layout: layoutInfo,
    runDir,
    startedAt: new Date().toISOString(),
  };
  writeFileSync(manifestPath, JSON.stringify(manifest, null, 2) + '\n');

  // ─── Scan health ────────────────────────────────────────────────────────────

  const targetDateWarning = isTradingHolidayLikely(targetDate);
  if (targetDateWarning) {
    console.error(`[warning] target date ${targetDate} may be non-trading: ${targetDateWarning}`);
  }

  const scanHealth = {
    stopReason: null,
    stopReasonDetail: null,
    cdpReconnects: 0,
    staleRetries: 0,
    manualReviewPanes: 0,
    duplicateLoopCount: 0,
    timingMetrics: [],
    navigationMode,
    plannedSymbolCount: plannedSymbols.length || 0,
    lastRenderedWindow: null,
    watchlistBoundaryEvents: [],
    targetDateWarning: targetDateWarning || null,
  };

  // ─── Health write helper ────────────────────────────────────────────────────

  function writeScanHealth() {
    writeFileSync(healthPath, JSON.stringify(scanHealth, null, 2) + '\n');
  }
  // Write initial health
  writeScanHealth();

  function writeSkippedSymbols() {
    writeCsv(
      join(runDir, 'skipped_symbols.csv'),
      skippedSymbols,
      ['symbol', 'reason', 'detail', 'index', 'skipped_at'],
    );
  }

  function markSymbolSkipped(symbol, reason, detail, scanIndex) {
    if (skippedSymbolSet.has(symbol)) return;
    const row = {
      symbol,
      reason: reason || 'symbol_skipped',
      detail: detail || '',
      index: scanIndex,
      skipped_at: new Date().toISOString(),
    };
    skippedSymbols.push(row);
    skippedSymbolSet.add(symbol);
    completedSymbols.add(symbol);
    checkpoint.skippedSymbols = skippedSymbols;
    checkpoint.completedSymbols = Array.from(completedSymbols);
    checkpoint.nextScanIndex = scanIndex + 1;
    writeSkippedSymbols();
    saveCheckpoint(checkpointPath, checkpoint);
  }

  // ─── Strategy Tester: Open and keep open ────────────────────────────────────

  if (args.stayOpen) {
    console.error(`[strategy-tester] opening and keeping open...`);
    await openStrategyTester(client);
    await triggerReportComputation(client);
  }

  // ─── Handle --start-symbol or --start-index ─────────────────────────────────

  if (args.startSymbol && navigationMode === 'row') {
    console.error(`[nav] navigating to start symbol: ${args.startSymbol}`);
    await selectWatchlistRowBySymbol(client, args.startSymbol);
    await sleep(1000);
    currentScanIndex = args.startIndex || 0;
  } else if (args.startIndex > 0 && navigationMode === 'row') {
    console.error(`[nav] starting from index: ${args.startIndex}`);
    for (let i = 0; i < args.startIndex; i += 1) {
      await selectNextWatchlistRow(client);
    }
    currentScanIndex = args.startIndex;
  } else if (args.startSymbol && plannedSymbols.length > 0) {
    // symbol-api mode: find the start symbol in plannedSymbols
    const idx = plannedSymbols.findIndex((s) => s === args.startSymbol);
    if (idx >= 0) {
      currentScanIndex = idx;
      console.error(`[nav] start symbol "${args.startSymbol}" found at index ${idx}`);
    } else {
      console.error(`[nav] start symbol "${args.startSymbol}" not found in planned symbols`);
      currentScanIndex = args.startIndex || 0;
    }
  } else if (args.startIndex > 0 && plannedSymbols.length > 0) {
    currentScanIndex = args.startIndex;
  }

  // ─── Main scan loop ─────────────────────────────────────────────────────────

  let stopReason = null;
  let symbolCount = 0;
  let lastSymbol = null;
  let duplicateCount = 0;
  const MAX_DUPLICATES = 2; // Allow one recovery advance

  async function processCurrentSymbol(symbol, scanIndex) {
    const symTiming = {
      symbol,
      selectionLatency: 0,
      paneSyncLatency: 0,
      reportReadyLatency: 0,
      extractionLatency: 0,
      totalLatency: 0,
      quadrantLatencies: {},
    };
    const symStart = now();

    console.error(`[scan] ${symbol} (idx=${scanIndex})...`);

    // Step 1: Wait for all panes to sync to this symbol
    const syncStart = now();
    let paneSync;
    try {
      paneSync = await withTimeout(
        waitForAllPanesReady(client, symbol, PANE_SYNC_TIMEOUT_MS, scanConfig),
        PANE_SYNC_TIMEOUT_MS + 5000,
        'paneSync',
      );
    } catch (e) {
      paneSync = { allReady: false, paneStatus: {}, error: e.message };
    }
    symTiming.paneSyncLatency = elapsed(syncStart);

    if (!paneSync.allReady) {
      console.error(`  [warn] not all panes synced: ${JSON.stringify(paneSync.paneStatus)}`);
    }

    // Step 2: Process each quadrant

    const rawReportsPath = join(runDir, 'raw_strategy_reports.jsonl');
    function saveQuadrantRawReport({ q, extractionResult, extractionMeta }) {
      const mergedExtractionMeta = {
        ...(extractionResult?.updateReport ? { updateReport: extractionResult.updateReport } : {}),
        ...(extractionMeta || {}),
      };
      const payload = buildRawReportPayload({
        symbol, quadrant: q.quadrant, pane: q.pane,
        strategyName: extractionResult?.strategyName || '',
        extractionResult: extractionResult || {},
        extractionMeta: mergedExtractionMeta,
      });
      writeFileSync(rawReportsPath, JSON.stringify(payload) + '\n', { flag: 'a' });
      // Archive in checkpoint for resume rebuild
      if (!checkpoint.rawReportArchive) checkpoint.rawReportArchive = [];
      checkpoint.rawReportArchive.push(payload);
    }

    for (const q of scanConfig) {
      const qKey = `${symbol}/${q.quadrant}`;
      const qLabel = `${q.quadrant}@pane${q.pane}`;
      const qStart = now();

      // Skip if already extracted (from checkpoint resume)
      const alreadyDone = allResults.find(
        (r) => r.symbol === symbol && r.quadrant === q.quadrant && (r.needsManualReview || r.trades || r.noEvents !== undefined || r.status),
      );
      if (alreadyDone) {
        console.error(`  [${qLabel}] already extracted, skipping`);
        continue;
      }

      let retryCount = 0;
      const MAX_RETRIES = 2;
      let quadrantDone = false;

      while (retryCount < MAX_RETRIES && !quadrantDone) {
        try {
          // Check if pane synced
          if (!paneSync?.paneStatus?.[q.quadrant]?.ready) {
            // Can't process — mark for review
            console.error(`  [${qLabel}] pane not synced, marking needs_manual_review`);
            const statusRow = {
              symbol, quadrant: q.quadrant,
              status: 'needs_manual_review',
              reason: paneSync.paneStatus?.[q.quadrant]?.reason || 'pane_not_synced',
              closed_trades: 0, open_trades: 0, screenshot: '',
            };
            allResults.push({ symbol, quadrant: q.quadrant, needsManualReview: true, trades: [], openTrades: [], error: statusRow.reason, noEvents: false });
            saveQuadrantRawReport({ q, extractionResult: { error: statusRow.reason, strategyName: null }, extractionMeta: { pane_not_synced: true } });
            scanHealth.manualReviewPanes += 1;
            quadrantDone = true;
            break;
          }

          // Extract events
          console.error(`  [${qLabel}] extracting strategy data...`);
          const extStart = now();
          const raw = await withTimeout(
            extractPaneChartEvents(client, q.pane, symbol, q.strategy_name || null),
            REPORT_READY_TIMEOUT_MS,
            `extract_${qLabel}`,
          );
          symTiming.quadrantLatencies[q.quadrant] = elapsed(extStart);

          // Strict params verification: validate pane config matches expected quadrant
          let paramsFingerprint = '';
          let paramsValid = true;
          let paramsFailureReason = '';
          try {
            const paramsCheck = await withTimeout(
              verifyPaneParams(client, q.pane, symbol, q.quadrant, q.strategy_keywords),
              10000,
              `verify_params_${qLabel}`,
            );
            if (paramsCheck?.valid) {
              paramsFingerprint = paramsCheck.fingerprint || '';
              if (!paramsFingerprint) {
                console.error(`  [${qLabel}] FAIL: missing strategy fingerprint — marking wrong_params`);
                paramsValid = false;
                paramsFailureReason = 'wrong_params';
              }
            } else {
              console.error(`  [${qLabel}] FAIL: params verification failed: ${paramsCheck?.error || 'unknown'} — marking wrong_params`);
              paramsValid = false;
              paramsFailureReason = paramsCheck?.error === 'symbol_mismatch' ? 'stale_report_data' : 'wrong_params';
            }
          } catch (e) {
            console.error(`  [${qLabel}] params verification error: ${e.message}`);
            paramsValid = false;
            paramsFailureReason = 'wrong_params';
          }

          // Fail closed on params failure — do not proceed with extraction
          if (!paramsValid) {
            allResults.push({
              symbol, quadrant: q.quadrant,
              needsManualReview: true,
              trades: [], openTrades: [],
              error: paramsFailureReason,
              reason: paramsFailureReason,
              noEvents: false,
            });
            saveQuadrantRawReport({ q, extractionResult: { error: paramsFailureReason, strategyName: null }, extractionMeta: { paramsVerificationFailed: true, reason: paramsFailureReason } });
            scanHealth.manualReviewPanes += 1;
            quadrantDone = true;
            break;
          }

          if (raw?.error === 'stale_report_data') {
            console.error(`  [${qLabel}] stale report data detected, retrying...`);
            retryCount += 1;
            scanHealth.staleRetries += 1;
            // Re-trigger computation
            await closeStrategyTester(client);
            await sleep(500);
            await openStrategyTester(client);
            await triggerReportComputation(client);
            await sleep(1000);
            continue;
          }

          if (raw?.error === 'no_report_data') {
            console.error(`  [${qLabel}] no report data found, marking needs_manual_review`);
            let screenshotPath = null;
            if (args.debugScreenshots) {
              screenshotPath = await capturePaneScreenshotCDP(client, screenshotsDir, `${symbol}_${q.quadrant}_no_report`);
            }
            allResults.push({
              symbol, quadrant: q.quadrant,
              needsManualReview: true,
              trades: [], openTrades: [],
              error: 'no_report_data',
              reason: 'no_report_data',
              noEvents: false,
              screenshot: screenshotPath || '',
            });
            saveQuadrantRawReport({ q, extractionResult: raw, extractionMeta: { status: 'missing_report' } });
            scanHealth.manualReviewPanes += 1;
            quadrantDone = true;
            break;
          }

          if (raw?.error) {
            console.error(`  [${qLabel}] FAIL: ${raw.error}${raw.detail ? ` — ${raw.detail}` : ''}`);
            let screenshotPath = null;
            if (args.debugScreenshots) {
              screenshotPath = await capturePaneScreenshotCDP(client, screenshotsDir, `${symbol}_${q.quadrant}_${raw.error}`);
            }
            allResults.push({
              symbol, quadrant: q.quadrant,
              needsManualReview: true,
              trades: [], openTrades: [],
              error: raw.detail || raw.error,
              reason: raw.error,
              noEvents: false,
              screenshot: screenshotPath || '',
            });
            saveQuadrantRawReport({ q, extractionResult: raw, extractionMeta: { status: raw.error, updateReport: raw.updateReport || null } });
            scanHealth.manualReviewPanes += 1;
            quadrantDone = true;
            break;
          }

          const rawEvents = raw?.events || [];
          const hasNoEvents = rawEvents.length === 0 || rawEvents.some((e) => e.label === 'no_events_found');
          const normalized = normalizeEvents(rawEvents);

          // Save raw events
          for (const ne of normalized) {
            allRawEvents.push({
              symbol,
              quadrant: q.quadrant,
              pane: q.pane,
              ...ne,
              raw_event: JSON.stringify(ne.raw_event),
            });
          }

          if (hasNoEvents || normalized.length === 0) {
            console.error(`  [${qLabel}] no events found on first read`);

            // Fast: poll direct _reportData snapshots to confirm empty state stability.
            // No second full extraction, no panel reopen, no List-of-trades click.
            const firstRawPayload = raw?.rawReportPayloads?.[0] || {};
            const reportSourceFingerprint = (raw?.rawReportPayloads || []).map((p) => p.studyName || '').filter(Boolean).join('|');
            const firstCanonicalPayload = {
              symbol,
              studyFingerprint: reportSourceFingerprint,
              tradeCount: firstRawPayload.tradeCount ?? 0,
              filledOrderCount: firstRawPayload.filledOrderCount ?? 0,
              trades: (firstRawPayload.trades || []).map((t) => ({ n: t.tn || t.n || 0, side: t.side || '' })),
              filledOrders: (firstRawPayload.filledOrders || []).map((o) => ({ label: o.label || '' })),
            };
            const firstReportHash = hashReportPayload(firstCanonicalPayload);
            let snapshotConsistent = false;
            let snapshotMethod = '';
            let snapshotReason = '';
            let snapshotDetail = '';
            let snapshotReportHash = '';
            let snapshotFingerprint = '';
            let snapshotTradeCount = 0;
            let snapshotFilledOrderCount = 0;
            try {
              const stability = await withTimeout(
                pollEmptyReportStability(client, q.pane, symbol, firstReportHash),
                EMPTY_CONFIRM_TIMEOUT_MS,
                `snapshot_poll_${qLabel}`,
              );
              snapshotMethod = stability.method;
              snapshotReason = stability.reason;
              snapshotDetail = stability.detail;
              snapshotReportHash = stability.reportHash || '';
              snapshotFingerprint = stability.studyFingerprint || paramsFingerprint;
              snapshotTradeCount = stability.tradeCount ?? 0;
              snapshotFilledOrderCount = stability.filledOrderCount ?? 0;

              if (stability.stable) {
                snapshotConsistent = true;
                console.error(`  [${qLabel}] snapshot poll: empty state confirmed (${stability.method})`);
              } else {
                console.error(`  [${qLabel}] snapshot poll: ${stability.reason} — ${stability.detail}`);
              }
            } catch (e) {
              console.error(`  [${qLabel}] snapshot poll failed: ${e.message} — empty state NOT confirmed`);
              snapshotReason = 'read_error';
              snapshotDetail = e.message;
            }

            if (!snapshotConsistent) {
              // Empty state not stable — mark as unverified
              let screenshotPath = null;
              if (args.debugScreenshots) {
                screenshotPath = await capturePaneScreenshotCDP(client, screenshotsDir, `${symbol}_${q.quadrant}_unverified`);
              }
              allResults.push({
                symbol, quadrant: q.quadrant,
                needsManualReview: true,
                trades: [], openTrades: [],
                noEvents: false,
                error: snapshotReason === 'repeated_read_mismatch' ? 'repeated_read_mismatch' : snapshotReason || 'snapshot_poll_unstable',
                reason: snapshotReason === 'missing_report' ? 'no_report_data' : snapshotReason || 'stale_report_data',
                screenshot: screenshotPath || '',
                closedTrades: 0,
                openTradeCount: 0,
                _strategyFingerprint: snapshotFingerprint || paramsFingerprint,
                _reportHash: snapshotReportHash || firstReportHash,
                _retryCount: retryCount,
                _emptyConfirmMethod: snapshotMethod,
                _snapshotReason: snapshotReason,
                _snapshotDetail: snapshotDetail,
                _snapshotTradeCount: snapshotTradeCount,
                _snapshotFilledOrderCount: snapshotFilledOrderCount,
              });
              saveQuadrantRawReport({ q, extractionResult: raw, extractionMeta: { status: snapshotReason || 'snapshot_poll_unstable', emptyConfirmMethod: snapshotMethod, snapshotReason, snapshotDetail } });
              scanHealth.manualReviewPanes += 1;
            } else {
              let screenshotPath = null;
              if (args.debugScreenshots) {
                screenshotPath = await capturePaneScreenshotCDP(client, screenshotsDir, `${symbol}_${q.quadrant}_no_trade`);
              }
              allResults.push({
                symbol, quadrant: q.quadrant,
                needsManualReview: false,
                trades: [], openTrades: [],
                noEvents: true,
                status: 'certified_no_trade',
                certifiedNoTrade: true,
                screenshot: screenshotPath || '',
                closedTrades: 0,
                openTradeCount: 0,
                _strategyFingerprint: snapshotFingerprint || paramsFingerprint,
                _reportHash: snapshotReportHash || firstReportHash,
                _retryCount: retryCount,
                _repeatedReadEmpty: true,
                _secondReadConfirmed: true,
                _emptyConfirmMethod: snapshotMethod || 'snapshot_poll',
                _snapshotReason: snapshotReason,
                _snapshotDetail: snapshotDetail,
                _snapshotTradeCount: snapshotTradeCount,
                _snapshotFilledOrderCount: snapshotFilledOrderCount,
                rawEvents: normalized.map((ne) => ({
                  symbol,
                  quadrant: q.quadrant,
                  pane: q.pane,
                  ...ne,
                  raw_event: JSON.stringify(ne.raw_event),
                })),
              });
              saveQuadrantRawReport({ q, extractionResult: raw, extractionMeta: { status: 'certified_no_trade', secondReadConfirmed: true, emptyConfirmMethod: snapshotMethod } });
            }
          } else {
            // Pair trades
            let effectiveNormalized = normalized;
            let rawForOutput = raw;
            let { paired, openEntries } = pairTrades(effectiveNormalized, targetStartDate, targetEndDate);
            const strategyName = raw?.strategyName || '';

            // In normal mode, _reportData.trades is the authoritative source for INR P&L.
            // The slow Strategy Tester table scroll is available only in explicit table mode.
            let extractionMeta = { listFallbackAttempted: false, listFallbackFailed: false, partialMatch: false };
            let tableMismatchFailed = false;
            const enforceTradeTableMatch = !args.singlePane;
            const directReportOutsideTarget = paired.length === 0
              && openEntries.length === 0
              && reportEventsOutsideTargetRange(effectiveNormalized, targetStartDate, targetEndDate);

            if (directReportOutsideTarget) {
              console.error(`  [${qLabel}] _reportData is outside requested range; reading visible List of trades...`);
              extractionMeta.listFallbackAttempted = true;
              extractionMeta.usedListOfTradesAsPrimary = true;
              extractionMeta.directReportOutsideTarget = true;
              const listSnapshot = await extractListOfTradesSnapshot(client, q.pane);
              extractionMeta.listRows = listSnapshot?.trades?.length || 0;
              extractionMeta.listTextSamples = listSnapshot?.textSamples || 0;
              extractionMeta.listTableHash = listSnapshot?.tableHash || '';

              if (listSnapshot?.error) {
                extractionMeta.listFallbackFailed = true;
                console.error(`  [${qLabel}] List of trades primary path failed: ${listSnapshot.error}`);
                allResults.push({
                  symbol, quadrant: q.quadrant,
                  needsManualReview: true,
                  trades: [], openTrades: [],
                  closedTrades: 0,
                  openTradeCount: 0,
                  noEvents: false,
                  status: 'list_table_unavailable',
                  reason: 'list_table_unavailable',
                  error: listSnapshot.error,
                  _strategyFingerprint: paramsFingerprint,
                  _reportHash: hashReportPayload(raw?.rawReportPayloads?.[0] || ''),
                  _tableHash: hashString(JSON.stringify(extractionMeta)),
                  _retryCount: retryCount,
                  rawEvents: serializeRawEvents(symbol, q, effectiveNormalized),
                });
                saveQuadrantRawReport({ q, extractionResult: raw, extractionMeta: { ...extractionMeta, status: 'list_table_unavailable' } });
                scanHealth.manualReviewPanes += 1;
                quadrantDone = true;
                break;
              } else if (listSnapshot?.hasTradeLikeText && (!listSnapshot.trades || listSnapshot.trades.length === 0)) {
                extractionMeta.listFallbackFailed = true;
                console.error(`  [${qLabel}] FAIL: visible List of trades looked populated but parser returned 0 rows`);
                allResults.push({
                  symbol, quadrant: q.quadrant,
                  needsManualReview: true,
                  trades: [], openTrades: [],
                  closedTrades: 0,
                  openTradeCount: 0,
                  noEvents: false,
                  status: 'list_table_parse_failed',
                  reason: 'list_table_parse_failed',
                  error: 'visible List of trades had trade-like text but no rows were parsed',
                  _strategyFingerprint: paramsFingerprint,
                  _reportHash: hashReportPayload(raw?.rawReportPayloads?.[0] || ''),
                  _tableHash: hashString(JSON.stringify(extractionMeta)),
                  _retryCount: retryCount,
                  rawEvents: serializeRawEvents(symbol, q, effectiveNormalized),
                });
                saveQuadrantRawReport({ q, extractionResult: raw, extractionMeta: { ...extractionMeta, status: 'list_table_parse_failed' } });
                scanHealth.manualReviewPanes += 1;
                quadrantDone = true;
                break;
              } else {
                const listEvents = listTradesToEvents(listSnapshot?.trades || [], strategyName);
                const listNormalized = normalizeEvents(listEvents);
                const listPairing = pairTrades(listNormalized, targetStartDate, targetEndDate);
                const listPayload = listTradesRawReportPayload(strategyName, listSnapshot?.trades || []);
                const listRaw = {
                  ...raw,
                  events: listEvents,
                  rawReportPayloads: [listPayload],
                  hasMfeMae: listSnapshot?.trades?.length > 0,
                  listSnapshot,
                };

                if (listPairing.paired.length > 0 || listPairing.openEntries.length > 0 || (listSnapshot?.trades || []).length === 0) {
                  effectiveNormalized = listNormalized;
                  rawForOutput = listRaw;
                  paired = listPairing.paired;
                  openEntries = listPairing.openEntries;
                  console.error(`  [${qLabel}] List of trades primary path: ${paired.length} closed, ${openEntries.length} open (${listSnapshot?.trades?.length || 0} visible rows)`);
                } else {
                  console.error(`  [${qLabel}] FAIL: visible List of trades rows are outside requested range`);
                  allResults.push({
                    symbol, quadrant: q.quadrant,
                    needsManualReview: true,
                    trades: [], openTrades: [],
                    closedTrades: 0,
                    openTradeCount: 0,
                    noEvents: false,
                    status: 'stale_report_data',
                    reason: 'stale_report_data',
                    error: 'visible List of trades rows were outside requested range',
                    _strategyFingerprint: paramsFingerprint,
                    _reportHash: hashReportPayload(listPayload),
                    _tableHash: hashString(JSON.stringify(extractionMeta)),
                    _retryCount: retryCount,
                    rawEvents: serializeRawEvents(symbol, q, listNormalized),
                  });
                  saveQuadrantRawReport({ q, extractionResult: listRaw, extractionMeta: { ...extractionMeta, status: 'stale_report_data' } });
                  scanHealth.manualReviewPanes += 1;
                  quadrantDone = true;
                  break;
                }
              }
            }

            const needsListPnl = paired.some((p) => {
              const ctx = (p.entry?.raw_event && typeof p.entry.raw_event === 'object')
                ? (p.entry.raw_event._tradeContext || {}) : {};
              return ctx.netPnlInr === null || ctx.netPnlInr === undefined || Number.isNaN(Number(ctx.netPnlInr));
            });
            if (needsListPnl && paired.length > 0 && args.inrPnlMode !== 'table') {
              console.error(`  [${qLabel}] INR P&L not in _reportData; not scrolling List of trades (--inr-pnl-mode ${args.inrPnlMode})`);
            } else if (needsListPnl && paired.length > 0) {
              console.error(`  [${qLabel}] INR P&L not in _reportData, trying List of trades...`);
              extractionMeta.listFallbackAttempted = true;
              try {
                const listTrades = await extractListOfTradesMFE(client, q.pane);
                if (listTrades && listTrades.length > 0) {
                  const mergeResult = mergeListOfTradesMFE(paired, listTrades);
                  extractionMeta.matched = mergeResult.matched;
                  extractionMeta.total = mergeResult.total;
                  extractionMeta.listRows = listTrades.length;
                  if (mergeResult.matched < mergeResult.total) {
                    extractionMeta.partialMatch = true;
                    if (enforceTradeTableMatch) {
                      // Strict quadrant scans require complete List-of-trades corroboration when fallback is used.
                      console.error(`  [${qLabel}] FAIL: List of trades partial match (${mergeResult.matched}/${mergeResult.total}) — trade_table_mismatch`);
                      tableMismatchFailed = true;
                    } else {
                      console.error(`  [${qLabel}] List of trades partial match (${mergeResult.matched}/${mergeResult.total}); keeping unmatched _reportData trades without INR P&L`);
                    }
                  }
                  console.error(`  [${qLabel}] List of trades: ${mergeResult.matched}/${mergeResult.total} trades matched (${listTrades.length} rows in table)`);
                } else {
                  extractionMeta.listFallbackFailed = true;
                  console.error(`  [${qLabel}] no List of trades data found`);
                }
              } catch (e) {
                extractionMeta.listFallbackFailed = true;
                console.error(`  [${qLabel}] List of trades fallback failed: ${e.message}`);
              }
            }

            const trades = paired.map((p) => buildTradeRow({
              symbol,
              quadrant: q.quadrant,
              pairedTrade: p,
              strategyName,
              extractionMeta,
            }));

            const openTrades = openEntries.map((oe) => ({
              symbol,
              quadrant: q.quadrant,
              entry_time: formatISTTimestamp(oe.entry.time) || '',
              entry_price: oe.entry.price || 0,
              side: oe.entry.side,
              entry_label: oe.entry.label,
            }));

            // Fail certification if table mismatch detected
            if (tableMismatchFailed) {
              allResults.push({
                symbol, quadrant: q.quadrant,
                needsManualReview: true,
                trades,
                openTrades,
                closedTrades: trades.length,
                openTradeCount: openTrades.length,
                noEvents: false,
                status: 'trade_table_mismatch',
                reason: 'trade_table_mismatch',
                error: `${extractionMeta.matched || 0}/${paired.length} trades matched in List of trades`,
                _strategyFingerprint: paramsFingerprint,
                _reportHash: hashReportPayload(rawForOutput?.rawReportPayloads?.[0] || ''),
                _tableHash: hashString(JSON.stringify(extractionMeta)),
                _retryCount: retryCount,
                rawEvents: serializeRawEvents(symbol, q, effectiveNormalized),
              });
              saveQuadrantRawReport({ q, extractionResult: rawForOutput, extractionMeta: { ...extractionMeta, status: 'trade_table_mismatch' } });
              scanHealth.manualReviewPanes += 1;
              quadrantDone = true;
              break;
            }

            if (trades.length === 0 && openTrades.length === 0) {
              console.error(`  [${qLabel}] no trades inside requested date/range`);
              allResults.push({
                symbol, quadrant: q.quadrant,
                needsManualReview: false,
                trades: [], openTrades: [],
                noEvents: true,
                status: 'certified_no_trade',
                certifiedNoTrade: true,
                closedTrades: 0,
                openTradeCount: 0,
                _strategyFingerprint: paramsFingerprint,
                _reportHash: hashReportPayload(rawForOutput?.rawReportPayloads?.[0] || ''),
                _tableHash: hashString(JSON.stringify({ ...extractionMeta, rangeFilteredNoTrade: true })),
                _retryCount: retryCount,
                _repeatedReadEmpty: true,
                _secondReadConfirmed: true,
                _emptyConfirmMethod: extractionMeta.usedListOfTradesAsPrimary ? 'list_of_trades_range_filter' : 'range_filter',
                _snapshotReason: 'no_trades_in_target_range',
                _snapshotTradeCount: 0,
                _snapshotFilledOrderCount: 0,
                rawEvents: serializeRawEvents(symbol, q, effectiveNormalized),
              });
              saveQuadrantRawReport({ q, extractionResult: rawForOutput, extractionMeta: { ...extractionMeta, status: 'certified_no_trade', rangeFilteredNoTrade: true } });
              quadrantDone = true;
              break;
            }

            // Strict: open/unpaired entries are NOT a valid final status.
            // Every position must close via fixed EOD exit on 15:15 candle.
            if (openTrades.length > 0) {
              console.error(`  [${qLabel}] ${openTrades.length} unpaired entry(s) — classified as missing_eod_exit (unverified)`);
            }

            allResults.push({
              symbol, quadrant: q.quadrant,
              needsManualReview: openTrades.length > 0,
              trades,
              openTrades,
              closedTrades: trades.length,
              openTradeCount: openTrades.length,
              noEvents: false,
              status: openTrades.length > 0 ? 'missing_eod_exit' : (trades.length > 0 ? 'certified_closed' : 'certified_no_trade'),
              certifiedClosed: trades.length > 0 && openTrades.length === 0,
              reason: openTrades.length > 0 ? 'missing_eod_exit' : '',
              error: openTrades.length > 0 ? `${openTrades.length} unpaired entry(s) without matching EOD exit` : '',
              certificationStatus: openTrades.length > 0 ? 'missing_eod_exit' : 'certified_closed',
              failureReason: openTrades.length > 0 ? `${openTrades.length} unpaired entries` : '',
              _strategyFingerprint: paramsFingerprint,
              _reportHash: hashReportPayload(rawForOutput?.rawReportPayloads?.[0] || ''),
              _tableHash: hashString(JSON.stringify(extractionMeta)),
              _retryCount: retryCount,
              rawEvents: serializeRawEvents(symbol, q, effectiveNormalized),
            });

            saveQuadrantRawReport({ q, extractionResult: rawForOutput, extractionMeta });

          }

          quadrantDone = true;
        } catch (error) {
          console.error(`  [${qLabel}] ERROR: ${error.message}`);

          // Check if CDP is still healthy
          const healthy = await isCDPHealthy(client);
          if (!healthy) {
            // Try CDP reconnect
            console.error(`  [${qLabel}] CDP unhealthy, attempting reconnect...`);
            await closeCDPClient(client).catch(() => {});
            try {
              const recover = await attemptCDPReconnect(health, args);
              client = recover.client;
              health = recover.health;
              scanHealth.cdpReconnects += 1;
              console.error(`  [${qLabel}] CDP reconnected successfully, retrying...`);
              // Re-open strategy tester
              if (args.stayOpen) {
                await openStrategyTester(client);
                await triggerReportComputation(client);
              }
              // Re-check pane readiness for this quadrant after reconnect
              try {
                const freshState = await withTimeout(
                  readPaneReadiness(client, q.pane, symbol),
                  10000,
                  `pane_recheck_${qLabel}`,
                );
                if (freshState) {
                  paneSync.paneStatus[q.quadrant] = {
                    ready: freshState.ready,
                    reason: freshState.reason || 'recheck',
                    sourceCount: freshState.studyCount || 0,
                  };
                  console.error(`  [${qLabel}] pane re-check: ready=${freshState.ready}, studies=${freshState.studyCount}`);
                }
              } catch (e) {
                console.error(`  [${qLabel}] pane re-check failed: ${e.message}`);
              }
              retryCount += 1;
              continue;
            } catch (recoveryError) {
              console.error(`  [${qLabel}] CDP recovery failed: ${recoveryError.message}`);
              // Mark as failure and continue
              allResults.push({
                symbol, quadrant: q.quadrant,
                needsManualReview: true,
                trades: [], openTrades: [],
                error: `cdp_disconnect:${recoveryError.message}`,
                reason: 'cdp_disconnect',
                noEvents: false,
              });
              saveQuadrantRawReport({ q, extractionResult: { error: 'cdp_disconnect', strategyName: null }, extractionMeta: { cdpDisconnect: true } });
              scanHealth.manualReviewPanes += 1;
              failures.push({ symbol, quadrant: q.quadrant, error: `cdp_disconnect:${recoveryError.message}`, retryCount });
              quadrantDone = true;
            }
          } else if (retryCount < MAX_RETRIES - 1) {
            retryCount += 1;
            console.error(`  [${qLabel}] retrying (${retryCount}/${MAX_RETRIES})...`);
            await sleep(1000);
            continue;
          } else {
            // Final retry exhausted
            allResults.push({
              symbol, quadrant: q.quadrant,
              needsManualReview: true,
              trades: [], openTrades: [],
              error: error.message,
              reason: 'extraction_failed',
              noEvents: false,
            });
            saveQuadrantRawReport({ q, extractionResult: { error: error.message, strategyName: null }, extractionMeta: { extractionFailed: true, retryCount } });
            scanHealth.manualReviewPanes += 1;
            failures.push({ symbol, quadrant: q.quadrant, error: error.message, retryCount });
            quadrantDone = true;
          }
        }
      }

      symTiming.quadrantLatencies[q.quadrant] = elapsed(qStart);

      // ─── Write checkpoint after EACH quadrant ──────────────────────────────
      checkpoint.completedSymbols = Array.from(completedSymbols);
      checkpoint.allResults = allResults;
      checkpoint.failures = failures;
      checkpoint.visitedSymbols = visitedSymbols;
      checkpoint.skippedSymbols = skippedSymbols;
      checkpoint.nextScanIndex = currentScanIndex;
      checkpoint.plannedSymbols = plannedSymbols;
      saveCheckpoint(checkpointPath, checkpoint);

      // Write scan health immediately
      writeScanHealth();
    }

    symTiming.totalLatency = elapsed(symStart);
    scanHealth.timingMetrics.push(symTiming);
    writeScanHealth(); // Write scan health immediately after each symbol

    // Mark symbol as complete
    completedSymbols.add(symbol);

    // ─── Rebuild CSV outputs ──────────────────────────────────────────────────
    buildOutputsFromResults(runDir, allResults);

    // Update summary
    const summary = buildSummary({
      targetDate,
      watchlist: watchlistName,
      symbols: Array.from(completedSymbols),
      runDir,
      allResults,
      failures,
      scanHealth,
      paneConfig: scanConfig,
    });
    writeFileSync(join(runDir, 'summary.md'), summary + '\n');

    // Update manifest
    manifest.completedCount = completedSymbols.size;
    manifest.failures = failures;
    manifest.endedAt = new Date().toISOString();
    writeFileSync(manifestPath, JSON.stringify(manifest, null, 2) + '\n');
  }

  // ─── Run the scan ──────────────────────────────────────────────────────────

  if (navigationMode === 'row') {
    // Watchlist row navigation mode (backward-compatible, comparison only)
    while (true) {
      // Check limits
      if (args.limit && symbolCount >= args.limit) {
        stopReason = 'limit_reached';
        console.error(`[scan] limit of ${args.limit} symbols reached`);
        break;
      }

      // Get current symbol from pane 0
      const currentSymbol = await getActiveWatchlistSymbol(client);
      if (!currentSymbol) {
        stopReason = 'no_active_symbol';
        console.error(`[scan] no active watchlist symbol detected`);
        break;
      }

      // Check for duplicates
      if (currentSymbol === lastSymbol) {
        duplicateCount += 1;
        scanHealth.duplicateLoopCount = duplicateCount;

        if (duplicateCount >= MAX_DUPLICATES) {
          stopReason = 'duplicate_selection_loop';
          console.error(`[scan] symbol "${currentSymbol}" repeated ${duplicateCount} times, stopping`);
          break;
        }

        console.error(`[scan] symbol "${currentSymbol}" repeated (${duplicateCount}), attempting recovery advance...`);
        try {
          await selectNextWatchlistRow(client);
        } catch (advErr) {
          console.error(`[scan] recovery advance failed: ${advErr.message}`);
          stopReason = advErr.message.includes('watchlist_boundary_stuck') ? 'watchlist_boundary_stuck' :
            advErr.message.includes('watchlist_row_not_clickable') ? 'watchlist_row_not_clickable' : 'advance_failed';
          scanHealth.stopReasonDetail = advErr.message;
          break;
        }
        await sleep(1000);
        lastSymbol = await getActiveWatchlistSymbol(client);
        if (lastSymbol === currentSymbol) {
          stopReason = 'duplicate_selection_loop';
          console.error(`[scan] recovery advance failed, symbol still "${currentSymbol}"`);
          break;
        }
        continue;
      }

      duplicateCount = 0;
      lastSymbol = currentSymbol;

      if (completedSymbols.has(currentSymbol)) {
        console.error(`[scan] skipping ${currentSymbol} (already completed at idx=${currentScanIndex})`);
        currentScanIndex += 1;

        const nextCheck = await hasNextWatchlistRow(client);
        if (!nextCheck.hasNext) {
          stopReason = 'watchlist_end_reached';
          console.error(`[scan] watchlist end reached`);
          break;
        }

        try {
          await selectNextWatchlistRow(client);
        } catch (advErr) {
          console.error(`[scan] skip-advance failed: ${advErr.message}`);
          stopReason = advErr.message.includes('watchlist_boundary_stuck') ? 'watchlist_boundary_stuck' : 'advance_failed';
          scanHealth.stopReasonDetail = advErr.message;
          break;
        }
        continue;
      }

      // Record first/last rendered for boundary diagnostics
      const winInfo = await _getRenderedWindowInfo(client);
      scanHealth.lastRenderedWindow = winInfo;

      // Append to watchlist symbols file
      writeFileSync(join(runDir, 'watchlist_symbols.txt'), `${currentSymbol}\n`, { flag: 'a' });

      // Check if next row exists
      const nextCheck = await hasNextWatchlistRow(client);

      // Process current symbol
      await processCurrentSymbol(currentSymbol, currentScanIndex);
      symbolCount += 1;
      visitedSymbols.push(currentSymbol);
      currentScanIndex += 1;

      // Stop conditions
      if (!nextCheck.hasNext) {
        stopReason = 'watchlist_end_reached';
        console.error(`[scan] watchlist end reached after ${symbolCount} symbols`);
        break;
      }

      if (args.expectedCount && symbolCount >= args.expectedCount) {
        stopReason = 'expected_count_reached';
        console.error(`[scan] expected count of ${args.expectedCount} symbols reached`);
        break;
      }

      // Navigate to next row
      try {
        await selectNextWatchlistRow(client);
      } catch (advErr) {
        console.error(`[scan] advance failed after ${symbolCount} symbols: ${advErr.message}`);
        stopReason = advErr.message.includes('watchlist_boundary_stuck') ? 'watchlist_boundary_stuck' :
          advErr.message.includes('watchlist_row_not_clickable') ? 'watchlist_row_not_clickable' : 'advance_failed';
        scanHealth.stopReasonDetail = advErr.message;
        if (advErr.message.includes('watchlist_boundary_stuck')) {
          scanHealth.watchlistBoundaryEvents.push({
            symbol: currentSymbol,
            symbolCount,
            error: advErr.message,
            renderedWindow: scanHealth.lastRenderedWindow,
          });
        }
        break;
      }
    }
  } else {
    // symbol-api mode: iterate plannedSymbols, set each via chart API
    const effectiveSymbols = plannedSymbols.length > 0 ? plannedSymbols : scanSymbols;

    for (let si = currentScanIndex; si < effectiveSymbols.length; si += 1) {
      if (args.limit && symbolCount >= args.limit) {
        stopReason = 'limit_reached';
        break;
      }
      const symbol = effectiveSymbols[si];
      if (completedSymbols.has(symbol)) {
        console.error(`[scan] skipping ${symbol} (already completed)`);
        continue;
      }
      if (skippedSymbolSet.has(symbol)) {
        console.error(`[scan] skipping ${symbol} (previously marked no-data)`);
        currentScanIndex = si + 1;
        continue;
      }

      // Set symbol on configured pane(s) via chart API
      console.error(`[scan] setting symbol via chart API: ${symbol}`);
      for (const q of scanConfig) {
        await cdpEvaluate(client, `
          (function() {
            var cwc = window.TradingViewApi._chartWidgetCollection;
            var charts = cwc.getAll();
            var chart = charts[${q.pane}];
            if (chart._mainDiv) chart._mainDiv.click();
          })()
        `);
        await sleep(200);
        await cdpEvaluate(client, `
          (function() {
            var chart = window.TradingViewApi._activeChartWidgetWV.value();
            chart.setSymbol('${symbol.replace(/'/g, "\\'")}', {});
            return new Promise(function(resolve) { setTimeout(resolve, 2000); });
          })()
        `, { awaitPromise: true });
        await sleep(300);
      }

      const loadProbe = await probeSymbolLoadForScan(client, symbol, scanConfig, 8000);
      if (loadProbe.skip) {
        console.error(`[scan] ${symbol} skipped quickly: ${loadProbe.reason}`);
        markSymbolSkipped(symbol, loadProbe.reason, loadProbe.detail || '', si);
        symbolCount += 1;
        visitedSymbols.push(symbol);
        currentScanIndex = si + 1;
        manifest.completedCount = completedSymbols.size;
        manifest.skippedCount = skippedSymbols.length;
        manifest.endedAt = new Date().toISOString();
        writeFileSync(manifestPath, JSON.stringify(manifest, null, 2) + '\n');
        continue;
      }

      await processCurrentSymbol(symbol, si);
      symbolCount += 1;
      visitedSymbols.push(symbol);
      currentScanIndex = si + 1;
    }
  }

  // ─── Final validation ───────────────────────────────────────────────────────

  const uniqueScanned = completedSymbols.size;
  const certifiablePlannedSymbols = plannedSymbols.filter((s) => !skippedSymbolSet.has(s));
  const inventoryMismatch = args.expectedCount && plannedSymbols.length > 0 &&
    plannedSymbols.length !== args.expectedCount;
  const finalBoundaryValidation = validateSymbolBoundaries(plannedSymbols, args.expectedFirstSymbol, args.expectedLastSymbol);

  if ((args.expectedCount && (uniqueScanned < args.expectedCount || inventoryMismatch)) || !finalBoundaryValidation.valid) {
    const reason = !finalBoundaryValidation.valid
      ? finalBoundaryValidation.reason
      : inventoryMismatch
      ? `inventory count ${plannedSymbols.length} != expected ${args.expectedCount}`
      : `scanned ${uniqueScanned} unique symbols, expected ${args.expectedCount}`;
    console.error(`[validation] FAIL: ${reason}`);
    scanHealth.stopReason = 'expected_count_not_met';
    scanHealth.stopReasonDetail = reason;
    // Save partial results before failing
    checkpoint.completedSymbols = Array.from(completedSymbols);
    checkpoint.allResults = allResults;
    checkpoint.failures = failures;
    checkpoint.visitedSymbols = visitedSymbols;
    checkpoint.skippedSymbols = skippedSymbols;
    checkpoint.nextScanIndex = currentScanIndex;
    checkpoint.plannedSymbols = plannedSymbols;
    checkpoint.endTime = new Date().toISOString();
    saveCheckpoint(checkpointPath, checkpoint);
    writeScanHealth();
    buildOutputsFromResults(runDir, allResults);
    manifest.completedCount = completedSymbols.size;
    manifest.failures = failures;
    manifest.endedAt = new Date().toISOString();
    manifest.stopReason = 'expected_count_not_met';
    manifest.stopReasonDetail = reason;
    writeFileSync(manifestPath, JSON.stringify(manifest, null, 2) + '\n');
    const summary = buildSummary({
      targetDate, watchlist: watchlistName,
      symbols: Array.from(completedSymbols), runDir,
      allResults, failures, scanHealth,
      paneConfig: scanConfig,
    });
    writeFileSync(join(runDir, 'summary.md'), summary + '\n');
    try { await closeCDPClient(client); } catch {}
    fail(reason);
  }

  scanHealth.stopReason = stopReason || 'completed';

  // ─── Final save ─────────────────────────────────────────────────────────────

  if (args.stayOpen) {
    try { await closeStrategyTester(client); } catch {}
  }

  checkpoint.completedSymbols = Array.from(completedSymbols);
  checkpoint.allResults = allResults;
  checkpoint.failures = failures;
  checkpoint.visitedSymbols = visitedSymbols;
  checkpoint.skippedSymbols = skippedSymbols;
  checkpoint.nextScanIndex = currentScanIndex;
  checkpoint.plannedSymbols = plannedSymbols;
  checkpoint.endTime = new Date().toISOString();
  saveCheckpoint(checkpointPath, checkpoint);

  writeScanHealth();

  buildOutputsFromResults(runDir, allResults);

  manifest.completedCount = completedSymbols.size;
  manifest.skippedCount = skippedSymbols.length;
  manifest.failures = failures;
  manifest.endedAt = new Date().toISOString();
  manifest.stopReason = stopReason;
  writeFileSync(manifestPath, JSON.stringify(manifest, null, 2) + '\n');

  // ─── Strict validation and certification ────────────────────────────────────

  const validation = validateStrictRun({ plannedSymbols: certifiablePlannedSymbols, allResults, targetDate: targetStartDate, targetEndDate, expectedResultsPerSymbol });
  console.error(`[validation] ${validation.valid ? 'PASS' : 'FAIL'}: ${validation.errors.length > 0 ? validation.errors.join('; ') : 'all checks passed'}`);

  const certification = buildRunCertification({
    runDir,
    targetDate,
    plannedSymbols: certifiablePlannedSymbols,
    allResults,
    scanHealth,
    strictValidation: validation,
    expectedResultsPerSymbol,
    paneConfig: scanConfig,
  });
  console.error(`[certification] ${certification.final_pass}`);

  const summary = buildSummary({
    targetDate,
    watchlist: watchlistName,
    symbols: certifiablePlannedSymbols.filter((s) => completedSymbols.has(s)),
    runDir,
    allResults,
    failures,
    scanHealth,
    paneConfig: scanConfig,
  });
  writeFileSync(join(runDir, 'summary.md'), summary + '\n');

  try { await closeCDPClient(client); } catch {}

  // ─── Fail closed: refuse to report success when certification failed ─────────

  const CERTIFICATION_FAILED = !validation.valid || certification.final_pass !== 'certified_complete';

  if (CERTIFICATION_FAILED) {
    const reasons = [];
    if (!validation.valid) reasons.push(`validation: ${validation.errors.join('; ')}`);
    if (certification.final_pass !== 'certified_complete') reasons.push(`certification: ${certification.final_pass}`);

    console.error(JSON.stringify({
      success: false,
      error: `CERTIFICATION_FAILED: ${reasons.join(' | ')}`,
      date: targetDate,
      validation_errors: validation.errors,
      certification: certification.final_pass,
      certified_count: certification.certified_count,
      failed_count: certification.failed_count,
      skipped_count: skippedSymbols.length,
      run_dir: runDir,
    }, null, 2));
    process.exit(1);
  }

  // ─── Run analytics (only on certified_complete pass) ─────────────────────────
  let analyticsResult = null;
  if (!args.noAnalyze) {
    const analyzerScript = join(REPO_ROOT, 'Trading View MCP', 'scripts', 'analyze-quadrant-scan.py');
    if (existsSync(analyzerScript)) {
      console.error(`[analytics] running analyzer...`);
      try {
        const analyticsOut = execFileSync('python3', [analyzerScript, '--run-dir', runDir], {
          encoding: 'utf8',
          maxBuffer: 10 * 1024 * 1024,
          timeout: 120000,
        });
        analyticsResult = analyticsOut.trim();
        console.error(`[analytics] complete:\n${analyticsResult}`);
      } catch (e) {
        console.error(`[analytics] ERROR: ${e.message}`);
        analyticsResult = `error: ${e.message}`;
      }
    } else {
      console.error(`[analytics] analyzer script not found at ${analyzerScript}`);
    }
  } else {
    console.error('[analytics] skipped (--no-analyze)');
  }

  const allTradesRows = allResults.flatMap((r) => r.trades || []);
  const allOpenTradesRows = allResults.flatMap((r) => r.openTrades || []);

  console.error(`\n[DONE] ${allResults.length} quadrant results, ${allTradesRows.length} closed trades`);
  if (skippedSymbols.length > 0) console.error(`[skipped] ${skippedSymbols.length} no-data/unloadable symbols`);
  console.error(`[stop] ${stopReason || 'completed'}`);
  console.error(`[validation] ${validation.valid ? 'PASS' : 'FAIL'}`);
  console.error(`[certification] ${certification.final_pass}`);
  console.error(`[output] ${runDir}`);
  console.log(JSON.stringify({
    success: true,
    date: targetDate,
    navigation_mode: navigationMode,
    planned_symbols: plannedSymbols.length,
    certifiable_symbols: certifiablePlannedSymbols.length,
    skipped_symbols: skippedSymbols.length,
    symbols_scanned: uniqueScanned,
    total_quadrant_results: allResults.length,
    closed_trades: allTradesRows.length,
    open_trades: allOpenTradesRows.length,
    failures: failures.length,
    stop_reason: stopReason || 'completed',
    cdp_reconnects: scanHealth.cdpReconnects,
    stale_retries: scanHealth.staleRetries,
    manual_review_panes: scanHealth.manualReviewPanes,
    target_date_warning: targetDateWarning || null,
    certification: certification.final_pass,
    validation_errors: validation.errors.length,
    analytics: analyticsResult,
    run_dir: runDir,
    outputs: {
      trades_csv: join(runDir, 'trades.csv'),
      open_trades_csv: join(runDir, 'open_trades.csv'),
      symbol_quadrant_status_csv: join(runDir, 'symbol_quadrant_status.csv'),
      verification_status_csv: join(runDir, 'verification_status.csv'),
      run_certification_json: join(runDir, 'run_certification.json'),
      raw_events_jsonl: join(runDir, 'raw_chart_events.jsonl'),
      raw_strategy_reports_jsonl: join(runDir, 'raw_strategy_reports.jsonl'),
      watchlist_symbols_txt: join(runDir, 'watchlist_symbols.txt'),
      skipped_symbols_csv: join(runDir, 'skipped_symbols.csv'),
      manifest_json: manifestPath,
      summary_md: join(runDir, 'summary.md'),
      scan_health_json: healthPath,
    },
  }, null, 2));
}

main().catch((error) => {
  console.error(JSON.stringify({ success: false, error: error.message }, null, 2));
  process.exit(1);
});
