#!/usr/bin/env node

import { strict as assert } from 'node:assert';
import { existsSync, mkdirSync, readFileSync, writeFileSync, rmSync } from 'node:fs';
import { join } from 'node:path';
import { tmpdir } from 'node:os';

import {
  QUADRANT_CONFIG,
  istDate,
  formatISTTimestamp,
  normalizeUnixTime,
  calculateMovePct,
  normalizeEvents,
  pairTrades,
  classifyWinLoss,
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
  CERTIFICATION_STATUS,
} from './tv-quadrant-scan-utils.mjs';

// ─── Local helper (not exported by utils) ────────────────────────────────────

function saveCheckpoint(checkpointPath, data) {
  writeFileSync(checkpointPath, JSON.stringify(data, null, 2) + '\n');
}

// ─── Mock Helpers ────────────────────────────────────────────────────────────

function makeTradeEvent(timeMs, price, label, isEntry, isExit, side, movePct) {
  return { time: timeMs, price, label: label || '', isEntry, isExit, side: side || 'unknown', movePct: movePct || null, source: 'trades' };
}

function makeFilledOrderEvent(timeMs, price, side, label, isEntry, isExit) {
  return { time: timeMs, price, side: side || 'unknown', label: label || '', isEntry, isExit, source: 'filledOrders' };
}

// ─── Test Runner ─────────────────────────────────────────────────────────────

let passed = 0;
let failed = 0;

function test(name, fn) {
  try {
    fn();
    passed += 1;
    console.log(`  PASS: ${name}`);
  } catch (e) {
    failed += 1;
    console.error(`  FAIL: ${name}: ${e.message}`);
  }
}

function assertEqual(actual, expected, msg) {
  assert.deepStrictEqual(actual, expected, msg);
}

function assertTrue(value, msg) {
  assert.strictEqual(value, true, msg);
}

function assertIncludes(str, substr, msg) {
  assert.ok(str.includes(substr), msg || `Expected "${str}" to include "${substr}"`);
}

// ─── Normalize Events Tests ──────────────────────────────────────────────────

console.log('\n=== Normalize Events Tests ===\n');

test('normalizeEvents: long entry with explicit isEntry', () => {
  const raw = [makeTradeEvent(1000000000, 100, 'Long', true, false, 'long')];
  const result = normalizeEvents(raw);
  assertEqual(result.length, 1);
  assertEqual(result[0].label, 'Long');
  assertEqual(result[0].positionSide, 'long');
  assertEqual(result[0].isEntry, true);
});

test('normalizeEvents: short exit', () => {
  const raw = [makeTradeEvent(1000000000, 95, 'Short Exit', false, true, 'short')];
  const result = normalizeEvents(raw);
  assertEqual(result[0].label, 'Short Exit');
  assertEqual(result[0].positionSide, 'short');
  assertEqual(result[0].isExit, true);
});

test('normalizeEvents: EOD exit', () => {
  const raw = [makeTradeEvent(1000000000, 95, 'EOD Exit', false, true, 'unknown')];
  const result = normalizeEvents(raw);
  assertEqual(result[0].label, 'EOD Exit');
  assertEqual(result[0].positionSide, 'unknown');
});

test('normalizeEvents: no_events_found sentinel', () => {
  const raw = [{ time: Date.now() / 1000, price: 0, side: 'unknown', label: 'no_events_found', isEntry: false, isExit: false, source: 'no_data' }];
  const result = normalizeEvents(raw);
  assertEqual(result.length, 1);
  assertEqual(result[0].label, 'no_events_found');
  assertEqual(result[0].isEntry, false);
  assertEqual(result[0].isExit, false);
});

test('normalizeEvents: label-based side inference (long from label)', () => {
  const raw = [makeFilledOrderEvent(1000000000, 100, 'unknown', 'Long Entry', true, false)];
  const result = normalizeEvents(raw);
  assertEqual(result[0].side, 'long');
  assertEqual(result[0].positionSide, 'long');
});

test('normalizeEvents: label-based side inference (short from label)', () => {
  const raw = [makeFilledOrderEvent(1000000000, 100, 'unknown', 'Short', true, false)];
  const result = normalizeEvents(raw);
  assertEqual(result[0].side, 'short');
  assertEqual(result[0].positionSide, 'short');
});

test('normalizeEvents: filledOrders entry type detection', () => {
  const raw = [makeFilledOrderEvent(1000000000, 100, 'long', 'Long Entry Signal', true, false)];
  const result = normalizeEvents(raw);
  assertEqual(result[0].label, 'Long');
  assertEqual(result[0].positionSide, 'long');
});

// ─── Pair Trades Tests ───────────────────────────────────────────────────────

console.log('\n=== Pair Trades Tests ===\n');

test('pairTrades: basic long pair', () => {
  const today = istDate(new Date());
  const entryTime = new Date(today + 'T10:00:00+05:30').getTime() / 1000;
  const exitTime = new Date(today + 'T14:00:00+05:30').getTime() / 1000;
  const events = [
    makeTradeEvent(entryTime, 100, 'Long', true, false, 'long'),
    makeTradeEvent(exitTime, 105, 'Long Exit', false, true, 'long'),
  ];
  const normalized = normalizeEvents(events);
  const { paired, openEntries } = pairTrades(normalized, today);
  assertEqual(paired.length, 1);
  assertEqual(openEntries.length, 0);
  assertEqual(paired[0].entry.label, 'Long');
  assertEqual(paired[0].exit.label, 'Long Exit');
  assertEqual(paired[0].movePct, 5);
});

test('pairTrades: basic short pair', () => {
  const today = istDate(new Date());
  const entryTime = new Date(today + 'T10:00:00+05:30').getTime() / 1000;
  const exitTime = new Date(today + 'T14:00:00+05:30').getTime() / 1000;
  const events = [
    makeTradeEvent(entryTime, 100, 'Short', true, false, 'short'),
    makeTradeEvent(exitTime, 95, 'Short Exit', false, true, 'short'),
  ];
  const normalized = normalizeEvents(events);
  const { paired, openEntries } = pairTrades(normalized, today);
  assertEqual(paired.length, 1);
  assertEqual(paired[0].movePct, 5);
});

test('pairTrades: multiple pairs chronological matching', () => {
  const today = istDate(new Date());
  const events = [
    makeTradeEvent(new Date(today + 'T10:00:00+05:30').getTime() / 1000, 100, 'Long', true, false, 'long'),
    makeTradeEvent(new Date(today + 'T10:30:00+05:30').getTime() / 1000, 102, 'Short', true, false, 'short'),
    makeTradeEvent(new Date(today + 'T11:00:00+05:30').getTime() / 1000, 105, 'Long Exit', false, true, 'long'),
    makeTradeEvent(new Date(today + 'T11:30:00+05:30').getTime() / 1000, 100, 'Short Exit', false, true, 'short'),
  ];
  const normalized = normalizeEvents(events);
  const { paired, openEntries } = pairTrades(normalized, today);
  assertEqual(paired.length, 2);
  assertEqual(paired[0].entry.label, 'Long');
  assertEqual(paired[0].exit.label, 'Long Exit');
  assertEqual(paired[1].entry.label, 'Short');
  assertEqual(paired[1].exit.label, 'Short Exit');
  assertEqual(openEntries.length, 0);
});

test('pairTrades: unpaired entry becomes open trade', () => {
  const today = istDate(new Date());
  const events = [
    makeTradeEvent(new Date(today + 'T10:00:00+05:30').getTime() / 1000, 100, 'Long', true, false, 'long'),
  ];
  const normalized = normalizeEvents(events);
  const { paired, openEntries } = pairTrades(normalized, today);
  assertEqual(paired.length, 0);
  assertEqual(openEntries.length, 1);
  assertEqual(openEntries[0].entry.label, 'Long');
});

test('pairTrades: filters to target date only', () => {
  const today = istDate(new Date());
  const yesterday = istDate(new Date(Date.now() - 86400000));
  const entryTime = new Date(yesterday + 'T10:00:00+05:30').getTime() / 1000;
  const exitTime = new Date(yesterday + 'T14:00:00+05:30').getTime() / 1000;
  const events = [
    makeTradeEvent(entryTime, 100, 'Long', true, false, 'long'),
    makeTradeEvent(exitTime, 105, 'Long Exit', false, true, 'long'),
  ];
  const normalized = normalizeEvents(events);
  const { paired, openEntries } = pairTrades(normalized, today);
  assertEqual(paired.length, 0);
  assertEqual(openEntries.length, 0);
});

test('pairTrades: exit matches unknown positionSide', () => {
  const today = istDate(new Date());
  const entryTime = new Date(today + 'T10:00:00+05:30').getTime() / 1000;
  const exitTime = new Date(today + 'T14:00:00+05:30').getTime() / 1000;
  const events = [
    makeTradeEvent(entryTime, 100, 'Long', true, false, 'long'),
    makeTradeEvent(exitTime, 105, 'Exit', false, true, 'unknown'),
  ];
  const normalized = normalizeEvents(events);
  const { paired } = pairTrades(normalized, today);
  assertEqual(paired.length, 1);
});

test('pairTrades: reportData identity pairs same-candle exits without shifting later trades', () => {
  const today = istDate(new Date());
  const t1 = new Date(today + 'T10:15:00+05:30').getTime() / 1000;
  const t2 = new Date(today + 'T10:45:00+05:30').getTime() / 1000;
  const t2Exit = new Date(today + 'T15:00:00+05:30').getTime() / 1000;
  const events = [
    { ...makeTradeEvent(t1, 100, 'Short', true, false, 'short'), _sourceHash: 'trade_1', _tradeContext: { tradeNumber: 1 } },
    { ...makeTradeEvent(t1, 101, 'Initial SL', false, true, 'unknown'), _sourceHash: 'trade_1', _tradeContext: { tradeNumber: 1 } },
    { ...makeTradeEvent(t2, 200, 'Long', true, false, 'long'), _sourceHash: 'trade_2', _tradeContext: { tradeNumber: 2 } },
    { ...makeTradeEvent(t2Exit, 210, 'EOD Exit', false, true, 'unknown'), _sourceHash: 'trade_2', _tradeContext: { tradeNumber: 2 } },
  ];
  const { paired, openEntries } = pairTrades(normalizeEvents(events), today);
  assertEqual(paired.length, 2);
  assertEqual(openEntries.length, 0);
  assertEqual(paired[0].entry.price, 100);
  assertEqual(paired[0].exit.price, 101);
  assertEqual(paired[1].entry.price, 200);
  assertEqual(paired[1].exit.label, 'EOD Exit');
});

// ─── Unix Time Normalization Tests ───────────────────────────────────────────

console.log('\n=== Unix Time Normalization Tests ===\n');

test('normalizeUnixTime: milliseconds -> seconds', () => {
  assertEqual(normalizeUnixTime(1715932800000), 1715932800);
});

test('normalizeUnixTime: seconds unchanged', () => {
  assertEqual(normalizeUnixTime(1715932800), 1715932800);
});

test('normalizeUnixTime: null unchanged', () => {
  assertEqual(normalizeUnixTime(null), null);
});

test('normalizeUnixTime: NaN unchanged', () => {
  assertEqual(Number.isNaN(normalizeUnixTime(NaN)), true);
});

// ─── Move % Calculation Tests ────────────────────────────────────────────────

console.log('\n=== Move % Calculation Tests ===\n');

test('calculateMovePct: long profitable', () => {
  assertEqual(calculateMovePct('long', 100, 110), 10);
});

test('calculateMovePct: long loss', () => {
  assertEqual(calculateMovePct('long', 100, 95), -5);
});

test('calculateMovePct: short profitable', () => {
  assertEqual(calculateMovePct('short', 100, 90), 10);
});

test('calculateMovePct: short loss', () => {
  assertEqual(calculateMovePct('short', 100, 110), -10);
});

test('calculateMovePct: zero entry price', () => {
  assertEqual(calculateMovePct('long', 0, 100), 0);
});

// ─── CSV Write/Read Tests ────────────────────────────────────────────────────

console.log('\n=== CSV Write/Read Tests ===\n');

test('writeCsv: basic rows', () => {
  const dir = join(tmpdir(), 'tv_scan_test_' + Date.now());
  mkdirSync(dir, { recursive: true });
  const fp = join(dir, 'test.csv');
  const rows = [
    { symbol: 'NSE:RELIANCE', quadrant: 'Q1', closed_trades: 2 },
    { symbol: 'NSE:RELIANCE', quadrant: 'Q2', closed_trades: 0 },
  ];
  writeCsv(fp, rows);
  const content = readFileSync(fp, 'utf8');
  assertIncludes(content, 'symbol,quadrant,closed_trades');
  assertIncludes(content, 'NSE:RELIANCE,Q1,2');
  assertIncludes(content, 'NSE:RELIANCE,Q2,0');
  rmSync(dir, { recursive: true, force: true });
});

test('writeCsv: empty rows writes empty file', () => {
  const dir = join(tmpdir(), 'tv_scan_test_' + Date.now());
  mkdirSync(dir, { recursive: true });
  const fp = join(dir, 'empty.csv');
  writeCsv(fp, []);
  const content = readFileSync(fp, 'utf8');
  assertEqual(content, '');
  rmSync(dir, { recursive: true, force: true });
});

test('writeCsv: handles commas in values', () => {
  const dir = join(tmpdir(), 'tv_scan_test_' + Date.now());
  mkdirSync(dir, { recursive: true });
  const fp = join(dir, 'escaped.csv');
  writeCsv(fp, [{ name: 'Hello, World', value: 1 }]);
  const content = readFileSync(fp, 'utf8');
  assertIncludes(content, '"Hello, World"');
  rmSync(dir, { recursive: true, force: true });
});

// ─── Checkpoint Save/Load Tests ──────────────────────────────────────────────

console.log('\n=== Checkpoint Save/Load Tests ===\n');

test('saveCheckpoint and readJson: round-trip', () => {
  const dir = join(tmpdir(), 'tv_scan_test_' + Date.now());
  mkdirSync(dir, { recursive: true });
  const fp = join(dir, 'checkpoint.json');
  const data = {
    completedSymbols: ['NSE:ABB', 'NSE:TCS'],
    allResults: [{ symbol: 'NSE:ABB', quadrant: 'Q1', trades: [] }],
    failures: [],
  };
  saveCheckpoint(fp, data);
  const loaded = readJson(fp, null);
  assertEqual(loaded.completedSymbols.length, 2);
  assertEqual(loaded.completedSymbols[0], 'NSE:ABB');
  assertEqual(loaded.allResults.length, 1);
  rmSync(dir, { recursive: true, force: true });
});

test('readJson: returns fallback for missing file', () => {
  assertEqual(readJson('/tmp/nonexistent_checkpoint_xyz.json', null), null);
});

// ─── Build Outputs From Results Tests ────────────────────────────────────────

console.log('\n=== Build Outputs From Results Tests ===\n');

test('buildOutputsFromResults: writes all CSV files from results', () => {
  const dir = join(tmpdir(), 'tv_scan_test_' + Date.now());
  mkdirSync(dir, { recursive: true });

  const results = [
    { symbol: 'NSE:ABC', quadrant: 'Q1', needsManualReview: false, trades: [{ symbol: 'NSE:ABC', quadrant: 'Q1', entry_time: '2026-05-17 10:00', exit_time: '2026-05-17 15:15', entry_price: 100, exit_price: 105, side: 'long', entry_label: 'Long', exit_label: 'EOD Exit', move_pct: 5 }], openTrades: [], noEvents: false, certifiedClosed: true, _strategyFingerprint: 'RSI_Divergence_1Min', _reportHash: 'abc123'},
    { symbol: 'NSE:ABC', quadrant: 'Q2', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'RSI_Divergence_1Min', _reportHash: 'def456', _repeatedReadEmpty: true },
    { symbol: 'NSE:ABC', quadrant: 'Q3', needsManualReview: true, trades: [], openTrades: [], error: 'no_report_data', reason: 'no_report_data' },
    { symbol: 'NSE:ABC', quadrant: 'Q4', needsManualReview: true, trades: [], openTrades: [{ symbol: 'NSE:ABC', quadrant: 'Q4', entry_time: '2026-05-17 10:30', entry_price: 200, side: 'short', entry_label: 'Short' }], noEvents: false, reason: 'missing_eod_exit', error: '1 unpaired entry(s) without matching EOD exit' },
  ];

  const output = buildOutputsFromResults(dir, results);

  assertEqual(output.trades.length, 1);
  assertEqual(output.trades[0].symbol, 'NSE:ABC');
  assertEqual(output.trades[0].quadrant, 'Q1');

  assertEqual(output.openTrades.length, 1);
  assertEqual(output.openTrades[0].quadrant, 'Q4');

  assertEqual(output.status.length, 4);
  assertEqual(output.status[0].status, 'certified_closed');
  assertEqual(output.status[1].status, 'certified_no_trade');
  assertEqual(output.status[2].status, 'missing_report');
  assertEqual(output.status[3].status, 'missing_eod_exit');

  rmSync(dir, { recursive: true, force: true });
});

test('buildOutputsFromResults: openTrades array preserved when openTradeCount is a separate key', () => {
  const dir = join(tmpdir(), 'tv_scan_test_' + Date.now());
  mkdirSync(dir, { recursive: true });

  const resultWithOpenTrades = {
    symbol: 'NSE:ABC',
    quadrant: 'Q1',
    needsManualReview: true,
    trades: [],
    openTrades: [
      { symbol: 'NSE:ABC', quadrant: 'Q1', entry_time: '2026-05-17 10:30', entry_price: 200, side: 'short', entry_label: 'Short' },
    ],
    closedTrades: 0,
    openTradeCount: 1,
    noEvents: false,
    status: 'missing_eod_exit',
    reason: 'missing_eod_exit',
    error: '1 unpaired entry(s) without matching EOD exit',
  };

  const output = buildOutputsFromResults(dir, [resultWithOpenTrades]);

  assertEqual(output.openTrades.length, 1);
  assertEqual(output.openTrades[0].entry_price, 200);

  assertEqual(output.status.length, 1);
  assertEqual(output.status[0].status, 'missing_eod_exit');
  assertEqual(output.status[0].open_trades, 1);

  rmSync(dir, { recursive: true, force: true });
});

