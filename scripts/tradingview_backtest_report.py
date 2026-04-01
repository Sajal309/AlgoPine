#!/usr/bin/env python3
import json
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


STRATEGY_NAME = "fib gap edit - banknifty vwap stretch toggles gap"
OUTPUT_DIR = Path("/Users/sajal/Documents/AlgoPine/output/analysis")
REPORT_MD = OUTPUT_DIR / "tradingview_backtest_report.md"
REPORT_JSON = OUTPUT_DIR / "tradingview_backtest_report.json"

PIVOT_LABELS = [
    "Enable Fib S1",
    "Enable Fib S2",
    "Enable Fib S3",
    "Enable Fib Center",
    "Enable Fib R1",
    "Enable Fib R2",
    "Enable Fib R3",
]

DISTANCES = [0.2, 0.3, 0.4, 0.5, 0.6]
TEXT_INPUT_KEYS = [
    "morning_session_start",
    "morning_session_end",
    "afternoon_session_start",
    "afternoon_session_end",
    "eod_hour",
    "eod_minute",
    "min_price_vwap_distance_pct",
    "max_price_vwap_distance_pct",
    "atr_length",
    "initial_atr_multiplier",
    "trailing_atr_multiplier",
    "max_trades_per_session",
    "min_fib_gap_points",
    "max_fib_gap_points",
    "underlying_symbol",
    "dhan_secret",
    "option_exchange",
    "product_type",
    "order_type",
    "instrument_type",
    "expiry_date",
    "order_quantity",
    "atm_strike_step",
]


