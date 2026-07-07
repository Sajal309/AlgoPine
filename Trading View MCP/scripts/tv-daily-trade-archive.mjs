#!/usr/bin/env node

import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import {
  copyFileSync,
  existsSync,
  mkdirSync,
  readFileSync,
  writeFileSync,
} from 'node:fs';
import { basename, dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = dirname(fileURLToPath(import.meta.url));
const WORKSPACE_ROOT = resolve(__dirname, '..');
const TV_CLI = '/Users/sajal/tradingview-mcp-jackson/src/cli/index.js';
const TV_SCREENSHOT_DIR = '/Users/sajal/tradingview-mcp-jackson/screenshots';
const ARCHIVE_ROOT = join(WORKSPACE_ROOT, 'trade-archive');
const DAILY_ROOT = join(ARCHIVE_ROOT, 'daily');
const MANIFEST_PATH = join(ARCHIVE_ROOT, 'manifest.json');
const CUMULATIVE_CSV_PATH = join(ARCHIVE_ROOT, 'all_trades.csv');
const DEFAULT_TIMEZONE_SUFFIX = 'GMT+0530';
const DEFAULT_TARGET_DATE = new Intl.DateTimeFormat('en-CA', {
  timeZone: 'Asia/Kolkata',
}).format(new Date());

const argv = process.argv.slice(2);
const cliOptions = parseArgs(argv);
const targetDate = cliOptions.date || DEFAULT_TARGET_DATE;

mkdirSync(ARCHIVE_ROOT, { recursive: true });
mkdirSync(DAILY_ROOT, { recursive: true });

const manifest = readJson(MANIFEST_PATH, { trades: {}, runs: [] });
const originalState = runTv(['state']);
const strategyEntityId = findStrategyId(originalState);

if (!strategyEntityId) {
  fail('Liquidity Sweep strategy is not present on the active chart.');
}

const originalRange = runTv(['range']);
const currentLayoutLabel = getCurrentLayoutLabel();

try {
  closeTransientUi();
  ensureStrategyTesterOpen();

  const listText = openTradeListAndReadText();
  const archivePayload = extractTradePayload({
    bodyText: listText,
    symbol: originalState.symbol,
    resolution: originalState.resolution,
    targetDate,
  });

  if (archivePayload.dailyTrades.length === 0) {
    fail(`No trades found for ${targetDate}.`);
  }

  const dayDir = join(DAILY_ROOT, targetDate);
  const screenshotsDir = join(dayDir, 'screenshots');
  mkdirSync(dayDir, { recursive: true });
  mkdirSync(screenshotsDir, { recursive: true });

  const strategyScreenshot = captureIntoDailyDir({
    region: 'strategy_tester',
    outputStem: `${targetDate}_strategy_tester`,
    screenshotsDir,
  });

  const rowsForCsv = [];
  const runSummary = [];

  for (const trade of archivePayload.dailyTrades) {
    const tradeId = buildTradeId({
      symbol: originalState.symbol,
      resolution: originalState.resolution,
      trade,
    });

    const rangeWindow = getTradeWindowSeconds(trade);
    runTv([
      'range',
      '--from',
      String(rangeWindow.from),
      '--to',
      String(rangeWindow.to),
    ]);
    sleep(700);

    const drawingRecord = ensureTradeDrawn({
      manifest,
      tradeId,
      trade,
      symbol: originalState.symbol,
      resolution: originalState.resolution,
      layout: currentLayoutLabel,
      dryRun: cliOptions['no-draw'],
    });

    if (!cliOptions['no-save-layout']) {
      clickSaveIfAvailable();
    }

    const chartScreenshot = cliOptions['no-screenshots']
      ? null
      : captureIntoDailyDir({
          region: 'chart',
          outputStem: `${targetDate}_trade_${trade.tradeNumber}_${trade.side.toLowerCase()}`,
          screenshotsDir,
        });

    const archiveRow = {
      archived_on: targetDate,
      trade_id: tradeId,
      symbol: originalState.symbol,
      resolution: originalState.resolution,
      layout: currentLayoutLabel,
      report_range: archivePayload.reportRange,
      strategy_name: archivePayload.strategyName,
      trade_number: trade.tradeNumber,
      side: trade.side,
      exit_label: trade.exitLabel,
      entry_label: trade.entryLabel,
      exit_signal: trade.exitSignal,
      entry_signal: trade.entrySignal,
      entry_time: trade.entryIso,
      exit_time: trade.exitIso,
      entry_price: trade.entryPrice,
      exit_price: trade.exitPrice,
      size: trade.size,
      notional: trade.notional,
      net_pnl_inr: trade.netPnl,
      net_pnl_pct: trade.netPnlPct,
      favorable_excursion_inr: trade.favorableExcursion,
      favorable_excursion_pct: trade.favorableExcursionPct,
      adverse_excursion_inr: trade.adverseExcursion,
      adverse_excursion_pct: trade.adverseExcursionPct,
      cumulative_pnl_inr: trade.cumulativePnl,
      cumulative_pnl_pct: trade.cumulativePnlPct,
      chart_screenshot: chartScreenshot ? relativeToWorkspace(chartScreenshot) : '',
      strategy_tester_screenshot: relativeToWorkspace(strategyScreenshot),
      chart_marker_line_id: drawingRecord.lineId || '',
      chart_marker_text_id: drawingRecord.textId || '',
    };

    upsertManifestTrade({
      manifest,
      tradeId,
      archiveRow,
      drawingRecord,
      dayDir,
    });

    rowsForCsv.push(archiveRow);
    runSummary.push({
      trade_id: tradeId,
      side: trade.side,
      entry_time: trade.entryIso,
      exit_time: trade.exitIso,
      net_pnl_inr: trade.netPnl,
      chart_screenshot: archiveRow.chart_screenshot,
    });
  }

  if (originalRange.visible_range?.from && originalRange.visible_range?.to) {
    runTv([
      'range',
      '--from',
      String(originalRange.visible_range.from),
      '--to',
      String(originalRange.visible_range.to),
    ]);
  }

  const dayCsvPath = join(dayDir, 'trades.csv');
  const dayJsonPath = join(dayDir, 'trades.json');
  writeCsv(dayCsvPath, rowsForCsv);
  writeFileSync(
    dayJsonPath,
    JSON.stringify(
      {
        date: targetDate,
        strategy_name: archivePayload.strategyName,
        report_range: archivePayload.reportRange,
        symbol: originalState.symbol,
        resolution: originalState.resolution,
        trades: rowsForCsv,
      },
      null,
      2,
    ) + '\n',
  );

  const cumulativeRows = mergeCumulativeRows(rowsForCsv);
  writeCsv(CUMULATIVE_CSV_PATH, cumulativeRows);

  manifest.runs.push({
    archived_at: new Date().toISOString(),
    date: targetDate,
    symbol: originalState.symbol,
    resolution: originalState.resolution,
    layout: currentLayoutLabel,
    trades_archived: rowsForCsv.length,
  });
  writeFileSync(MANIFEST_PATH, JSON.stringify(manifest, null, 2) + '\n');

  console.log(
    JSON.stringify(
      {
        success: true,
        date: targetDate,
        symbol: originalState.symbol,
        resolution: originalState.resolution,
        strategy_name: archivePayload.strategyName,
        report_range: archivePayload.reportRange,
        trades_archived: rowsForCsv.length,
        daily_csv: dayCsvPath,
        daily_json: dayJsonPath,
        cumulative_csv: CUMULATIVE_CSV_PATH,
        strategy_tester_screenshot: strategyScreenshot,
        summary: runSummary,
      },
      null,
      2,
    ),
  );
} catch (error) {
  try {
    if (originalRange.visible_range?.from && originalRange.visible_range?.to) {
      runTv([
        'range',
        '--from',
        String(originalRange.visible_range.from),
        '--to',
        String(originalRange.visible_range.to),
      ]);
    }
  } catch {}

  console.error(
    JSON.stringify(
      {
        success: false,
        error: error.message,
      },
      null,
      2,
    ),
  );
  process.exitCode = 1;
}

function parseArgs(args) {
  const options = {};
  for (let i = 0; i < args.length; i += 1) {
    const value = args[i];
    if (value === '--date') {
      options.date = args[i + 1];
      i += 1;
      continue;
    }
    if (value === '--no-draw') {
      options['no-draw'] = true;
      continue;
    }
    if (value === '--no-screenshots') {
      options['no-screenshots'] = true;
      continue;
    }
    if (value === '--no-save-layout') {
      options['no-save-layout'] = true;
    }
  }
  return options;
}

function runTv(args) {
  const output = execFileSync('node', [TV_CLI, ...args], {
    encoding: 'utf8',
    maxBuffer: 10 * 1024 * 1024,
  });
  return JSON.parse(output);
}

function closeTransientUi() {
  for (let i = 0; i < 2; i += 1) {
    try {
      runTv(['ui', 'keyboard', 'Escape']);
      sleep(200);
    } catch {}
  }
}

function ensureStrategyTesterOpen() {
  runTv(['ui', 'panel', 'strategy-tester', 'open']);
  sleep(500);
}

function openTradeListAndReadText() {
  runTv(['ui', 'click', '--by', 'text', '--value', 'List of trades']);
  sleep(600);
  const textPayload = runTv(['ui', 'eval', 'document.body.innerText']);
  if (!textPayload.result) {
    fail('Could not read TradingView page text.');
  }
  return textPayload.result;
}

function extractTradePayload({ bodyText, symbol, resolution, targetDate }) {
  const lines = normalizeLines(bodyText);
  const strategyReportIndex = lines.indexOf('Strategy Report');
  const strategyName = strategyReportIndex >= 0 ? lines[strategyReportIndex + 1] : 'Unknown Strategy';
  const reportRange = strategyReportIndex >= 0 ? lines[strategyReportIndex + 2] : '';
  const tradeHeaderIndex = lines.indexOf('Trade #');

  if (tradeHeaderIndex < 0) {
    if (lines.includes('No data')) {
      return {
        strategyName,
        reportRange,
        symbol,
        resolution,
        allTrades: [],
        dailyTrades: [],
      };
    }
    fail('Trade list header was not found in the Strategy Tester.');
  }

  const cautionIndex = lines.findIndex((line) => line.startsWith('Caution!'));
  const tradeLines = lines.slice(tradeHeaderIndex, cautionIndex >= 0 ? cautionIndex : undefined);
  const trades = parseTradesFromLines(tradeLines);
  const dailyTrades = trades.filter((trade) => {
    return trade.entryDate === targetDate || trade.exitDate === targetDate;
  });

  return {
    strategyName,
    reportRange,
    symbol,
    resolution,
    allTrades: trades,
    dailyTrades,
  };
}

function normalizeLines(text) {
  return text
    .replace(/\u202f/g, ' ')
    .replace(/\u00a0/g, ' ')
    .split('\n')
    .map((line) => line.replace(/\t/g, '').trim())
    .filter(Boolean);
}

function parseTradesFromLines(lines) {
  const startIndex = lines.findIndex((line) => /^\d+(Long|Short)$/.test(line));
  if (startIndex < 0) {
    return [];
  }

  const rows = [];
  let i = startIndex;
  while (i < lines.length) {
    const firstToken = lines[i];
    const tradeMatch = /^(\d+)(Long|Short)$/.exec(firstToken);
    if (!tradeMatch) {
      i += 1;
      continue;
    }

    const chunk = lines.slice(i, i + 25);
    if (chunk.length < 25) {
      break;
    }

    const exitTimeLocal = chunk[3];
    const entryTimeLocal = chunk[4];
    const exitTime = parseTradingViewTime(exitTimeLocal);
    const entryTime = parseTradingViewTime(entryTimeLocal);

    rows.push({
      tradeNumber: Number(tradeMatch[1]),
      side: tradeMatch[2],
      exitLabel: chunk[1],
      entryLabel: chunk[2],
      exitTimeLocal,
      entryTimeLocal,
      exitDate: isoDate(exitTime),
      entryDate: isoDate(entryTime),
      exitIso: exitTime.toISOString(),
      entryIso: entryTime.toISOString(),
      exitTimestamp: Math.floor(exitTime.getTime() / 1000),
      entryTimestamp: Math.floor(entryTime.getTime() / 1000),
      exitSignal: chunk[5],
      entrySignal: chunk[6],
      exitPrice: parseNumber(chunk[7]),
      entryPrice: parseNumber(chunk[9]),
      size: parseNumber(chunk[11]),
      notional: chunk[12],
      netPnl: parseNumber(chunk[13]),
      netPnlPct: chunk[15],
      favorableExcursion: parseNumber(chunk[16]),
      favorableExcursionPct: chunk[18],
      adverseExcursion: parseNumber(chunk[19]),
      adverseExcursionPct: chunk[21],
      cumulativePnl: parseNumber(chunk[22]),
      cumulativePnlPct: chunk[24],
    });

    i += 25;
  }

  return rows;
}

function parseTradingViewTime(value) {
  const date = new Date(`${value} ${DEFAULT_TIMEZONE_SUFFIX}`);
  if (Number.isNaN(date.getTime())) {
    fail(`Could not parse TradingView date: ${value}`);
  }
  return date;
}

function parseNumber(value) {
  const normalized = String(value)
    .replace(/\u2212/g, '-')
    .replace(/,/g, '')
    .replace(/[^\d.+-]/g, '');
  return normalized ? Number(normalized) : 0;
}

function isoDate(date) {
  return new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Kolkata',
  }).format(date);
}