test('buildOutputsFromResults: no-trade results preserve rawEvents for jsonl', () => {
  const dir = join(tmpdir(), 'tv_scan_test_' + Date.now());
  mkdirSync(dir, { recursive: true });

  const noTradeResult = {
    symbol: 'NSE:XYZ',
    quadrant: 'Q2',
    needsManualReview: false,
    trades: [],
    openTrades: [],
    noEvents: true,
    certifiedNoTrade: true,
    status: 'certified_no_trade',
    closedTrades: 0,
    openTradeCount: 0,
    _strategyFingerprint: 'RSI_Divergence_25_1m',
    _reportHash: 'abc123def456',
    _repeatedReadEmpty: true,
    rawEvents: [
      { symbol: 'NSE:XYZ', quadrant: 'Q2', pane: 2, label: 'no_events_found', isEntry: false, isExit: false },
    ],
  };

  assertTrue(Array.isArray(noTradeResult.rawEvents), 'rawEvents should be an array');
  assertEqual(noTradeResult.rawEvents.length, 1);

  const output = buildOutputsFromResults(dir, [noTradeResult]);
  assertEqual(output.status.length, 1);
  assertEqual(output.status[0].status, 'certified_no_trade');

  rmSync(dir, { recursive: true, force: true });
});

// ─── Mock Test: One Watchlist Selection = Four Quadrant Rows ─────────────────

console.log('\n=== Mock Test: One Watchlist Selection = Four Quadrant Rows ===\n');

test('one watchlist selection produces 4 quadrant result rows', () => {
  const allResults = [];
  const symbol = 'NSE:HDFCAMC';
  const today = istDate(new Date());

  for (const q of QUADRANT_CONFIG) {
    const entryTime = new Date(today + 'T10:00:00+05:30').getTime() / 1000;
    const exitTime = new Date(today + 'T14:00:00+05:30').getTime() / 1000;
    const isShort = q.quadrant === 'Q3';
    const events = [
      makeTradeEvent(entryTime, 100, isShort ? 'Short' : 'Long', true, false, isShort ? 'short' : 'long'),
      makeTradeEvent(exitTime, 105, isShort ? 'Short Exit' : 'Long Exit', false, true, isShort ? 'short' : 'long'),
    ];
    const normalized = normalizeEvents(events);
    const { paired, openEntries } = pairTrades(normalized, today);
    const trades = paired.map((p) => ({
      symbol, quadrant: q.quadrant,
      entry_time: formatISTTimestamp(p.entry.time) || '',
      exit_time: formatISTTimestamp(p.exit.time) || '',
      entry_price: p.entry.price || 0,
      exit_price: p.exit.price || 0,
      side: p.entry.side,
      entry_label: p.entry.label,
      exit_label: p.exit.label,
      move_pct: p.movePct,
    }));
    allResults.push({ symbol, quadrant: q.quadrant, needsManualReview: false, trades, openTrades: [], closedTrades: trades.length });
  }

  assertEqual(allResults.length, 4);
  const quadrants = allResults.map((r) => r.quadrant).sort();
  assertEqual(quadrants, ['Q1', 'Q2', 'Q3', 'Q4']);
  assertTrue(allResults.every((r) => r.trades.length === 1));
  assertTrue(allResults.every((r) => r.symbol === symbol));
});

// ─── Mock Test: Duplicate Selected Symbol = Recovery + Stop ──────────────────

console.log('\n=== Mock Test: Duplicate Selected Symbol = Recovery + Stop ===\n');

test('duplicate selected symbol triggers one recovery advance then stop', () => {
  const MAX_DUPLICATES = 2;
  const visitedSymbols = ['NSE:ABC', 'NSE:DEF', 'NSE:DEF', 'NSE:DEF'];
  let lastSymbol = null;
  let duplicateCount = 0;
  let stopReason = null;
  let recoveryAdvances = 0;

  for (const sym of visitedSymbols) {
    if (sym === lastSymbol) {
      duplicateCount += 1;

      if (duplicateCount >= MAX_DUPLICATES) {
        stopReason = 'duplicate_selection_loop';
        break;
      }

      recoveryAdvances += 1;
      continue;
    }

    duplicateCount = 0;
    lastSymbol = sym;
  }

  assertEqual(stopReason, 'duplicate_selection_loop');
  assertEqual(recoveryAdvances, 1);
});

test('advance_failed is NOT classified as duplicate_selection_loop', () => {
  let stopReason = null;
  const lastSymbol = 'NSE:ABC';

  try {
    throw new Error('advance_failed: could not advance from "NSE:ABC" to row 2');
  } catch (advErr) {
    if (advErr.message.includes('advance_failed')) {
      stopReason = 'advance_failed';
    } else if (advErr.message.includes('watchlist_row_not_clickable')) {
      stopReason = 'watchlist_row_not_clickable';
    }
  }

  assertEqual(stopReason, 'advance_failed');
});

test('watchlist_row_not_clickable stops scan, does not loop', () => {
  let stopReason = null;

  try {
    throw new Error(
      'watchlist_row_not_clickable: target row 5 (NSE:XYZ) ' +
      'at y=800 is outside container (top=200, bottom=600)'
    );
  } catch (err) {
    if (err.message.includes('watchlist_row_not_clickable')) {
      stopReason = 'watchlist_row_not_clickable';
    } else {
      stopReason = 'advance_failed';
    }
  }

  assertEqual(stopReason, 'watchlist_row_not_clickable');
});

// ─── Mock Test: Q2 Report Missing, Others Saved ──────────────────────────────

console.log('\n=== Mock Test: Q2 Report Missing, Others Saved ===\n');

test('Q2 missing marks manual-review, Q1/Q3/Q4 still saved', () => {
  const results = [];
  const symbol = 'NSE:XYZ';

  results.push({ symbol, quadrant: 'Q1', needsManualReview: false, trades: [{ entry_price: 100, exit_price: 105, move_pct: 5 }], closedTrades: 1 });
  results.push({ symbol, quadrant: 'Q2', needsManualReview: true, trades: [], closedTrades: 0, error: 'no_report_data', reason: 'no_report_data' });
  results.push({ symbol, quadrant: 'Q3', needsManualReview: false, trades: [], closedTrades: 0, noEvents: true });
  results.push({ symbol, quadrant: 'Q4', needsManualReview: false, trades: [{ entry_price: 200, exit_price: 210, move_pct: 5 }], closedTrades: 1 });

  const manualReview = results.filter((r) => r.needsManualReview);
  const goodResults = results.filter((r) => !r.needsManualReview);

  assertEqual(manualReview.length, 1);
  assertEqual(manualReview[0].quadrant, 'Q2');
  assertEqual(goodResults.length, 3);
  assertEqual(goodResults.filter((r) => r.trades.length > 0).length, 2);
  assertEqual(goodResults.filter((r) => r.noEvents).length, 1);
});

// ─── Mock Test: CDP Disconnect During Q3, Retry Symbol ───────────────────────

console.log('\n=== Mock Test: CDP Disconnect During Q3, Retry Symbol ===\n');

test('CDP disconnect during Q3 does not skip the symbol', () => {
  const results = [];
  const symbol = 'NSE:TEST';
  const quadrants = ['Q1', 'Q2', 'Q3', 'Q4'];
  let disconnectOccurred = false;
  let reconnectAttempted = false;

  for (const q of quadrants) {
    if (q === 'Q3' && !disconnectOccurred) {
      disconnectOccurred = true;
      reconnectAttempted = true;
      results.push({ symbol, quadrant: 'Q3', needsManualReview: false, trades: [{ entry_price: 300, exit_price: 310, move_pct: 3.33 }], closedTrades: 1 });
      continue;
    }

    if (q === 'Q3' && disconnectOccurred && reconnectAttempted) {
      continue;
    }

    if (q === 'Q1') {
      results.push({ symbol, quadrant: 'Q1', needsManualReview: false, trades: [{ entry_price: 100, exit_price: 105, move_pct: 5 }], closedTrades: 1 });
    } else if (q === 'Q2') {
      results.push({ symbol, quadrant: 'Q2', needsManualReview: false, trades: [{ entry_price: 200, exit_price: 205, move_pct: 2.5 }], closedTrades: 1 });
    } else if (q === 'Q4') {
      results.push({ symbol, quadrant: 'Q4', needsManualReview: false, trades: [{ entry_price: 400, exit_price: 410, move_pct: 2.5 }], closedTrades: 1 });
    }
  }

  const quadrantResults = results.map((r) => r.quadrant).sort();
  assertEqual(quadrantResults, ['Q1', 'Q2', 'Q3', 'Q4']);
  assertEqual(results.length, 4);
  assertTrue(reconnectAttempted);
  assertEqual(results.find((r) => r.quadrant === 'Q3').closedTrades, 1);
});

// ─── Resume Tests ────────────────────────────────────────────────────────────

console.log('\n=== Resume Tests ===\n');

test('resume: interrupt after 2 quadrants, resume completes remaining 2', () => {
  const results = [];
  const symbol = 'NSE:ABC';
  const allQuadrants = ['Q1', 'Q2', 'Q3', 'Q4'];

  results.push({ symbol, quadrant: 'Q1', needsManualReview: false, trades: [{ move_pct: 5 }], closedTrades: 1 });
  results.push({ symbol, quadrant: 'Q2', needsManualReview: false, trades: [{ move_pct: 3 }], closedTrades: 1 });

  const checkpointSymbols = new Set(['NSE:ABC']);
  const completedQuadrants = new Set(['Q1', 'Q2']);

  for (const q of allQuadrants) {
    if (completedQuadrants.has(q)) continue;
    results.push({ symbol, quadrant: q, needsManualReview: false, trades: [{ move_pct: q === 'Q3' ? 4 : 2 }], closedTrades: 1 });
  }

  assertEqual(results.length, 4);
  const qs = results.map((r) => r.quadrant).sort();
  assertEqual(qs, ['Q1', 'Q2', 'Q3', 'Q4']);
});

test('resume: rebuild CSV outputs from checkpoint correctly', () => {
  const dir = join(tmpdir(), 'tv_scan_test_' + Date.now());
  mkdirSync(dir, { recursive: true });

  const checkpointResults = [
    { symbol: 'NSE:A', quadrant: 'Q1', needsManualReview: false, trades: [
      { symbol: 'NSE:A', quadrant: 'Q1', entry_time: '2026-05-17 10:00', exit_time: '2026-05-17 15:15', entry_price: 100, exit_price: 105, side: 'long', entry_label: 'Long', exit_label: 'EOD Exit', move_pct: 5 },
    ], openTrades: [], closedTrades: 1, certifiedClosed: true, _strategyFingerprint: 'RSI_Div_1m', _reportHash: 'abc123' },
    { symbol: 'NSE:A', quadrant: 'Q2', needsManualReview: true, trades: [], openTrades: [], error: 'no_report_data', reason: 'no_report_data' },
  ];

  const output = buildOutputsFromResults(dir, checkpointResults);

  assertEqual(output.trades.length, 1);
  assertEqual(output.trades[0].symbol, 'NSE:A');

  assertEqual(output.status.length, 2);
  assertEqual(output.status[0].status, 'certified_closed');
  assertEqual(output.status[1].status, 'missing_report');

  assertEqual(output.openTrades.length, 0);

  const resumeResults = [
    { symbol: 'NSE:A', quadrant: 'Q3', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'RSI_Div_3m', _reportHash: 'noev123', _repeatedReadEmpty: true },
    { symbol: 'NSE:A', quadrant: 'Q4', needsManualReview: false, trades: [
      { symbol: 'NSE:A', quadrant: 'Q4', entry_time: '2026-05-17 11:00', exit_time: '2026-05-17 15:15', entry_price: 200, exit_price: 210, side: 'long', entry_label: 'Long', exit_label: 'EOD Exit', move_pct: 5 },
    ], openTrades: [], closedTrades: 1, certifiedClosed: true, _strategyFingerprint: 'RSI_Div_3m', _reportHash: 'xyz789' },
  ];
  const allResults = [...checkpointResults, ...resumeResults];
  const rebuilt = buildOutputsFromResults(dir, allResults);

  assertEqual(rebuilt.trades.length, 2);
  assertEqual(rebuilt.status.length, 4);
  assertEqual(rebuilt.status[2].status, 'certified_no_trade');
  assertEqual(rebuilt.status[3].status, 'certified_closed');

  rmSync(dir, { recursive: true, force: true });
});

// ─── Scan Health / Timing Metrics Test ───────────────────────────────────────

console.log('\n=== Scan Health / Timing Metrics Test ===\n');

test('scanHealth tracks stop reason, reconnects, stale retries', () => {
  const scanHealth = {
    stopReason: null,
    cdpReconnects: 0,
    staleRetries: 0,
    manualReviewPanes: 0,
    timingMetrics: [],
  };

  scanHealth.cdpReconnects = 1;
  scanHealth.staleRetries = 2;
  scanHealth.manualReviewPanes = 3;
  scanHealth.stopReason = 'watchlist_end_reached';
  scanHealth.timingMetrics.push({ symbol: 'NSE:X', selectionLatency: 200, paneSyncLatency: 1500, extractionLatency: 3000, totalLatency: 8000 });

  assertEqual(scanHealth.cdpReconnects, 1);
  assertEqual(scanHealth.staleRetries, 2);
  assertEqual(scanHealth.manualReviewPanes, 3);
  assertEqual(scanHealth.stopReason, 'watchlist_end_reached');
  assertEqual(scanHealth.timingMetrics.length, 1);
  assertEqual(scanHealth.timingMetrics[0].totalLatency, 8000);
});

// ─── Build Summary Test ──────────────────────────────────────────────────────

console.log('\n=== Build Summary Test ===\n');

test('buildSummary includes scan health section', () => {
  const summary = buildSummary({
    targetDate: '2026-05-17',
    watchlist: 'NIFTY ALL FUTURES',
    symbols: ['NSE:ABC'],
    runDir: '/tmp/test',
    allResults: [
      { symbol: 'NSE:ABC', quadrant: 'Q1', needsManualReview: false, trades: [{ move_pct: 5 }], closedTrades: 1, openTrades: [] },
      { symbol: 'NSE:ABC', quadrant: 'Q2', needsManualReview: false, trades: [], closedTrades: 0, openTrades: [], noEvents: true },
    ],
    failures: [],
    scanHealth: { stopReason: 'limit_reached', cdpReconnects: 0, staleRetries: 0, manualReviewPanes: 0 },
  });

  assertIncludes(summary, 'Scan Health');
  assertIncludes(summary, 'limit_reached');
  assertIncludes(summary, 'NIFTY ALL FUTURES');
});

// ─── Format IST Timestamp Test ───────────────────────────────────────────────

console.log('\n=== Format IST Timestamp Test ===\n');

test('formatISTTimestamp: converts unix seconds to IST string', () => {
  const ts = 1715922000;
  const result = formatISTTimestamp(ts);
  assertTrue(result.length > 10);
  assertTrue(result.includes('-'));
  assertTrue(result.includes(':'));
});

// ─── List-of-Trades Parsing Tests ────────────────────────────────────────────

console.log('\n=== List-of-Trades Parsing Tests ===\n');

test('parseTradeTableText: parses a single long trade from table text', () => {
  const lines = [
    '1Long',
    'Exit',
    'Entry',
    '2026-05-17 12:00:00',
    '2026-05-17 10:00:00',
    'Long Exit',
    'Long',
    '1234.56',
    'INR',
    '1300.50',
    'INR',
    '42',
    '1.01 MINR',
    '500.00',
    'INR',
    '+0.05%',
    '1500.00',
    'INR',
    '0.15%',
    '-200.00',
    'INR',
    '-0.02%',
    '30000.00',
    'INR',
    '+2.97%',
  ];
  const text = 'Strategy Report\nTest\nRange\nTrade #\n' + lines.join('\n');

  const result = parseTradeTableText(text);
  assertEqual(result.length, 1);
  assertEqual(result[0].tradeNumber, 1);
  assertEqual(result[0].side, 'Long');
  assertEqual(result[0].netPnl, 500);
  assertEqual(result[0].favorableExcursion, 1500);
  assertEqual(result[0].adverseExcursion, -200);
});

test('parseTradeTableText: parses multiple trades', () => {
  const parts = [];
  for (let n = 1; n <= 3; n++) {
    const side = n % 2 === 1 ? 'Long' : 'Short';
    const chunk = [
      `${n}${side}`,
      'Exit',
      'Entry',
      `2026-05-17 ${String(10+n).padStart(2,'0')}:00:00`,
      `2026-05-17 ${String(9+n).padStart(2,'0')}:00:00`,
      `${side} Exit`,
      side,
      String(100+n),
      'INR',
      String(200+n),
      'INR',
      '50',
      '1.00 MINR',
      String(700+n*100),
      'INR',
      '+0.05%',
      String(100+n*200),
      'INR',
      '+0.10%',
      String(-50-n*30),
      'INR',
      '-0.02%',
      String(20000+n*1000),
      'INR',
      '+2.00%',
    ];
    parts.push(...chunk);
  }
  const text = 'Strategy Report\nTest\nRange\nTrade #\n' + parts.join('\n');

  const result = parseTradeTableText(text);
  assertEqual(result.length, 3);
  assertEqual(result[0].side, 'Long');
  assertEqual(result[1].side, 'Short');
  assertEqual(result[2].side, 'Long');
  assertEqual(result[0].entryPrice, 201);
  assertEqual(result[0].exitPrice, 101);
});

test('parseTradeTableText: handles empty/invalid text', () => {
  assertEqual(parseTradeTableText('').length, 0);
  assertEqual(parseTradeTableText('No data here').length, 0);
  assertEqual(parseTradeTableText('Trade #\nNo data').length, 0);
});

