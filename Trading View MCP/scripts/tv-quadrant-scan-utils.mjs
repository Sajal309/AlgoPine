/**
 * Shared pure utilities for the quadrant scanner and its tests.
 * Imported by tv-quadrant-watchlist-scan.mjs and test-tv-quadrant-scan.mjs.
 */

import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { createHash } from 'node:crypto';

export const QUADRANT_CONFIG = [
  { quadrant: 'Q1', pane: 0, label: 'Min Liq 20, RSI Divergence 1 Min', strategy_keywords: ['rsi', 'divergence', '20', '1m'] },
  { quadrant: 'Q2', pane: 2, label: 'Min Liq 25, RSI Divergence 1 Min', strategy_keywords: ['rsi', 'divergence', '25', '1m'] },
  { quadrant: 'Q3', pane: 1, label: 'Min Liq 20, RSI Divergence 3 Min', strategy_keywords: ['rsi', 'divergence', '20', '3m'] },
  { quadrant: 'Q4', pane: 3, label: 'Min Liq 25, RSI Divergence 3 Min', strategy_keywords: ['rsi', 'divergence', '25', '3m'] },
];

// ─── Strict Certification Constants ───────────────────────────────────────

export const CERTIFICATION_STATUS = {
  CERTIFIED_CLOSED: 'certified_closed',
  CERTIFIED_NO_TRADE: 'certified_no_trade',
  MISSING_REPORT: 'missing_report',
  WRONG_STRATEGY: 'wrong_strategy',
  WRONG_PARAMS: 'wrong_params',
  PANE_NOT_SYNCED: 'pane_not_synced',
  STALE_REPORT_DATA: 'stale_report_data',
  TRADE_TABLE_MISMATCH: 'trade_table_mismatch',
  DATE_MISMATCH: 'date_mismatch',
  MISSING_EOD_EXIT: 'missing_eod_exit',
  EXTRACTION_FAILED: 'extraction_failed',
  UNVERIFIED: 'unverified',
};

export const VERIFICATION_STATUS_FIELDS = [
  'symbol',
  'quadrant',
  'certification_status',
  'failure_reason',
  'strategy_fingerprint',
  'report_hash',
  'table_hash',
  'retry_count',
  'empty_confirm_method',
  'snapshot_reason',
  'snapshot_trade_count',
  'snapshot_filled_order_count',
];

// ─── Hash Utility ─────────────────────────────────────────────────────────

export function hashString(str) {
  if (!str) return '';
  return createHash('sha256').update(str, 'utf8').digest('hex').slice(0, 16);
}

export function hashReportPayload(payload) {
  if (!payload) return '';
  return hashString(JSON.stringify(payload));
}

// ─── Date Helpers ──────────────────────────────────────────────────────────

export function istDate(date) {
  return new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Kolkata',
  }).format(date);
}

export function formatISTTimestamp(unixSeconds) {
  if (!unixSeconds) return '';
  const d = new Date(unixSeconds * 1000);
  return new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Kolkata',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  }).format(d).replace(/, /, ' ');
}

// ─── Unix Time ─────────────────────────────────────────────────────────────

export function normalizeUnixTime(rawTime) {
  if (rawTime === null || rawTime === undefined || Number.isNaN(rawTime)) return rawTime;
  if (rawTime > 10_000_000_000) {
    return rawTime / 1000;
  }
  return rawTime;
}

// ─── Move % ────────────────────────────────────────────────────────────────

export function calculateMovePct(side, entryPrice, exitPrice) {
  if (entryPrice === 0) return 0;
  if (side === 'long') {
    return parseFloat(((exitPrice - entryPrice) / entryPrice * 100).toFixed(4));
  }
  return parseFloat(((entryPrice - exitPrice) / entryPrice * 100).toFixed(4));
}

function parseTradingViewTime(value) {
  const raw = String(value || '').trim();
  if (!raw) return null;
  const parsed = new Date(`${raw} GMT+0530`);
  if (!Number.isNaN(parsed.getTime())) return Math.floor(parsed.getTime() / 1000);
  const isoLike = raw.replace(',', '').replace(' ', 'T');
  const parsedIso = new Date(`${isoLike}+05:30`);
  return Number.isNaN(parsedIso.getTime()) ? null : Math.floor(parsedIso.getTime() / 1000);
}

function parseTableNumber(value) {
  const normalized = String(value || '')
    .replace(/\u2212/g, '-')
    .replace(/,/g, '')
    .replace(/[^\d.+-]/g, '');
  return normalized ? Number(normalized) : 0;
}

function parseTablePercent(value) {
  const n = parseTableNumber(value);
  return Number.isNaN(n) ? null : n;
}

// ─── Event Normalization ────────────────────────────────────────────────────

export function normalizeEvents(rawEvents) {
  const normalized = [];
  for (const e of rawEvents) {
    if (e.label === 'no_events_found') {
      normalized.push({
        time: null,
        price: null,
        side: 'unknown',
        positionSide: 'unknown',
        label: 'no_events_found',
        isEntry: false,
        isExit: false,
        source: e.source || 'unknown',
        raw_event: e,
      });
      continue;
    }

    const label = String(e.label || '');
    const labelLower = label.toLowerCase();

    let side = 'unknown';
    if (labelLower.includes('short')) side = 'short';
    else if (labelLower.includes('long')) side = 'long';
    if (e.side && e.side !== 'unknown') side = e.side;

    let normalizedLabel = label;
    let positionSide = side;

    if (e.preserveLabel || e._preserveLabel) {
      positionSide = e.positionSide || side || 'unknown';
    } else if (labelLower.includes('long exit') || (side === 'long' && e.isExit)) {
      normalizedLabel = 'Long Exit';
      positionSide = 'long';
    } else if (labelLower.includes('short exit') || (side === 'short' && e.isExit)) {
      normalizedLabel = 'Short Exit';
      positionSide = 'short';
    } else if (labelLower.includes('eod exit') || labelLower === 'eod exit') {
      normalizedLabel = 'EOD Exit';
      positionSide = 'unknown';
    } else if (side === 'long' && e.isEntry) {
      normalizedLabel = 'Long';
      positionSide = 'long';
    } else if (side === 'short' && e.isEntry) {
      normalizedLabel = 'Short';
      positionSide = 'short';
    } else if (e.isExit) {
      positionSide = 'unknown';
    }

    normalized.push({
      time: e.time || null,
      price: e.price || null,
      side,
      positionSide,
      label: normalizedLabel,
      isEntry: e.isEntry || false,
      isExit: e.isExit || false,
      source: e.source || 'chart_model',
      movePct: e.movePct || null,
      raw_event: e,
    });
  }
  return normalized;
}

// ─── Trade Pairing ──────────────────────────────────────────────────────────

function dateInRange(dateStr, startDate, endDate) {
  if (!dateStr) return false;
  if (startDate && dateStr < startDate) return false;
  if (endDate && dateStr > endDate) return false;
  return true;
}

