from __future__ import annotations

import csv
import io
import json
import math
import re
import uuid
from datetime import UTC, datetime
from typing import Any

from .metrics import build_analytics_series, compute_detailed_metrics, compute_headline_metrics
from .models import BacktestBundle, StrategyVersionRecord
from .robustness import monte_carlo_analysis, return_distribution_analysis


DEFAULT_IMPORTED_CAPITAL = 1_000_000.0


def bundle_to_json_bytes(bundle: BacktestBundle) -> bytes:
    return json.dumps(bundle.model_dump(mode="json"), separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def bundle_trades_to_csv_bytes(bundle: BacktestBundle) -> bytes:
    output = io.StringIO()
    fieldnames = ordered_trade_fieldnames(bundle.trade_ledger)
    writer = csv.DictWriter(output, fieldnames=fieldnames, extrasaction="ignore")
    writer.writeheader()
    for trade in bundle.trade_ledger:
        writer.writerow({field: trade.get(field, "") for field in fieldnames})
    return output.getvalue().encode("utf-8")


def ordered_trade_fieldnames(trades: list[dict[str, Any]]) -> list[str]:
    preferred = [
        "trade_no",
        "symbol",
        "side",
        "entry_timestamp",
        "exit_timestamp",
        "entry_price",
        "exit_price",
        "quantity",
        "position_size",
        "gross_pnl_amount",
        "net_pnl_amount",
        "return_pct",
        "cumulative_pnl_amount",
        "cumulative_pnl_percent",
        "bars_held",
        "entry_label",
        "exit_label",
        "exit_type",
        "favorable_excursion_amount",
        "adverse_excursion_amount",
        "transaction_cost_amount",
    ]
    seen = set(preferred)
    extras: list[str] = []
    for trade in trades:
        for key in trade:
            if key not in seen:
                seen.add(key)
                extras.append(key)
    return preferred + sorted(extras)


def imported_backtest_bundle_from_upload(
    *,
    filename: str,
    content: bytes,
    strategy_version: StrategyVersionRecord,
    label: str | None = None,
    symbol: str | None = None,
    timeframe: str | None = None,
    initial_capital: float = DEFAULT_IMPORTED_CAPITAL,
) -> BacktestBundle:
    text = content.decode("utf-8-sig")
    stripped = text.lstrip()
    if stripped.startswith("{"):
        return imported_bundle_from_json(
            text,
            strategy_version=strategy_version,
            label=label,
            symbol=symbol,
            timeframe=timeframe,
            initial_capital=initial_capital,
        )
    rows = list(csv.DictReader(io.StringIO(text)))
    if not rows:
        raise ValueError("No trade rows found in uploaded file")
    trades = normalize_trade_rows(rows, symbol_hint=symbol)
    return build_imported_bundle(
        filename=filename,
        trades=trades,
        strategy_version=strategy_version,
        label=label,
        symbol=symbol,
        timeframe=timeframe,
        initial_capital=initial_capital,
        source_format="csv",
    )


def imported_bundle_from_json(
    text: str,
    *,
    strategy_version: StrategyVersionRecord,
    label: str | None,
    symbol: str | None,
    timeframe: str | None,
    initial_capital: float,
) -> BacktestBundle:
    payload = json.loads(text)
    if isinstance(payload, dict) and isinstance(payload.get("trade_ledger"), list):
        raw_context = payload.get("run_context") if isinstance(payload.get("run_context"), dict) else {}
        source_symbol = raw_context.get("source_symbol") or symbol
        source_timeframe = raw_context.get("timeframe") or timeframe
        trades = normalize_trade_rows(payload["trade_ledger"], symbol_hint=source_symbol)
        chart_payload = normalize_imported_chart_payload(
            payload.get("chart_payload"),
            trades=trades,
            symbol=str(source_symbol or ""),
            timeframe=str(source_timeframe or ""),
        )
        return build_imported_bundle(
            filename=str(payload.get("id") or "algopine-backtest.json"),
            trades=trades,
            strategy_version=strategy_version,
            label=label or str(raw_context.get("import_label") or payload.get("id") or "Imported Backtest"),
            symbol=source_symbol,
            timeframe=source_timeframe,
            initial_capital=float(raw_context.get("initial_capital") or initial_capital),
            source_format="algopine_json",
            chart_payload=chart_payload,
        )
    if isinstance(payload, dict) and isinstance(payload.get("trades"), list):
        trades = normalize_trade_rows(payload["trades"], symbol_hint=symbol)
        chart_payload = normalize_imported_chart_payload(
            payload.get("chart_payload"),
            trades=trades,
            symbol=str(symbol or ""),
            timeframe=str(timeframe or ""),
        )
        return build_imported_bundle(
            filename="backtest-trades.json",
            trades=trades,
            strategy_version=strategy_version,
            label=label,
            symbol=symbol,
            timeframe=timeframe,
            initial_capital=initial_capital,
            source_format="json_trades",
            chart_payload=chart_payload,
        )
    raise ValueError("JSON import must contain trade_ledger or trades")


def normalize_trade_rows(rows: list[dict[str, Any]], *, symbol_hint: str | None = None) -> list[dict[str, Any]]:
    if looks_like_split_tradingview_export(rows):
        rows = pair_split_tradingview_rows(rows)
    trades: list[dict[str, Any]] = []
    cumulative = 0.0
    for index, row in enumerate(rows, start=1):
        trade_no = int_or_none(first(row, "trade_no", "trade_number", "Trade #", "#", "id")) or index
        side = normalize_side(first(row, "side", "Side", "direction", "Type", "Signal", "entry_label", "Entry Label"))
        entry_price = number_or_none(first(row, "entry_price", "Entry Price", "entry", "open_price"))
        exit_price = number_or_none(first(row, "exit_price", "Exit Price", "exit", "close_price"))
        quantity = number_or_none(first(row, "quantity", "qty", "Size", "size", "Contracts", "contracts")) or 1.0
        pnl = number_or_none(first(row, "net_pnl_amount", "net_pnl_inr", "Net Profit (Currency)", "Net Profit", "Profit", "pnl", "P&L", "Net P&L"))
        if pnl is None and entry_price is not None and exit_price is not None:
            direction = 1 if side == "long" else -1
            pnl = (exit_price - entry_price) * quantity * direction
        pnl = float(pnl or 0.0)
        gross_pnl = number_or_none(first(row, "gross_pnl_amount", "gross_pnl", "gross_profit")) or pnl
        position_size = number_or_none(first(row, "position_size", "notional", "Notional"))
        if position_size is None:
            position_size = abs((entry_price or 0.0) * quantity) or max(abs(pnl), 1.0)
        cumulative += pnl
        cumulative_value = number_or_none(first(row, "cumulative_pnl_amount", "cumulative_pnl_inr", "Cumulative Profit", "Cum. Profit")) or cumulative
        entry_timestamp = parse_timestamp(first(row, "entry_timestamp", "entry_time", "Entry Time", "Entry Date/Time", "open_time", "Date/Time"))
        exit_timestamp = parse_timestamp(first(row, "exit_timestamp", "exit_time", "Exit Time", "Exit Date/Time", "close_time"))
        if not exit_timestamp:
            exit_timestamp = entry_timestamp or datetime.now(UTC).replace(tzinfo=None).isoformat(timespec="seconds")
        if not entry_timestamp:
            entry_timestamp = exit_timestamp
        trade = {
            "trade_no": trade_no,
            "symbol": str(first(row, "symbol", "Symbol", "ticker", "instrument") or symbol_hint or "IMPORTED"),
            "side": side,
            "entry_timestamp": entry_timestamp,
            "exit_timestamp": exit_timestamp,
            "entry_price": round(float(entry_price or 0.0), 6),
            "exit_price": round(float(exit_price or 0.0), 6),
            "quantity": round(float(quantity), 6),
            "position_size": round(float(position_size), 2),
            "gross_pnl_amount": round(float(gross_pnl), 2),
            "net_pnl_amount": round(pnl, 2),
            "return_pct": normalize_percent(first(row, "return_pct", "net_pnl_pct", "Net Profit (%)", "Profit %", "Return %")),
            "cumulative_pnl_amount": round(float(cumulative_value), 2),
            "cumulative_pnl_percent": normalize_percent(first(row, "cumulative_pnl_percent", "cumulative_pnl_pct", "Cumulative Profit (%)")),
            "bars_held": number_or_none(first(row, "bars_held", "duration_bars")) or 1,
            "entry_label": str(first(row, "entry_label", "Entry Label", "Signal") or ""),
            "exit_label": str(first(row, "exit_label", "Exit Label") or ""),
            "exit_type": str(first(row, "exit_type", "Exit Type", "exit_reason") or ""),
            "favorable_excursion_amount": number_or_none(first(row, "favorable_excursion_amount", "favorable_excursion_inr", "Run-up", "Runup")) or 0.0,
            "adverse_excursion_amount": abs(number_or_none(first(row, "adverse_excursion_amount", "adverse_excursion_inr", "Drawdown")) or 0.0),
            "transaction_cost_amount": number_or_none(first(row, "transaction_cost_amount", "commission", "fees", "charges")) or 0.0,
        }
        initial_stop = number_or_none(first(row, "initial_stop", "stop_loss", "stop_price", "sl"))
        target_price = number_or_none(first(row, "target_price", "target", "limit_price"))
        base_low = number_or_none(first(row, "base_low", "impulse_base_low", "first_impulse_low"))
        if initial_stop is not None:
            trade["initial_stop"] = round(initial_stop, 6)
        if target_price is not None:
            trade["target_price"] = round(target_price, 6)
        if base_low is not None:
            trade["base_low"] = round(base_low, 6)
        trades.append(trade)
    trades.sort(key=lambda trade: (str(trade["exit_timestamp"]), int(trade["trade_no"])))
    cumulative = 0.0
    for index, trade in enumerate(trades, start=1):
        cumulative += float(trade["net_pnl_amount"])
        trade["trade_no"] = index
        trade["cumulative_pnl_amount"] = round(cumulative, 2)
    return trades


def build_imported_bundle(
    *,
    filename: str,
    trades: list[dict[str, Any]],
    strategy_version: StrategyVersionRecord,
    label: str | None,
    symbol: str | None,
    timeframe: str | None,
    initial_capital: float,
    source_format: str,
    chart_payload: dict[str, Any] | None = None,
) -> BacktestBundle:
    if not trades:
        raise ValueError("No valid trades found in uploaded file")
    source_symbol = symbol or most_common([str(trade.get("symbol") or "") for trade in trades]) or "IMPORTED"
    start = min(str(trade["entry_timestamp"])[:10] for trade in trades)
    end = max(str(trade["exit_timestamp"])[:10] for trade in trades)
    for trade in trades:
        trade["cumulative_pnl_percent"] = round((float(trade["cumulative_pnl_amount"]) / initial_capital) * 100, 4) if initial_capital else 0.0
    headline = compute_headline_metrics(trades, initial_capital)
    detailed = compute_detailed_metrics(trades, initial_capital, 0.0)
    analytics = build_analytics_series(trades, initial_capital, [])
    stress_trades = trades
    stress_sample_note: dict[str, Any] = {"sampled": False, "trade_count": len(trades)}
    if len(trades) > 5000:
        step = max(math.ceil(len(trades) / 5000), 1)
        stress_trades = trades[::step][:5000]
        stress_sample_note = {"sampled": True, "trade_count": len(trades), "stress_sample_count": len(stress_trades)}
    robustness = {
        "monte_carlo": monte_carlo_analysis(trade_ledger=stress_trades, initial_capital=initial_capital, iterations=300),
        "return_distribution": return_distribution_analysis(trades),
        "import_notes": {
            "status": "chart_ready" if chart_payload and chart_payload.get("candles") else "trade_only",
            "message": "Imported chart payload includes candles for visual trade review." if chart_payload and chart_payload.get("candles") else "Stress tests use imported realized trades. Parameter sensitivity and walk-forward require strategy source plus OHLC bars.",
            **stress_sample_note,
        },
    }
    final_chart_payload = chart_payload or build_trade_only_chart_payload(trades)
    now = datetime.now(UTC)
    return BacktestBundle(
        id=str(uuid.uuid4()),
        run_context={
            "language": "pine",
            "data_source": "imported_backtest",
            "source_format": source_format,
            "source_file": filename,
            "source_symbol": source_symbol,
            "timeframe": timeframe or "5m",
            "initial_capital": initial_capital,
            "date_range": {"start": start, "end": end},
            "instrument_selection": {"symbol": source_symbol, "segment": "EQUITY", "exchange": "NSE"},
            "execution_model": "imported_closed_trades",
            "import_label": label or filename,
            "chart_mode": final_chart_payload.get("chart_mode", "algopine_local_chart"),
        },
        strategy_snapshot={
            "strategy_version_id": strategy_version.id,
            "input_values": {},
            "source_preview": "Imported backtest trade ledger",
        },
        headline_metrics=headline,
        detailed_metrics=detailed,
        analytics_series=analytics,
        robustness_report=robustness,
        trade_ledger=trades,
        chart_payload=final_chart_payload,
        created_at=now,
    )


def build_trade_only_chart_payload(trades: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "chart_mode": "algopine_local_chart",
        "candles": [],
        "volume": [],
        "overlay_indicator_series": [],
        "horizontal_levels": [],
        "zone_annotations": [],
        "entry_exit_markers": [],
        "position_spans": [],
        "stop_target_markers": [],
        "trade_markers": build_trade_markers(trades),
        "notes": [
            "Imported backtest contains trade data only. Import an AlgoPine JSON with chart_payload.candles for candle-level review.",
            "Trade markers are sampled for large imported ledgers; the full trade list remains in trade_ledger.",
        ],
    }


def normalize_imported_chart_payload(
    payload: Any,
    *,
    trades: list[dict[str, Any]],
    symbol: str,
    timeframe: str,
) -> dict[str, Any] | None:
    if not isinstance(payload, dict):
        return None
    candles = normalize_chart_candles(payload.get("candles") or payload.get("bars") or [])
    if not candles:
        return None
    return {
        "chart_mode": str(payload.get("chart_mode") or "algopine_local_chart"),
        "candles": candles,
        "volume": normalize_chart_volume(payload.get("volume"), candles),
        "overlay_indicator_series": list(payload.get("overlay_indicator_series") or payload.get("indicator_overlays") or []),
        "horizontal_levels": list(payload.get("horizontal_levels") or []),
        "zone_annotations": list(payload.get("zone_annotations") or []),
        "entry_exit_markers": list(payload.get("entry_exit_markers") or build_entry_exit_markers(trades, candles)),
        "position_spans": list(payload.get("position_spans") or build_position_spans(trades, candles)),
        "stop_target_markers": list(payload.get("stop_target_markers") or []),
        "highlighted_trade_window": payload.get("highlighted_trade_window"),
        "remote_indicator_instances": list(payload.get("remote_indicator_instances") or []),
        "tradingview_link_status": str(payload.get("tradingview_link_status") or "not_required"),
        "tradingview_chart_url": str(payload.get("tradingview_chart_url") or ""),
        "tradingview_widget_url": str(payload.get("tradingview_widget_url") or ""),
        "notes": list(payload.get("notes") or [f"Imported chart payload for {symbol or 'symbol'} {timeframe or ''}".strip()]),
    }


def normalize_chart_candles(rows: Any) -> list[dict[str, Any]]:
    if not isinstance(rows, list):
        return []
    candles: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        timestamp = parse_timestamp(row.get("timestamp") or row.get("time") or row.get("date"))
        open_value = number_or_none(row.get("open") or row.get("Open"))
        high_value = number_or_none(row.get("high") or row.get("High"))
        low_value = number_or_none(row.get("low") or row.get("Low"))
        close_value = number_or_none(row.get("close") or row.get("Close"))
        if not timestamp or any(value is None for value in (open_value, high_value, low_value, close_value)):
            continue
        candles.append(
            {
                "timestamp": timestamp,
                "open": float(open_value),
                "high": float(high_value),
                "low": float(low_value),
                "close": float(close_value),
                "volume": float(number_or_none(row.get("volume") or row.get("Volume")) or 0.0),
            }
        )
    return sorted(candles, key=lambda row: str(row["timestamp"]))


def normalize_chart_volume(rows: Any, candles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if isinstance(rows, list) and rows:
        normalized: list[dict[str, Any]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            time_value = parse_timestamp(row.get("time") or row.get("timestamp") or row.get("date"))
            volume_value = number_or_none(row.get("value") or row.get("volume"))
            if time_value and volume_value is not None:
                normalized.append({"time": time_value, "value": float(volume_value)})
        if normalized:
            return sorted(normalized, key=lambda row: str(row["time"]))
    return [{"time": row["timestamp"], "value": float(row.get("volume", 0.0))} for row in candles]


def build_entry_exit_markers(trades: list[dict[str, Any]], candles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    markers: list[dict[str, Any]] = []
    for trade in sample_chart_trades(trades):
        side = str(trade.get("side") or "long")
        is_long = side == "long"
        entry_time = snap_imported_chart_time(str(trade["entry_timestamp"]), candles)
        exit_time = snap_imported_chart_time(str(trade["exit_timestamp"]), candles)
        trade_no = trade["trade_no"]
        markers.append(
            {
                "id": f"{trade_no}-entry",
                "time": entry_time,
                "position": "belowBar" if is_long else "aboveBar",
                "shape": "arrowUp" if is_long else "arrowDown",
                "color": "#0f8b6d" if is_long else "#d1495b",
                "text": f"Entry {trade_no}",
            }
        )
        markers.append(
            {
                "id": f"{trade_no}-exit",
                "time": exit_time,
                "position": "aboveBar" if is_long else "belowBar",
                "shape": "circle",
                "color": "#3d405b",
                "text": f"Exit {trade_no}",
            }
        )
    return sorted(markers, key=lambda marker: str(marker.get("time", "")))


def build_position_spans(trades: list[dict[str, Any]], candles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "trade_no": trade["trade_no"],
            "side": trade.get("side") or "long",
            "start": snap_imported_chart_time(str(trade["entry_timestamp"]), candles),
            "end": snap_imported_chart_time(str(trade["exit_timestamp"]), candles),
        }
        for trade in sample_chart_trades(trades)
    ]


def sample_chart_trades(trades: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if len(trades) <= 1000:
        return trades
    step = max(math.ceil(len(trades) / 1000), 1)
    return trades[::step][:1000]


def snap_imported_chart_time(timestamp: str, candles: list[dict[str, Any]]) -> str:
    if not candles:
        return timestamp
    exact = {str(row["timestamp"]): str(row["timestamp"]) for row in candles}
    if timestamp in exact:
        return exact[timestamp]
    parsed = parse_timestamp(timestamp)
    if not parsed:
        return timestamp
    parsed_date = parsed[:10]
    for row in candles:
        row_time = str(row["timestamp"])
        if row_time[:10] == parsed_date:
            return row_time
    return timestamp


def build_trade_markers(trades: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if len(trades) > 1000:
        step = max(math.ceil(len(trades) / 1000), 1)
        trades = trades[::step][:1000]
    markers: list[dict[str, Any]] = []
    for trade in trades:
        side = str(trade.get("side") or "long")
        color = "#16a34a" if float(trade.get("net_pnl_amount", 0.0)) >= 0 else "#dc2626"
        markers.append({"timestamp": trade["entry_timestamp"], "price": trade["entry_price"], "type": f"{side}_entry", "label": f"#{trade['trade_no']} entry", "color": color})
        markers.append({"timestamp": trade["exit_timestamp"], "price": trade["exit_price"], "type": f"{side}_exit", "label": f"#{trade['trade_no']} exit", "color": color})
    return markers


def looks_like_split_tradingview_export(rows: list[dict[str, Any]]) -> bool:
    if not rows:
        return False
    keys = set(rows[0])
    has_trade_no = "Trade #" in keys or "trade_number" in keys or "trade_no" in keys
    has_single_timestamp = "Date/Time" in keys and "Entry Time" not in keys and "Exit Time" not in keys
    return has_trade_no and has_single_timestamp


def pair_split_tradingview_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        trade_no = str(first(row, "Trade #", "trade_number", "trade_no", "#") or "")
        groups.setdefault(trade_no, []).append(row)
    paired: list[dict[str, Any]] = []
    for trade_no, group in groups.items():
        ordered = group[:]
        entry = next((row for row in ordered if row_kind(row) == "entry"), ordered[0])
        exit_row = next((row for row in ordered if row is not entry and row_kind(row) == "exit"), ordered[-1])
        paired.append(
            {
                "Trade #": trade_no,
                "Symbol": first(entry, "Symbol", "symbol") or first(exit_row, "Symbol", "symbol"),
                "Side": normalize_side(first(entry, "Type", "Signal", "Side") or first(exit_row, "Type", "Signal", "Side")),
                "Entry Time": first(entry, "Date/Time"),
                "Entry Price": first(entry, "Price"),
                "Entry Label": first(entry, "Signal", "Type"),
                "Exit Time": first(exit_row, "Date/Time"),
                "Exit Price": first(exit_row, "Price"),
                "Exit Label": first(exit_row, "Signal", "Type"),
                "Size": first(entry, "Contracts", "Size") or first(exit_row, "Contracts", "Size"),
                "Net Profit (Currency)": first(exit_row, "Profit", "Net Profit", "Net Profit (Currency)"),
                "Cumulative Profit (%)": first(exit_row, "Cumulative Profit", "Cum. Profit", "Cumulative Profit (%)"),
                "Run-up": first(exit_row, "Run-up", "Runup"),
                "Drawdown": first(exit_row, "Drawdown"),
            }
        )
    return paired


def row_kind(row: dict[str, Any]) -> str:
    text = " ".join(str(first(row, "Type", "Signal", "Side") or "").lower().split())
    if "exit" in text or "close" in text:
        return "exit"
    if "entry" in text or "buy" in text or "sell" in text or "long" in text or "short" in text:
        return "entry"
    return "unknown"


def first(row: dict[str, Any], *keys: str) -> Any:
    normalized = {normalize_key(key): value for key, value in row.items()}
    for key in keys:
        value = row.get(key)
        if value not in (None, ""):
            return value
        value = normalized.get(normalize_key(key))
        if value not in (None, ""):
            return value
    return None


def normalize_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value).lower())


def normalize_side(value: Any) -> str:
    text = str(value or "").lower()
    if "short" in text or "sell" in text:
        return "short"
    return "long"


def number_or_none(value: Any) -> float | None:
    if value in (None, ""):
        return None
    text = str(value).strip().replace(",", "")
    text = text.replace("\u20b9", "").replace("$", "").replace("%", "")
    text = text.replace("\u2212", "-")
    match = re.search(r"-?\d+(?:\.\d+)?", text)
    if not match:
        return None
    number = float(match.group(0))
    return number if math.isfinite(number) else None


def int_or_none(value: Any) -> int | None:
    number = number_or_none(value)
    return int(number) if number is not None else None


def normalize_percent(value: Any) -> float:
    number = number_or_none(value)
    if number is None:
        return 0.0
    return round(number, 6)


def parse_timestamp(value: Any) -> str | None:
    if value in (None, ""):
        return None
    text = str(value).strip().replace("Z", "+00:00")
    for parser in (
        lambda item: datetime.fromisoformat(item),
        lambda item: datetime.strptime(item, "%d/%m/%Y, %H:%M:%S"),
        lambda item: datetime.strptime(item, "%d/%m/%Y %H:%M:%S"),
        lambda item: datetime.strptime(item, "%Y-%m-%d %H:%M:%S"),
        lambda item: datetime.strptime(item, "%Y-%m-%d"),
    ):
        try:
            parsed = parser(text)
            if parsed.tzinfo:
                parsed = parsed.astimezone(UTC).replace(tzinfo=None)
            return parsed.isoformat(timespec="seconds")
        except ValueError:
            continue
    return None


def most_common(values: list[str]) -> str | None:
    counts: dict[str, int] = {}
    for value in values:
        if not value:
            continue
        counts[value] = counts.get(value, 0) + 1
    if not counts:
        return None
    return max(counts.items(), key=lambda item: item[1])[0]