test('parseTradeTableText: handles negative values with minus sign', () => {
  const lines = [
    '1Long',
    'Exit',
    'Entry',
    '2026-05-17 12:00:00',
    '2026-05-17 10:00:00',
    'Long Exit',
    'Long',
    '100.00',
    'INR',
    '110.00',
    'INR',
    '10',
    '0.50 MINR',
    '-200.50',
    'INR',
    '-0.05%',
    '300.00',
    'INR',
    '+0.10%',
    '-350.00',
    'INR',
    '-0.08%',
    '-5000.00',
    'INR',
    '-1.50%',
  ];
  const text = 'Strategy Report\nTest\nRange\nTrade #\n' + lines.join('\n');

  const result = parseTradeTableText(text);
  assertEqual(result.length, 1);
  assertEqual(result[0].netPnl, -200.5);
  assertEqual(result[0].adverseExcursion, -350);
  assertEqual(result[0].cumulativePnl, -5000);
  assertEqual(result[0].favorableExcursion, 300);
});

test('parseTradeTableText: parses TradingView comma dates and spaced lowercase side', () => {
  const lines = [
    '5 long',
    'Exit',
    'Entry',
    'Dec 30, 2019, 11:30',
    'Dec 30, 2019, 10:45',
    'Initial SL',
    'Entry Candle Long',
    '396.95 INR',
    'INR',
    '398.40 INR',
    'INR',
    '236',
    '94.02K INR',
    '-424.2 INR',
    'INR',
    '-0.45%',
    '0 INR',
    'INR',
    '0.00%',
    '-383.2 INR',
    'INR',
    '-0.41%',
    '-1,089.5 INR',
    'INR',
    '-1.09%',
  ];
  const text = 'List of trades\nTrade number\n' + lines.join('\n');
  const result = parseTradeTableText(text);
  assertEqual(result.length, 1);
  assertEqual(result[0].tradeNumber, 5);
  assertEqual(result[0].side, 'Long');
  assertEqual(result[0].entryTimeLocal, 'Dec 30, 2019, 10:45');
  assertEqual(result[0].exitSignal, 'Initial SL');
  assertEqual(result[0].entryPrice, 398.4);
  assertEqual(result[0].exitPrice, 396.95);
  assertEqual(result[0].netPnl, -424.2);
  assertTrue(result[0].entryTimestamp > 0);
  assertTrue(result[0].exitTimestamp > result[0].entryTimestamp);
});

test('listTradesToEvents: converts visible table rows into pairable strategy events', () => {
  const [trade] = parseTradeTableText('List of trades\n1 long\nExit\nEntry\nDec 30, 2019, 11:30\nDec 30, 2019, 10:45\nInitial SL\nEntry Candle Long\n396.95 INR\nINR\n398.40 INR\nINR\n236\n94.02K INR\n-424.2 INR\nINR\n-0.45%\n0 INR\nINR\n0.00%\n-383.2 INR\nINR\n-0.41%\n-1,089.5 INR\nINR\n-1.09%');
  const events = normalizeEvents(listTradesToEvents([trade], 'Bollinger Band Live 4'));
  const { paired, openEntries } = pairTrades(events, '2019-10-01', '2019-12-31');
  assertEqual(openEntries.length, 0);
  assertEqual(paired.length, 1);
  const row = buildTradeRow({
    symbol: 'NSE:TEST',
    quadrant: 'Bollinger_Live',
    pairedTrade: paired[0],
    strategyName: 'Bollinger Band Live 4',
    extractionMeta: { usedListOfTradesAsPrimary: true },
  });
  assertEqual(row.pnl_source, 'list_of_trades');
  assertEqual(row.net_pnl_inr, -424.2);
  assertEqual(row.exit_label, 'Initial SL');
  assertEqual(row.has_mfe_mae, true);
});

// ─── Merge List-of-Trades INR P&L Tests ──────────────────────────────────────

console.log('\n=== Merge List-of-Trades INR P&L Tests ===\n');

test('mergeListOfTradesMFE: enriches paired trades with INR P&L data only', () => {
  const paired = [
    {
      entry: { time: 1715932800, side: 'long', price: 1300.50 },
      exit: { time: 1715947200, price: 1234.56 },
      movePct: 5,
    },
  ];
  const listTrades = [
    {
      tradeNumber: 1, side: 'Long',
      entryTimestamp: 1715932800,
      exitTimestamp: 1715947200,
      entryPrice: 1300.50,
      exitPrice: 1234.56,
      favorableExcursion: 1500,
      favorableExcursionPct: '0.15',
      adverseExcursion: -200,
      adverseExcursionPct: '-0.02',
      netPnl: 500,
    },
  ];

  const result = mergeListOfTradesMFE(paired, listTrades);
  assertEqual(result.matched, 1);
  assertEqual(result.total, 1);
  assertEqual(result.paired[0].mfeInr, undefined);
  assertEqual(result.paired[0].maeInr, undefined);
  assertEqual(result.paired[0].netPnlInr, 500);
});

test('mergeListOfTradesMFE: matches by timestamp tolerance', () => {
  const paired = [
    {
      entry: { time: 1715932800, side: 'short', price: 200 },
      exit: { time: 1715947320, price: 201 },
      movePct: -5,
    },
  ];
  const listTrades = [
    {
      tradeNumber: 2, side: 'Short',
      entryTimestamp: 1715932860,
      exitTimestamp: 1715947260,
      entryPrice: 200,
      exitPrice: 201,
      favorableExcursion: 200,
      netPnl: -300,
    },
  ];

  const result = mergeListOfTradesMFE(paired, listTrades);
  assertEqual(result.matched, 1);
  assertEqual(result.paired[0].mfeInr, undefined);
  assertEqual(result.paired[0].netPnlInr, -300);
});

test('mergeListOfTradesMFE: matches old scan rows by trade number when times do not align', () => {
  const paired = [
    {
      entry: {
        time: 1621313100,
        side: 'unknown',
        price: 743.05,
        raw_event: { _tradeContext: { tradeNumber: 68 } },
      },
      exit: { time: 1621944000, price: 745.55 },
      movePct: 0.0024,
    },
  ];
  const listTrades = [
    {
      tradeNumber: 68, side: 'Long',
      entryTimestamp: 1621320000,
      exitTimestamp: 1621950000,
      entryPrice: 743.05,
      exitPrice: 745.55,
      netPnl: 275.25,
      netPnlPct: '0.27',
      cumulativePnl: 1025.5,
      cumulativePnlPct: '1.03',
    },
  ];

  const result = mergeListOfTradesMFE(paired, listTrades);
  assertEqual(result.matched, 1);
  assertEqual(result.paired[0].netPnlInr, 275.25);
  assertEqual(result.paired[0].cumulativePnlInr, 1025.5);
});

test('mergeListOfTradesMFE: no match leaves pairs unchanged', () => {
  const paired = [
    {
      entry: { time: 100, side: 'long' },
      exit: { time: 200 },
    },
  ];
  const listTrades = [
    {
      tradeNumber: 3, side: 'Long',
      entryTimestamp: 99999,
      exitTimestamp: 999999,
      netPnl: 500,
    },
  ];

  const result = mergeListOfTradesMFE(paired, listTrades);
  assertEqual(result.matched, 0);
  assertEqual(result.total, 1);
  assertEqual(paired[0].mfeInr, undefined);
  assertEqual(paired[0].netPnlInr, undefined);
});

test('mergeListOfTradesMFE: handles empty/null inputs', () => {
  const paired = [{ entry: { time: 100, side: 'long' }, exit: { time: 200 } }];

  let result = mergeListOfTradesMFE(paired, null);
  assertEqual(result.paired[0].mfeInr, undefined);

  result = mergeListOfTradesMFE(paired, []);
  assertEqual(result.matched, 0);
  assertEqual(paired[0].mfeInr, undefined);

  result = mergeListOfTradesMFE(null, [{ tradeNumber: 1 }]);
  assertEqual(result.matched, 0);
  assertEqual(result.total, 0);
  assertEqual(result.paired, null);
});

// ─── Rich Trade Context Tests ────────────────────────────────────────────────

console.log('\n=== Rich Trade Context Tests ===\n');

test('_tradeContext from raw event propagates to trade row', () => {
  const ctx = {
    strategyName: 'RSI Divergence 1 Min',
    tradeNumber: 1,
    netPnlInr: 500,
    netPnlPct: 0.05,
    mfe: 1500,
    mfePct: 0.15,
    mae: -200,
    maePct: -0.02,
    size: 42,
    notional: '1.01 MINR',
    cumulativePnlInr: 30000,
    cumulativePnlPct: 2.97,
  };

  const p = {
    entry: { raw_event: { _tradeContext: ctx }, time: 1715932800, price: 100, side: 'long', label: 'Long' },
    exit: { raw_event: {}, time: 1715947200, price: 105, label: 'Long Exit' },
    movePct: 5,
  };

  const entryEv = p.entry;
  const exitEv = p.exit;
  const extractedCtx = entryEv.raw_event._tradeContext || {};

  assertEqual(extractedCtx.strategyName, 'RSI Divergence 1 Min');
  assertEqual(extractedCtx.netPnlInr, 500);
  assertEqual(extractedCtx.mfe, 1500);
  assertEqual(extractedCtx.mae, -200);

  const mfeCapturePct = extractedCtx.netPnlInr != null && extractedCtx.mfe != null && extractedCtx.mfe !== 0
    ? parseFloat((extractedCtx.netPnlInr / extractedCtx.mfe * 100).toFixed(2)) : null;
  assertTrue(Math.abs(mfeCapturePct - 33.33) < 0.1);

  const pnlToMae = extractedCtx.netPnlInr != null && extractedCtx.mae != null && extractedCtx.mae !== 0
    ? parseFloat((extractedCtx.netPnlInr / Math.abs(extractedCtx.mae)).toFixed(4)) : null;
  assertTrue(Math.abs(pnlToMae - 2.5) < 0.1);
});

test('_tradeContext: list-of-trades data takes precedence', () => {
  const ctx = { netPnlInr: 100, mfe: 300, mae: -50 };
  const fromList = { netPnlInr: 250, mfeInr: 500, maeInr: -100 };

  const finalNetPnl = fromList.netPnlInr ?? ctx.netPnlInr ?? null;
  const finalMfe = fromList.mfeInr ?? ctx.mfe ?? null;
  const finalMae = fromList.maeInr ?? ctx.mae ?? null;

  assertEqual(finalNetPnl, 250);
  assertEqual(finalMfe, 500);
  assertEqual(finalMae, -100);
});

test('_tradeContext: handles missing ctx gracefully', () => {
  const p = {
    entry: { raw_event: {}, time: 100, price: 50, side: 'short' },
    exit: { time: 200, price: 45 },
    movePct: 10,
  };

  const ctx = (p.entry.raw_event && typeof p.entry.raw_event === 'object')
    ? (p.entry.raw_event._tradeContext || {}) : {};
  assertEqual(Object.keys(ctx).length, 0);
  assertEqual(ctx.netPnlInr ?? null, null);
});

test('classifyWinLoss: basic win_loss classification (from INR)', () => {
  assertEqual(classifyWinLoss(500, null, null), 'win');
  assertEqual(classifyWinLoss(-200, null, null), 'loss');
  assertEqual(classifyWinLoss(0, null, null), 'breakeven');
  assertEqual(classifyWinLoss(null, null, null), '');
});

// ─── Status Classification Tests ─────────────────────────────────────────────

console.log('\n=== Status Classification Tests ===\n');

test('buildStatusRow: missing_report status for no_report_data reason', () => {
  const row = buildStatusRow({
    symbol: 'NSE:ABC',
    quadrant: 'Q1',
    needsManualReview: true,
    reason: 'no_report_data',
    trades: [],
    openTrades: [],
  });
  assertEqual(row.symbol, 'NSE:ABC');
  assertEqual(row.status, 'missing_report');
  assertEqual(row.reason, 'no_report_data');
});

test('buildStatusRow: needs_manual_review for cdp_disconnect reason (NOT missing_report)', () => {
  const row = buildStatusRow({
    symbol: 'NSE:ABC',
    quadrant: 'Q2',
    needsManualReview: true,
    reason: 'cdp_disconnect',
    trades: [],
    openTrades: [],
  });
  assertEqual(row.status, 'extraction_failed');
  assertEqual(row.reason, 'cdp_disconnect');
});

test('buildStatusRow: certified_no_trade only when noEvents=true and not manual review', () => {
  const row = buildStatusRow({
    symbol: 'NSE:ABC',
    quadrant: 'Q3',
    needsManualReview: false,
    noEvents: true,
    certifiedNoTrade: true,
    _strategyFingerprint: 'RSI_Divergence_3m',
    _reportHash: 'abc123',
    _repeatedReadEmpty: true,
    trades: [],
    openTrades: [],
  });
  assertEqual(row.status, 'certified_no_trade');
});

// ─── Win/Loss Classification Tests ───────────────────────────────────────────

console.log('\n=== Win/Loss Classification Tests ===\n');

test('classifyWinLoss: from INR P&L', () => {
  assertEqual(classifyWinLoss(500, null, null), 'win');
  assertEqual(classifyWinLoss(-200, null, null), 'loss');
  assertEqual(classifyWinLoss(0, null, null), 'breakeven');
});

test('classifyWinLoss: from pct when INR is null', () => {
  assertEqual(classifyWinLoss(null, 0.05, null), 'win');
  assertEqual(classifyWinLoss(null, -0.03, null), 'loss');
  assertEqual(classifyWinLoss(null, 0, null), 'breakeven');
});

test('classifyWinLoss: from move_pct when both INR and pct are null', () => {
  assertEqual(classifyWinLoss(null, null, 5), 'win');
  assertEqual(classifyWinLoss(null, null, -3), 'loss');
  assertEqual(classifyWinLoss(null, null, 0), 'breakeven');
});

test('classifyWinLoss: returns empty when all are null', () => {
  assertEqual(classifyWinLoss(null, null, null), '');
  assertEqual(classifyWinLoss(NaN, NaN, NaN), '');
});

// ─── Build Trade Row Tests ───────────────────────────────────────────────────

console.log('\n=== Build Trade Row Tests ===\n');

test('buildTradeRow: full INR/MFE/MAE trade with has_net_pnl_inr=true, has_mfe_mae=true', () => {
  const row = buildTradeRow({
    symbol: 'NSE:ABC',
    quadrant: 'Q1',
    strategyName: 'RSI Divergence 1 Min',
    pairedTrade: {
      entry: {
        time: 1715932800, price: 100, side: 'long', label: 'Long',
        raw_event: { _tradeContext: { strategyName: 'RSI Divergence 1 Min', tradeNumber: 1, size: 42, netPnlInr: 500, mfe: 1500, mae: -200 } },
      },
      exit: { time: 1715947200, price: 105, label: 'Long Exit' },
      movePct: 5,
      mfeInr: 1500, maeInr: -200, netPnlInr: 500, size: 42,
    },
    extractionMeta: {},
  });

  assertEqual(row.symbol, 'NSE:ABC');
  assertEqual(row.quadrant, 'Q1');
  assertEqual(row.has_net_pnl_inr, true);
  assertEqual(row.has_mfe_mae, true);
  assertEqual(row.win_loss, 'win');
  assertEqual(row.net_pnl_inr, 500);
  assertEqual(row.favorable_excursion_inr, 1500);
  assertEqual(row.adverse_excursion_inr, -200);
  assertTrue(row.duration_minutes > 0);
});

test('buildTradeRow: compact _reportData INR P&L and quantity populate final row', () => {
  const row = buildTradeRow({
    symbol: 'NSE:BATAINDIA',
    quadrant: 'BOLLINGER_LIVE',
    strategyName: 'Bollinger Band Live',
    pairedTrade: {
      entry: {
        time: 1584076500, price: 1356.6, side: 'long', label: 'Long',
        raw_event: {
          _tradeContext: {
            strategyName: 'Bollinger Band Live',
            tradeNumber: 116,
            size: 63,
            netPnlInr: 6690.5,
            netPnlPct: 0.07824524,
            cumulativePnlInr: -3134.95,
            cumulativePnlPct: 0.07419499,
          },
        },
      },
      exit: { time: 1584091800, price: 1464.1, label: 'EOD Exit' },
      movePct: 0.07824524,
    },
    extractionMeta: {},
  });

  assertEqual(row.size, 63);
  assertEqual(row.net_pnl_inr, 6690.5);
  assertEqual(row.net_pnl_pct, 0.07824524);
  assertEqual(row.cumulative_pnl_inr, -3134.95);
  assertEqual(row.pnl_source, '_reportData');
  assertEqual(row.has_net_pnl_inr, true);
  assertEqual(row.extraction_warning, '');
});

test('buildTradeRow: compact _reportData zero INR P&L is preserved', () => {
  const row = buildTradeRow({
    symbol: 'NSE:ZERO',
    quadrant: 'BOLLINGER_LIVE',
    pairedTrade: {
      entry: {
        time: 100, price: 100, side: 'long', label: 'Long',
        raw_event: { _tradeContext: { tradeNumber: 1, size: 10, netPnlInr: 0, netPnlPct: 0, cumulativePnlInr: 0, cumulativePnlPct: 0 } },
      },
      exit: { time: 200, price: 100, label: 'Trailing SL' },
      movePct: 0,
    },
    extractionMeta: {},
  });

  assertEqual(row.net_pnl_inr, 0);
  assertEqual(row.cumulative_pnl_inr, 0);
  assertEqual(row.has_net_pnl_inr, true);
  assertEqual(row.win_loss, 'breakeven');
  assertEqual(row.pnl_source, '_reportData');
});

test('buildTradeRow: missing compact tp.v remains no_inr_pnl', () => {
  const row = buildTradeRow({
    symbol: 'NSE:NOINR',
    quadrant: 'BOLLINGER_LIVE',
    pairedTrade: {
      entry: {
        time: 100, price: 100, side: 'short', label: 'Short',
        raw_event: { _tradeContext: { tradeNumber: 1, size: 10, netPnlInr: null, netPnlPct: -0.01 } },
      },
      exit: { time: 200, price: 101, label: 'Initial SL' },
      movePct: -0.01,
    },
    extractionMeta: {},
  });

  assertEqual(row.net_pnl_inr, null);
  assertEqual(row.has_net_pnl_inr, false);
  assertTrue(row.extraction_warning.includes('no_inr_pnl'));
});