function unwrapRawEvent(raw) {
  let current = raw;
  for (let i = 0; i < 3; i += 1) {
    if (!current || typeof current !== 'object') return current;
    if (!('raw_event' in current)) return current;
    const nested = current.raw_event;
    if (!nested) return current;
    if (typeof nested === 'string') {
      try {
        current = JSON.parse(nested);
      } catch {
        return current;
      }
    } else if (typeof nested === 'object') {
      current = nested;
    } else {
      return current;
    }
  }
  return current;
}

function tradeIdentity(event) {
  const raw = unwrapRawEvent(event?.raw_event || event);
  if (!raw || typeof raw !== 'object') return '';
  if (raw._sourceHash) return `source:${raw._sourceHash}`;
  const ctx = raw._tradeContext || {};
  const tradeNumber = ctx.tradeNumber ?? raw.tradeNumber ?? raw.tn;
  const studyName = ctx.strategyName || raw.studyName || raw.strategyName || '';
  if (tradeNumber !== undefined && tradeNumber !== null && tradeNumber !== '') {
    return `trade:${studyName}:${tradeNumber}`;
  }
  return '';
}

function eventInTargetRange(entry, exit, targetDate, targetEndDate) {
  const entryDateIST = istDate(new Date(entry.time * 1000));
  const exitDateIST = istDate(new Date(exit.time * 1000));
  return targetEndDate
    ? (dateInRange(entryDateIST, targetDate, targetEndDate) && dateInRange(exitDateIST, targetDate, targetEndDate))
    : (!targetDate || (entryDateIST === targetDate && exitDateIST === targetDate));
}

function exitMatchesEntrySide(exit, entry) {
  return exit.positionSide === entry.positionSide ||
    exit.positionSide === 'unknown' ||
    (exit.positionSide === 'long' && entry.positionSide === 'long') ||
    (exit.positionSide === 'short' && entry.positionSide === 'short');
}

export function pairTrades(events, targetDate, targetEndDate = null) {
  const entries = events
    .filter((e) => e.isEntry && e.time && e.price)
    .map((e) => ({ ...e, time: normalizeUnixTime(e.time) }));

  const exits = events
    .filter((e) => e.isExit && e.time && e.price)
    .map((e) => ({ ...e, time: normalizeUnixTime(e.time) }));

  entries.sort((a, b) => a.time - b.time);
  exits.sort((a, b) => a.time - b.time);

  const paired = [];
  const pairedEntryIndices = new Set();
  const usedExits = new Set();
  const exitsByIdentity = new Map();

  for (let j = 0; j < exits.length; j += 1) {
    const identity = tradeIdentity(exits[j]);
    if (!identity) continue;
    if (!exitsByIdentity.has(identity)) exitsByIdentity.set(identity, []);
    exitsByIdentity.get(identity).push(j);
  }

  for (let i = 0; i < entries.length; i += 1) {
    const entry = entries[i];
    const identity = tradeIdentity(entry);
    if (!identity) continue;
    const candidates = exitsByIdentity.get(identity) || [];
    for (const j of candidates) {
      if (usedExits.has(j)) continue;
      const exit = exits[j];
      if (exit.time < entry.time) continue;
      if (!exitMatchesEntrySide(exit, entry)) continue;
      usedExits.add(j);
      if (eventInTargetRange(entry, exit, targetDate, targetEndDate)) {
        paired.push({
          entry,
          exit,
          movePct: entry.movePct || calculateMovePct(entry.positionSide, entry.price, exit.price),
        });
        pairedEntryIndices.add(i);
      }
      break;
    }
  }

  for (let i = 0; i < entries.length; i += 1) {
    if (pairedEntryIndices.has(i)) continue;
    const entry = entries[i];
    for (let j = 0; j < exits.length; j += 1) {
      if (usedExits.has(j)) continue;
      const exit = exits[j];
      if (exit.time < entry.time) continue;
      if (!exitMatchesEntrySide(exit, entry)) continue;

      usedExits.add(j);
      if (eventInTargetRange(entry, exit, targetDate, targetEndDate)) {
        paired.push({
          entry,
          exit,
          movePct: entry.movePct || calculateMovePct(entry.positionSide, entry.price, exit.price),
        });
        pairedEntryIndices.add(i);
      }
      break;
    }
  }

  const openEntries = [];
  for (let i = 0; i < entries.length; i += 1) {
    if (!pairedEntryIndices.has(i)) {
      const entryDateIST = istDate(new Date(entries[i].time * 1000));
      const inTargetRange = targetEndDate ? dateInRange(entryDateIST, targetDate, targetEndDate) : entryDateIST === targetDate;
      if (inTargetRange) {
        openEntries.push({ entry: entries[i], exit: null, movePct: null });
      }
    }
  }

  return { paired, openEntries };
}

// ─── Win/Loss Classification ────────────────────────────────────────────────

export function classifyWinLoss(netPnlInr, netPnlPct, movePct) {
  // Prefer INR P&L for classification
  if (netPnlInr != null && !Number.isNaN(Number(netPnlInr))) {
    const v = Number(netPnlInr);
    if (v > 0) return 'win';
    if (v < 0) return 'loss';
    return 'breakeven';
  }
  // Fall back to net_pnl_pct
  if (netPnlPct != null && !Number.isNaN(Number(netPnlPct))) {
    const v = Number(netPnlPct);
    if (v > 0) return 'win';
    if (v < 0) return 'loss';
    return 'breakeven';
  }
  // Last resort: move_pct
  if (movePct != null && !Number.isNaN(Number(movePct))) {
    const v = Number(movePct);
    if (v > 0) return 'win';
    if (v < 0) return 'loss';
    return 'breakeven';
  }
  return '';
}

// ─── Data Quality Helpers ───────────────────────────────────────────────────

export function safeFloat(v, fallback) {
  if (v === null || v === undefined) return fallback;
  const n = Number(v);
  return Number.isNaN(n) ? fallback : n;
}

export function hasRealNetPnlInr(netPnlInr) {
  return netPnlInr !== null && netPnlInr !== undefined && !Number.isNaN(Number(netPnlInr)) && netPnlInr !== '';
}

export function hasMfeMaeData(mfeInr, maeInr) {
  const hasMfe = mfeInr !== null && mfeInr !== undefined && !Number.isNaN(Number(mfeInr));
  const hasMae = maeInr !== null && maeInr !== undefined && !Number.isNaN(Number(maeInr));
  return hasMfe || hasMae;
}

export const TRADE_CSV_FIELDS = [
  'symbol',
  'quadrant',
  'strategy_name',
  'trade_number',
  'side',
  'entry_time',
  'exit_time',
  'duration_minutes',
  'entry_price',
  'exit_price',
  'size',
  'notional',
  'net_pnl_inr',
  'net_pnl_pct',
  'cumulative_pnl_inr',
  'cumulative_pnl_pct',
  'favorable_excursion_inr',
  'favorable_excursion_pct',
  'adverse_excursion_inr',
  'adverse_excursion_pct',
  'mfe_capture_pct',
  'pnl_to_mae',
  'win_loss',
  'move_pct',
  'entry_label',
  'exit_label',
  'exit_type',
  'pnl_source',
  'has_net_pnl_inr',
  'has_mfe_mae',
  'extraction_warning',
];