function buildTradeId({ symbol, resolution, trade }) {
  const raw = [
    symbol,
    resolution,
    trade.tradeNumber,
    trade.side,
    trade.entryIso,
    trade.exitIso,
    trade.entryPrice,
    trade.exitPrice,
    trade.netPnl,
  ].join('|');
  const hash = createHash('sha1').update(raw).digest('hex').slice(0, 10);
  return `${trade.entryDate}_${trade.tradeNumber}_${trade.side.toLowerCase()}_${hash}`;
}

function getTradeWindowSeconds(trade) {
  const duration = Math.max(trade.exitTimestamp - trade.entryTimestamp, 60);
  const padding = Math.max(30 * 60, duration * 2);
  return {
    from: trade.entryTimestamp - padding,
    to: trade.exitTimestamp + padding,
  };
}

function ensureTradeDrawn({ manifest, tradeId, trade, symbol, resolution, layout, dryRun }) {
  const existing = manifest.trades[tradeId]?.drawings;
  if (existing || dryRun) {
    return existing || {};
  }

  const color = trade.side === 'Long' ? '#16a34a' : '#dc2626';
  const line = runTv([
    'draw',
    'shape',
    '--type',
    'trend_line',
    '--time',
    String(trade.entryTimestamp),
    '--price',
    String(trade.entryPrice),
    '--time2',
    String(trade.exitTimestamp),
    '--price2',
    String(trade.exitPrice),
    '--overrides',
    JSON.stringify({
      linecolor: color,
      linewidth: 2,
    }),
  ]);
  sleep(250);

  const labelText = [
    `LS ${trade.side.toUpperCase()} #${trade.tradeNumber}`,
    `Entry ${trade.entryTimeLocal.split(', ').at(-1)} @ ${trade.entryPrice}`,
    `Exit ${trade.exitTimeLocal.split(', ').at(-1)} @ ${trade.exitPrice}`,
    `PnL ${trade.netPnl >= 0 ? '+' : ''}${trade.netPnl} INR`,
  ].join(' | ');

  const text = runTv([
    'draw',
    'shape',
    '--type',
    'text',
    '--time',
    String(trade.entryTimestamp),
    '--price',
    String(trade.entryPrice),
    '--text',
    labelText,
  ]);
  sleep(250);

  return {
    lineId: line.entity_id || '',
    textId: text.entity_id || '',
    marker_symbol: symbol,
    marker_resolution: resolution,
    marker_layout: layout,
  };
}