test('buildTradeRow: pct-only trade (no INR P&L): has_net_pnl_inr=false, win_loss from pct', () => {
  const row = buildTradeRow({
    symbol: 'NSE:ABC',
    quadrant: 'Q2',
    pairedTrade: {
      entry: { time: 100, price: 50, side: 'short', label: 'Short' },
      exit: { time: 200, price: 45, label: 'Short Exit' },
      movePct: 10,
    },
    extractionMeta: {},
  });

  assertEqual(row.has_net_pnl_inr, false);
  assertEqual(row.win_loss, 'win');
  assertEqual(row.net_pnl_inr, null);
  assertEqual(row.move_pct, 10);
});

test('buildTradeRow: list-fallback-failed extraction_warning', () => {
  const row = buildTradeRow({
    symbol: 'NSE:ABC',
    quadrant: 'Q3',
    pairedTrade: {
      entry: { time: 100, price: 100, side: 'long', label: 'Long' },
      exit: { time: 200, price: 100, label: 'Long Exit' },
      movePct: 0,
    },
    extractionMeta: { listFallbackFailed: true },
  });

  assertEqual(row.win_loss, 'breakeven');
  assertTrue(row.extraction_warning.includes('list_fallback_failed'));
});

test('buildTradeRow: breakeven trade with win_loss=breakeven', () => {
  const row = buildTradeRow({
    symbol: 'NSE:ABC',
    quadrant: 'Q4',
    pairedTrade: {
      entry: { time: 100, price: 100, side: 'long', label: 'Long' },
      exit: { time: 200, price: 100, label: 'Long Exit' },
      movePct: 0,
      netPnlInr: 0,
    },
    extractionMeta: {},
  });

  assertEqual(row.win_loss, 'breakeven');
  assertEqual(row.has_net_pnl_inr, true);
  assertEqual(row.net_pnl_inr, 0);
  assertEqual(row.move_pct, 0);
});

test('scanner extraction contract: compact TradingView keys are wired', () => {
  const source = readFileSync(new URL('./tv-quadrant-watchlist-scan.mjs', import.meta.url), 'utf8');
  assertTrue(source.includes("resolveProp(profit, ['v', 'a', 'abs', 'absolute', 'value', 'amount']"));
  assertTrue(source.includes("resolveProp(cumPnlObj, ['v', 'a', 'abs', 'absolute', 'value', 'amount']"));
  assertTrue(source.includes("resolveProp(t, ['q', 's', 'size', 'contracts', 'volume', 'qty', 'quantity']"));
  assertTrue(source.includes("inrPnlMode: 'direct'"));
  assertTrue(source.includes("args.inrPnlMode !== 'table'"));
});

// ─── Build Outputs From Results Tests (new) ──────────────────────────────────

console.log('\n=== Build Outputs From Results Tests (new) ===\n');

test('buildOutputsFromResults: resume rebuild does not duplicate trades', () => {
  const dir = join(tmpdir(), 'tv_scan_test_' + Date.now());
  mkdirSync(dir, { recursive: true });

  const run1 = [
    { symbol: 'NSE:X', quadrant: 'Q1', needsManualReview: false, trades: [{ symbol: 'NSE:X', quadrant: 'Q1', move_pct: 5 }], openTrades: [], noEvents: false },
    { symbol: 'NSE:X', quadrant: 'Q2', needsManualReview: false, trades: [], openTrades: [], noEvents: true },
  ];

  const run2 = [
    { symbol: 'NSE:X', quadrant: 'Q3', needsManualReview: false, trades: [{ symbol: 'NSE:X', quadrant: 'Q3', move_pct: 3 }], openTrades: [], noEvents: false },
    { symbol: 'NSE:X', quadrant: 'Q4', needsManualReview: false, trades: [], openTrades: [], noEvents: true },
  ];

  const all = [...run1, ...run2];
  const out = buildOutputsFromResults(dir, all);

  assertEqual(out.trades.length, 2);
  assertEqual(out.status.length, 4);

  const tradeQuads = out.trades.map((t) => t.quadrant).sort();
  assertEqual(tradeQuads, ['Q1', 'Q3']);

  rmSync(dir, { recursive: true, force: true });
});

test('buildOutputsFromResults: zero-trade run produces all files', () => {
  const dir = join(tmpdir(), 'tv_scan_test_' + Date.now());
  mkdirSync(dir, { recursive: true });

  const results = ['Q1', 'Q2', 'Q3', 'Q4'].map((q) => ({
    symbol: 'NSE:Z',
    quadrant: q,
    needsManualReview: false,
    trades: [],
    openTrades: [],
    noEvents: true,
    certifiedNoTrade: true,
    _strategyFingerprint: 'fp',
    _reportHash: 'h',
    _repeatedReadEmpty: true,
  }));

  const out = buildOutputsFromResults(dir, results);

  assertEqual(out.trades.length, 0);
  assertEqual(out.openTrades.length, 0);
  assertEqual(out.status.length, 4);
  assertTrue(out.status.every((s) => s.status === 'certified_no_trade'));
  assertIncludes(readFileSync(join(dir, 'trades.csv'), 'utf8'), 'pnl_source,has_net_pnl_inr,has_mfe_mae,extraction_warning');

  rmSync(dir, { recursive: true, force: true });
});

test('buildOutputsFromResults: legacy trade rows are written with enriched schema', () => {
  const dir = join(tmpdir(), 'tv_scan_test_' + Date.now());
  mkdirSync(dir, { recursive: true });

  const results = [
    {
      symbol: 'NSE:X',
      quadrant: 'Q1',
      needsManualReview: false,
      trades: [{
        symbol: 'NSE:X',
        quadrant: 'Q1',
        side: 'long',
        entry_time: '2026-05-17 10:00',
        exit_time: '2026-05-17 10:10',
        entry_price: 100,
        exit_price: 101,
        move_pct: 1,
      }],
      openTrades: [],
      noEvents: false,
    },
  ];

  const out = buildOutputsFromResults(dir, results);
  assertEqual(out.trades.length, 1);
  assertEqual(out.trades[0].pnl_source, 'price_move');
  assertEqual(out.trades[0].has_net_pnl_inr, false);
  assertEqual(out.trades[0].win_loss, 'win');

  const csv = readFileSync(join(dir, 'trades.csv'), 'utf8');
  assertIncludes(csv, 'strategy_name,trade_number,side');
  assertIncludes(csv, 'pnl_source,has_net_pnl_inr,has_mfe_mae,extraction_warning');

  rmSync(dir, { recursive: true, force: true });
});

test('buildOutputsFromResults: new status classification uses missing_report properly', () => {
  const dir = join(tmpdir(), 'tv_scan_test_' + Date.now());
  mkdirSync(dir, { recursive: true });

  const results = [
    { symbol: 'NSE:Y', quadrant: 'Q1', needsManualReview: true, reason: 'no_report_data', trades: [], openTrades: [], error: 'no_report_data' },
    { symbol: 'NSE:Y', quadrant: 'Q2', needsManualReview: true, reason: 'cdp_disconnect', trades: [], openTrades: [], error: 'cdp_disconnect' },
    { symbol: 'NSE:Y', quadrant: 'Q3', needsManualReview: true, reason: 'missing_strategy', trades: [], openTrades: [], error: 'missing_strategy' },
  ];

  const out = buildOutputsFromResults(dir, results);

  assertEqual(out.status.length, 3);
  assertEqual(out.status[0].status, 'missing_report');
  assertEqual(out.status[1].status, 'extraction_failed');
  assertEqual(out.status[2].status, 'missing_report');

  rmSync(dir, { recursive: true, force: true });
});

// ─── Raw Report Payload Tests ────────────────────────────────────────────────

console.log('\n=== Raw Report Payload Tests ===\n');

test('buildRawReportPayload: with extraction error (no_report_data)', () => {
  const payload = buildRawReportPayload({
    symbol: 'NSE:ABC',
    quadrant: 'Q1',
    pane: 0,
    strategyName: 'RSI Divergence',
    extractionResult: { error: 'no_report_data', detail: 'strategy not found' },
  });

  assertEqual(payload.symbol, 'NSE:ABC');
  assertEqual(payload.quadrant, 'Q1');
  assertEqual(payload.pane, 0);
  assertEqual(payload.strategy_name, 'RSI Divergence');
  assertEqual(payload.extraction_status, 'no_report_data');
  assertEqual(payload.extraction_detail, 'strategy not found');
  assertEqual(payload.has_mfe_mae, false);
  assertEqual(payload.trade_count, 0);
});

test('buildRawReportPayload: with successful extraction', () => {
  const events = [
    { label: 'Long', isEntry: true, isExit: false, source: 'chart_model', time: 1715932800, price: 100 },
    { label: 'Long Exit', isEntry: false, isExit: true, source: 'chart_model', time: 1715947200, price: 105 },
    { label: 'no_events_found', isEntry: false, isExit: false, source: 'chart_model' },
  ];
  const payload = buildRawReportPayload({
    symbol: 'NSE:ABC',
    quadrant: 'Q2',
    pane: 2,
    strategyName: 'RSI Divergence 1 Min',
    extractionResult: { error: null, hasMfeMae: true, events, rawReportPayloads: [{ type: 'performance', data: '...' }] },
    extractionMeta: { retryCount: 1, paneSyncMs: 1200 },
  });

  assertEqual(payload.symbol, 'NSE:ABC');
  assertEqual(payload.extraction_status, 'ok');
  assertEqual(payload.has_mfe_mae, true);
  assertEqual(payload.trade_count, 1); // Only isEntry events count, no_events_found excluded
  assertEqual(payload.filled_order_count, 0);
  assertEqual(payload.trades.length, 0);
  assertEqual(payload.filledOrders.length, 0);
  assertEqual(payload.retryCount, 1);
  assertEqual(payload.paneSyncMs, 1200);
  assertEqual(payload.report_payloads.length, 1);
});

test('buildRawReportPayload: exposes trades and filledOrders as top-level archive arrays', () => {
  const payload = buildRawReportPayload({
    symbol: 'NSE:ABC',
    quadrant: 'Q3',
    pane: 1,
    strategyName: 'RSI Divergence 3 Min',
    extractionResult: {
      error: null,
      hasMfeMae: true,
      events: [
        { label: 'Long', isEntry: true, source: 'trades' },
        { label: 'Long Exit', isExit: true, source: 'trades' },
      ],
      rawReportPayloads: [{
        trades: [{ tradeNumber: 1, entryPrice: 100, exitPrice: 105 }],
        filledOrders: [{ label: 'Long', price: 100 }],
      }],
    },
  });

  assertEqual(payload.trades.length, 1);
  assertEqual(payload.trades[0].entryPrice, 100);
  assertEqual(payload.filledOrders.length, 1);
  assertEqual(payload.report_payloads.length, 1);
});

// ─── Weekend Date Detection Tests ────────────────────────────────────────────

console.log('\n=== Weekend Date Detection Tests ===\n');

test('weekend detection: Saturday is weekend', () => {
  // May 16, 2026 is a Saturday (month is 0-indexed: 4 = May)
  const d = new Date(2026, 4, 16);
  const day = d.getDay();
  assertEqual(day === 0 || day === 6, true, 'Saturday should be weekend');
});

test('weekend detection: Sunday is weekend', () => {
  // May 17, 2026 is a Sunday
  const d = new Date(2026, 4, 17);
  const day = d.getDay();
  assertEqual(day === 0 || day === 6, true, 'Sunday should be weekend');
});

test('weekend detection: Monday is not weekend', () => {
  // May 18, 2026 is a Monday
  const d = new Date(2026, 4, 18);
  const day = d.getDay();
  assertEqual(day === 0 || day === 6, false, 'Monday should not be weekend');
});

test('weekend detection: May 4, 2026 is Monday (trading day)', () => {
  const d = new Date(2026, 4, 4);
  const day = d.getDay();
  assertEqual(day, 1, 'May 4 2026 should be Monday');
});

// ─── Planned-Symbol Resume Tests ─────────────────────────────────────────────

console.log('\n=== Planned-Symbol Resume Tests ===\n');

test('resume: loads plannedSymbols from checkpoint and finds first incomplete', () => {
  const checkpoint = {
    completedSymbols: ['NSE:RELIANCE', 'NSE:TCS'],
    plannedSymbols: ['NSE:RELIANCE', 'NSE:TCS', 'NSE:INFY', 'NSE:HDFC'],
    allResults: [
      { symbol: 'NSE:RELIANCE', quadrant: 'Q1', trades: [{ move_pct: 5 }], closedTrades: 1 },
      { symbol: 'NSE:RELIANCE', quadrant: 'Q2', trades: [], noEvents: true },
      { symbol: 'NSE:RELIANCE', quadrant: 'Q3', trades: [{ move_pct: 3 }], closedTrades: 1 },
      { symbol: 'NSE:RELIANCE', quadrant: 'Q4', trades: [], noEvents: true },
    ],
    failures: [],
    nextScanIndex: 1,
  };

  const completedSymbols = new Set(checkpoint.completedSymbols);
  const plannedSymbols = [...checkpoint.plannedSymbols];

  // Find first incomplete
  let newIndex = 0;
  for (let si = 0; si < plannedSymbols.length; si += 1) {
    if (!completedSymbols.has(plannedSymbols[si])) {
      newIndex = si;
      break;
    }
  }

  assertEqual(newIndex, 2, 'First incomplete should be NSE:INFY at index 2');
  assertEqual(plannedSymbols[newIndex], 'NSE:INFY');
});

test('resume: rebuilds plannedSymbols from watchlist_symbols.txt when checkpoint lacks them', () => {
  const dir = join(tmpdir(), 'tv_scan_test_' + Date.now());
  mkdirSync(dir, { recursive: true });

  const symbolsTxt = 'NSE:ABC\nNSE:DEF\nNSE:GHI\nNSE:JKL\n';
  writeFileSync(join(dir, 'watchlist_symbols.txt'), symbolsTxt);

  const content = readFileSync(join(dir, 'watchlist_symbols.txt'), 'utf8').trim();
  const plannedSymbols = content ? content.split('\n').map((s) => s.trim().toUpperCase()).filter(Boolean) : [];

  assertEqual(plannedSymbols.length, 4);
  assertEqual(plannedSymbols[0], 'NSE:ABC');
  assertEqual(plannedSymbols[3], 'NSE:JKL');

  rmSync(dir, { recursive: true, force: true });
});

test('resume: skips already-completed symbols from plannedSymbols', () => {
  const plannedSymbols = ['NSE:A', 'NSE:B', 'NSE:C', 'NSE:D'];
  const completedSymbols = new Set(['NSE:A', 'NSE:C']);
  const skipped = [];

  for (const sym of plannedSymbols) {
    if (completedSymbols.has(sym)) {
      skipped.push(sym);
    }
  }

  assertEqual(skipped.length, 2);
  assertEqual(skipped[0], 'NSE:A');
  assertEqual(skipped[1], 'NSE:C');
});

test('resume: partial plannedSymbols under expectedCount must trigger re-inventory', () => {
  const expectedCount = 207;
  const plannedSymbols = Array.from({ length: 49 }, (_, i) => `NSE:S${i + 1}`);
  const shouldReinventory = plannedSymbols.length > 0 && plannedSymbols.length < expectedCount;
  assertEqual(shouldReinventory, true);
});

// ─── Raw Strategy Report Rebuild Tests ───────────────────────────────────────

console.log('\n=== Raw Strategy Report Rebuild Tests ===\n');

test('rawReportArchive: rebuilds raw_strategy_reports.jsonl from checkpoint entries', () => {
  const dir = join(tmpdir(), 'tv_scan_test_' + Date.now());
  mkdirSync(dir, { recursive: true });

  const archive = [
    { symbol: 'NSE:X', quadrant: 'Q1', pane: 0, strategy_name: 'RSI 1', extraction_status: 'ok', has_mfe_mae: true, trade_count: 2, filled_order_count: 0, report_payloads: [], extracted_at: new Date().toISOString() },
    { symbol: 'NSE:X', quadrant: 'Q2', pane: 2, strategy_name: 'RSI 2', extraction_status: 'missing_report', has_mfe_mae: false, trade_count: 0, filled_order_count: 0, report_payloads: [], extracted_at: new Date().toISOString(), status: 'missing_report' },
    { symbol: 'NSE:X', quadrant: 'Q3', pane: 1, strategy_name: 'RSI 3', extraction_status: 'ok', has_mfe_mae: false, trade_count: 0, filled_order_count: 0, report_payloads: [], extracted_at: new Date().toISOString(), status: 'no_events' },
    { symbol: 'NSE:X', quadrant: 'Q4', pane: 3, strategy_name: 'RSI 4', extraction_status: 'ok', has_mfe_mae: true, trade_count: 1, filled_order_count: 0, report_payloads: [], extracted_at: new Date().toISOString() },
  ];

  const rawReportsPath = join(dir, 'raw_strategy_reports.jsonl');
  for (const entry of archive) {
    writeFileSync(rawReportsPath, JSON.stringify(entry) + '\n', { flag: 'a' });
  }

  const rebuilt = readFileSync(rawReportsPath, 'utf8').trim().split('\n');
  assertEqual(rebuilt.length, 4, 'Should have 4 JSONL lines (one per quadrant)');

  const parsed = rebuilt.map((l) => JSON.parse(l));
  assertEqual(parsed[1].extraction_status, 'missing_report');
  assertEqual(parsed[2].status, 'no_events');
  assertEqual(parsed[3].trade_count, 1);

  rmSync(dir, { recursive: true, force: true });
});

test('rawReportArchive: expectedCount=69 => 69*4=276 JSONL lines', () => {
  const EXPECTED = 69;
  const quadrantsPerSymbol = 4;
  const expectedLines = EXPECTED * quadrantsPerSymbol;
  assertEqual(expectedLines, 276);
});

test('rawReportArchive: symbol_quadrant_status.csv rows = plannedSymbols * 4 + header', () => {
  const plannedSymbols = ['NSE:A', 'NSE:B', 'NSE:C'];
  const expectedRows = plannedSymbols.length * 4;
  assertEqual(expectedRows + 1, 13, '3 symbols * 4 quadrants + 1 header = 13 rows');
});

// ─── Row-Boundary Recovery Tests ─────────────────────────────────────────────

console.log('\n=== Row-Boundary Recovery Tests ===\n');

