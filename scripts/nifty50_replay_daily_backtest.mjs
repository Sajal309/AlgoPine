#!/usr/bin/env node

import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  disconnect,
  evaluate,
} from '/Users/sajal/tradingview-mcp-jackson/src/connection.js';

const __dirname = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(__dirname, '..');
const DEFAULT_START = '2026-05-21';
const DEFAULT_END = '2026-01-01';
const DEFAULT_REPLAY_TIME = '15:29:00';
const STRATEGY_NAME = 'Liquidity Sweep Confirm Nifty50 Live';

const args = parseArgs(process.argv.slice(2));
const startDate = args.start || DEFAULT_START;
const endDate = args.end || DEFAULT_END;
const replayTime = args.time || DEFAULT_REPLAY_TIME;
const outDir = resolve(
  args.out || join(ROOT, 'data', 'nifty50_replay_backtests', `${startDate}_to_${endDate}_${stamp()}`),
);

mkdirSync(outDir, { recursive: true });

const run = {
  generated_at: new Date().toISOString(),
  symbol_expected: 'NSE:NIFTY',
  timeframe_expected: '1',
  strategy_name: STRATEGY_NAME,
  start_date: startDate,
  end_date: endDate,
  replay_time_ist: replayTime,
  dates: [],
  trades: [],
};

try {
  const preflight = await evaluate(buildPreflightScript(STRATEGY_NAME));
  run.preflight = preflight;

  if (!preflight.ok) {
    throw new Error(preflight.error || 'TradingView preflight failed.');
  }

  await evaluate(buildReplayResetScript());

  for (const date of enumerateDates(startDate, endDate)) {
    const snapshot = await evaluate(buildSnapshotScript({ date, replayTime, strategyName: STRATEGY_NAME }), {
      awaitPromise: true,
      timeout: 30000,
    });
    run.dates.push(snapshot);
    for (const trade of snapshot.daily_trades || []) {
      run.trades.push({
        target_date: date,
        replay_selected_time_ist: replayTime,
        ...trade,
      });
    }
    const status = snapshot.market_date_matches ? 'ok' : 'skip';
    console.error(`${date} ${status} trades=${snapshot.daily_trades?.length || 0}`);
  }

  run.summary = summarize(run);

  const jsonPath = join(outDir, 'nifty50_replay_daily_backtest.json');
  const tradeCsvPath = join(outDir, 'trades.csv');
  const dayCsvPath = join(outDir, 'daily_summary.csv');
  const summaryPath = join(outDir, 'summary.md');

  writeFileSync(jsonPath, JSON.stringify(run, null, 2) + '\n');
  writeCsv(tradeCsvPath, run.trades);
  writeCsv(dayCsvPath, run.dates.map(daySummaryRow));
  writeFileSync(summaryPath, renderSummary(run, { jsonPath, tradeCsvPath, dayCsvPath }) + '\n');

  console.log(JSON.stringify({
    success: true,
    out_dir: outDir,
    json: jsonPath,
    trades_csv: tradeCsvPath,
    daily_summary_csv: dayCsvPath,
    summary_md: summaryPath,
    summary: run.summary,
  }, null, 2));
} catch (error) {
  run.error = error && error.message ? error.message : String(error);
  const failedPath = join(outDir, 'failed_run.json');
  writeFileSync(failedPath, JSON.stringify(run, null, 2) + '\n');
  console.error(JSON.stringify({ success: false, error: run.error, failed_json: failedPath }, null, 2));
  process.exitCode = 1;
} finally {
  await disconnect();
}

function parseArgs(values) {
  const parsed = {};
  for (let i = 0; i < values.length; i += 1) {
    const value = values[i];
    if (value === '--start') parsed.start = values[++i];
    else if (value === '--end') parsed.end = values[++i];
    else if (value === '--time') parsed.time = values[++i];
    else if (value === '--out') parsed.out = values[++i];
  }
  return parsed;
}

function enumerateDates(start, end) {
  const dates = [];
  const cursor = parseDate(start);
  const last = parseDate(end);
  const step = cursor >= last ? -1 : 1;
  while ((step < 0 && cursor >= last) || (step > 0 && cursor <= last)) {
    dates.push(formatDate(cursor));
    cursor.setUTCDate(cursor.getUTCDate() + step);
  }
  return dates;
}

function parseDate(value) {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  if (!match) throw new Error(`Invalid date: ${value}`);
  return new Date(Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3])));
}

function formatDate(date) {
  return date.toISOString().slice(0, 10);
}

function stamp() {
  return new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19);
}