export const OPEN_TRADE_CSV_FIELDS = [
  'symbol',
  'quadrant',
  'entry_time',
  'entry_price',
  'side',
  'entry_label',
];

export const STATUS_CSV_FIELDS = [
  'symbol',
  'quadrant',
  'status',
  'closed_trades',
  'open_trades',
  'screenshot',
  'error',
  'reason',
  'certification_status',
  'failure_reason',
];

export function normalizeTradeOutputRow(row) {
  const netPnlInr = row.net_pnl_inr ?? null;
  const netPnlPct = row.net_pnl_pct ?? null;
  const mfeInr = row.favorable_excursion_inr ?? null;
  const maeInr = row.adverse_excursion_inr ?? null;
  const movePct = row.move_pct ?? null;
  const normalizeBool = (value, fallback) => {
    if (value === null || value === undefined || value === '') return fallback;
    if (typeof value === 'boolean') return value;
    return ['true', '1', '1.0', 'yes'].includes(String(value).toLowerCase());
  };
  const hasNetPnl = normalizeBool(row.has_net_pnl_inr, hasRealNetPnlInr(netPnlInr));
  const hasMfeMae = normalizeBool(row.has_mfe_mae, hasMfeMaeData(mfeInr, maeInr));
  const winLoss = row.win_loss || classifyWinLoss(netPnlInr, netPnlPct, movePct);
  const pnlSource = row.pnl_source || (hasNetPnl ? '_reportData' : 'price_move');

  return {
    ...row,
    strategy_name: row.strategy_name ?? '',
    trade_number: row.trade_number ?? '',
    duration_minutes: row.duration_minutes ?? '',
    size: row.size ?? '',
    notional: row.notional ?? '',
    net_pnl_inr: hasNetPnl ? netPnlInr : null,
    net_pnl_pct: netPnlPct,
    cumulative_pnl_inr: row.cumulative_pnl_inr ?? '',
    cumulative_pnl_pct: row.cumulative_pnl_pct ?? '',
    favorable_excursion_inr: mfeInr,
    favorable_excursion_pct: row.favorable_excursion_pct ?? '',
    adverse_excursion_inr: maeInr,
    adverse_excursion_pct: row.adverse_excursion_pct ?? '',
    mfe_capture_pct: row.mfe_capture_pct ?? '',
    pnl_to_mae: row.pnl_to_mae ?? '',
    win_loss: winLoss,
    exit_type: row.exit_type ?? '',
    pnl_source: pnlSource,
    has_net_pnl_inr: hasNetPnl,
    has_mfe_mae: hasMfeMae,
    extraction_warning: row.extraction_warning ?? '',
  };
}

// ─── Trade Row Builder ──────────────────────────────────────────────────────

export function buildTradeRow({ symbol, quadrant, pairedTrade, strategyName, extractionMeta }) {
  const entryEv = pairedTrade.entry || {};
  const exitEv = pairedTrade.exit || {};
  const ctx = (entryEv.raw_event && typeof entryEv.raw_event === 'object')
    ? (entryEv.raw_event._tradeContext || {}) : {};

  // Merge sources: list-of-trades INR fallback takes precedence.
  const fromList = {
    size: pairedTrade.size, notional: pairedTrade.notional,
    netPnlInr: pairedTrade.netPnlInr, netPnlPct: pairedTrade.netPnlPct,
    cumulativePnlInr: pairedTrade.cumulativePnlInr, cumulativePnlPct: pairedTrade.cumulativePnlPct,
  };

  const netPnlInr = fromList.netPnlInr ?? ctx.netPnlInr ?? null;
  const netPnlPct = fromList.netPnlPct ?? ctx.netPnlPct ?? null;
  const mfeInr = fromList.mfeInr ?? ctx.mfe ?? null;
  const mfePct = fromList.mfePct ?? ctx.mfePct ?? null;
  const maeInr = fromList.maeInr ?? ctx.mae ?? null;
  const maePct = fromList.maePct ?? ctx.maePct ?? null;
  const size = fromList.size ?? ctx.size ?? null;
  const notional = fromList.notional ?? ctx.notional ?? '';
  const cumulativePnlInr = fromList.cumulativePnlInr ?? ctx.cumulativePnlInr ?? null;
  const cumulativePnlPct = fromList.cumulativePnlPct ?? ctx.cumulativePnlPct ?? null;

  const entryTime = entryEv.time;
  const exitTime = exitEv.time;
  const durationMinutes = entryTime && exitTime
    ? parseFloat(((exitTime - entryTime) / 60).toFixed(2)) : null;

  const movePct = pairedTrade.movePct ?? null;

  const _hasNetPnl = hasRealNetPnlInr(netPnlInr);
  const _hasMfe = hasMfeMaeData(mfeInr, maeInr);

  const mfeCapturePct = (_hasNetPnl && mfeInr != null && mfeInr !== 0)
    ? parseFloat((netPnlInr / mfeInr * 100).toFixed(2)) : null;
  const pnlToMae = (_hasNetPnl && maeInr != null && maeInr !== 0)
    ? parseFloat((netPnlInr / Math.abs(maeInr)).toFixed(4)) : null;

  const winLoss = classifyWinLoss(netPnlInr, netPnlPct, movePct);

  // Data quality columns
  const ctxPnlSource = ctx.pnlSource || (entryEv.source === 'list_of_trades' ? 'list_of_trades' : '_reportData');
  const pnlSource = fromList.netPnlInr != null ? 'list_of_trades'
    : (ctx.netPnlInr != null ? ctxPnlSource : 'price_move');

  const warnings = [];
  if (!_hasNetPnl && winLoss) warnings.push('no_inr_pnl');
  if (extractionMeta?.listFallbackFailed) warnings.push('list_fallback_failed');
  if (extractionMeta?.partialMatch) warnings.push('list_partial_match');

  const exitLabel = exitEv.label || '';

  // Classify exit type: eod or trailing_sl
  const EOD_EXIT_LABELS = new Set(['EOD Exit', 'EOD EXIT', 'eod exit']);
  const TRAILING_SL_LABELS = new Set(['Long Exit', 'Short Exit', 'LONG EXIT', 'SHORT EXIT', 'Initial SL', 'INITIAL SL', 'Trailing SL', 'TRAILING SL']);
  let exitType = '';
  if (EOD_EXIT_LABELS.has(exitLabel.trim())) exitType = 'eod';
  else if (TRAILING_SL_LABELS.has(exitLabel.trim())) exitType = 'trailing_sl';

  return {
    symbol,
    quadrant,
    strategy_name: ctx.strategyName || strategyName || '',
    trade_number: ctx.tradeNumber ?? '',
    side: entryEv.side || 'unknown',
    entry_time: formatISTTimestamp(entryTime) || '',
    exit_time: formatISTTimestamp(exitTime) || '',
    duration_minutes: durationMinutes,
    entry_price: entryEv.price ?? 0,
    exit_price: exitEv.price ?? 0,
    size: size,
    notional: notional,
    net_pnl_inr: _hasNetPnl ? netPnlInr : null,
    net_pnl_pct: netPnlPct,
    cumulative_pnl_inr: cumulativePnlInr,
    cumulative_pnl_pct: cumulativePnlPct,
    favorable_excursion_inr: mfeInr,
    favorable_excursion_pct: mfePct,
    adverse_excursion_inr: maeInr,
    adverse_excursion_pct: maePct,
    mfe_capture_pct: mfeCapturePct,
    pnl_to_mae: pnlToMae,
    win_loss: winLoss,
    move_pct: movePct,
    entry_label: entryEv.label || '',
    exit_label: exitLabel,
    exit_type: exitType,
    pnl_source: pnlSource,
    has_net_pnl_inr: _hasNetPnl,
    has_mfe_mae: _hasMfe,
    extraction_warning: warnings.length ? warnings.join(';') : '',
  };
}