function clickSaveIfAvailable() {
  try {
    runTv(['ui', 'keyboard', 's', '--meta']);
    sleep(600);
    return;
  } catch {}

  try {
    runTv(['ui', 'click', '--by', 'text', '--value', 'Save']);
    sleep(600);
  } catch {}
}

function captureIntoDailyDir({ region, outputStem, screenshotsDir }) {
  const capture = runTv(['screenshot', '--region', region, '--output', outputStem]);
  const sourcePath = capture.file_path;
  const targetPath = join(screenshotsDir, basename(sourcePath));
  copyFileSync(sourcePath, targetPath);
  return targetPath;
}

function upsertManifestTrade({ manifest, tradeId, archiveRow, drawingRecord, dayDir }) {
  manifest.trades[tradeId] = {
    ...manifest.trades[tradeId],
    archive: archiveRow,
    drawings: drawingRecord,
    day_dir: dayDir,
    updated_at: new Date().toISOString(),
  };
}

function mergeCumulativeRows(newRows) {
  const existingRows = readCsv(CUMULATIVE_CSV_PATH);
  const byId = new Map(existingRows.map((row) => [row.trade_id, row]));
  for (const row of newRows) {
    byId.set(row.trade_id, row);
  }
  return Array.from(byId.values()).sort((a, b) => {
    if (a.entry_time === b.entry_time) {
      return Number(a.trade_number) - Number(b.trade_number);
    }
    return a.entry_time.localeCompare(b.entry_time);
  });
}