def applescript_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def exec_js(js: str) -> str:
    script = f'tell application "Microsoft Edge" to execute active tab of front window javascript "{applescript_escape(js)}"'
    result = subprocess.run(
        ["osascript", "-e", script],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def click_settings() -> None:
    js = f"""
(() => {{
  const rows = Array.from(document.querySelectorAll('[data-qa-id="legend-source-item"]'))
    .filter(el => {{
      const title = el.querySelector('[data-qa-id="title-wrapper legend-source-title"]');
      return ((title?.innerText || '').trim() === {json.dumps(STRATEGY_NAME)});
    }});
  const row = rows[rows.length - 1];
  if (!row) return 'NO_ROW';
  const btn = Array.from(row.querySelectorAll('button,[role=button]'))
    .find(b => (b.getAttribute('aria-label') || '') === 'Settings');
  if (!btn) return 'NO_BTN';
  const rect = btn.getBoundingClientRect();
  const init = {{
    bubbles: true,
    cancelable: true,
    composed: true,
    clientX: rect.left + rect.width / 2,
    clientY: rect.top + rect.height / 2,
    button: 0,
    buttons: 1,
    pointerId: 1,
    pointerType: 'mouse'
  }};
  btn.dispatchEvent(new PointerEvent('pointerdown', init));
  btn.dispatchEvent(new MouseEvent('mousedown', init));
  btn.dispatchEvent(new PointerEvent('pointerup', init));
  btn.dispatchEvent(new MouseEvent('mouseup', init));
  btn.dispatchEvent(new MouseEvent('click', init));
  return 'OK';
}})()
"""
    result = exec_js(js)
    if result != "OK":
        raise RuntimeError(f"Could not open strategy settings: {result}")
    time.sleep(0.8)


def close_settings(button_text: str = "Ok") -> None:
    js = f"""
(() => {{
  const btn = Array.from(document.querySelectorAll('button'))
    .find(b => (b.innerText || '').trim() === {json.dumps(button_text)});
  if (!btn) return 'NO_BUTTON';
  btn.click();
  return 'OK';
}})()
"""
    result = exec_js(js)
    if result != "OK":
        raise RuntimeError(f"Could not click {button_text}: {result}")
    time.sleep(1.4)


def ensure_inputs_tab() -> None:
    js = """
(() => {
  const dialog = document.querySelector('[role=dialog]');
  if (!dialog) return 'NO_DIALOG';
  const tab = Array.from(dialog.querySelectorAll('[role=tab]'))
    .find(el => (el.innerText || '').trim() === 'Inputs');
  if (!tab) return 'NO_TAB';
  tab.click();
  return 'OK';
})()
"""
    result = exec_js(js)
    if result != "OK":
        raise RuntimeError(f"Could not switch to Inputs tab: {result}")
    time.sleep(0.3)


def ensure_metrics_tab() -> None:
    js = """
(() => {
  const tab = Array.from(document.querySelectorAll('[role=tab]'))
    .find(el => (el.innerText || '').trim() === 'Metrics');
  if (!tab) return 'NO_TAB';
  tab.click();
  return 'OK';
})()
"""
    result = exec_js(js)
    if result != "OK":
        raise RuntimeError(f"Could not switch to Metrics tab: {result}")
    time.sleep(0.5)


def ensure_trades_tab() -> None:
    js = """
(() => {
  const tab = Array.from(document.querySelectorAll('[role=tab]'))
    .find(el => (el.innerText || '').trim() === 'List of trades');
  if (!tab) return 'NO_TAB';
  tab.click();
  return 'OK';
})()
"""
    result = exec_js(js)
    if result != "OK":
        raise RuntimeError(f"Could not switch to List of trades tab: {result}")
    time.sleep(0.6)


def get_current_settings() -> dict:
    click_settings()
    ensure_inputs_tab()
    js = """
(() => {
  const dialog = document.querySelector('[role=dialog]');
  if (!dialog) return 'NO_DIALOG';
  const checkboxState = {};
  for (const label of dialog.querySelectorAll('label')) {
    const text = (label.innerText || '').trim();
    const input = label.querySelector('input[type=checkbox]');
    if (text && input) checkboxState[text] = !!input.checked;
  }
  const textInputs = Array.from(dialog.querySelectorAll('input')).filter(el => el.type === 'text').map(el => el.value || '');
  return JSON.stringify({checkboxes: checkboxState, text_inputs: textInputs});
})()
"""
    data = json.loads(exec_js(js))
    close_settings("Cancel")
    data["pivot_profile"] = {label: bool(data["checkboxes"].get(label, False)) for label in PIVOT_LABELS}
    data["named_inputs"] = {
        key: data["text_inputs"][index]
        for index, key in enumerate(TEXT_INPUT_KEYS)
        if index < len(data["text_inputs"])
    }
    return data


def apply_run_settings(pivot_profile: dict, distance: float) -> None:
    click_settings()
    ensure_inputs_tab()
    js = f"""
(() => {{
  const dialog = document.querySelector('[role=dialog]');
  if (!dialog) return 'NO_DIALOG';
  const desired = {json.dumps(pivot_profile)};
  for (const [labelText, wanted] of Object.entries(desired)) {{
    const label = Array.from(dialog.querySelectorAll('label'))
      .find(el => (el.innerText || '').trim() === labelText);
    if (!label) return 'MISSING_LABEL:' + labelText;
    const input = label.querySelector('input[type=checkbox]');
    if (!input) return 'MISSING_CHECKBOX:' + labelText;
    if (!!input.checked !== !!wanted) {{
      label.click();
    }}
  }}
  const textInputs = Array.from(dialog.querySelectorAll('input')).filter(el => el.type === 'text');
  if (textInputs.length < 7) return 'MISSING_DISTANCE_INPUT';
  const distanceInput = textInputs[6];
  const nativeSetter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')?.set;
  distanceInput.focus();
  nativeSetter ? nativeSetter.call(distanceInput, {json.dumps(str(distance))}) : distanceInput.value = {json.dumps(str(distance))};
  distanceInput.dispatchEvent(new Event('input', {{ bubbles: true }}));
  distanceInput.dispatchEvent(new Event('change', {{ bubbles: true }}));
  distanceInput.blur();
  return 'OK';
}})()
"""
    result = exec_js(js)
    if result != "OK":
        raise RuntimeError(f"Could not apply settings: {result}")
    close_settings("Ok")


def extract_metrics_text() -> str:
    ensure_metrics_tab()
    js = """
(() => {{
  const root = document.querySelector('.bottom-widgetbar-content.backtesting');
  if (!root) return 'NO_ROOT';
  const labels = ['Total P&L', 'Max equity drawdown', 'Total trades', 'Profitable trades', 'Profit factor'];
  const candidates = Array.from(root.querySelectorAll('*'))
    .filter(el => {
      const text = (el.innerText || '').trim();
      if (!text) return false;
      if (el.offsetParent === null) return false;
      return labels.every(label => text.includes(label));
    })
    .sort((a, b) => (a.innerText || '').length - (b.innerText || '').length);
  return candidates.length ? candidates[0].innerText : 'NO_METRICS';
}})()
"""
    text = exec_js(js)
    if text in {"NO_METRICS", "NO_ROOT"}:
        raise RuntimeError("Could not extract metrics text")
    return text


def wait_for_metrics_settle(previous_text: str | None = None, timeout_seconds: float = 15.0) -> str:
    deadline = time.time() + timeout_seconds
    last_text = None
    stable_reads = 0
    changed_once = previous_text is None

    while time.time() < deadline:
        current = extract_metrics_text()
        if previous_text is not None and current != previous_text:
            changed_once = True
        if current == last_text:
            stable_reads += 1
        else:
            stable_reads = 1
            last_text = current
        if stable_reads >= 3 and changed_once:
            return current
        time.sleep(0.6)
    return last_text or extract_metrics_text()


def parse_first(pattern: str, text: str, default: str = "") -> str:
    match = re.search(pattern, text, re.S)
    return match.group(1).strip() if match else default


def parse_metrics(text: str) -> dict:
    return {
        "total_pnl_inr": parse_first(r"Total P&L\s*([+\-−0-9,.\u202fK]+)\s*INR", text),
        "total_pnl_pct": parse_first(r"Total P&L\s*[+\-−0-9,.\u202fK]+\s*INR\s*([+\-−0-9.,%]+)", text),
        "max_drawdown_inr": parse_first(r"Max equity drawdown\s*([0-9,.\u202fK]+)\s*INR", text),
        "max_drawdown_pct": parse_first(r"Max equity drawdown\s*[0-9,.\u202fK]+\s*INR\s*([0-9.,%]+)", text),
        "total_trades": parse_first(r"Total trades\s*([0-9]+)", text),
        "profitable_trades_pct": parse_first(r"Profitable trades\s*([0-9.]+%)", text),
        "profit_factor": parse_first(r"Profit factor\s*([0-9.]+)", text),
    }


def metric_money(value: str) -> float:
    return parse_money((value or "0").replace("+", "").replace("−", "-"))


def metric_float(value: str) -> float:
    try:
        return float(value or 0)
    except ValueError:
        return 0.0


def metric_int(value: str) -> int:
    try:
        return int(value or 0)
    except ValueError:
        return 0


def get_trade_scroll_state() -> dict:
    js = """
(() => {
  const table = document.querySelector('.ka-table');
  if (!table) return JSON.stringify({error: 'NO_TABLE'});
  let node = table;
  while (node && !(node.scrollHeight > node.clientHeight + 10)) node = node.parentElement;
  if (!node) return JSON.stringify({error: 'NO_SCROLL_CONTAINER'});
  const rows = Array.from(document.querySelectorAll('.ka-tr.ka-row')).map(el => (el.innerText || '').trim());
  return JSON.stringify({
    scroll_top: node.scrollTop,
    scroll_height: node.scrollHeight,
    client_height: node.clientHeight,
    rows
  });
})()
"""
    return json.loads(exec_js(js))


def set_trade_scroll(scroll_top: int) -> None:
    js = f"""
(() => {{
  const table = document.querySelector('.ka-table');
  if (!table) return 'NO_TABLE';
  let node = table;
  while (node && !(node.scrollHeight > node.clientHeight + 10)) node = node.parentElement;
  if (!node) return 'NO_SCROLL_CONTAINER';
  node.scrollTop = {scroll_top};
  node.dispatchEvent(new Event('scroll', {{ bubbles: true }}));
  return 'OK';
}})()
"""
    result = exec_js(js)
    if result != "OK":
        raise RuntimeError(f"Could not scroll trade table: {result}")
    time.sleep(0.3)


def collect_trade_rows() -> list[str]:
    ensure_trades_tab()
    set_trade_scroll(0)
    seen = []
    seen_set = set()
    last_top = None
    for _ in range(80):
        state = get_trade_scroll_state()
        if state.get("error"):
            raise RuntimeError(state["error"])
        for row in state["rows"]:
            row = row.strip()
            if row and row not in seen_set:
                seen.append(row)
                seen_set.add(row)
        scroll_top = int(state["scroll_top"])
        scroll_height = int(state["scroll_height"])
        client_height = int(state["client_height"])
        if scroll_top == last_top:
            break
        last_top = scroll_top
        next_top = min(scroll_top + max(client_height - 60, 80), max(scroll_height - client_height, 0))
        if next_top == scroll_top:
            break
        set_trade_scroll(next_top)
    return seen


@dataclass
class TradeRecord:
    trade_no: int
    direction: str
    exit_time: datetime
    entry_time: datetime
    exit_signal: str
    entry_signal: str
    exit_price: float
    entry_price: float
    net_pnl_inr: float
    cum_pnl_inr: float
    raw: str


def parse_money(value: str) -> float:
    clean = value.replace(",", "").replace("\u202f", "").strip()
    multiplier = 1.0
    if clean.endswith("K"):
        clean = clean[:-1].strip()
        multiplier = 1000.0
    elif clean.endswith("M"):
        clean = clean[:-1].strip()
        multiplier = 1_000_000.0
    return float(clean) * multiplier


def parse_trade_row(row: str) -> TradeRecord | None:
    compact = re.sub(r"\s+", " ", row).strip()
    pattern = re.compile(
        r"^(?P<trade_no>\d+)(?P<direction>Long|Short) Exit Entry "
        r"(?P<exit_time>[A-Z][a-z]{2} \d{2}, \d{4}, \d{2}:\d{2}) "
        r"(?P<entry_time>[A-Z][a-z]{2} \d{2}, \d{4}, \d{2}:\d{2}) "
        r"(?P<exit_signal>Long Exit|Short Exit|EOD Exit) "
        r"(?P<entry_signal>Long|Short) "
        r"(?P<exit_price>[0-9,]+\.\d+) INR "
        r"(?P<entry_price>[0-9,]+\.\d+) INR "
        r"\d+ [0-9,.\u202fK]+ ?KINR "
        r"(?P<net_pnl>[+\-−]?[0-9,.\u202fK]+) INR [+\-−]?[0-9.,%]+ "
        r"[+\-−]?[0-9,.\u202fK]+ INR [+\-−]?[0-9.,%]+ "
        r"[+\-−]?[0-9,.\u202fK]+ INR [+\-−]?[0-9.,%]+ "
        r"(?P<cum_pnl>[+\-−]?[0-9,.\u202fK]+) INR [+\-−]?[0-9.,%]+$"
    )
    match = pattern.match(compact)
    if not match:
        return None
    data = match.groupdict()
    return TradeRecord(
        trade_no=int(data["trade_no"]),
        direction=data["direction"],
        exit_time=datetime.strptime(data["exit_time"], "%b %d, %Y, %H:%M"),
        entry_time=datetime.strptime(data["entry_time"], "%b %d, %Y, %H:%M"),
        exit_signal=data["exit_signal"],
        entry_signal=data["entry_signal"],
        exit_price=parse_money(data["exit_price"]),
        entry_price=parse_money(data["entry_price"]),
        net_pnl_inr=parse_money(data["net_pnl"].replace("−", "-")),
        cum_pnl_inr=parse_money(data["cum_pnl"].replace("−", "-")),
        raw=row,
    )


def in_session(dt: datetime, current_settings: dict) -> bool:
    hm = dt.strftime("%H:%M")
    named = current_settings.get("named_inputs", {})
    morning_start = named.get("morning_session_start", "09:30")
    morning_end = named.get("morning_session_end", "12:00")
    afternoon_start = named.get("afternoon_session_start", "13:00")
    afternoon_end = named.get("afternoon_session_end", "15:30")
    return (morning_start <= hm <= morning_end) or (afternoon_start <= hm <= afternoon_end)


def validate_trades(trades: list[TradeRecord], current_settings: dict) -> dict:
    invalid_entry_time = [t for t in trades if not in_session(t.entry_time, current_settings)]
    overnight = [t for t in trades if t.entry_time.date() != t.exit_time.date()]
    bad_signals = [
        t
        for t in trades
        if t.entry_signal != t.direction or t.exit_signal not in {f"{t.direction} Exit", "EOD Exit"}
    ]
    return {
        "total_parsed_trades": len(trades),
        "entries_outside_session": [
            {
                "trade_no": t.trade_no,
                "direction": t.direction,
                "entry_time": t.entry_time.isoformat(sep=" "),
                "raw": t.raw,
            }
            for t in invalid_entry_time
        ],
        "overnight_trades": [
            {
                "trade_no": t.trade_no,
                "direction": t.direction,
                "entry_time": t.entry_time.isoformat(sep=" "),
                "exit_time": t.exit_time.isoformat(sep=" "),
                "raw": t.raw,
            }
            for t in overnight
        ],
        "signal_mismatches": [
            {
                "trade_no": t.trade_no,
                "direction": t.direction,
                "entry_signal": t.entry_signal,
                "exit_signal": t.exit_signal,
                "raw": t.raw,
            }
            for t in bad_signals
        ],
    }


def build_pivot_profiles(current_pivots: dict) -> dict:
    def profile(**overrides: bool) -> dict:
        base = {label: False for label in PIVOT_LABELS}
        base.update(overrides)
        return base

    return {
        "current": {label: bool(current_pivots.get(label, False)) for label in PIVOT_LABELS},
        "center_only": profile(**{"Enable Fib Center": True}),
        "s1_only": profile(**{"Enable Fib S1": True}),
        "r1_only": profile(**{"Enable Fib R1": True}),
        "s1_center": profile(**{"Enable Fib S1": True, "Enable Fib Center": True}),
        "center_r1": profile(**{"Enable Fib Center": True, "Enable Fib R1": True}),
        "s1_center_r1": profile(**{"Enable Fib S1": True, "Enable Fib Center": True, "Enable Fib R1": True}),
        "supports_plus_center": profile(
            **{
                "Enable Fib S1": True,
                "Enable Fib S2": True,
                "Enable Fib S3": True,
                "Enable Fib Center": True,
            }
        ),
        "center_plus_resistances": profile(
            **{
                "Enable Fib Center": True,
                "Enable Fib R1": True,
                "Enable Fib R2": True,
                "Enable Fib R3": True,
            }
        ),
        "all_fibs": {label: True for label in PIVOT_LABELS},
    }


def run_matrix(current_pivots: dict) -> list[dict]:
    profiles = build_pivot_profiles(current_pivots)
    results = []
    previous_metrics_text = extract_metrics_text()
    for profile_name, profile in profiles.items():
        for distance in DISTANCES:
            apply_run_settings(profile, distance)
            metrics_text = wait_for_metrics_settle(previous_metrics_text)
            previous_metrics_text = metrics_text
            metrics = parse_metrics(metrics_text)
            results.append(
                {
                    "profile": profile_name,
                    "distance": distance,
                    "metrics": metrics,
                }
            )
            print(f"Captured {profile_name} @ {distance}", file=sys.stderr)
    return results


def render_report(current_settings: dict, baseline_metrics: dict, matrix: list[dict], validation: dict) -> str:
    best_pnl = max(matrix, key=lambda x: metric_money(x["metrics"]["total_pnl_inr"]))
    best_pf = max(matrix, key=lambda x: metric_float(x["metrics"]["profit_factor"]))
    most_trades = max(matrix, key=lambda x: metric_int(x["metrics"]["total_trades"]))

    lines = []
    lines.append("# TradingView Backtest Comparison Report")
    lines.append("")
    lines.append(f"Strategy: `{STRATEGY_NAME}`")
    lines.append("Source: Active TradingView tab in Microsoft Edge")
    lines.append("")
    lines.append("## Baseline")
    lines.append("")
    lines.append(f"- Total P&L: {baseline_metrics['total_pnl_inr']} INR ({baseline_metrics['total_pnl_pct']})")
    lines.append(f"- Max drawdown: {baseline_metrics['max_drawdown_inr']} INR ({baseline_metrics['max_drawdown_pct']})")
    lines.append(f"- Total trades: {baseline_metrics['total_trades']}")
    lines.append(f"- Profitable trades: {baseline_metrics['profitable_trades_pct']}")
    lines.append(f"- Profit factor: {baseline_metrics['profit_factor']}")
    lines.append("")
    lines.append("Current settings captured from the strategy Inputs dialog:")
    lines.append("")
    lines.append("```json")
    lines.append(json.dumps({"pivot_profile": current_settings["pivot_profile"], "named_inputs": current_settings["named_inputs"]}, indent=2))
    lines.append("```")
    lines.append("")
    lines.append("## Matrix Summary")
    lines.append("")
    lines.append("| Pivot Profile | Min VWAP Distance % | Total P&L (INR) | Drawdown (INR) | Trades | Win % | Profit Factor |")
    lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: |")
    for run in matrix:
        m = run["metrics"]
        lines.append(
            f"| {run['profile']} | {run['distance']:.1f} | {m['total_pnl_inr']} | {m['max_drawdown_inr']} | {m['total_trades']} | {m['profitable_trades_pct']} | {m['profit_factor']} |"
        )
    lines.append("")
    lines.append("## Best Runs")
    lines.append("")
    lines.append(
        f"- Best P&L: `{best_pnl['profile']}` at `{best_pnl['distance']:.1f}%` -> {best_pnl['metrics']['total_pnl_inr']} INR, PF {best_pnl['metrics']['profit_factor']}, {best_pnl['metrics']['total_trades']} trades."
    )
    lines.append(
        f"- Best Profit Factor: `{best_pf['profile']}` at `{best_pf['distance']:.1f}%` -> PF {best_pf['metrics']['profit_factor']}, P&L {best_pf['metrics']['total_pnl_inr']} INR."
    )
    lines.append(
        f"- Most Trades: `{most_trades['profile']}` at `{most_trades['distance']:.1f}%` -> {most_trades['metrics']['total_trades']} trades."
    )
    lines.append("")
    lines.append("## Trade Validity Audit")
    lines.append("")
    lines.append(f"- Parsed trades from List of trades: {validation['total_parsed_trades']}")
    lines.append(f"- Entries outside configured sessions: {len(validation['entries_outside_session'])}")
    lines.append(f"- Overnight trades: {len(validation['overnight_trades'])}")
    lines.append(f"- Direction/signal mismatches: {len(validation['signal_mismatches'])}")
    lines.append("")
    if validation["entries_outside_session"]:
        lines.append("Entries outside session:")
        for item in validation["entries_outside_session"][:10]:
            lines.append(f"- Trade {item['trade_no']} {item['direction']} entered at {item['entry_time']}")
        lines.append("")
    if validation["overnight_trades"]:
        lines.append("Overnight trades:")
        for item in validation["overnight_trades"][:10]:
            lines.append(f"- Trade {item['trade_no']} {item['direction']} held from {item['entry_time']} to {item['exit_time']}")
        lines.append("")
    if validation["signal_mismatches"]:
        lines.append("Signal mismatches:")
        for item in validation["signal_mismatches"][:10]:
            lines.append(
                f"- Trade {item['trade_no']} {item['direction']} entry signal `{item['entry_signal']}`, exit signal `{item['exit_signal']}`"
            )
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    current_settings = get_current_settings()
    baseline_metrics_text = extract_metrics_text()
    baseline_metrics = parse_metrics(baseline_metrics_text)

    trade_rows = collect_trade_rows()
    parsed_trades = [trade for row in trade_rows if (trade := parse_trade_row(row))]
    validation = validate_trades(parsed_trades, current_settings)

    try:
        matrix = run_matrix(current_settings["pivot_profile"])
    finally:
        apply_run_settings(
            current_settings["pivot_profile"],
            float(current_settings["named_inputs"].get("min_price_vwap_distance_pct", DISTANCES[0])),
        )
    report_md = render_report(current_settings, baseline_metrics, matrix, validation)

    REPORT_MD.write_text(report_md, encoding="utf-8")
    REPORT_JSON.write_text(
        json.dumps(
            {
                "current_settings": current_settings,
                "baseline_metrics": baseline_metrics,
                "matrix": matrix,
                "trade_validation": validation,
                "parsed_trades": [trade.__dict__ for trade in parsed_trades],
            },
            indent=2,
            default=str,
        ),
        encoding="utf-8",
    )
    print(str(REPORT_MD))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