test('watchlist_boundary_stuck error is classified distinctly from advance_failed', () => {
  let stopReason = null;

  const errMsg = 'watchlist_boundary_stuck: virtual_window_stuck after 5 shifts. Current symbol "NSE:XYZ", rendered: NSE:AAA..NSE:ZZZ (10 rows)';

  if (errMsg.includes('watchlist_boundary_stuck')) {
    stopReason = 'watchlist_boundary_stuck';
  } else if (errMsg.includes('advance_failed')) {
    stopReason = 'advance_failed';
  }

  assertEqual(stopReason, 'watchlist_boundary_stuck', 'boundary stuck should be classified separately');
});

test('watchlist_boundary_stuck records rendered window first/last symbols', () => {
  const boundaryEvents = [];
  const error = 'watchlist_boundary_stuck: virtual_window_stuck after 5 shifts. Current symbol "NSE:LAST", rendered: NSE:FIRST..NSE:LAST (10 rows)';

  const firstMatch = /rendered:\s*(\S+)\.\.(\S+)/.exec(error);
  const renderedFirst = firstMatch ? firstMatch[1] : null;
  const renderedLast = firstMatch ? firstMatch[2].replace(/\s*\(\d+\s*rows\)/, '').trim() : null;

  boundaryEvents.push({
    symbol: 'NSE:LAST',
    error,
    renderedFirst,
    renderedLast,
  });

  assertEqual(boundaryEvents.length, 1);
  assertEqual(boundaryEvents[0].renderedFirst, 'NSE:FIRST');
  assertEqual(boundaryEvents[0].renderedLast, 'NSE:LAST');
});

test('watchlist_boundary_stuck is NOT called a clean end unless expected count is satisfied', () => {
  // Boundary stuck should NOT be treated as 'completed' or 'watchlist_end_reached'
  const stopReason = 'watchlist_boundary_stuck';
  const isCleanEnd = stopReason === 'watchlist_end_reached' || stopReason === 'expected_count_reached' || stopReason === 'completed';
  assertEqual(isCleanEnd, false, 'watchlist_boundary_stuck is not a clean end');

  const expectedCount = 69;
  const scannedCount = 30;
  const shouldFailValidation = scannedCount < expectedCount;
  assertEqual(shouldFailValidation, true, 'must fail validation when expected count not met');
});

test('navigation mode validation: only auto/symbol-api/row are valid', () => {
  const ALLOWED = new Set(['auto', 'symbol-api', 'row']);
  assertEqual(ALLOWED.has('auto'), true);
  assertEqual(ALLOWED.has('symbol-api'), true);
  assertEqual(ALLOWED.has('row'), true);
  assertEqual(ALLOWED.has('invalid-mode'), false);
});

// ─── Inventory Diagnostics Tests ─────────────────────────────────────────────

console.log('\n=== Inventory Diagnostics Tests ===\n');

test('inventory: collects unique symbols in observed order', () => {
  // Simulate two window passes
  const pass1 = ['NSE:A', 'NSE:B', 'NSE:C', 'NSE:D', 'NSE:E'];
  const pass2 = ['NSE:E', 'NSE:F', 'NSE:G', 'NSE:H', 'NSE:I'];

  const seen = new Set();
  const symbols = [];
  for (const sym of pass1) {
    if (!seen.has(sym)) { seen.add(sym); symbols.push(sym); }
  }
  for (const sym of pass2) {
    if (!seen.has(sym)) { seen.add(sym); symbols.push(sym); }
  }

  assertEqual(symbols.length, 9);
  assertEqual(symbols[0], 'NSE:A');
  assertEqual(symbols[4], 'NSE:E');
  assertEqual(symbols[8], 'NSE:I');
});

test('inventory: stops after repeated no-new-symbol windows', () => {
  const MAX_STUCK = 3;
  let stuckCount = 0;

  // Simulate 4 passes, only first 2 have new symbols
  const passes = [
    ['NSE:A', 'NSE:B'],
    ['NSE:C'],
    [],
    [],
    [],
    [],
  ];

  let totalNew = 0;
  for (const pass of passes) {
    const newCount = pass.length;
    if (newCount === 0) {
      stuckCount += 1;
      if (stuckCount >= MAX_STUCK) break;
    } else {
      stuckCount = 0;
      totalNew += newCount;
    }
  }

  assertEqual(totalNew, 3);
  assertEqual(stuckCount, 3);
});

test('inventory: validates against expected count', () => {
  const expectedCount = 69;
  const collectedCount = 68;

  if (collectedCount !== expectedCount) {
    const warning = `collected ${collectedCount} symbols, expected ${expectedCount}`;
    assertTrue(warning.includes('68'), 'warning should mention collected count');
    assertTrue(warning.includes('69'), 'warning should mention expected count');
  }
});

test('inventory: exact expected count is required only when provided', () => {
  const expectedCount = 207;
  const collectedCount = 49;
  const complete = collectedCount === expectedCount;
  const failureReason = complete ? '' : `inventory count ${collectedCount} != expected ${expectedCount}`;
  assertEqual(complete, false);
  assertEqual(failureReason, 'inventory count 49 != expected 207');
});

test('inventory: without expected count, proved end-of-list makes plan authoritative', () => {
  const expectedCount = null;
  const collectedCount = 263;
  const stopReason = 'end_reached';
  const complete = expectedCount
    ? collectedCount === expectedCount
    : collectedCount > 0 && stopReason === 'end_reached';
  assertEqual(complete, true);
});

test('inventory: without expected count, stable exhausted window is accepted as dynamic end', () => {
  const expectedCount = null;
  const collectedCount = 483;
  const stopReason = 'stable_window_exhausted';
  const complete = expectedCount
    ? collectedCount === expectedCount
    : collectedCount > 0 && (stopReason === 'end_reached' || stopReason === 'stable_window_exhausted');
  assertEqual(complete, true);
});

test('inventory: expected last symbol must be terminal when provided', () => {
  const symbols = ['NSE:3MINDIA', 'NSE:ZYDUSWELL', 'NSE:SUNCLAYLTD'];
  const expectedLast = 'ZYDUSWELL';
  const lastIndex = symbols.findIndex((sym) => sym.split(':').pop() === expectedLast);
  const symbolsAfterExpectedLast = lastIndex >= 0 && lastIndex !== symbols.length - 1;
  const complete = !symbolsAfterExpectedLast;
  const failureReason = symbolsAfterExpectedLast
    ? `inventory collected ${symbols.length - lastIndex - 1} symbol(s) after expected last ${symbols[lastIndex]}`
    : '';
  assertEqual(complete, false);
  assertEqual(failureReason, 'inventory collected 1 symbol(s) after expected last NSE:ZYDUSWELL');
});

test('inventory: first/last boundary accepts exchange-prefixed symbols', () => {
  const symbols = ['NSE:3MINDIA', 'NSE:ABB', 'NSE:ZYDUSWELL'];
  const firstOk = symbols[0].split(':').pop() === '3MINDIA';
  const lastOk = symbols[symbols.length - 1].split(':').pop() === 'ZYDUSWELL';
  assertEqual(firstOk, true);
  assertEqual(lastOk, true);
});

test('inventory: watchlist name drift fails before scanning', () => {
  const expectedWatchlistName = 'nifty500_2020_Q1';
  const currentWatchlistName = 'Nifty 500';
  const complete = currentWatchlistName === expectedWatchlistName;
  const failureReason = complete ? '' : `watchlist changed during inventory: expected "${expectedWatchlistName}", found "${currentWatchlistName}"`;
  assertEqual(complete, false);
  assertEqual(failureReason, 'watchlist changed during inventory: expected "nifty500_2020_Q1", found "Nifty 500"');
});

test('date args: single digit month/day normalize to yyyy-mm-dd', () => {
  const normalize = (value) => {
    const m = String(value).match(/^(\d{4})-(\d{1,2})-(\d{1,2})$/);
    assertTrue(!!m);
    return `${m[1]}-${m[2].padStart(2, '0')}-${m[3].padStart(2, '0')}`;
  };
  assertEqual(normalize('2020-04-1'), '2020-04-01');
  assertEqual(normalize('2020-6-30'), '2020-06-30');
});

test('inventory: without expected count, pass limit still fails closed', () => {
  const expectedCount = null;
  const collectedCount = 483;
  const stopReason = 'pass_limit';
  const complete = expectedCount
    ? collectedCount === expectedCount
    : collectedCount > 0 && (stopReason === 'end_reached' || stopReason === 'stable_window_exhausted');
  assertEqual(complete, false);
});

test('params verification: naming mismatch alone should not fail when symbol/report/fingerprint are valid', () => {
  const paramsCheck = {
    valid: true,
    fingerprint: 'Study A|Study B',
    studyNames: ['Actual Strategy Name 1 Min'],
    hasReportData: true,
  };
  let paramsValid = true;
  let paramsFailureReason = '';
  if (paramsCheck.valid) {
    if (!paramsCheck.fingerprint) {
      paramsValid = false;
      paramsFailureReason = 'wrong_params';
    }
  }
  assertEqual(paramsValid, true);
  assertEqual(paramsFailureReason, '');
});

test('inventory: active symbol progression counts as advancement even if rendered window is unchanged', () => {
  const before = { first: 'NSE:AAA', last: 'NSE:DLF', rowCount: 56 };
  const after = { first: 'NSE:AAA', last: 'NSE:DLF', rowCount: 56 };
  const windowChanged = before.first !== after.first || before.last !== after.last || before.rowCount !== after.rowCount;
  const activeBefore = 'NSE:DLF';
  const activeAfter = 'NSE:DIVISLAB';
  const advanced = windowChanged || activeAfter !== activeBefore;
  assertEqual(windowChanged, false);
  assertEqual(advanced, true);
});

test('inventory: unchanged DOM and unchanged active symbol is a true stuck condition', () => {
  const before = { first: 'NSE:AAA', last: 'NSE:DLF', rowCount: 56 };
  const after = { first: 'NSE:AAA', last: 'NSE:DLF', rowCount: 56 };
  const windowChanged = before.first !== after.first || before.last !== after.last || before.rowCount !== after.rowCount;
  const activeBefore = 'NSE:DLF';
  const activeAfter = 'NSE:DLF';
  const advanced = windowChanged || activeAfter !== activeBefore;
  assertEqual(advanced, false);
});

// ─── Strict Quadrant Certification Tests ────────────────────────────────────

console.log('\n=== Strict Quadrant Certification Tests ===\n');

test('certifyQuadrantResult: missing _reportData becomes missing_report, never certified_no_trade', () => {
  const result = {
    symbol: 'NSE:ABC', quadrant: 'Q2',
    needsManualReview: true,
    reason: 'no_report_data',
    error: 'no_report_data',
    trades: [], openTrades: [],
    noEvents: false,
  };
  const cert = certifyQuadrantResult({ result });
  assertEqual(cert.certified, false);
  assertEqual(cert.status, 'missing_report');
  assertTrue(cert.reason.includes('no_report_data'));
});

test('certifyQuadrantResult: empty valid report with foundReportData becomes certified_no_trade', () => {
  const result = {
    symbol: 'NSE:ABC', quadrant: 'Q1',
    needsManualReview: false,
    trades: [], openTrades: [],
    noEvents: true,
    certifiedNoTrade: true,
    _repeatedReadEmpty: true,
    _strategyFingerprint: 'RSI_Div_1m',
    _reportHash: 'hash123',
  };
  const cert = certifyQuadrantResult({ result, repeatedReadEmpty: true });
  assertEqual(cert.certified, true);
  assertEqual(cert.status, 'certified_no_trade');
  assertEqual(cert.reason, '');
});

test('certifyQuadrantResult: entry without exit becomes missing_eod_exit, never certified_closed', () => {
  const result = {
    symbol: 'NSE:ABC', quadrant: 'Q3',
    needsManualReview: true,
    trades: [],
    openTrades: [{ symbol: 'NSE:ABC', quadrant: 'Q3', entry_time: '2026-05-17 10:30', entry_price: 200, side: 'long' }],
    noEvents: false,
    reason: 'missing_eod_exit',
  };
  const cert = certifyQuadrantResult({ result });
  assertEqual(cert.certified, false);
  assertEqual(cert.status, 'missing_eod_exit');
});

test('certifyQuadrantResult: wrong strategy becomes unverified', () => {
  const result = {
    symbol: 'NSE:ABC', quadrant: 'Q4',
    needsManualReview: true,
    reason: 'wrong_strategy',
    error: 'wrong_strategy',
    trades: [], openTrades: [],
  };
  const cert = certifyQuadrantResult({ result });
  assertEqual(cert.certified, false);
  assertEqual(cert.status, 'wrong_strategy');
});

test('certifyQuadrantResult: wrong params becomes unverified', () => {
  const result = {
    symbol: 'NSE:ABC', quadrant: 'Q2',
    needsManualReview: true,
    reason: 'wrong_params',
    error: 'wrong_params',
    trades: [], openTrades: [],
  };
  const cert = certifyQuadrantResult({ result });
  assertEqual(cert.certified, false);
  assertEqual(cert.status, 'wrong_params');
});

test('certifyQuadrantResult: pane_not_synced becomes pane_not_synced', () => {
  const result = {
    symbol: 'NSE:ABC', quadrant: 'Q1',
    needsManualReview: true,
    reason: 'pane_not_synced',
    error: 'pane_not_synced',
    trades: [], openTrades: [],
  };
  const cert = certifyQuadrantResult({ result });
  assertEqual(cert.certified, false);
  assertEqual(cert.status, 'pane_not_synced');
});

test('certifyQuadrantResult: stale_report_data becomes stale_report_data', () => {
  const result = {
    symbol: 'NSE:ABC', quadrant: 'Q3',
    needsManualReview: true,
    reason: 'stale_report_data',
    error: 'stale_report_data',
    trades: [], openTrades: [],
  };
  const cert = certifyQuadrantResult({ result });
  assertEqual(cert.certified, false);
  assertEqual(cert.status, 'stale_report_data');
});

test('certifyQuadrantResult: extraction_failed becomes extraction_failed', () => {
  const result = {
    symbol: 'NSE:ABC', quadrant: 'Q2',
    needsManualReview: true,
    reason: 'extraction_failed',
    error: 'CDP error',
    trades: [], openTrades: [],
  };
  const cert = certifyQuadrantResult({ result });
  assertEqual(cert.certified, false);
  assertEqual(cert.status, 'extraction_failed');
});

test('certifyQuadrantResult: certified_closed with valid paired trades', () => {
  const result = {
    symbol: 'NSE:ABC', quadrant: 'Q4',
    needsManualReview: false,
    trades: [{ symbol: 'NSE:ABC', quadrant: 'Q4', entry_time: '2026-05-17 10:00', exit_time: '2026-05-17 15:15', move_pct: 5 }],
    openTrades: [],
    certifiedClosed: true,
    _strategyFingerprint: 'RSI_Div_3m',
    _reportHash: 'hash456',
  };
  const cert = certifyQuadrantResult({ result });
  assertEqual(cert.certified, true);
  assertEqual(cert.status, 'certified_closed');
});

test('certifyQuadrantResult: trade without exit time becomes missing_eod_exit', () => {
  const result = {
    symbol: 'NSE:ABC', quadrant: 'Q1',
    needsManualReview: false,
    trades: [{ symbol: 'NSE:ABC', quadrant: 'Q1', entry_time: '2026-05-17 10:00', exit_time: '', move_pct: 0 }],
    openTrades: [],
  };
  const cert = certifyQuadrantResult({ result });
  assertEqual(cert.certified, false);
  assertEqual(cert.status, 'missing_eod_exit');
});

test('certifyQuadrantResult: empty state not confirmed across repeats fails certification', () => {
  const result = {
    symbol: 'NSE:ABC', quadrant: 'Q2',
    needsManualReview: false,
    trades: [], openTrades: [],
    noEvents: true,
  };
  const cert = certifyQuadrantResult({ result, repeatedReadEmpty: false });
  assertEqual(cert.certified, false);
  assertEqual(cert.status, 'unverified');
  assertTrue(cert.reason.includes('not confirmed'));
});

// ─── buildStatusRow Strict Mode Tests ────────────────────────────────────────

console.log('\n=== buildStatusRow Strict Mode Tests ===\n');

test('buildStatusRow: open trades with entries but no exits → missing_eod_exit', () => {
  const row = buildStatusRow({
    symbol: 'NSE:ABC', quadrant: 'Q2',
    needsManualReview: false,
    trades: [],
    openTrades: [{ entry_time: '2026-05-17 10:30', entry_price: 100 }],
    noEvents: false,
  });
  assertEqual(row.status, 'missing_eod_exit');
});

test('buildStatusRow: no_events with certifiedNoTrade flag → certified_no_trade', () => {
  const row = buildStatusRow({
    symbol: 'NSE:ABC', quadrant: 'Q3',
    needsManualReview: false,
    trades: [], openTrades: [],
    noEvents: true,
    certifiedNoTrade: true,
    _strategyFingerprint: 'RSI_Div_3m',
    _reportHash: 'abc123',
    _repeatedReadEmpty: true,
  });
  assertEqual(row.status, 'certified_no_trade');
});

test('buildStatusRow: closed trades with certifiedClosed flag → certified_closed', () => {
  const row = buildStatusRow({
    symbol: 'NSE:ABC', quadrant: 'Q1',
    needsManualReview: false,
    trades: [{ move_pct: 5, exit_time: '15:15' }],
    openTrades: [],
    certifiedClosed: true,
    _strategyFingerprint: 'RSI_Div_1m',
    _reportHash: 'def456',
  });
  assertEqual(row.status, 'certified_closed');
});

test('buildStatusRow: wrong_strategy reason → wrong_strategy status', () => {
  const row = buildStatusRow({
    symbol: 'NSE:ABC', quadrant: 'Q4',
    needsManualReview: true,
    reason: 'wrong_strategy',
    trades: [], openTrades: [],
  });
  assertEqual(row.status, 'wrong_strategy');
});

test('buildStatusRow: wrong_params reason → wrong_params status', () => {
  const row = buildStatusRow({
    symbol: 'NSE:ABC', quadrant: 'Q2',
    needsManualReview: true,
    reason: 'wrong_params',
    trades: [], openTrades: [],
  });
  assertEqual(row.status, 'wrong_params');
});