function writeCsv(filePath, rows) {
  if (rows.length === 0) {
    writeFileSync(filePath, '');
    return;
  }

  const headers = Array.from(
    rows.reduce((set, row) => {
      for (const key of Object.keys(row)) {
        set.add(key);
      }
      return set;
    }, new Set()),
  );

  const csv = [
    headers.join(','),
    ...rows.map((row) => {
      return headers
        .map((header) => {
          const value = row[header] ?? '';
          const text = String(value).replace(/"/g, '""');
          return /[",\n]/.test(text) ? `"${text}"` : text;
        })
        .join(',');
    }),
  ].join('\n');

  writeFileSync(filePath, csv + '\n');
}

function readCsv(filePath) {
  if (!existsSync(filePath)) {
    return [];
  }

  const content = readFileSync(filePath, 'utf8').trim();
  if (!content) {
    return [];
  }

  const lines = content.split('\n');
  const headers = parseCsvLine(lines[0]);
  return lines.slice(1).map((line) => {
    const values = parseCsvLine(line);
    const row = {};
    headers.forEach((header, index) => {
      row[header] = values[index] ?? '';
    });
    return row;
  });
}

function parseCsvLine(line) {
  const result = [];
  let current = '';
  let inQuotes = false;

  for (let i = 0; i < line.length; i += 1) {
    const char = line[i];
    if (char === '"' && line[i + 1] === '"' && inQuotes) {
      current += '"';
      i += 1;
      continue;
    }
    if (char === '"') {
      inQuotes = !inQuotes;
      continue;
    }
    if (char === ',' && !inQuotes) {
      result.push(current);
      current = '';
      continue;
    }
    current += char;
  }

  result.push(current);
  return result;
}

function readJson(filePath, fallback) {
  if (!existsSync(filePath)) {
    return fallback;
  }
  return JSON.parse(readFileSync(filePath, 'utf8'));
}

function relativeToWorkspace(filePath) {
  if (!filePath.startsWith(WORKSPACE_ROOT)) {
    return filePath;
  }
  return filePath.slice(WORKSPACE_ROOT.length + 1);
}

function findStrategyId(state) {
  const match = (state.studies || []).find((study) =>
    study.name.toLowerCase().includes('liquidity sweep confirm nifty50 live'),
  );
  return match?.id || null;
}

function getCurrentLayoutLabel() {
  try {
    const payload = runTv(['ui-state']);
    const label = payload.buttons?.top_bar?.find((button) =>
      String(button.label || '').includes('Save'),
    )?.label;
    return label || 'Unknown Layout';
  } catch {
    return 'Unknown Layout';
  }
}

function sleep(ms) {
  Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms);
}

function fail(message) {
  throw new Error(message);
}