function buildPreflightScript(strategyName) {
  return `
    (() => {
      try {
        const api = window.TradingViewApi && window.TradingViewApi._activeChartWidgetWV && window.TradingViewApi._activeChartWidgetWV.value();
        const chart = api && api._chartWidget;
        const replay = window.TradingViewApi && window.TradingViewApi._replayApi;
        if (!api || !chart) return { ok: false, error: 'Active TradingView chart API is unavailable.' };
        const sources = chart.model().model().dataSources();
        const studies = sources.map((source) => {
          try {
            const meta = source.metaInfo && source.metaInfo();
            return {
              id: source.id && source.id(),
              name: meta && (meta.description || meta.shortDescription || meta.id || meta.scriptIdPart),
              is_price_study: meta && meta.is_price_study,
            };
          } catch (_) {
            return null;
          }
        }).filter(Boolean);
        const strategy = sources.find((source) => {
          try {
            const meta = source.metaInfo && source.metaInfo();
            const name = String(meta && (meta.description || meta.shortDescription || ''));
            return name.includes(${JSON.stringify(strategyName)}) && typeof source.reportData === 'function';
          } catch (_) {
            return false;
          }
        });
        return {
          ok: !!strategy,
          error: strategy ? null : 'Expected strategy report data not found on active chart.',
          symbol: api.symbol && api.symbol(),
          resolution: api.resolution && api.resolution(),
          replay_available: replay ? unwrap(replay.isReplayAvailable()) : false,
          replay_started: replay ? unwrap(replay.isReplayStarted()) : false,
          studies,
        };
        function unwrap(value) {
          return value && typeof value.value === 'function' ? value.value() : value;
        }
      } catch (error) {
        return { ok: false, error: error && error.message ? error.message : String(error) };
      }
    })()
  `;
}

function buildReplayResetScript() {
  return `
    (async () => {
      const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
      const replay = window.TradingViewApi && window.TradingViewApi._replayApi;
      const unwrap = (value) => value && typeof value.value === 'function' ? value.value() : value;
      if (!replay) return { reset: false, error: 'Replay API unavailable.' };
      try {
        if (unwrap(replay.isAutoplayStarted())) replay.toggleAutoplay();
      } catch (_) {}
      try {
        if (unwrap(replay.isReplayStarted())) {
          replay.stopReplay();
          await sleep(1000);
        }
      } catch (_) {}
      replay.showReplayToolbar();
      await sleep(500);
      return { reset: true, replay_started: unwrap(replay.isReplayStarted()) };
    })()
  `;
}