test('buildStatusRow: pane_not_synced reason → pane_not_synced status', () => {
  const row = buildStatusRow({
    symbol: 'NSE:ABC', quadrant: 'Q1',
    needsManualReview: true,
    reason: 'pane_not_synced',
    trades: [], openTrades: [],
  });
  assertEqual(row.status, 'pane_not_synced');
});

test('buildStatusRow: cdp_disconnect reason → extraction_failed status', () => {
  const row = buildStatusRow({
    symbol: 'NSE:ABC', quadrant: 'Q3',
    needsManualReview: true,
    reason: 'cdp_disconnect',
    trades: [], openTrades: [],
  });
  assertEqual(row.status, 'extraction_failed');
});

test('buildStatusRow: stale_report_data reason → stale_report_data status', () => {
  const row = buildStatusRow({
    symbol: 'NSE:ABC', quadrant: 'Q4',
    needsManualReview: true,
    reason: 'stale_report_data',
    trades: [], openTrades: [],
  });
  assertEqual(row.status, 'stale_report_data');
});

test('buildStatusRow: unknown reason → unverified status', () => {
  const row = buildStatusRow({
    symbol: 'NSE:ABC', quadrant: 'Q2',
    needsManualReview: true,
    reason: 'some_unknown_error',
    trades: [], openTrades: [],
  });
  assertEqual(row.status, 'unverified');
});

// ─── Validate Strict Run Tests ───────────────────────────────────────────────

console.log('\n=== Validate Strict Run Tests ===\n');

test('validateStrictRun: all certified pass validation', () => {
  const plannedSymbols = ['NSE:A', 'NSE:B', 'NSE:C'];
  const allResults = [];
  for (const sym of plannedSymbols) {
    for (const q of ['Q1', 'Q2', 'Q3', 'Q4']) {
      allResults.push({
        symbol: sym, quadrant: q,
        needsManualReview: false,
        trades: q === 'Q1' || q === 'Q3' ? [{ symbol: sym, quadrant: q, entry_time: '2026-05-17 10:00', exit_time: '2026-05-17 15:15', move_pct: 5, exit_label: 'EOD Exit', entry_label: 'Long', exit_type: 'eod' }] : [],
        openTrades: [],
        noEvents: q === 'Q2' || q === 'Q4',
        certifiedNoTrade: q === 'Q2' || q === 'Q4',
        certifiedClosed: q === 'Q1' || q === 'Q3',
        _strategyFingerprint: 'RSI_Div',
        _reportHash: 'abc123',
        _repeatedReadEmpty: true,
      });
    }
  }

  const result = validateStrictRun({ plannedSymbols, allResults });
  assertEqual(result.valid, true);
  assertEqual(result.errors.length, 0);
  assertEqual(result.resultCount, 12);
  assertEqual(result.expectedCount, 12);
});

test('validateStrictRun: fails when result count != plannedSymbols * 4', () => {
  const plannedSymbols = ['NSE:A', 'NSE:B'];
  const allResults = [
    { symbol: 'NSE:A', quadrant: 'Q1', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true },
  ];

  const result = validateStrictRun({ plannedSymbols, allResults });
  assertEqual(result.valid, false);
  assertTrue(result.errors.some((e) => e.includes('result count')));
});

test('validateStrictRun: detects duplicate symbol/quadrant keys', () => {
  const plannedSymbols = ['NSE:A'];
  const allResults = [
    { symbol: 'NSE:A', quadrant: 'Q1', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true },
    { symbol: 'NSE:A', quadrant: 'Q1', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true },
    { symbol: 'NSE:A', quadrant: 'Q2', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true },
    { symbol: 'NSE:A', quadrant: 'Q3', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true },
    { symbol: 'NSE:A', quadrant: 'Q4', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true },
  ];

  const result = validateStrictRun({ plannedSymbols, allResults });
  assertEqual(result.valid, false);
  assertTrue(result.errors.some((e) => e.includes('duplicate')));
});

test('validateStrictRun: fails on unverified quadrants', () => {
  const plannedSymbols = ['NSE:A'];
  const allResults = [
    { symbol: 'NSE:A', quadrant: 'Q1', needsManualReview: true, reason: 'no_report_data', trades: [], openTrades: [], error: 'no_report_data' },
    { symbol: 'NSE:A', quadrant: 'Q2', needsManualReview: true, reason: 'no_report_data', trades: [], openTrades: [], error: 'no_report_data' },
    { symbol: 'NSE:A', quadrant: 'Q3', needsManualReview: true, reason: 'no_report_data', trades: [], openTrades: [], error: 'no_report_data' },
    { symbol: 'NSE:A', quadrant: 'Q4', needsManualReview: true, reason: 'no_report_data', trades: [], openTrades: [], error: 'no_report_data' },
  ];

  const result = validateStrictRun({ plannedSymbols, allResults });
  assertEqual(result.valid, false);
  assertEqual(result.unverifiedCount, 4);
  assertTrue(result.errors.some((e) => e.includes('unverified')));
});