// ─── Status Row Builder ─────────────────────────────────────────────────────

export function buildStatusRow(result) {
  // Strict status classification:
  // - 'certified_closed': valid report, paired trades exist, EOD exit verified
  // - 'certified_no_trade': valid report, zero trades/orders, stable empty state
  // - 'missing_report': no _reportData found on any data source
  // - 'wrong_strategy' / 'wrong_params': strategy identity mismatch
  // - 'pane_not_synced': pane didn't reach ready state
  // - 'stale_report_data': symbol mismatch in report
  // - 'trade_table_mismatch': List of trades doesn't reconcile
  // - 'date_mismatch': report date range doesn't match target
  // - 'missing_eod_exit': entry without a matching EOD exit
  // - 'extraction_failed': CDP or other extraction error
  // - 'unverified': catch-all for anything not certified

  let status;
  if (result.needsManualReview) {
    const r = result.reason || result.error || '';
    if (r === 'no_report_data' || r === 'missing_strategy') {
      status = 'missing_report';
    } else if (r === 'wrong_strategy') {
      status = 'wrong_strategy';
    } else if (r === 'wrong_params') {
      status = 'wrong_params';
    } else if (r === 'pane_not_synced') {
      status = 'pane_not_synced';
    } else if (r === 'stale_report_data') {
      status = 'stale_report_data';
    } else if (r === 'trade_table_mismatch') {
      status = 'trade_table_mismatch';
    } else if (r === 'date_mismatch') {
      status = 'date_mismatch';
    } else if (r === 'missing_eod_exit') {
      status = 'missing_eod_exit';
    } else if (r === 'extraction_failed' || r === 'cdp_disconnect') {
      status = 'extraction_failed';
    } else {
      status = 'unverified';
    }
  } else if (result.certifiedNoTrade && result._strategyFingerprint && result._reportHash && result._repeatedReadEmpty) {
    status = 'certified_no_trade';
  } else if (result.trades?.length && result.certifiedClosed && result._strategyFingerprint && result._reportHash) {
    const missingExits = result.trades.filter((t) => !t.exit_time);
    status = missingExits.length > 0 ? 'missing_eod_exit' : 'certified_closed';
  } else if (result.noEvents || result.certifiedNoTrade) {
    status = 'unverified';
  } else if (result.trades?.length) {
    status = 'unverified';
  } else if (result.openTrades?.length) {
    status = 'missing_eod_exit';
  } else {
    status = 'unverified';
  }

  return {
    symbol: result.symbol,
    quadrant: result.quadrant,
    status,
    closed_trades: result.trades?.length || 0,
    open_trades: result.openTrades?.length || 0,
    screenshot: result.screenshot || '',
    error: result.error || '',
    reason: result.reason || '',
  };
}

// ─── Raw Report Payload Builder ─────────────────────────────────────────────

export function buildRawReportPayload({ symbol, quadrant, pane, strategyName, extractionResult, extractionMeta }) {
  const reportPayloads = extractionResult?.rawReportPayloads || [];
  const trades = reportPayloads.flatMap((payload) => payload.trades || []);
  const filledOrders = reportPayloads.flatMap((payload) => payload.filledOrders || []);

  return {
    symbol,
    quadrant,
    pane,
    strategy_name: strategyName || '',
    extraction_status: extractionResult?.error || 'ok',
    extraction_detail: extractionResult?.detail || extractionResult?.error || '',
    has_mfe_mae: extractionResult?.hasMfeMae || false,
    trade_count: extractionResult?.events?.filter((e) => e.isEntry && e.label !== 'no_events_found').length || 0,
    filled_order_count: extractionResult?.events?.filter((e) => e.source === 'filledOrders').length || 0,
    trades,
    filledOrders,
    report_payloads: reportPayloads,
    extracted_at: new Date().toISOString(),
    ...(extractionMeta || {}),
  };
}

// ─── List-of-Trades Parsing ─────────────────────────────────────────────────

export function parseTradeTableText(text) {
  const lines = text
    .replace(/\u202f/g, ' ')
    .replace(/\u00a0/g, ' ')
    .split('\n')
    .map((line) => line.replace(/\t/g, '').trim())
    .filter(Boolean);

  const startIndex = lines.findIndex((line) => /^\d+\s*(Long|Short)$/i.test(line));
  if (startIndex < 0) return [];

  const trades = [];
  let i = startIndex;
  while (i < lines.length) {
    const firstToken = lines[i];
    const tradeMatch = /^(\d+)\s*(Long|Short)$/i.exec(firstToken);
    if (!tradeMatch) { i += 1; continue; }

    const chunk = lines.slice(i, i + 25);
    if (chunk.length < 25) break;

    const side = tradeMatch[2].toLowerCase() === 'long' ? 'Long' : 'Short';

    trades.push({
      tradeNumber: Number(tradeMatch[1]),
      side,
      exitTimeLocal: chunk[3],
      entryTimeLocal: chunk[4],
      entryTimestamp: parseTradingViewTime(chunk[4]),
      exitTimestamp: parseTradingViewTime(chunk[3]),
      exitSignal: chunk[5],
      entrySignal: chunk[6],
      exitPrice: parseTableNumber(chunk[7]),
      entryPrice: parseTableNumber(chunk[9]),
      size: parseTableNumber(chunk[11]),
      notional: chunk[12],
      netPnl: parseTableNumber(chunk[13]),
      netPnlPct: chunk[15],
      favorableExcursion: parseTableNumber(chunk[16]),
      favorableExcursionPct: chunk[18],
      adverseExcursion: parseTableNumber(chunk[19]),
      adverseExcursionPct: chunk[21],
      cumulativePnl: parseTableNumber(chunk[22]),
      cumulativePnlPct: chunk[24],
    });

    i += 25;
  }

  return trades;
}