function buildSnapshotScript({ date, replayTime, strategyName }) {
  return `
    (async () => {
      const targetDate = ${JSON.stringify(date)};
      const replayTime = ${JSON.stringify(replayTime)};
      const strategyName = ${JSON.stringify(strategyName)};
      const target = new Date(targetDate + 'T' + replayTime + '+05:30');
      const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
      const unwrap = (value) => value && typeof value.value === 'function' ? value.value() : value;
      const istDate = (ms) => new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Kolkata' }).format(new Date(ms));
      const istDateTime = (ms) => new Intl.DateTimeFormat('en-CA', {
        timeZone: 'Asia/Kolkata',
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
        hour12: false,
      }).format(new Date(ms)).replace(', ', ' ');
      const api = window.TradingViewApi._activeChartWidgetWV.value();
      const chart = api._chartWidget;
      const replay = window.TradingViewApi._replayApi;
      const initialReplayCurrent = unwrap(replay.currentDate());
      replay.showReplayToolbar();
      replay.selectDate(target);
      const strategy = findStrategy();
      if (!strategy) {
        return {
          target_date: targetDate,
          error: 'Strategy report data not found after replay selection.',
          market_date_matches: false,
          daily_trades: [],
        };
      }
      const report = await waitForReport(strategy, targetDate, initialReplayCurrent);
      if (!report) {
        return {
          target_date: targetDate,
          error: 'Strategy report did not settle after replay selection.',
          market_date_matches: false,
          daily_trades: [],
        };
      }
      const bars = chart.model().mainSeries().bars();
      const lastBar = bars && typeof bars.lastIndex === 'function' ? bars.valueAt(bars.lastIndex()) : null;
      const replayCurrentSec = unwrap(replay.currentDate());
      const tradeRange = report.settings && report.settings.dateRange && report.settings.dateRange.trade || {};
      const backtestRange = report.settings && report.settings.dateRange && report.settings.dateRange.backtest || {};
      const reportToMs = tradeRange.to || backtestRange.to || (lastBar ? lastBar[0] * 1000 : null);
      const marketDate = reportToMs ? istDate(reportToMs) : null;
      const allTrades = (Array.isArray(report.trades) ? report.trades : []).map((trade, index) => normalizeTrade(trade, index));
      const dailyTrades = allTrades.filter((trade) => trade.entry_date_ist === targetDate || trade.exit_date_ist === targetDate);
      const dayPnl = dailyTrades.reduce((sum, trade) => sum + numberOrZero(trade.net_pnl), 0);
      return {
        target_date: targetDate,
        replay_target_time_ist: replayTime,
        replay_current_unix: replayCurrentSec,
        replay_current_ist: replayCurrentSec ? istDateTime(replayCurrentSec * 1000) : null,
        report_trade_from_ist: tradeRange.from ? istDateTime(tradeRange.from) : null,
        report_trade_to_ist: tradeRange.to ? istDateTime(tradeRange.to) : null,
        report_backtest_from_ist: backtestRange.from ? istDateTime(backtestRange.from) : null,
        report_backtest_to_ist: backtestRange.to ? istDateTime(backtestRange.to) : null,
        market_date: marketDate,
        market_date_matches: marketDate === targetDate,
        symbol: api.symbol && api.symbol(),
        resolution: api.resolution && api.resolution(),
        strategy_name: strategyName,
        all_trades_count: allTrades.length,
        daily_trade_count: dailyTrades.length,
        daily_net_pnl: round2(dayPnl),
        performance_all: copyPlain(report.performance && report.performance.all || {}),
        performance_long: copyPlain(report.performance && report.performance.long || {}),
        performance_short: copyPlain(report.performance && report.performance.short || {}),
        daily_trades: dailyTrades,
      };
      function findStrategy() {
        const sources = chart.model().model().dataSources();
        return sources.find((source) => {
          try {
            const meta = source.metaInfo && source.metaInfo();
            const name = String(meta && (meta.description || meta.shortDescription || ''));
            return name.includes(strategyName) && typeof source.reportData === 'function';
          } catch (_) {
            return false;
          }
        });
      }
      async function waitForReport(strategy, targetDate, initialReplayCurrent) {
        const deadline = Date.now() + 15000;
        const startedAt = Date.now();
        let lastKey = null;
        let lastReplayCurrent = null;
        let stableReplayReads = 0;
        let stableReads = 0;
        let lastReport = null;
        while (Date.now() < deadline) {
          let report = null;
          try {
            report = strategy.reportData && strategy.reportData();
          } catch (_) {}
          const ranges = report && report.settings && report.settings.dateRange || {};
          const tradeTo = ranges.trade && ranges.trade.to;
          const tradeFrom = ranges.trade && ranges.trade.from;
          const backtestTo = ranges.backtest && ranges.backtest.to;
          const backtestFrom = ranges.backtest && ranges.backtest.from;
          const trades = Array.isArray(report && report.trades) ? report.trades : null;
          const reportTo = tradeTo || backtestTo;
          const marketDate = reportTo ? istDate(reportTo) : null;
          const replayCurrent = unwrap(replay.currentDate());
          const replayMoved = !initialReplayCurrent || replayCurrent !== initialReplayCurrent;
          if (replayCurrent === lastReplayCurrent) stableReplayReads += 1;
          else stableReplayReads = 1;
          lastReplayCurrent = replayCurrent;
          const key = JSON.stringify({
            marketDate,
            tradeFrom,
            tradeTo,
            backtestFrom,
            backtestTo,
            trades: trades ? trades.length : null,
            pnl: report && report.performance && report.performance.all && report.performance.all.netProfit,
          });
          const replayDate = replayCurrent ? istDate(replayCurrent * 1000) : null;
          if (report && reportTo && trades && replayMoved && replayDate === targetDate && marketDate === targetDate) {
            if (key === lastKey) stableReads += 1;
            else stableReads = 1;
            lastKey = key;
            lastReport = report;
            if (stableReads >= 2) return lastReport;
          } else if (report && reportTo && trades && replayMoved && replayDate !== targetDate && stableReplayReads >= 3 && Date.now() - startedAt >= 2500) {
            return report;
          }
          await sleep(500);
        }
        return lastReport;
      }
      function normalizeTrade(trade, index) {
        const entry = trade.e || {};
        const exit = trade.x || {};
        const profit = trade.tp || {};
        const cumulative = trade.cp || {};
        const runup = trade.rn || {};
        const drawdown = trade.dd || {};
        const entryMs = entry.tm || null;
        const exitMs = exit.tm || null;
        return {
          trade_number: index + 1,
          side: String(entry.c || '').toLowerCase().includes('short') ? 'Short' : 'Long',
          entry_label: entry.c || '',
          exit_label: exit.c || '',
          entry_time_ist: entryMs ? istDateTime(entryMs) : null,
          exit_time_ist: exitMs ? istDateTime(exitMs) : null,
          entry_date_ist: entryMs ? istDate(entryMs) : null,
          exit_date_ist: exitMs ? istDate(exitMs) : null,
          entry_price: entry.p ?? null,
          exit_price: exit.p ?? null,
          quantity: trade.q ?? null,
          net_pnl: profit.v ?? null,
          net_pnl_pct: profit.p ?? null,
          cumulative_pnl: cumulative.v ?? null,
          cumulative_pnl_pct: cumulative.p ?? null,
          favorable_excursion: runup.v ?? null,
          favorable_excursion_pct: runup.p ?? null,
          adverse_excursion: drawdown.v ?? null,
          adverse_excursion_pct: drawdown.p ?? null,
          entry_type: entry.tp || '',
          exit_type: exit.tp || '',
        };
      }
      function numberOrZero(value) {
        return typeof value === 'number' && Number.isFinite(value) ? value : 0;
      }
      function round2(value) {
        return Math.round(value * 100) / 100;
      }
      function copyPlain(value) {
        if (!value || typeof value !== 'object') return {};
        const out = {};
        for (const [key, val] of Object.entries(value)) {
          if (val === null || ['number', 'string', 'boolean'].includes(typeof val)) out[key] = val;
        }
        return out;
      }
    })()
  `;
}