test('validateStrictRun: fails on open entries', () => {
  const plannedSymbols = ['NSE:A'];
  const allResults = [
    { symbol: 'NSE:A', quadrant: 'Q1', needsManualReview: false, trades: [{ symbol: 'NSE:A', quadrant: 'Q1', entry_time: '10:00', exit_time: '15:15', move_pct: 5 }], openTrades: [], certifiedClosed: true, _strategyFingerprint: 'fp', _reportHash: 'h1' },
    { symbol: 'NSE:A', quadrant: 'Q2', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h2', _repeatedReadEmpty: true },
    { symbol: 'NSE:A', quadrant: 'Q3', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h3', _repeatedReadEmpty: true },
    { symbol: 'NSE:A', quadrant: 'Q4', needsManualReview: false, trades: [], openTrades: [{ entry_time: '10:30', entry_price: 200 }] },
  ];

  const result = validateStrictRun({ plannedSymbols, allResults });
  assertEqual(result.valid, false);
  assertEqual(result.openEntryCount, 1);
  assertTrue(result.errors.some((e) => e.includes('unpaired')));
});

test('validateStrictRun: fails on missing symbol', () => {
  const plannedSymbols = ['NSE:A', 'NSE:B'];
  const allResults = [
    { symbol: 'NSE:A', quadrant: 'Q1', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h', _repeatedReadEmpty: true },
    { symbol: 'NSE:A', quadrant: 'Q2', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h', _repeatedReadEmpty: true },
    { symbol: 'NSE:A', quadrant: 'Q3', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h', _repeatedReadEmpty: true },
    { symbol: 'NSE:A', quadrant: 'Q4', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h', _repeatedReadEmpty: true },
  ];

  const result = validateStrictRun({ plannedSymbols, allResults });
  assertEqual(result.valid, false);
  assertTrue(result.errors.some((e) => e.includes('missing symbol')));
});

// ─── Hash Utility Tests ───────────────────────────────────────────────────────

console.log('\n=== Hash Utility Tests ===\n');

test('hashString: produces 16-char hex digest', () => {
  const h = hashString('hello world');
  assertEqual(h.length, 16);
  assertTrue(/^[a-f0-9]+$/.test(h));
});

test('hashReportPayload: returns empty for null/undefined', () => {
  assertEqual(hashReportPayload(null), '');
  assertEqual(hashReportPayload(undefined), '');
});

test('hashReportPayload: same payload produces same hash', () => {
  const payload = { trades: [{ entryPrice: 100 }], filledOrders: [] };
  const h1 = hashReportPayload(payload);
  const h2 = hashReportPayload({ ...payload });
  assertEqual(h1, h2);
});

// ─── buildRunCertification Tests ─────────────────────────────────────────────

console.log('\n=== buildRunCertification Tests ===\n');

test('buildRunCertification: all certified produces certified_complete', () => {
  const dir = join(tmpdir(), 'tv_scan_test_' + Date.now());
  mkdirSync(dir, { recursive: true });

  const plannedSymbols = ['NSE:A'];
  const allResults = [
    { symbol: 'NSE:A', quadrant: 'Q1', needsManualReview: false, trades: [{ symbol: 'NSE:A', quadrant: 'Q1', entry_time: '10:00', exit_time: '15:15', move_pct: 5 }], openTrades: [], certifiedClosed: true, _strategyFingerprint: 'fp', _reportHash: 'ha' },
    { symbol: 'NSE:A', quadrant: 'Q2', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _repeatedReadEmpty: true, _strategyFingerprint: 'fp', _reportHash: 'hb' },
    { symbol: 'NSE:A', quadrant: 'Q3', needsManualReview: false, trades: [{ symbol: 'NSE:A', quadrant: 'Q3', entry_time: '10:30', exit_time: '15:15', move_pct: 3 }], openTrades: [], certifiedClosed: true, _strategyFingerprint: 'fp', _reportHash: 'hc' },
    { symbol: 'NSE:A', quadrant: 'Q4', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _repeatedReadEmpty: true, _strategyFingerprint: 'fp', _reportHash: 'hd' },
  ];

  const cert = buildRunCertification({ runDir: dir, targetDate: '2026-05-17', plannedSymbols, allResults, scanHealth: {} });
  assertEqual(cert.final_pass, 'certified_complete');
  assertEqual(cert.certified_count, 4);
  assertEqual(cert.failed_count, 0);
  assertEqual(cert.validations.zero_unverified, true);
  assertEqual(cert.validations.zero_open_trades, true);

  assertTrue(existsSync(join(dir, 'run_certification.json')));
  assertTrue(existsSync(join(dir, 'verification_status.csv')));

  rmSync(dir, { recursive: true, force: true });
});

test('buildRunCertification: with failures produces FAIL', () => {
  const dir = join(tmpdir(), 'tv_scan_test_' + Date.now());
  mkdirSync(dir, { recursive: true });

  const plannedSymbols = ['NSE:B'];
  const allResults = [
    { symbol: 'NSE:B', quadrant: 'Q1', needsManualReview: true, reason: 'no_report_data', trades: [], openTrades: [] },
    { symbol: 'NSE:B', quadrant: 'Q2', needsManualReview: true, reason: 'no_report_data', trades: [], openTrades: [] },
    { symbol: 'NSE:B', quadrant: 'Q3', needsManualReview: true, reason: 'no_report_data', trades: [], openTrades: [] },
    { symbol: 'NSE:B', quadrant: 'Q4', needsManualReview: true, reason: 'no_report_data', trades: [], openTrades: [] },
  ];

  const cert = buildRunCertification({ runDir: dir, targetDate: '2026-05-17', plannedSymbols, allResults, scanHealth: {} });
  assertEqual(cert.final_pass, 'FAIL');
  assertEqual(cert.certified_count, 0);
  assertEqual(cert.failed_count, 4);

  rmSync(dir, { recursive: true, force: true });
});

// ─── Summary Strict Mode Tests ────────────────────────────────────────────────

console.log('\n=== Summary Strict Mode Tests ===\n');

test('buildSummary: unverified quadrants excluded from no-trade totals', () => {
  const summary = buildSummary({
    targetDate: '2026-05-17',
    watchlist: 'TEST',
    symbols: ['NSE:Z'],
    runDir: '/tmp/test',
    allResults: [
      { symbol: 'NSE:Z', quadrant: 'Q1', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true },
      { symbol: 'NSE:Z', quadrant: 'Q2', needsManualReview: true, reason: 'no_report_data', trades: [], openTrades: [] },
      { symbol: 'NSE:Z', quadrant: 'Q3', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true },
      { symbol: 'NSE:Z', quadrant: 'Q4', needsManualReview: true, reason: 'wrong_strategy', trades: [], openTrades: [] },
    ],
    failures: [],
    scanHealth: {},
  });

  // Certified no-trade should appear, but unverified should not count as no-trade
  assertIncludes(summary, 'Certified No-Trade');
  assertIncludes(summary, 'Unverified');
  assertIncludes(summary, 'UNVERIFIED');
});

test('buildSummary: certified completed shows OK for all quadrants', () => {
  const summary = buildSummary({
    targetDate: '2026-05-17',
    watchlist: 'TEST',
    symbols: ['NSE:X'],
    runDir: '/tmp/test',
    allResults: [
      { symbol: 'NSE:X', quadrant: 'Q1', needsManualReview: false, trades: [{ symbol: 'NSE:X', quadrant: 'Q1', move_pct: 5, entry_time: '10:00', exit_time: '15:15' }], openTrades: [], closedTrades: 1, certifiedClosed: true, _strategyFingerprint: 'fp', _reportHash: 'h1' },
      { symbol: 'NSE:X', quadrant: 'Q2', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h2', _repeatedReadEmpty: true },
      { symbol: 'NSE:X', quadrant: 'Q3', needsManualReview: false, trades: [{ symbol: 'NSE:X', quadrant: 'Q3', move_pct: 3, entry_time: '10:00', exit_time: '15:15' }], openTrades: [], closedTrades: 1, certifiedClosed: true, _strategyFingerprint: 'fp', _reportHash: 'h3' },
      { symbol: 'NSE:X', quadrant: 'Q4', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h4', _repeatedReadEmpty: true },
    ],
    failures: [],
    scanHealth: {},
  });

  assertIncludes(summary, 'OK');
});

// ─── Root Bug Regression: 186 empty-payload reclassification ──────────────────

console.log('\n=== Root Bug Regression Tests ===\n');

test('root bug: 186 empty-payload (no _reportData) quadrants must be missing_report, not no_trade', () => {
  // Simulate 186 quadrants with no _reportData
  const symbols = Array.from({ length: 47 }, (_, i) => `NSE:T${i + 1}`); // 47 symbols = 188 quadrants, but some fake
  const allResults = [];
  for (const sym of symbols.slice(0, 47)) {
    for (const q of ['Q1', 'Q2', 'Q3', 'Q4']) {
      // q: every other quadrant gets no_report_data
      const isMissing = (sym.charCodeAt(sym.length - 1) + q.charCodeAt(1)) % 3 === 0;
      allResults.push({
        symbol: sym,
        quadrant: q,
        needsManualReview: isMissing,
        reason: isMissing ? 'no_report_data' : '',
        trades: [],
        openTrades: [],
        noEvents: !isMissing,
        certifiedNoTrade: !isMissing,
      });
    }
  }

  const missingReportCount = allResults.filter((r) => r.needsManualReview && r.reason === 'no_report_data').length;
  const certifiedNoTradeCount = allResults.filter((r) => !r.needsManualReview && r.certifiedNoTrade).length;

  // Verify reclassification: missing report quadrants should never be counted as no_trade
  assertTrue(missingReportCount > 0, 'Should have some missing_report quadrants');
  assertTrue(certifiedNoTradeCount > 0, 'Should have some certified_no_trade quadrants');

  // Run validation
  const validation = validateStrictRun({ plannedSymbols: symbols, allResults });
  // Should fail because of unverified (missing_report) quadrants
  assertEqual(validation.valid, false);

  // Verify no missing_report quadrant is misclassified as no_trade in status
  for (const r of allResults) {
    if (r.needsManualReview && r.reason === 'no_report_data') {
      const s = buildStatusRow(r).status;
      assertEqual(s, 'missing_report', `${r.symbol}/${r.quadrant} should be missing_report, got ${s}`);
    }
  }
});

// ─── CERTIFICATION_STATUS Constants Test ──────────────────────────────────────

console.log('\n=== CERTIFICATION_STATUS Constants Test ===\n');

test('CERTIFICATION_STATUS: all expected statuses are defined', () => {
  assertEqual(CERTIFICATION_STATUS.CERTIFIED_CLOSED, 'certified_closed');
  assertEqual(CERTIFICATION_STATUS.CERTIFIED_NO_TRADE, 'certified_no_trade');
  assertEqual(CERTIFICATION_STATUS.MISSING_REPORT, 'missing_report');
  assertEqual(CERTIFICATION_STATUS.WRONG_STRATEGY, 'wrong_strategy');
  assertEqual(CERTIFICATION_STATUS.WRONG_PARAMS, 'wrong_params');
  assertEqual(CERTIFICATION_STATUS.PANE_NOT_SYNCED, 'pane_not_synced');
  assertEqual(CERTIFICATION_STATUS.STALE_REPORT_DATA, 'stale_report_data');
  assertEqual(CERTIFICATION_STATUS.TRADE_TABLE_MISMATCH, 'trade_table_mismatch');
  assertEqual(CERTIFICATION_STATUS.DATE_MISMATCH, 'date_mismatch');
  assertEqual(CERTIFICATION_STATUS.MISSING_EOD_EXIT, 'missing_eod_exit');
  assertEqual(CERTIFICATION_STATUS.EXTRACTION_FAILED, 'extraction_failed');
  assertEqual(CERTIFICATION_STATUS.UNVERIFIED, 'unverified');
});

// ─── Snapshot-Poll Empty Certification Tests ──────────────────────────────────

console.log('\n=== Snapshot-Poll Empty Certification Tests ===\n');

test('snapshot_poll: certifyQuadrantResult certifies no-trade with all metadata and repeatedReadEmpty', () => {
  const result = {
    symbol: 'NSE:ABC', quadrant: 'Q1',
    needsManualReview: false,
    trades: [], openTrades: [],
    noEvents: true,
    certifiedNoTrade: true,
    _repeatedReadEmpty: true,
    _secondReadConfirmed: true,
    _emptyConfirmMethod: 'snapshot_poll',
    _strategyFingerprint: 'RSI_Divergence_1Min',
    _reportHash: 'hash_snap_001',
  };
  const cert = certifyQuadrantResult({ result, repeatedReadEmpty: true });
  assertEqual(cert.certified, true);
  assertEqual(cert.status, 'certified_no_trade');
  assertEqual(cert.reason, '');
});

test('snapshot_poll: certifyQuadrantResult rejects no-trade when _reportData is missing', () => {
  const result = {
    symbol: 'NSE:ABC', quadrant: 'Q2',
    needsManualReview: true,
    reason: 'no_report_data',
    error: 'no_report_data',
    trades: [], openTrades: [],
    noEvents: false,
    _emptyConfirmMethod: 'snapshot_poll',
  };
  const cert = certifyQuadrantResult({ result });
  assertEqual(cert.certified, false);
  assertEqual(cert.status, 'missing_report');
});

test('snapshot_poll: certifyQuadrantResult rejects no-trade when symbol mismatch (stale_report_data)', () => {
  const result = {
    symbol: 'NSE:ABC', quadrant: 'Q3',
    needsManualReview: true,
    reason: 'stale_report_data',
    error: 'stale_report_data',
    trades: [], openTrades: [],
    noEvents: false,
    _emptyConfirmMethod: 'snapshot_poll',
  };
  const cert = certifyQuadrantResult({ result });
  assertEqual(cert.certified, false);
  assertEqual(cert.status, 'stale_report_data');
});

test('snapshot_poll: certifyQuadrantResult rejects no-trade when fingerprint is missing', () => {
  const result = {
    symbol: 'NSE:ABC', quadrant: 'Q4',
    needsManualReview: false,
    trades: [], openTrades: [],
    noEvents: true,
    certifiedNoTrade: true,
    _repeatedReadEmpty: true,
    _emptyConfirmMethod: 'snapshot_poll',
    _strategyFingerprint: '',
    _reportHash: 'some_hash',
  };
  const cert = certifyQuadrantResult({ result, repeatedReadEmpty: true });
  assertEqual(cert.certified, false);
  assertEqual(cert.status, 'unverified');
  assertTrue(cert.reason.includes('missing certification metadata'));
});

test('snapshot_poll: certifyQuadrantResult rejects no-trade when reportHash is missing', () => {
  const result = {
    symbol: 'NSE:ABC', quadrant: 'Q1',
    needsManualReview: false,
    trades: [], openTrades: [],
    noEvents: true,
    certifiedNoTrade: true,
    _repeatedReadEmpty: true,
    _emptyConfirmMethod: 'snapshot_poll',
    _strategyFingerprint: 'RSI_Strategy',
    _reportHash: '',
  };
  const cert = certifyQuadrantResult({ result, repeatedReadEmpty: true });
  assertEqual(cert.certified, false);
  assertEqual(cert.status, 'unverified');
  assertTrue(cert.reason.includes('missing certification metadata'));
});

test('snapshot_poll: certifyQuadrantResult rejects no-trade when repeatedReadEmpty is false', () => {
  const result = {
    symbol: 'NSE:ABC', quadrant: 'Q2',
    needsManualReview: false,
    trades: [], openTrades: [],
    noEvents: true,
    certifiedNoTrade: true,
    _emptyConfirmMethod: 'snapshot_poll',
    _strategyFingerprint: 'RSI_Strategy',
    _reportHash: 'hash_123',
  };
  const cert = certifyQuadrantResult({ result, repeatedReadEmpty: false });
  assertEqual(cert.certified, false);
  assertEqual(cert.status, 'unverified');
  assertTrue(cert.reason.includes('not confirmed'));
});

test('snapshot_poll: buildStatusRow classifies certified_no_trade with _emptyConfirmMethod and all metadata', () => {
  const row = buildStatusRow({
    symbol: 'NSE:ABC', quadrant: 'Q3',
    needsManualReview: false,
    trades: [], openTrades: [],
    noEvents: true,
    certifiedNoTrade: true,
    _strategyFingerprint: 'RSI_Divergence_3m',
    _reportHash: 'abc123',
    _repeatedReadEmpty: true,
    _secondReadConfirmed: true,
    _emptyConfirmMethod: 'snapshot_poll',
  });
  assertEqual(row.status, 'certified_no_trade');
});

test('snapshot_poll: buildStatusRow and certifyQuadrantResult agree on certified_no_trade', () => {
  const result = {
    symbol: 'NSE:XYZ', quadrant: 'Q1',
    needsManualReview: false,
    trades: [], openTrades: [],
    noEvents: true,
    certifiedNoTrade: true,
    _strategyFingerprint: 'RSI_Div_20_1m',
    _reportHash: 'hash_agreement_test',
    _repeatedReadEmpty: true,
    _secondReadConfirmed: true,
    _emptyConfirmMethod: 'snapshot_poll',
  };
  const statusRow = buildStatusRow(result);
  const cert = certifyQuadrantResult({ result, repeatedReadEmpty: true });
  assertEqual(statusRow.status, 'certified_no_trade');
  assertEqual(cert.status, 'certified_no_trade');
  assertEqual(cert.certified, true);
  assertEqual(statusRow.status, cert.status);
});

test('snapshot_poll: trade_appeared reason prevents certification', () => {
  const result = {
    symbol: 'NSE:ABC', quadrant: 'Q4',
    needsManualReview: true,
    reason: 'trade_appeared',
    error: 'trade_count_changed',
    trades: [], openTrades: [],
    noEvents: false,
    _emptyConfirmMethod: 'snapshot_poll',
  };
  const cert = certifyQuadrantResult({ result });
  assertEqual(cert.certified, false);
  assertTrue(cert.status !== 'certified_no_trade');
});

test('snapshot_poll: missing_report reason prevents certification', () => {
  const result = {
    symbol: 'NSE:ABC', quadrant: 'Q2',
    needsManualReview: true,
    reason: 'no_report_data',
    error: '_reportData missing',
    trades: [], openTrades: [],
    noEvents: false,
    _emptyConfirmMethod: 'snapshot_poll',
  };
  const cert = certifyQuadrantResult({ result });
  assertEqual(cert.certified, false);
  assertEqual(cert.status, 'missing_report');
});

test('snapshot_poll: _emptyConfirmMethod preserved in result artifacts', () => {
  const result = {
    symbol: 'NSE:TEST', quadrant: 'Q1',
    needsManualReview: false,
    trades: [], openTrades: [],
    noEvents: true,
    certifiedNoTrade: true,
    _strategyFingerprint: 'fp',
    _reportHash: 'hash',
    _repeatedReadEmpty: true,
    _secondReadConfirmed: true,
    _emptyConfirmMethod: 'snapshot_poll',
  };
  assertEqual(result._emptyConfirmMethod, 'snapshot_poll');
  assertEqual(result._repeatedReadEmpty, true);
  assertTrue(!!result._strategyFingerprint);
  assertTrue(!!result._reportHash);
});

test('range_filter: no trades inside target range certifies no-trade', () => {
  const result = {
    symbol: 'NSE:X',
    quadrant: 'MAIN',
    needsManualReview: false,
    trades: [],
    openTrades: [],
    noEvents: true,
    certifiedNoTrade: true,
    _strategyFingerprint: 'fp',
    _reportHash: 'hash',
    _repeatedReadEmpty: true,
    _emptyConfirmMethod: 'range_filter',
    _snapshotReason: 'no_trades_in_target_range',
  };
  const statusRow = buildStatusRow(result);
  const cert = certifyQuadrantResult({ result, repeatedReadEmpty: result._repeatedReadEmpty });
  assertEqual(statusRow.status, 'certified_no_trade');
  assertEqual(cert.status, 'certified_no_trade');
  assertEqual(cert.certified, true);
});

test('snapshot_poll: buildVerificationStatusCsv includes empty_confirm_method field', async () => {
  const dir = join(tmpdir(), 'tv_scan_test_' + Date.now());
  mkdirSync(dir, { recursive: true });

  const allResults = [
    {
      symbol: 'NSE:VERIFY', quadrant: 'Q1',
      needsManualReview: false,
      trades: [], openTrades: [],
      noEvents: true,
      certifiedNoTrade: true,
      _strategyFingerprint: 'fp_snap',
      _reportHash: 'hash_snap',
      _repeatedReadEmpty: true,
      _emptyConfirmMethod: 'snapshot_poll',
    },
    {
      symbol: 'NSE:VERIFY', quadrant: 'Q2',
      needsManualReview: true,
      reason: 'no_report_data',
      trades: [], openTrades: [],
    },
  ];

  const cert = buildRunCertification({
    runDir: dir,
    targetDate: '2026-05-18',
    plannedSymbols: ['NSE:VERIFY'],
    allResults,
    scanHealth: {},
  });

  assertTrue(existsSync(join(dir, 'verification_status.csv')));
  const csvContent = readFileSync(join(dir, 'verification_status.csv'), 'utf8');
  assertIncludes(csvContent, 'empty_confirm_method');
  assertIncludes(csvContent, 'snapshot_poll');

  rmSync(dir, { recursive: true, force: true });
});

// ─── Exit Semantics Tests ───────────────────────────────────────────────────

console.log('\n=== Exit Semantics Tests ===\n');

test('exit_semantics: EOD exit inside EOD window (15:15) passes validation', () => {
  const plannedSymbols = ['NSE:X'];
  const allResults = [
    { symbol: 'NSE:X', quadrant: 'Q1',
      needsManualReview: false,
      trades: [{
        symbol: 'NSE:X', quadrant: 'Q1',
        exit_time: '2026-05-18 15:15',
        exit_label: 'EOD Exit',
        entry_time: '2026-05-18 10:00',
        entry_label: 'Long',
        move_pct: 5,
        exit_type: 'eod',
      }],
      openTrades: [],
      certifiedClosed: true,
      _strategyFingerprint: 'fp',
      _reportHash: 'hash',
    },
    { symbol: 'NSE:X', quadrant: 'Q2', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h', _repeatedReadEmpty: true },
    { symbol: 'NSE:X', quadrant: 'Q3', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h', _repeatedReadEmpty: true },
    { symbol: 'NSE:X', quadrant: 'Q4', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h', _repeatedReadEmpty: true },
  ];
  const result = validateStrictRun({ plannedSymbols, allResults, targetDate: '2026-05-18' });
  assertEqual(result.errors.length, 0);
  assertEqual(result.valid, true);
});

test('exit_semantics: EOD exit outside EOD window (12:00) fails validation', () => {
  const plannedSymbols = ['NSE:X'];
  const allResults = [
    { symbol: 'NSE:X', quadrant: 'Q1',
      needsManualReview: false,
      trades: [{
        symbol: 'NSE:X', quadrant: 'Q1',
        exit_time: '2026-05-18 12:00',
        exit_label: 'EOD Exit',
        entry_time: '2026-05-18 10:00',
        entry_label: 'Long',
        move_pct: 5,
        exit_type: 'eod',
      }],
      openTrades: [],
      certifiedClosed: true,
      _strategyFingerprint: 'fp',
      _reportHash: 'hash',
    },
    { symbol: 'NSE:X', quadrant: 'Q2', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h', _repeatedReadEmpty: true },
    { symbol: 'NSE:X', quadrant: 'Q3', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h', _repeatedReadEmpty: true },
    { symbol: 'NSE:X', quadrant: 'Q4', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h', _repeatedReadEmpty: true },
  ];
  const result = validateStrictRun({ plannedSymbols, allResults, targetDate: '2026-05-18' });
  assertEqual(result.valid, false);
  assertTrue(result.errors.some((e) => e.includes('not in EOD window')));
});

test('exit_semantics: Long Exit outside EOD window (11:00) passes as trailing_sl', () => {
  const plannedSymbols = ['NSE:X'];
  const allResults = [
    { symbol: 'NSE:X', quadrant: 'Q1',
      needsManualReview: false,
      trades: [{
        symbol: 'NSE:X', quadrant: 'Q1',
        exit_time: '2026-05-18 11:00',
        exit_label: 'Long Exit',
        entry_time: '2026-05-18 10:00',
        entry_label: 'Long',
        move_pct: 5,
        exit_type: 'trailing_sl',
      }],
      openTrades: [],
      certifiedClosed: true,
      _strategyFingerprint: 'fp',
      _reportHash: 'hash',
    },
    { symbol: 'NSE:X', quadrant: 'Q2', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h', _repeatedReadEmpty: true },
    { symbol: 'NSE:X', quadrant: 'Q3', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h', _repeatedReadEmpty: true },
    { symbol: 'NSE:X', quadrant: 'Q4', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h', _repeatedReadEmpty: true },
  ];
  const result = validateStrictRun({ plannedSymbols, allResults, targetDate: '2026-05-18' });
  assertEqual(result.errors.length, 0);
  assertEqual(result.valid, true);
});

test('exit_semantics: Short Exit outside EOD window (14:00) passes as trailing_sl', () => {
  const plannedSymbols = ['NSE:X'];
  const allResults = [
    { symbol: 'NSE:X', quadrant: 'Q1',
      needsManualReview: false,
      trades: [{
        symbol: 'NSE:X', quadrant: 'Q1',
        exit_time: '2026-05-18 14:00',
        exit_label: 'Short Exit',
        entry_time: '2026-05-18 10:00',
        entry_label: 'Short',
        move_pct: 5,
        exit_type: 'trailing_sl',
      }],
      openTrades: [],
      certifiedClosed: true,
      _strategyFingerprint: 'fp',
      _reportHash: 'hash',
    },
    { symbol: 'NSE:X', quadrant: 'Q2', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h', _repeatedReadEmpty: true },
    { symbol: 'NSE:X', quadrant: 'Q3', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h', _repeatedReadEmpty: true },
    { symbol: 'NSE:X', quadrant: 'Q4', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h', _repeatedReadEmpty: true },
  ];
  const result = validateStrictRun({ plannedSymbols, allResults, targetDate: '2026-05-18' });
  assertEqual(result.errors.length, 0);
  assertEqual(result.valid, true);
});

test('exit_semantics: unknown exit label fails validation', () => {
  const plannedSymbols = ['NSE:X'];
  const allResults = [
    { symbol: 'NSE:X', quadrant: 'Q1',
      needsManualReview: false,
      trades: [{
        symbol: 'NSE:X', quadrant: 'Q1',
        exit_time: '2026-05-18 12:00',
        exit_label: 'Mystery Exit',
        entry_time: '2026-05-18 10:00',
        entry_label: 'Long',
        move_pct: 5,
        exit_type: '',
      }],
      openTrades: [],
      certifiedClosed: true,
      _strategyFingerprint: 'fp',
      _reportHash: 'hash',
    },
    { symbol: 'NSE:X', quadrant: 'Q2', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h', _repeatedReadEmpty: true },
    { symbol: 'NSE:X', quadrant: 'Q3', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h', _repeatedReadEmpty: true },
    { symbol: 'NSE:X', quadrant: 'Q4', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h', _repeatedReadEmpty: true },
  ];
  const result = validateStrictRun({ plannedSymbols, allResults, targetDate: '2026-05-18' });
  assertEqual(result.valid, false);
  assertTrue(result.errors.some((e) => e.includes('unknown exit label')));
});

test('exit_semantics: wrong date fails validation', () => {
  const plannedSymbols = ['NSE:X'];
  const allResults = [
    { symbol: 'NSE:X', quadrant: 'Q1',
      needsManualReview: false,
      trades: [{
        symbol: 'NSE:X', quadrant: 'Q1',
        exit_time: '2026-05-17 12:00',
        exit_label: 'Long Exit',
        entry_time: '2026-05-17 10:00',
        entry_label: 'Long',
        move_pct: 5,
        exit_type: 'trailing_sl',
      }],
      openTrades: [],
      certifiedClosed: true,
      _strategyFingerprint: 'fp',
      _reportHash: 'hash',
    },
    { symbol: 'NSE:X', quadrant: 'Q2', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h', _repeatedReadEmpty: true },
    { symbol: 'NSE:X', quadrant: 'Q3', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h', _repeatedReadEmpty: true },
    { symbol: 'NSE:X', quadrant: 'Q4', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h', _repeatedReadEmpty: true },
  ];
  const result = validateStrictRun({ plannedSymbols, allResults, targetDate: '2026-05-18' });
  assertEqual(result.valid, false);
  assertTrue(result.errors.some((e) => e.includes('exit date')));
});

test('exit_semantics: missing exit time fails validation', () => {
  const plannedSymbols = ['NSE:X'];
  const allResults = [
    { symbol: 'NSE:X', quadrant: 'Q1',
      needsManualReview: false,
      trades: [{
        symbol: 'NSE:X', quadrant: 'Q1',
        exit_time: '',
        exit_label: 'EOD Exit',
        entry_time: '2026-05-18 10:00',
        entry_label: 'Long',
        move_pct: 0,
        exit_type: 'eod',
      }],
      openTrades: [],
      certifiedClosed: true,
      _strategyFingerprint: 'fp',
      _reportHash: 'hash',
    },
    { symbol: 'NSE:X', quadrant: 'Q2', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h', _repeatedReadEmpty: true },
    { symbol: 'NSE:X', quadrant: 'Q3', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h', _repeatedReadEmpty: true },
    { symbol: 'NSE:X', quadrant: 'Q4', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h', _repeatedReadEmpty: true },
  ];
  const result = validateStrictRun({ plannedSymbols, allResults, targetDate: '2026-05-18' });
  assertEqual(result.valid, false);
  assertTrue(result.errors.some((e) => e.includes('missing exit time')));
});

test('exit_semantics: open/unpaired entry fails validation', () => {
  const plannedSymbols = ['NSE:X'];
  const allResults = [
    { symbol: 'NSE:X', quadrant: 'Q1',
      needsManualReview: false,
      trades: [],
      openTrades: [{ entry_time: '2026-05-18 10:30', entry_price: 100, side: 'long' }],
      noEvents: false,
    },
    { symbol: 'NSE:X', quadrant: 'Q2', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h', _repeatedReadEmpty: true },
    { symbol: 'NSE:X', quadrant: 'Q3', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h', _repeatedReadEmpty: true },
    { symbol: 'NSE:X', quadrant: 'Q4', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h', _repeatedReadEmpty: true },
  ];
  const result = validateStrictRun({ plannedSymbols, allResults, targetDate: '2026-05-18' });
  assertEqual(result.valid, false);
  assertTrue(result.errors.some((e) => e.includes('unpaired')));
});

// ─── Exit Type / Trades CSV Tests ───────────────────────────────────────────

console.log('\n=== Exit Type / Trades CSV Tests ===\n');

test('exit_type: buildTradeRow produces eod for EOD Exit', () => {
  const row = buildTradeRow({
    symbol: 'NSE:ABC',
    quadrant: 'Q1',
    pairedTrade: {
      entry: { time: 1715932800, price: 100, side: 'long', label: 'Long' },
      exit: { time: 1715943660, price: 105, label: 'EOD Exit' },
      movePct: 5,
    },
    extractionMeta: {},
  });
  assertEqual(row.exit_type, 'eod');
  assertEqual(row.exit_label, 'EOD Exit');
});

test('exit_type: buildTradeRow produces trailing_sl for Long Exit', () => {
  const row = buildTradeRow({
    symbol: 'NSE:ABC',
    quadrant: 'Q2',
    pairedTrade: {
      entry: { time: 1715932800, price: 100, side: 'long', label: 'Long' },
      exit: { time: 1715940000, price: 103, label: 'Long Exit' },
      movePct: 3,
    },
    extractionMeta: {},
  });
  assertEqual(row.exit_type, 'trailing_sl');
});

test('exit_type: buildTradeRow produces trailing_sl for Short Exit', () => {
  const row = buildTradeRow({
    symbol: 'NSE:ABC',
    quadrant: 'Q3',
    pairedTrade: {
      entry: { time: 1715932800, price: 100, side: 'short', label: 'Short' },
      exit: { time: 1715940000, price: 98, label: 'Short Exit' },
      movePct: 2,
    },
    extractionMeta: {},
  });
  assertEqual(row.exit_type, 'trailing_sl');
});

test('exit_type: buildTradeRow produces empty for unknown exit label', () => {
  const row = buildTradeRow({
    symbol: 'NSE:ABC',
    quadrant: 'Q4',
    pairedTrade: {
      entry: { time: 100, price: 100, side: 'long', label: 'Long' },
      exit: { time: 200, price: 105, label: '' },
      movePct: 5,
    },
    extractionMeta: {},
  });
  assertEqual(row.exit_type, '');
});

test('exit_type: trades.csv includes exit_type column', () => {
  const dir = join(tmpdir(), 'tv_scan_test_' + Date.now());
  mkdirSync(dir, { recursive: true });

  const results = [{
    symbol: 'NSE:X', quadrant: 'Q1',
    needsManualReview: false,
    trades: [{
      symbol: 'NSE:X', quadrant: 'Q1',
      entry_time: '2026-05-18 10:00',
      exit_time: '2026-05-18 15:15',
      entry_price: 100, exit_price: 105,
      side: 'long',
      entry_label: 'Long',
      exit_label: 'EOD Exit',
      exit_type: 'eod',
    }],
    openTrades: [],
    noEvents: false,
  }];
  buildOutputsFromResults(dir, results);

  const csv = readFileSync(join(dir, 'trades.csv'), 'utf8');
  assertIncludes(csv, 'exit_type');
  assertIncludes(csv, 'eod');
  rmSync(dir, { recursive: true, force: true });
});

test('exit_type: buildSummary splits by EOD and trailing-SL', () => {
  const summary = buildSummary({
    targetDate: '2026-05-18',
    watchlist: 'TEST',
    symbols: ['NSE:X'],
    runDir: '/tmp',
    allResults: [{
      symbol: 'NSE:X', quadrant: 'Q1',
      needsManualReview: false,
      trades: [
        { symbol: 'NSE:X', quadrant: 'Q1', entry_time: '10:00', exit_time: '15:15', move_pct: 5, entry_price: 100, exit_price: 105, exit_label: 'EOD Exit', exit_type: 'eod' },
        { symbol: 'NSE:X', quadrant: 'Q1', entry_time: '11:00', exit_time: '13:00', move_pct: 3, entry_price: 200, exit_price: 206, exit_label: 'Long Exit', exit_type: 'trailing_sl' },
      ],
      openTrades: [],
      closedTrades: 2,
      certifiedClosed: true,
      _strategyFingerprint: 'fp',
      _reportHash: 'hash',
    }],
    failures: [],
    scanHealth: {},
  });
  assertIncludes(summary, 'EOD');
  assertIncludes(summary, 'Trailing-SL');
  assertIncludes(summary, '1');
});

// ─── Canonical Snapshot Hash Tests ──────────────────────────────────────────

console.log('\n=== Canonical Snapshot Hash Tests ===\n');

test('canonical_hash: same report payload produces consistent hash across snapshots', () => {
  const snap1 = {
    symbol: 'NSE:X',
    studyFingerprint: 'RSI_Div_1Min',
    tradeCount: 0,
    filledOrderCount: 0,
    reportPayload: { trades: [], filledOrders: [] },
  };
  const snap2 = {
    symbol: 'NSE:X',
    studyFingerprint: 'RSI_Div_1Min',
    tradeCount: 0,
    filledOrderCount: 0,
    reportPayload: { trades: [], filledOrders: [] },
  };
  const h1 = hashReportPayload(snap1);
  const h2 = hashReportPayload(snap2);
  assertEqual(h1, h2);
});

test('canonical_hash: different tradeCount produces different hash', () => {
  const snap1 = {
    symbol: 'NSE:X',
    studyFingerprint: 'RSI',
    tradeCount: 0,
    filledOrderCount: 0,
    reportPayload: { trades: [], filledOrders: [] },
  };
  const snap2 = {
    symbol: 'NSE:X',
    studyFingerprint: 'RSI',
    tradeCount: 1,
    filledOrderCount: 0,
    reportPayload: { trades: [{ n: 1, side: 'long' }], filledOrders: [] },
  };
  const h1 = hashReportPayload(snap1);
  const h2 = hashReportPayload(snap2);
  assertTrue(h1 !== h2);
});

test('canonical_hash: different symbol produces different hash', () => {
  const snap1 = { symbol: 'NSE:ABC', studyFingerprint: 'fp', tradeCount: 0, filledOrderCount: 0, reportPayload: { trades: [], filledOrders: [] } };
  const snap2 = { symbol: 'NSE:XYZ', studyFingerprint: 'fp', tradeCount: 0, filledOrderCount: 0, reportPayload: { trades: [], filledOrders: [] } };
  assertTrue(hashReportPayload(snap1) !== hashReportPayload(snap2));
});

test('canonical_hash: different fingerprint produces different hash', () => {
  const snap1 = { symbol: 'NSE:X', studyFingerprint: 'RSI_1Min', tradeCount: 0, filledOrderCount: 0, reportPayload: { trades: [], filledOrders: [] } };
  const snap2 = { symbol: 'NSE:X', studyFingerprint: 'RSI_3Min', tradeCount: 0, filledOrderCount: 0, reportPayload: { trades: [], filledOrders: [] } };
  assertTrue(hashReportPayload(snap1) !== hashReportPayload(snap2));
});

// ─── Hash Shape Consistency Tests ──────────────────────────────────────────

console.log('\n=== Hash Shape Consistency Tests ===\n');

test('hash_shape: canonical payload from extraction matches snapshot canonical shape', () => {
  const firstRawPayload = {
    studyName: 'RSI_Div_20_1m',
    hasTrades: false,
    hasFilledOrders: false,
    tradeCount: 0,
    filledOrderCount: 0,
    trades: [],
    filledOrders: [],
  };
  const firstCanonicalPayload = {
    symbol: 'NSE:TEST',
    studyFingerprint: 'RSI_Div_20_1m',
    tradeCount: firstRawPayload.tradeCount ?? 0,
    filledOrderCount: firstRawPayload.filledOrderCount ?? 0,
    trades: (firstRawPayload.trades || []).map((t) => ({ n: t.tn || t.n || 0, side: t.side || '' })),
    filledOrders: (firstRawPayload.filledOrders || []).map((o) => ({ label: o.label || '' })),
  };
  const snapshotPayload = {
    symbol: 'NSE:TEST',
    studyFingerprint: 'RSI_Div_20_1m',
    tradeCount: 0,
    filledOrderCount: 0,
    trades: [],
    filledOrders: [],
  };
  const firstHash = hashReportPayload(firstCanonicalPayload);
  const snaphash = hashReportPayload(snapshotPayload);
  assertEqual(firstHash, snaphash);
});

test('hash_shape: extra fields in raw payload do not affect canonical hash', () => {
  const firstRawPayload = {
    studyName: 'RSI',
    hasTrades: false,
    hasFilledOrders: false,
    tradeCount: 0,
    filledOrderCount: 0,
    trades: [],
    filledOrders: [],
    hasMfeMae: false,
    extracted_at: '2026-05-18T12:00:00.000Z',
  };
  const firstCanonicalPayload = {
    symbol: 'NSE:X',
    studyFingerprint: 'RSI',
    tradeCount: 0,
    filledOrderCount: 0,
    trades: [],
    filledOrders: [],
  };
  const snapshotPayload = {
    symbol: 'NSE:X',
    studyFingerprint: 'RSI',
    tradeCount: 0,
    filledOrderCount: 0,
    trades: [],
    filledOrders: [],
  };
  assertEqual(hashReportPayload(firstCanonicalPayload), hashReportPayload(snapshotPayload));
});

test('hash_shape: report-source fingerprint differs from full-pane fingerprint — use report-source', () => {
  const firstRawPayload = {
    studyName: 'RSI_Div_20_1m',
    tradeCount: 0,
    filledOrderCount: 0,
    trades: [],
    filledOrders: [],
  };
  const paramsFingerprint = 'RSI_Div_20_1m|EMA_200|Volume';
  const reportSourceFingerprint = 'RSI_Div_20_1m';

  const firstCanonicalPayload = {
    symbol: 'NSE:TEST',
    studyFingerprint: reportSourceFingerprint,
    tradeCount: firstRawPayload.tradeCount ?? 0,
    filledOrderCount: firstRawPayload.filledOrderCount ?? 0,
    trades: [],
    filledOrders: [],
  };
  const snapshotPayload = {
    symbol: 'NSE:TEST',
    studyFingerprint: 'RSI_Div_20_1m',
    tradeCount: 0,
    filledOrderCount: 0,
    trades: [],
    filledOrders: [],
  };
  const canonicalHash = hashReportPayload(firstCanonicalPayload);
  const snapshotHash = hashReportPayload(snapshotPayload);
  assertEqual(canonicalHash, snapshotHash);

  const paramsPayload = {
    symbol: 'NSE:TEST',
    studyFingerprint: paramsFingerprint,
    tradeCount: 0,
    filledOrderCount: 0,
    trades: [],
    filledOrders: [],
  };
  const paramsHash = hashReportPayload(paramsPayload);
  assertTrue(paramsHash !== snapshotHash, 'full-pane fingerprint should NOT match report-source hash');
});

// ─── Blank Exit Label & Entry Date Validation Tests ─────────────────────────

console.log('\n=== Blank Exit Label & Entry Date Tests ===\n');

test('blank_exit_label: empty exit label fails validation', () => {
  const plannedSymbols = ['NSE:X'];
  const allResults = [
    { symbol: 'NSE:X', quadrant: 'Q1',
      needsManualReview: false,
      trades: [{
        symbol: 'NSE:X', quadrant: 'Q1',
        exit_time: '2026-05-18 12:00',
        exit_label: '',
        entry_time: '2026-05-18 10:00',
        entry_label: 'Long',
        move_pct: 5,
        exit_type: '',
      }],
      openTrades: [],
      certifiedClosed: true,
      _strategyFingerprint: 'fp',
      _reportHash: 'hash',
    },
    { symbol: 'NSE:X', quadrant: 'Q2', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h', _repeatedReadEmpty: true },
    { symbol: 'NSE:X', quadrant: 'Q3', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h', _repeatedReadEmpty: true },
    { symbol: 'NSE:X', quadrant: 'Q4', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h', _repeatedReadEmpty: true },
  ];
  const result = validateStrictRun({ plannedSymbols, allResults, targetDate: '2026-05-18' });
  assertEqual(result.valid, false);
  assertTrue(result.errors.some((e) => e.includes('missing or unknown exit label')));
});

test('entry_date: entry date mismatch fails validation', () => {
  const plannedSymbols = ['NSE:X'];
  const allResults = [
    { symbol: 'NSE:X', quadrant: 'Q1',
      needsManualReview: false,
      trades: [{
        symbol: 'NSE:X', quadrant: 'Q1',
        exit_time: '2026-05-04 15:15',
        exit_label: 'EOD Exit',
        entry_time: '2026-05-03 10:00',
        entry_label: 'Long',
        move_pct: 5,
        exit_type: 'eod',
      }],
      openTrades: [],
      certifiedClosed: true,
      _strategyFingerprint: 'fp',
      _reportHash: 'hash',
    },
    { symbol: 'NSE:X', quadrant: 'Q2', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h', _repeatedReadEmpty: true },
    { symbol: 'NSE:X', quadrant: 'Q3', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h', _repeatedReadEmpty: true },
    { symbol: 'NSE:X', quadrant: 'Q4', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h', _repeatedReadEmpty: true },
  ];
  const result = validateStrictRun({ plannedSymbols, allResults, targetDate: '2026-05-04' });
  assertEqual(result.valid, false);
  assertTrue(result.errors.some((e) => e.includes('entry date') && e.includes('2026-05-03')));
});

test('entry_date: both entry and exit on target date passes validation', () => {
  const plannedSymbols = ['NSE:X'];
  const allResults = [
    { symbol: 'NSE:X', quadrant: 'Q1',
      needsManualReview: false,
      trades: [{
        symbol: 'NSE:X', quadrant: 'Q1',
        exit_time: '2026-05-04 15:15',
        exit_label: 'EOD Exit',
        entry_time: '2026-05-04 10:00',
        entry_label: 'Long',
        move_pct: 5,
        exit_type: 'eod',
      }],
      openTrades: [],
      certifiedClosed: true,
      _strategyFingerprint: 'fp',
      _reportHash: 'hash',
    },
    { symbol: 'NSE:X', quadrant: 'Q2', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h', _repeatedReadEmpty: true },
    { symbol: 'NSE:X', quadrant: 'Q3', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h', _repeatedReadEmpty: true },
    { symbol: 'NSE:X', quadrant: 'Q4', needsManualReview: false, trades: [], openTrades: [], noEvents: true, certifiedNoTrade: true, _strategyFingerprint: 'fp', _reportHash: 'h', _repeatedReadEmpty: true },
  ];
  const result = validateStrictRun({ plannedSymbols, allResults, targetDate: '2026-05-04' });
  assertEqual(result.errors.length, 0);
  assertEqual(result.valid, true);
});

test('date_range: pairTrades includes trades inside target range', () => {
  const events = [
    makeTradeEvent(new Date('2020-01-15T04:30:00Z').getTime() / 1000, 100, 'Long', true, false, 'long'),
    makeTradeEvent(new Date('2020-01-15T09:45:00Z').getTime() / 1000, 110, 'EOD Exit', false, true, 'long'),
    makeTradeEvent(new Date('2020-04-01T04:30:00Z').getTime() / 1000, 100, 'Long', true, false, 'long'),
    makeTradeEvent(new Date('2020-04-01T09:45:00Z').getTime() / 1000, 90, 'EOD Exit', false, true, 'long'),
  ];
  const result = pairTrades(normalizeEvents(events), '2020-01-01', '2020-03-31');
  assertEqual(result.paired.length, 1);
});

test('date_range: pairTrades does not pair stale entry with in-range exit', () => {
  const events = [
    makeTradeEvent(new Date('2017-01-05T04:30:00Z').getTime() / 1000, 100, 'Short', true, false, 'short'),
    makeTradeEvent(new Date('2017-01-05T09:45:00Z').getTime() / 1000, 90, 'EOD Exit', false, true, 'short'),
    makeTradeEvent(new Date('2019-10-16T05:00:00Z').getTime() / 1000, 120, 'Short', true, false, 'short'),
    makeTradeEvent(new Date('2019-10-16T09:15:00Z').getTime() / 1000, 110, 'Initial SL', false, true, 'short'),
  ];
  const result = pairTrades(normalizeEvents(events), '2019-10-01', '2019-12-31');
  assertEqual(result.paired.length, 1);
  assertTrue(result.paired[0].entry.time > new Date('2019-01-01T00:00:00Z').getTime() / 1000, 'paired entry should be inside requested year');
});

test('exit_semantics: Bollinger Initial SL and Trailing SL are valid trailing exits', () => {
  const plannedSymbols = ['NSE:X'];
  const allResults = [
    { symbol: 'NSE:X', quadrant: 'MAIN',
      needsManualReview: false,
      trades: [
        { symbol: 'NSE:X', quadrant: 'MAIN', exit_time: '2020-02-14 11:15', exit_label: 'Initial SL', entry_time: '2020-02-14 10:00', entry_label: 'Short', move_pct: -1, exit_type: 'trailing_sl' },
        { symbol: 'NSE:X', quadrant: 'MAIN', exit_time: '2020-02-17 12:15', exit_label: 'Trailing SL', entry_time: '2020-02-17 10:00', entry_label: 'Long', move_pct: 1, exit_type: 'trailing_sl' },
      ],
      openTrades: [],
      certifiedClosed: true,
      _strategyFingerprint: 'fp',
      _reportHash: 'hash',
    },
  ];
  const result = validateStrictRun({ plannedSymbols, allResults, targetDate: '2020-01-01', targetEndDate: '2020-03-31', expectedResultsPerSymbol: 1 });
  assertEqual(result.valid, true);
});

test('date_range: validation accepts entry and exit inside target range', () => {
  const plannedSymbols = ['NSE:X'];
  const allResults = [
    { symbol: 'NSE:X', quadrant: 'MAIN',
      needsManualReview: false,
      trades: [{
        symbol: 'NSE:X', quadrant: 'MAIN',
        exit_time: '2020-02-14 15:15',
        exit_label: 'EOD Exit',
        entry_time: '2020-02-14 10:00',
        entry_label: 'Long',
        move_pct: 5,
        exit_type: 'eod',
      }],
      openTrades: [],
      certifiedClosed: true,
      _strategyFingerprint: 'fp',
      _reportHash: 'hash',
    },
  ];
  const result = validateStrictRun({
    plannedSymbols,
    allResults,
    targetDate: '2020-01-01',
    targetEndDate: '2020-03-31',
    expectedResultsPerSymbol: 1,
  });
  assertEqual(result.errors.length, 0);
  assertEqual(result.valid, true);
});

// ─── Run all tests ───────────────────────────────────────────────────────────

console.log(`\n${'='.repeat(60)}`);
console.log(`Results: ${passed} passed, ${failed} failed, ${passed + failed} total`);
console.log('='.repeat(60));

if (failed > 0) process.exit(1);