export function listTradesToEvents(listTrades, strategyName = '') {
  const events = [];
  for (const trade of listTrades || []) {
    const entryTime = Number(trade.entryTimestamp || 0);
    const exitTime = Number(trade.exitTimestamp || 0);
    const entryPrice = Number(trade.entryPrice || 0);
    const exitPrice = Number(trade.exitPrice || 0);
    if (!entryTime || !exitTime || !entryPrice || !exitPrice) continue;

    const side = String(trade.side || '').toLowerCase() === 'short' ? 'short' : 'long';
    const tradeNumber = trade.tradeNumber ?? '';
    const sourceHash = `${strategyName || 'strategy'}_list_${tradeNumber}_${entryTime}_${exitTime}`;
    const movePct = calculateMovePct(side, entryPrice, exitPrice);
    const ctx = {
      tradeNumber,
      side,
      netPnlInr: trade.netPnl,
      netPnlPct: parseTablePercent(trade.netPnlPct),
      mfe: trade.favorableExcursion,
      mfePct: parseTablePercent(trade.favorableExcursionPct),
      mae: trade.adverseExcursion,
      maePct: parseTablePercent(trade.adverseExcursionPct),
      size: trade.size,
      notional: trade.notional || '',
      cumulativePnlInr: trade.cumulativePnl,
      cumulativePnlPct: parseTablePercent(trade.cumulativePnlPct),
      strategyName,
      hasMfeMae: true,
      pnlSource: 'list_of_trades',
    };

    events.push({
      time: entryTime,
      price: entryPrice,
      side,
      label: trade.entrySignal || (side === 'long' ? 'Entry Candle Long' : 'Entry Candle Short'),
      isEntry: true,
      isExit: false,
      source: 'list_of_trades',
      positionSide: side,
      preserveLabel: true,
      studyName: strategyName,
      movePct,
      _sourceHash: sourceHash,
      _tradeContext: ctx,
    });
    events.push({
      time: exitTime,
      price: exitPrice,
      side,
      label: trade.exitSignal || '',
      isEntry: false,
      isExit: true,
      source: 'list_of_trades',
      positionSide: side,
      preserveLabel: true,
      studyName: strategyName,
      movePct,
      _sourceHash: sourceHash,
      _tradeContext: ctx,
    });
  }
  return events;
}

export function mergeListOfTradesMFE(pairedTrades, listTrades) {
  if (!listTrades || !listTrades.length) return { paired: pairedTrades, matched: 0, total: pairedTrades.length };
  if (!pairedTrades || !pairedTrades.length) return { paired: pairedTrades, matched: 0, total: 0 };

  let matched = 0;
  const usedListRows = new Set();

  const realNumber = (value) => value !== null && value !== undefined && !Number.isNaN(Number(value));
  const tradeNumberForPair = (pair) => {
    const ctx = (pair.entry?.raw_event && typeof pair.entry.raw_event === 'object')
      ? (pair.entry.raw_event._tradeContext || {}) : {};
    const n = pair.tradeNumber ?? pair.tn ?? ctx.tradeNumber ?? pair.entry?.tradeNumber ?? pair.entry?.tn;
    return realNumber(n) ? Number(n) : null;
  };
  const priceMatches = (actual, expected) => {
    if (!realNumber(actual) || !realNumber(expected)) return false;
    const tolerance = Math.max(0.05, Math.abs(Number(expected)) * 0.0005);
    return Math.abs(Number(actual) - Number(expected)) <= tolerance;
  };
  const timeMatches = (actual, expected, toleranceSeconds = 120) => (
    realNumber(actual) && realNumber(expected) && Math.abs(Number(actual) - Number(expected)) <= toleranceSeconds
  );

  for (const pair of pairedTrades) {
    const entryTime = Math.floor(pair.entry?.time || 0);
    const exitTime = Math.floor(pair.exit?.time || 0);
    const entryPrice = pair.entry?.price ?? 0;
    const exitPrice = pair.exit?.price ?? 0;
    const side = (pair.entry?.side || pair.entry?.positionSide || '').toLowerCase();
    const tradeNumber = tradeNumberForPair(pair);

    let matchIndex = listTrades.findIndex((lt, index) => {
      if (usedListRows.has(index)) return false;
      return tradeNumber !== null && Number(lt.tradeNumber) === tradeNumber;
    });

    if (matchIndex < 0) {
      matchIndex = listTrades.findIndex((lt, index) => {
        if (usedListRows.has(index)) return false;
        const ltSide = (lt.side || '').toLowerCase();
        const ltEntryTime = lt.entryTimestamp || 0;
        const ltExitTime = lt.exitTimestamp || 0;
        const ltEntryPrice = lt.entryPrice || 0;
        const ltExitPrice = lt.exitPrice || 0;

        const timeMatch = timeMatches(ltEntryTime, entryTime) && timeMatches(ltExitTime, exitTime);
        const sideMatch = ltSide === side || side === 'unknown' || side === '';
        const priceMatch = priceMatches(ltEntryPrice, entryPrice) && priceMatches(ltExitPrice, exitPrice);

        return timeMatch && sideMatch && priceMatch;
      });
    }

    if (matchIndex < 0) {
      matchIndex = listTrades.findIndex((lt, index) => {
        if (usedListRows.has(index)) return false;
        const ltSide = (lt.side || '').toLowerCase();
        const ltEntryTime = lt.entryTimestamp || 0;
        const ltExitTime = lt.exitTimestamp || 0;
        const ltEntryPrice = lt.entryPrice || 0;
        const ltExitPrice = lt.exitPrice || 0;

        const sideMatch = ltSide === side || side === 'unknown' || side === '';
        const priceMatch = priceMatches(ltEntryPrice, entryPrice) && priceMatches(ltExitPrice, exitPrice);
        const sameEntryDay = realNumber(ltEntryTime) && realNumber(entryTime)
          && Math.abs(ltEntryTime - entryTime) <= 36 * 60 * 60;
        const sameExitDay = realNumber(ltExitTime) && realNumber(exitTime)
          && Math.abs(ltExitTime - exitTime) <= 36 * 60 * 60;

        return sideMatch && priceMatch && sameEntryDay && sameExitDay;
      });
    }

    if (matchIndex >= 0) {
      const match = listTrades[matchIndex];
      usedListRows.add(matchIndex);
      matched += 1;
      pair.size = realNumber(match.size) ? Number(match.size) : null;
      pair.notional = match.notional || '';
      pair.netPnlInr = realNumber(match.netPnl) ? Number(match.netPnl) : null;
      pair.netPnlPct = realNumber(parseFloat(match.netPnlPct)) ? parseFloat(match.netPnlPct) : null;
      pair.cumulativePnlInr = realNumber(match.cumulativePnl) ? Number(match.cumulativePnl) : null;
      pair.cumulativePnlPct = realNumber(parseFloat(match.cumulativePnlPct)) ? parseFloat(match.cumulativePnlPct) : null;
    }
  }

  return { paired: pairedTrades, matched, total: pairedTrades.length };
}

// ─── CSV I/O ────────────────────────────────────────────────────────────────

