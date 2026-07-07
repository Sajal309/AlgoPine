#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path


TV_CLI = Path("/Users/sajal/tradingview-mcp-jackson/src/cli/index.js")
TV_DEBUG_LAUNCHER = Path("/Users/sajal/Documents/AlgoPine/scripts/ensure_tradingview_debug.sh")
DEFAULT_TV_TIMEOUT = 20
FAST_TV_TIMEOUT = 12


class SyncError(RuntimeError):
    pass


def run_tv(*args: str, timeout: int = DEFAULT_TV_TIMEOUT) -> dict:
    proc = _run_tv_once(args, timeout)
    if proc.returncode == 0:
        return _parse_tv_output(proc, args)
    raw = (proc.stdout or proc.stderr or "").strip()
    if "timed out" in raw.lower() and TV_DEBUG_LAUNCHER.exists():
        restart_tradingview_debug()
        proc = _run_tv_once(args, timeout)
    return _parse_tv_output(proc, args)


def _run_tv_once(args: tuple[str, ...], timeout: int) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["node", str(TV_CLI), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        return subprocess.CompletedProcess(
            args=exc.cmd,
            returncode=1,
            stdout=exc.stdout or "",
            stderr=f"Command {list(args)!r} timed out after {exc.timeout} seconds",
        )


def _parse_tv_output(proc: subprocess.CompletedProcess[str], args: tuple[str, ...]) -> dict:
    raw = (proc.stdout or proc.stderr or "").strip()
    if not raw:
        raise SyncError(f"TradingView CLI returned no output for: {' '.join(args)}")
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise SyncError(f"TradingView CLI returned non-JSON output for {' '.join(args)}: {raw}") from exc
    if proc.returncode != 0 or payload.get("success") is False:
        raise SyncError(payload.get("error") or f"TradingView CLI command failed: {' '.join(args)}")
    return payload


def restart_tradingview_debug() -> None:
    launch = subprocess.run(
        ["bash", str(TV_DEBUG_LAUNCHER), "9222"],
        capture_output=True,
        text=True,
        timeout=45,
    )
    if launch.returncode != 0:
        detail = (launch.stderr or launch.stdout or "").strip()
        raise SyncError(f"TradingView debug relaunch failed: {detail or 'no output'}")


def ui_eval(expression: str, timeout: int = DEFAULT_TV_TIMEOUT):
    return run_tv("ui", "eval", expression, timeout=timeout).get("result")


def watchlist_get() -> dict:
    return run_tv("watchlist", "get", timeout=FAST_TV_TIMEOUT)


def watchlist_add(symbol: str) -> dict:
    return run_tv("watchlist", "add", symbol, timeout=DEFAULT_TV_TIMEOUT)


def ensure_watchlist_panel() -> None:
    state = watchlist_get()
    if state.get("source") != "panel_closed":
        return
    run_tv("ui", "click", "--by", "data-name", "--value", "base", timeout=FAST_TV_TIMEOUT)
    time.sleep(0.8)
    state = watchlist_get()
    if state.get("source") == "panel_closed":
        raise SyncError("TradingView watchlist panel is closed and could not be opened automatically.")


def active_watchlist_name() -> str:
    result = ui_eval(
        """
        (function(){
          const btn = document.querySelector('[data-name="watchlists-button"]');
          return btn ? (btn.textContent || '').trim() : '';
        })()
        """
    )
    return str(result or "").strip()


def click_visible_exact_text(text: str) -> bool:
    result = ui_eval(
        f"""
        (function(){{
          const target = {json.dumps(text)};
          const candidates = Array.from(document.querySelectorAll('button,div,span,[role="menuitem"],[role="button"],[class*="item"]'));
          const matches = candidates.filter((node) => {{
            const label = (node.textContent || '').trim();
            const rect = node.getBoundingClientRect();
            const style = window.getComputedStyle(node);
            return (
              label === target &&
              rect.width > 0 &&
              rect.height > 0 &&
              style.visibility !== 'hidden' &&
              style.display !== 'none'
            );
          }});
          matches.sort((a, b) => {{
            const ar = a.getBoundingClientRect();
            const br = b.getBoundingClientRect();
            return (ar.width * ar.height) - (br.width * br.height);
          }});
          const el = matches[0];
          if (!el) return {{ clicked: false }};
          const rect = el.getBoundingClientRect();
          const x = rect.left + rect.width / 2;
          const y = rect.top + rect.height / 2;
          for (const type of ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click']) {{
            el.dispatchEvent(new MouseEvent(type, {{
              bubbles: true,
              cancelable: true,
              view: window,
              clientX: x,
              clientY: y,
            }}));
          }}
          return {{ clicked: true, tag: el.tagName, text: (el.textContent || '').trim(), x, y }};
        }})()
        """
    )
    return bool(result and result.get("clicked"))


def click_data_name(data_name: str) -> bool:
    result = ui_eval(
        f"""
        (function(){{
          const target = {json.dumps(data_name)};
          const candidates = Array.from(document.querySelectorAll(`[data-name="${{target}}"]`));
          const matches = candidates.filter((node) => {{
            const rect = node.getBoundingClientRect();
            const style = window.getComputedStyle(node);
            return rect.width > 0 && rect.height > 0 && style.visibility !== 'hidden' && style.display !== 'none';
          }});
          matches.sort((a, b) => {{
            const ar = a.getBoundingClientRect();
            const br = b.getBoundingClientRect();
            return (ar.width * ar.height) - (br.width * br.height);
          }});
          const el = matches[0];
          if (!el) return {{ clicked: false }};
          const rect = el.getBoundingClientRect();
          const x = rect.left + rect.width / 2;
          const y = rect.top + rect.height / 2;
          for (const type of ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click']) {{
            el.dispatchEvent(new MouseEvent(type, {{
              bubbles: true,
              cancelable: true,
              view: window,
              clientX: x,
              clientY: y,
            }}));
          }}
          return {{ clicked: true, tag: el.tagName, dataName: el.getAttribute('data-name'), x, y }};
        }})()
        """,
        timeout=FAST_TV_TIMEOUT,
    )
    return bool(result and result.get("clicked"))


def open_watchlist_menu() -> None:
    if _watchlist_menu_is_open():
        return
    if not click_data_name("watchlists-button"):
        run_tv("ui", "click", "--by", "data-name", "--value", "watchlists-button", timeout=FAST_TV_TIMEOUT)
    for _ in range(10):
        time.sleep(0.2)
        if _watchlist_menu_is_open():
            return
    raise SyncError("TradingView watchlist menu did not open.")


def _watchlist_menu_is_open() -> bool:
    result = ui_eval(
        """
        (function(){
          const labels = new Set(['Clear list', 'Create new list…', 'Open list…', 'Upload list…']);
          return Array.from(document.querySelectorAll('button,div,span,[role="menuitem"],[role="button"],[class*="item"]')).some((node) => {
            const label = (node.textContent || '').trim();
            const rect = node.getBoundingClientRect();
            const style = window.getComputedStyle(node);
            return labels.has(label) && rect.width > 0 && rect.height > 0 && style.visibility !== 'hidden' && style.display !== 'none';
          });
        })()
        """,
        timeout=FAST_TV_TIMEOUT,
    )
    return bool(result)


def select_watchlist(name: str) -> None:
    current = active_watchlist_name()
    if current == name:
        return
    open_watchlist_menu()
    if not click_visible_exact_text(name):
        raise SyncError(f'Watchlist "{name}" was not found in the TradingView watchlist menu.')
    for _ in range(10):
        time.sleep(0.3)
        if active_watchlist_name() == name:
            return
    raise SyncError(f'Failed to switch TradingView watchlist to "{name}".')


def clear_active_watchlist() -> None:
    current = watchlist_get()
    if int(current.get("count") or 0) == 0:
        return
    open_watchlist_menu()
    if not click_visible_exact_text("Clear list"):
        raise SyncError("TradingView watchlist menu does not expose a Clear list action.")
    time.sleep(0.4)
    if not click_visible_exact_text("Clear"):
        raise SyncError("TradingView did not show the Clear confirmation button.")
    for _ in range(15):
        time.sleep(0.5)
        if int(watchlist_get().get("count") or 0) == 0:
            return
    raise SyncError("TradingView did not clear the active watchlist.")


def add_symbols(symbols: list[str]) -> None:
    for symbol in symbols:
        expected = symbol.strip().upper()
        search_symbol = tradingview_search_symbol(expected)
        watchlist_add(search_symbol)
        for _ in range(12):
            time.sleep(0.35)
            observed = normalize_symbol_rows(watchlist_get().get("symbols") or [])
            if expected in observed:
                break
        else:
            raise SyncError(f"TradingView did not add {expected} after searching {search_symbol}.")


def tradingview_search_symbol(symbol: str) -> str:
    normalized = symbol.strip().upper()
    if normalized.startswith("NSE:"):
        return normalized.split(":", 1)[1]
    return normalized


def normalize_symbol_rows(rows: list[dict]) -> list[str]:
    normalized: list[str] = []
    for row in rows:
        symbol = row.get("symbol") if isinstance(row, dict) else None
        if symbol:
            normalized.append(str(symbol).strip().upper())
    return normalized


def sync_watchlist(name: str, symbols: list[str]) -> dict:
    ensure_watchlist_panel()
    select_watchlist(name)
    clear_active_watchlist()
    if symbols:
        add_symbols(symbols)
    final_state = watchlist_get()
    final_symbols = normalize_symbol_rows(final_state.get("symbols") or [])
    expected = [item.strip().upper() for item in symbols]
    expected_set = set(expected)
    final_set = set(final_symbols)
    missing = [symbol for symbol in expected if symbol not in final_set]
    unexpected = [symbol for symbol in final_symbols if symbol not in expected_set]
    if missing or unexpected:
        raise SyncError(
            "TradingView watchlist contents do not match the requested symbol set. "
            f"Missing: {missing or 'none'}. Unexpected: {unexpected or 'none'}. "
            f'Active watchlist: "{active_watchlist_name()}".'
        )
    return {
        "success": True,
        "watchlist_name": name,
        "count": len(final_symbols),
        "symbols": final_symbols,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Replace a named TradingView watchlist with a symbol set.")
    parser.add_argument("--name", required=True, help="TradingView watchlist name")
    parser.add_argument("symbols", nargs="*", help="Symbols to place into the watchlist")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        result = sync_watchlist(args.name, args.symbols)
    except Exception as exc:  # pragma: no cover - CLI error path
        print(json.dumps({"success": False, "error": str(exc)}, indent=2))
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