function summarize(payload) {
  const validDays = payload.dates.filter((day) => day.market_date_matches);
  const skippedDays = payload.dates.length - validDays.length;
  const totalTrades = payload.trades.length;
  const netPnl = payload.trades.reduce((sum, trade) => sum + (typeof trade.net_pnl === 'number' ? trade.net_pnl : 0), 0);
  const wins = payload.trades.filter((trade) => typeof trade.net_pnl === 'number' && trade.net_pnl > 0).length;
  const losses = payload.trades.filter((trade) => typeof trade.net_pnl === 'number' && trade.net_pnl < 0).length;
  return {
    calendar_days_checked: payload.dates.length,
    market_days_recorded: validDays.length,
    skipped_nonmatching_days: skippedDays,
    total_trades: totalTrades,
    winning_trades: wins,
    losing_trades: losses,
    net_pnl: Math.round(netPnl * 100) / 100,
  };
}

function daySummaryRow(day) {
  return {
    target_date: day.target_date,
    market_date: day.market_date || '',
    market_date_matches: day.market_date_matches ? 'true' : 'false',
    replay_current_ist: day.replay_current_ist || '',
    report_trade_from_ist: day.report_trade_from_ist || '',
    report_trade_to_ist: day.report_trade_to_ist || '',
    report_backtest_from_ist: day.report_backtest_from_ist || '',
    report_backtest_to_ist: day.report_backtest_to_ist || '',
    daily_trade_count: day.daily_trade_count || 0,
    daily_net_pnl: day.daily_net_pnl || 0,
    total_trades_report: day.performance_all?.totalTrades ?? day.all_trades_count ?? 0,
    net_profit_report: day.performance_all?.netProfit ?? '',
    long_trades_report: day.performance_long?.totalTrades ?? '',
    short_trades_report: day.performance_short?.totalTrades ?? '',
    error: day.error || '',
  };
}

function renderSummary(payload, paths) {
  const s = payload.summary;
  return [
    '# Nifty50 Replay Daily Backtest',
    '',
    `Range: ${payload.start_date} to ${payload.end_date}`,
    `Replay selection: ${payload.replay_time_ist} IST`,
    `Chart: ${payload.preflight?.symbol || ''} ${payload.preflight?.resolution || ''}`,
    `Strategy: ${payload.strategy_name}`,
    '',
    `Calendar days checked: ${s.calendar_days_checked}`,
    `Market days recorded: ${s.market_days_recorded}`,
    `Skipped/nonmatching days: ${s.skipped_nonmatching_days}`,
    `Total trades: ${s.total_trades}`,
    `Winning trades: ${s.winning_trades}`,
    `Losing trades: ${s.losing_trades}`,
    `Net P&L: ${s.net_pnl}`,
    '',
    'Artifacts:',
    `- JSON: ${paths.jsonPath}`,
    `- Trades CSV: ${paths.tradeCsvPath}`,
    `- Daily summary CSV: ${paths.dayCsvPath}`,
  ].join('\n');
}

function writeCsv(filePath, rows) {
  if (!rows.length) {
    writeFileSync(filePath, '');
    return;
  }
  const headers = Array.from(rows.reduce((set, row) => {
    Object.keys(row).forEach((key) => set.add(key));
    return set;
  }, new Set()));
  const lines = [
    headers.join(','),
    ...rows.map((row) => headers.map((header) => csvCell(row[header])).join(',')),
  ];
  writeFileSync(filePath, lines.join('\n') + '\n');
}

function csvCell(value) {
  if (value === null || value === undefined) return '';
  const text = String(value).replace(/"/g, '""');
  return /[",\n]/.test(text) ? `"${text}"` : text;
}