export function writeCsv(filePath, rows, preferredHeaders = null) {
  if (rows.length === 0) {
    writeFileSync(filePath, preferredHeaders?.length ? `${preferredHeaders.join(',')}\n` : '');
    return;
  }
  const dynamicHeaders = Array.from(
    rows.reduce((set, row) => {
      for (const key of Object.keys(row)) set.add(key);
      return set;
    }, new Set()),
  );
  const headers = preferredHeaders?.length
    ? [...preferredHeaders, ...dynamicHeaders.filter((h) => !preferredHeaders.includes(h))]
    : dynamicHeaders;
  const csv = [
    headers.join(','),
    ...rows.map((row) => {
      return headers
        .map((h) => {
          const value = row[h] ?? '';
          const text = String(value).replace(/"/g, '""');
          return /[",\n]/.test(text) ? `"${text}"` : text;
        })
        .join(',');
    }),
  ].join('\n');
  writeFileSync(filePath, csv + '\n');
}

export function readJson(filePath, fallback) {
  if (!existsSync(filePath)) return fallback;
  return JSON.parse(readFileSync(filePath, 'utf8'));
}

// ─── Output Rebuilder ───────────────────────────────────────────────────────

export function buildOutputsFromResults(runDir, allResults) {
  const allRawEvents = [];
  const allTradesRows = [];
  const allOpenTradesRows = [];
  const allStatusRows = [];

  for (const result of allResults) {
    if (result.rawEvents) {
      for (const re of result.rawEvents) {
        allRawEvents.push(re);
      }
    }

    if (result.trades) {
      for (const t of result.trades) {
        allTradesRows.push(normalizeTradeOutputRow(t));
      }
    }

    if (result.openTrades) {
      for (const ot of result.openTrades) {
        allOpenTradesRows.push(ot);
      }
    }

    const statusRow = buildStatusRow(result);
    statusRow.certification_status = result.certificationStatus || '';
    statusRow.failure_reason = result.failureReason || '';
    allStatusRows.push(statusRow);
  }

  writeFileSync(join(runDir, 'raw_chart_events.jsonl'),
    allRawEvents.map((e) => JSON.stringify(e)).join('\n') + '\n');
  writeCsv(join(runDir, 'trades.csv'), allTradesRows, TRADE_CSV_FIELDS);
  writeCsv(join(runDir, 'open_trades.csv'), allOpenTradesRows, OPEN_TRADE_CSV_FIELDS);
  writeCsv(join(runDir, 'symbol_quadrant_status.csv'), allStatusRows, STATUS_CSV_FIELDS);

  return { trades: allTradesRows, openTrades: allOpenTradesRows, status: allStatusRows };
}

// ─── Summary Builder ────────────────────────────────────────────────────────

export function buildSummary({ targetDate, watchlist, symbols, runDir, allResults, failures, scanHealth, paneConfig = QUADRANT_CONFIG }) {
  const lines = [];
  lines.push('# Quadrant Watchlist Scan Summary');
  lines.push('');
  lines.push(`- **Date:** ${targetDate}`);
  lines.push(`- **Watchlist:** ${watchlist || 'N/A'}`);
  lines.push(`- **Symbols scanned:** ${symbols.length}`);
  lines.push(`- **Run directory:** ${runDir}`);

  if (scanHealth) {
    lines.push('');
    lines.push('## Scan Health');
    lines.push(`- **Stop reason:** ${scanHealth.stopReason || 'completed'}`);
    lines.push(`- **CDP reconnects:** ${scanHealth.cdpReconnects || 0}`);
    lines.push(`- **Stale data retries:** ${scanHealth.staleRetries || 0}`);
    lines.push(`- **Manual review panes:** ${scanHealth.manualReviewPanes || 0}`);
  }

  const totals = {};
  for (const q of paneConfig) {
    totals[q.quadrant] = { closed: 0, closedEod: 0, closedTrailingSl: 0, open: 0, noTrade: 0, missingReport: 0, manualReview: 0, unverified: 0, positive: 0, negative: 0, moves: [] };
  }

  // Strict: only count certified results; unverified quadrants excluded from no-trade totals
  const UNVERIFIED_STATUSES = new Set([
    'unverified', 'missing_report', 'wrong_strategy', 'wrong_params',
    'pane_not_synced', 'stale_report_data', 'trade_table_mismatch',
    'date_mismatch', 'missing_eod_exit', 'extraction_failed',
    'needs_manual_review',
  ]);

  for (const r of allResults) {
    const t = totals[r.quadrant];
    if (!t) continue;
    t.closed += r.closedTrades || 0;

    const status = buildStatusRow(r).status;
    const isUnverified = UNVERIFIED_STATUSES.has(status);

    if (isUnverified) {
      t.unverified += 1;
      if (status === 'missing_report') t.missingReport += 1;
      if (status === 'missing_eod_exit') t.open += r.openTrades?.length || 0;
      if (status === 'needs_manual_review') t.manualReview += 1;
    } else if (status === 'certified_no_trade' || status === 'no_trade') {
      t.noTrade += 1;
    }

    if (r.trades) {
      for (const trade of r.trades) {
        const mv = trade.move_pct ?? trade.movePct ?? 0;
        t.moves.push(mv);
        if (mv > 0) t.positive += 1;
        else if (mv < 0) t.negative += 1;
        if (trade.exit_type === 'eod') t.closedEod += 1;
        else if (trade.exit_type === 'trailing_sl') t.closedTrailingSl += 1;
      }
    }
  }

  lines.push('');
  lines.push('## Quadrant Totals');
  lines.push('');
  lines.push('| Quadrant | Label | Certified Closed | EOD | Trailing-SL | Certified No-Trade | Unverified | Pos | Neg | Avg Move% |');
  lines.push('|----------|-------|-----------------|-----|-------------|-------------------|------------|-----|-----|-----------|');

  for (const q of paneConfig) {
    const t = totals[q.quadrant];
    const avg = t.moves.length ? (t.moves.reduce((a, b) => a + b, 0) / t.moves.length) : 0;
    const certifiedClosed = t.closed;
    const certifiedNoTrade = t.noTrade;
    lines.push(`| ${q.quadrant} | ${q.label} | ${certifiedClosed} | ${t.closedEod} | ${t.closedTrailingSl} | ${certifiedNoTrade} | ${t.unverified} | ${t.positive} | ${t.negative} | ${avg.toFixed(4)}% |`);
  }

  lines.push('');
  lines.push('## Per-Symbol Results');
  lines.push('');

  const uniqueSymbols = [...new Set(allResults.map((r) => r.symbol))].sort();
  for (const sym of uniqueSymbols) {
    const symResults = allResults.filter((x) => x.symbol === sym);
    const certifiedCount = symResults.filter((r) => {
      const s = buildStatusRow(r).status;
      return s === 'certified_closed' || s === 'certified_no_trade' || s === 'closed_trades' || s === 'no_trade';
    }).length;
    const failCount = symResults.filter((r) => {
      const s = buildStatusRow(r).status;
      return UNVERIFIED_STATUSES.has(s);
    }).length;
    const expectedPaneCount = paneConfig.length;
    const statusIcon = failCount === expectedPaneCount ? 'X' : failCount > 0 ? '~' : certifiedCount === expectedPaneCount ? 'OK' : certifiedCount > 0 ? '~' : '?';
    lines.push(`### ${sym} ${statusIcon}`);

    for (const r of symResults) {
      const s = buildStatusRow(r).status;
      if (UNVERIFIED_STATUSES.has(s)) {
        lines.push(`- **${r.quadrant}:** UNVERIFIED (${r.error || r.reason || s})`);
      } else if (s === 'certified_no_trade' || r.noEvents) {
        lines.push(`- **${r.quadrant}:** certified no trade`);
      } else if (r.trades?.length) {
        lines.push(`- **${r.quadrant}:** ${r.trades.length} closed`);
        for (const t of r.trades) {
          lines.push(`  - ${t.symbol} ${t.entry_time || ''} -> ${t.exit_time || ''} | move: ${t.move_pct || t.movePct}% | ${t.entry_price} -> ${t.exit_price} | ${t.exit_type || ''} ${t.exit_label ? '(' + t.exit_label + ')' : ''}`);
        }
      } else if (r.openTrades?.length) {
        lines.push(`- **${r.quadrant}:** ${r.openTrades.length} unpaired (missing EOD exit)`);
      } else {
        lines.push(`- **${r.quadrant}:** unverified`);
      }
    }
  }

  if (failures.length) {
    lines.push('');
    lines.push('## Failures');
    for (const f of failures) {
      lines.push(`- ${f.symbol}/${f.quadrant}: ${f.error}${f.retryCount ? ` (retries: ${f.retryCount})` : ''}`);
    }
  }

  return lines.join('\n');
}

// ─── Strict Certification ─────────────────────────────────────────────────

export function certifyQuadrantResult({ result, strategyName, expectedParams, repeatedReadEmpty }) {
  const status = buildStatusRow(result).status;

  // Already classified as missing_report, wrong_strategy, etc. by buildStatusRow
  if (result.needsManualReview) {
    return {
      certified: false,
      status: status,
      reason: result.reason || result.error || '',
    };
  }

  // Open/unpaired entries → missing_eod_exit
  if (result.openTrades?.length > 0) {
    return {
      certified: false,
      status: 'missing_eod_exit',
      reason: `${result.openTrades.length} unpaired entry(s) without matching EOD exit`,
    };
  }

  // Certified no-trade: valid report, zero trades, zero filled orders, stable empty
  // Must have certification metadata (fingerprint + report hash + confirmed repeat read)
  if (result.noEvents || status === 'certified_no_trade' || status === 'no_trade') {
    const emptyStable = repeatedReadEmpty === true;
    const hasMetadata = !!(result._strategyFingerprint && result._reportHash);
    if (!emptyStable) {
      return {
        certified: false,
        status: 'unverified',
        reason: 'empty state not confirmed across repeated reads',
      };
    }
    if (!hasMetadata) {
      return {
        certified: false,
        status: 'unverified',
        reason: 'missing certification metadata (fingerprint/report hash)',
      };
    }
    return {
      certified: true,
      status: 'certified_no_trade',
      reason: '',
    };
  }

  // Certified closed: trades exist with proper pairings and certification metadata
  if (result.trades?.length > 0) {
    // Verify all trades have exit times BEFORE checking certifiedClosed
    const tradesWithoutExit = result.trades.filter((t) => !t.exit_time);
    if (tradesWithoutExit.length > 0) {
      return {
        certified: false,
        status: 'missing_eod_exit',
        reason: `${tradesWithoutExit.length} trade(s) missing exit time`,
      };
    }

    if (!result.certifiedClosed) {
      return {
        certified: false,
        status: 'unverified',
        reason: 'trades present but not certified closed',
      };
    }

    const hasMetadata = !!(result._strategyFingerprint && result._reportHash);
    if (!hasMetadata) {
      return {
        certified: false,
        status: 'unverified',
        reason: 'missing certification metadata (fingerprint/report hash) for closed trade',
      };
    }
    return {
      certified: true,
      status: 'certified_closed',
      reason: '',
    };
  }

  return {
    certified: false,
    status: 'unverified',
    reason: 'could not determine certification status',
  };
}

// ─── Verification Artifacts ───────────────────────────────────────────────

export function buildVerificationStatusCsv(allResults) {
  const rows = [];
  for (const result of allResults) {
    const certification = result._certification || certifyQuadrantResult({
      result,
      strategyName: result.strategyName || '',
      repeatedReadEmpty: result._repeatedReadEmpty,
    });

    rows.push({
      symbol: result.symbol,
      quadrant: result.quadrant,
      certification_status: certification.status,
      failure_reason: certification.reason,
      strategy_fingerprint: result._strategyFingerprint || '',
      report_hash: result._reportHash || '',
      table_hash: result._tableHash || '',
      retry_count: result._retryCount ?? 0,
      empty_confirm_method: result._emptyConfirmMethod || '',
      snapshot_reason: result._snapshotReason || '',
      snapshot_trade_count: result._snapshotTradeCount ?? '',
      snapshot_filled_order_count: result._snapshotFilledOrderCount ?? '',
    });
  }
  return rows;
}

export function buildRunCertification({ runDir, targetDate, plannedSymbols, allResults, scanHealth, strictValidation, expectedResultsPerSymbol = 4, paneConfig = QUADRANT_CONFIG }) {
  const verificationRows = buildVerificationStatusCsv(allResults);
  const certified = verificationRows.filter((r) =>
    r.certification_status === 'certified_closed' || r.certification_status === 'certified_no_trade',
  );
  const failed = verificationRows.filter((r) =>
    !certified.includes(r),
  );

  const expectedQuadrantCount = plannedSymbols.length * expectedResultsPerSymbol;
  const certifiedCount = certified.length;
  const failedCount = failed.length;
  const totalCount = verificationRows.length;

  const symbolQuadrantKeys = new Set();
  let hasDuplicates = false;
  for (const r of verificationRows) {
    const key = `${r.symbol}/${r.quadrant}`;
    if (symbolQuadrantKeys.has(key)) {
      hasDuplicates = true;
      break;
    }
    symbolQuadrantKeys.add(key);
  }

  const scannedSymbols = new Set(allResults.map((r) => r.symbol));
  const scannedSymbolCount = scannedSymbols.size;
  const expectedSymbolCount = plannedSymbols.length;

  const allCertified = certifiedCount === expectedQuadrantCount;
  const symbolsMatch = scannedSymbolCount === expectedSymbolCount;
  const resultCountMatch = totalCount === expectedQuadrantCount;
  const noOpenTrades = allResults.every((r) => (r.openTrades?.length || 0) === 0);
  const noUnverified = failedCount === 0;

  // Strict validation includes EOD exit enforcement — if provided, must pass
  const strictPass = strictValidation ? strictValidation.valid : true;

  const pass = allCertified && symbolsMatch && resultCountMatch && !hasDuplicates && noOpenTrades && noUnverified && strictPass;

  const certification = {
    run_dir: runDir,
    target_date: targetDate,
    expected_symbols: plannedSymbols,
    expected_symbol_count: expectedSymbolCount,
    expected_quadrant_count: expectedQuadrantCount,
    scanned_symbol_count: scannedSymbolCount,
    total_quadrant_results: totalCount,
    certified_count: certifiedCount,
    failed_count: failedCount,
    strict_params: paneConfig.map((q) => ({
      quadrant: q.quadrant,
      pane: q.pane,
      expected_keywords: q.strategy_keywords,
    })),
    validations: {
      all_certified: allCertified,
      symbols_match_planned: symbolsMatch,
      result_count_eq_planned: resultCountMatch,
      no_duplicate_keys: !hasDuplicates,
      zero_unverified: noUnverified,
      zero_open_trades: noOpenTrades,
      strict_run_valid: strictPass,
      eod_exits_verified: strictValidation ? strictValidation.valid : null,
    },
    final_pass: pass ? 'certified_complete' : 'FAIL',
    failures: failed.map((r) => ({
      symbol: r.symbol,
      quadrant: r.quadrant,
      status: r.certification_status,
      reason: r.failure_reason,
    })),
    stop_reason: scanHealth?.stopReason || '',
    generated_at: new Date().toISOString(),
  };

  writeFileSync(join(runDir, 'run_certification.json'), JSON.stringify(certification, null, 2) + '\n');
  writeCsv(join(runDir, 'verification_status.csv'), verificationRows, VERIFICATION_STATUS_FIELDS);

  return certification;
}

export function validateStrictRun({ plannedSymbols, allResults, targetDate, targetEndDate = null, expectedResultsPerSymbol = 4 }) {
  const errors = [];

  // 1. Scanned symbols equal planned symbols
  const scannedSymbols = new Set(allResults.map((r) => r.symbol));
  if (scannedSymbols.size !== plannedSymbols.length) {
    errors.push(`scanned ${scannedSymbols.size} symbols, planned ${plannedSymbols.length}`);
  }
  for (const sym of plannedSymbols) {
    if (!scannedSymbols.has(sym)) {
      errors.push(`missing symbol in results: ${sym}`);
    }
  }

  // 2. Result count equals plannedSymbols * expectedResultsPerSymbol
  const expectedCount = plannedSymbols.length * expectedResultsPerSymbol;
  if (allResults.length !== expectedCount) {
    errors.push(`result count ${allResults.length} != expected ${expectedCount}`);
  }

  // 3. No duplicate symbol/quadrant keys
  const keys = new Set();
  for (const r of allResults) {
    const key = `${r.symbol}/${r.quadrant}`;
    if (keys.has(key)) {
      errors.push(`duplicate key: ${key}`);
    }
    keys.add(key);
  }

  // 4. Zero unverified quadrants
  const unverified = allResults.filter((r) => {
    const s = buildStatusRow(r).status;
    return !['certified_closed', 'certified_no_trade', 'closed_trades', 'no_trade'].includes(s);
  });
  if (unverified.length > 0) {
    errors.push(`${unverified.length} unverified quadrant(s): ${unverified.map((r) => `${r.symbol}/${r.quadrant} (${buildStatusRow(r).status})`).join(', ')}`);
  }

  // 5. Zero open/unpaired entries
  const openResults = allResults.filter((r) => (r.openTrades?.length || 0) > 0);
  if (openResults.length > 0) {
    errors.push(`${openResults.length} quadrant(s) with unpaired entries: ${openResults.map((r) => `${r.symbol}/${r.quadrant}`).join(', ')}`);
  }

  const EOD_EXIT_LABELS = new Set(['EOD Exit', 'EOD EXIT', 'eod exit']);
  const TRAILING_SL_LABELS = new Set(['Long Exit', 'Short Exit', 'LONG EXIT', 'SHORT EXIT', 'Initial SL', 'INITIAL SL', 'Trailing SL', 'TRAILING SL']);

  // 6. Exit validation: EOD Exit must be in EOD window; Long/Short Exit valid at any intraday time
  for (const r of allResults) {
    if (r.trades) {
      for (const t of r.trades) {
        if (!t.exit_time) {
          errors.push(`${r.symbol}/${r.quadrant} trade missing exit time`);
          continue;
        }
        const exitLabel = (t.exit_label || '').trim();
        const exitTimeStr = t.exit_time;
        const match = /(\d{4}-\d{2}-\d{2})\s+(\d{1,2}):(\d{2})(?::(\d{2}))?/.exec(exitTimeStr);
        if (match) {
          const exitDate = match[1];
          const exitHour = parseInt(match[2], 10);
          const exitMin = parseInt(match[3], 10);
          const exitMinutesTotal = exitHour * 60 + exitMin;
          const EOD_START = 14 * 60 + 55; // 14:55 IST
          const EOD_END = 15 * 60 + 25;   // 15:25 IST

          if (targetEndDate && !dateInRange(exitDate, targetDate, targetEndDate)) {
            errors.push(`${r.symbol}/${r.quadrant} trade exit date ${exitDate} outside target range ${targetDate}..${targetEndDate}`);
          } else if (!targetEndDate && targetDate && exitDate !== targetDate) {
            errors.push(`${r.symbol}/${r.quadrant} trade exit date ${exitDate} != target ${targetDate}`);
          }

          if (EOD_EXIT_LABELS.has(exitLabel)) {
            if (exitMinutesTotal < EOD_START || exitMinutesTotal > EOD_END) {
              errors.push(`${r.symbol}/${r.quadrant} EOD exit at ${exitTimeStr} not in EOD window (14:55-15:25 IST)`);
            }
          } else if (TRAILING_SL_LABELS.has(exitLabel)) {
            // Trailing SL exit valid at any intraday time
          } else {
            // Blank or unknown exit label fails closed
            errors.push(`${r.symbol}/${r.quadrant} trade has missing or unknown exit label: "${exitLabel}"`);
          }
        }

        // Validate entry date matches target date/range
        const entryTimeStr = t.entry_time;
        if (targetDate && entryTimeStr) {
          const entryMatch = /(\d{4}-\d{2}-\d{2})/.exec(entryTimeStr);
          if (entryMatch && targetEndDate && !dateInRange(entryMatch[1], targetDate, targetEndDate)) {
            errors.push(`${r.symbol}/${r.quadrant} trade entry date ${entryMatch[1]} outside target range ${targetDate}..${targetEndDate}`);
          } else if (entryMatch && !targetEndDate && entryMatch[1] !== targetDate) {
            errors.push(`${r.symbol}/${r.quadrant} trade entry date ${entryMatch[1]} != target ${targetDate}`);
          }
        }
      }
    }
  }

  return {
    valid: errors.length === 0,
    errors,
    plannedSymbolCount: plannedSymbols.length,
    scannedSymbolCount: scannedSymbols.size,
    resultCount: allResults.length,
    expectedCount,
    unverifiedCount: unverified.length,
    openEntryCount: openResults.length,
  };
}
