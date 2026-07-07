from __future__ import annotations

import json
import re
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .models import TradingViewRuntimeStatus


APP_NAME = "TradingView"
TV_CLI = Path("/Users/sajal/tradingview-mcp-jackson/src/cli/index.js")
TV_DEBUG_LAUNCHER = Path("/Users/sajal/Documents/AlgoPine/scripts/ensure_tradingview_debug.sh")
TV_HEALTHCHECK = Path("/Users/sajal/Documents/AlgoPine/scripts/tradingview_healthcheck.mjs")
NODE = Path("/opt/homebrew/bin/node")
if not NODE.exists():
    NODE = Path("/usr/local/bin/node")
if not NODE.exists():
    NODE = Path("node")
SYNC_ATTEMPTS = 2


@dataclass(slots=True)
class TradingViewAccessibilitySyncResult:
    status: str
    detail: str
    mode: str = "ax"
    applied_symbols: list[str] | None = None


def get_tradingview_runtime_status() -> TradingViewRuntimeStatus:
    health = _run_healthcheck(repair=False)
    if health:
        return _status_from_healthcheck(health)

    if not _is_app_running():
        return TradingViewRuntimeStatus(status="stopped", detail="TradingView Desktop is not running.")

    try:
        window_title = _get_window_title()
    except RuntimeError as error:
        return TradingViewRuntimeStatus(
            status="degraded",
            accessibility_ready=False,
            detail=str(error),
        )

    return TradingViewRuntimeStatus(
        status="running",
        window_title=window_title or None,
        accessibility_ready=True,
    )


def ensure_tradingview_runtime() -> TradingViewRuntimeStatus:
    health = _run_healthcheck(repair=True)
    if health:
        status = _status_from_healthcheck(health)
        if status.status == "running":
            return status

    if not _is_app_running():
        _launch_repaired_tradingview()
        for _ in range(40):
            if _is_app_running():
                break
            time.sleep(0.25)
    health = _run_healthcheck(repair=True)
    if health:
        status = _status_from_healthcheck(health)
        if status.status == "running":
            return status

    _run_applescript(
        """
        tell application "TradingView" to activate
        delay 0.2
        tell application "System Events"
          tell process "TradingView"
            set frontmost to true
            try
              set position of window 1 to {40, 40}
              set size of window 1 to {1600, 1000}
            end try
          end tell
        end tell
        """
    )
    if not _wait_for_window_ready(timeout_seconds=10):
        _launch_repaired_tradingview()
        if _wait_for_window_ready(timeout_seconds=10):
            return get_tradingview_runtime_status()
        return TradingViewRuntimeStatus(
            status="degraded",
            accessibility_ready=False,
            detail="TradingView launched but its main window did not become available to Accessibility.",
        )
    return get_tradingview_runtime_status()


def _run_healthcheck(*, repair: bool) -> dict[str, Any] | None:
    if not TV_HEALTHCHECK.exists():
        return None
    cmd = [str(NODE), str(TV_HEALTHCHECK)]
    if repair:
        cmd.append("--repair")
    try:
        completed = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=180 if repair else 12,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {
            "status": "degraded",
            "detail": "TradingView CDP healthcheck timed out.",
            "success": False,
        }
    raw = (completed.stdout or completed.stderr or "").strip()
    if not raw:
        return None
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return {
            "status": "degraded",
            "detail": f"TradingView CDP healthcheck returned non-JSON output: {raw}",
            "success": False,
        }
    if completed.returncode != 0 and payload.get("status") == "running":
        payload["status"] = "degraded"
    return payload


def _status_from_healthcheck(payload: dict[str, Any]) -> TradingViewRuntimeStatus:
    raw_status = str(payload.get("status") or "degraded")
    status = raw_status if raw_status in {"running", "stopped", "unavailable", "degraded"} else "degraded"
    detail = str(payload.get("detail") or payload.get("reason") or "")
    repair_action = payload.get("repair_action")
    if repair_action:
        detail = f"{detail} Repaired by {repair_action}."
    return TradingViewRuntimeStatus(
        status=status,  # type: ignore[arg-type]
        window_title=payload.get("window_title") or (payload.get("target") or {}).get("title"),
        accessibility_ready=False,
        detail=detail or None,
    )


def _get_cdp_chart_title() -> str | None:
    try:
        with urllib.request.urlopen("http://127.0.0.1:9222/json/list", timeout=3) as response:
            targets = json.loads(response.read().decode("utf-8"))
    except (OSError, urllib.error.URLError, TimeoutError, json.JSONDecodeError):
        return None
    for target in targets:
        if target.get("type") == "page" and "tradingview.com/chart/" in str(target.get("url") or ""):
            return str(target.get("title") or target.get("url") or "TradingView chart")
    return None


def sync_watchlist_via_accessibility(watchlist_name: str, symbols: list[str]) -> TradingViewAccessibilitySyncResult:
    normalized_symbols = [symbol.strip().upper() for symbol in symbols if symbol.strip()]
    last_error = "TradingView accessibility sync did not run."

    for attempt in range(1, SYNC_ATTEMPTS + 1):
        runtime = ensure_tradingview_runtime()
        if runtime.status != "running":
            last_error = runtime.detail or "TradingView runtime is unavailable."
            time.sleep(0.5)
            continue

        try:
            if not _wait_for_window_ready(timeout_seconds=6):
                raise RuntimeError("TradingView window is not ready.")
            _dismiss_transient_ui()
            _ensure_watchlist_panel_open()
            _switch_watchlist(watchlist_name)
            _clear_current_watchlist()
            if normalized_symbols:
                _add_symbols(normalized_symbols)
            observed = _verify_watchlist_symbols(normalized_symbols)
            return TradingViewAccessibilitySyncResult(
                status="synced",
                detail=f"TradingView watchlist {watchlist_name} matched the requested symbol set.",
                applied_symbols=observed,
            )
        except RuntimeError as error:
            last_error = str(error)
            if attempt < SYNC_ATTEMPTS:
                _dismiss_transient_ui()
                time.sleep(1.0)
                continue

    return TradingViewAccessibilitySyncResult(
        status="failed",
        detail=last_error,
        applied_symbols=[],
    )


def _verify_watchlist_symbols(expected_symbols: list[str]) -> list[str]:
    observed = _read_active_watchlist_symbols_via_cli()
    if observed is not None:
        if observed == expected_symbols:
            return observed
        raise RuntimeError(
            f"TradingView CLI readback did not match the expected symbol set. expected={expected_symbols} observed={observed}"
        )

    visible = _read_visible_symbols_from_ax(expected_symbols)
    if visible == expected_symbols:
        return visible
    raise RuntimeError(
        f"TradingView accessibility readback did not match the expected visible symbol set. expected={expected_symbols} observed={visible}"
    )


def _read_active_watchlist_symbols_via_cli() -> list[str] | None:
    if not TV_CLI.exists():
        return None
    try:
        probe = subprocess.run(
            ["node", str(TV_CLI), "watchlist", "get"],
            capture_output=True,
            text=True,
            timeout=12,
        )
    except subprocess.TimeoutExpired:
        return None
    raw = (probe.stdout or probe.stderr or "").strip()
    if probe.returncode != 0 or not raw:
        return None
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return None
    rows = payload.get("symbols")
    if not isinstance(rows, list):
        return None
    normalized: list[str] = []
    for row in rows:
        symbol = row.get("symbol") if isinstance(row, dict) else row
        if symbol:
            normalized.append(str(symbol).strip().upper())
    return normalized


def _read_visible_symbols_from_ax(expected_symbols: list[str]) -> list[str]:
    raw = _run_applescript(
        """
        on append_if_present(outputLines, candidateValue)
          if candidateValue is missing value then return outputLines
          try
            set textValue to candidateValue as text
          on error
            return outputLines
          end try
          if textValue is "" then return outputLines
          copy textValue to end of outputLines
          return outputLines
        end append_if_present

        set outputLines to {}
        tell application "System Events"
          tell process "TradingView"
            repeat with elementRef in entire contents of window 1
              try
                set outputLines to my append_if_present(outputLines, name of elementRef)
              end try
              try
                set outputLines to my append_if_present(outputLines, value of elementRef)
              end try
              try
                set outputLines to my append_if_present(outputLines, description of elementRef)
              end try
            end repeat
          end tell
        end tell
        return outputLines as string
        """
    )
    expected_by_symbol = [item.split(":", 1)[1] if ":" in item else item for item in expected_symbols]
    allowed = set(expected_by_symbol)
    observed: list[str] = []
    seen: set[str] = set()
    for line in raw.splitlines():
        line = line.strip().upper()
        match = re.match(r"^[A-Z0-9&._-]\s+([A-Z0-9&._-]+)$", line)
        candidate = match.group(1) if match else line
        if candidate in allowed and candidate not in seen:
            observed.append(f"NSE:{candidate}")
            seen.add(candidate)
    return observed


def _add_symbols(symbols: list[str]) -> None:
    _press_named_element("Add symbol")
    _wait_for_element("Symbol, ISIN, or CUSIP", timeout_seconds=8)
    _press_named_if_exists("Stocks")
    time.sleep(0.3)
    for index, symbol in enumerate(symbols):
        _focus_search_field()
        _select_all_and_delete()
        _type_text(symbol)
        time.sleep(0.8)
        _press_return()
        time.sleep(0.6)
        if index == len(symbols) - 1:
            _press_escape()
            time.sleep(0.2)
    _press_named_if_exists("Close menu")


def _clear_current_watchlist() -> None:
    _open_watchlist_menu()
    _press_named_element("Clear list")
    time.sleep(0.5)
    for label in ("Clear", "Yes", "OK", "Delete"):
        if _press_named_if_exists(label):
            time.sleep(0.5)
            break
    _dismiss_transient_ui()


def _switch_watchlist(watchlist_name: str) -> None:
    _open_watchlist_menu()
    if _press_named_if_exists(watchlist_name):
        _wait_for_element(watchlist_name, timeout_seconds=4)
        _dismiss_transient_ui()
        return
    if _press_named_if_exists("Create new list…"):
        time.sleep(0.5)
        _type_text(watchlist_name)
        _press_return()
        time.sleep(1.0)
        _dismiss_transient_ui()
        return
    raise RuntimeError(f'Watchlist "{watchlist_name}" was not found and could not be created from the TradingView UI.')


def _ensure_watchlist_panel_open() -> None:
    if _element_exists("Add symbol"):
        return
    _press_named_element("Watchlist, details, and news")
    _wait_for_element("Add symbol", timeout_seconds=6)


def _open_watchlist_menu() -> None:
    _dismiss_transient_ui()
    _press_shift_w()
    if not _wait_for_any(("Create new list…", "Open list…", "Clear list"), timeout_seconds=4):
        raise RuntimeError("TradingView watchlist menu did not open.")


def _dismiss_transient_ui() -> None:
    _press_named_if_exists("Close menu")
    _press_escape()
    _press_escape()


def _focus_search_field() -> None:
    _press_named_element("Symbol, ISIN, or CUSIP")
    time.sleep(0.2)


def _type_text(value: str) -> None:
    _run_applescript(
        f"""
        tell application "System Events"
          keystroke {_as_apple_string(value)}
        end tell
        """
    )


def _select_all_and_delete() -> None:
    _run_applescript(
        """
        tell application "System Events"
          keystroke "a" using {command down}
          key code 51
        end tell
        """
    )


def _press_return() -> None:
    _run_applescript(
        """
        tell application "System Events"
          key code 36
        end tell
        """
    )


def _press_shift_w() -> None:
    _run_applescript(
        """
        tell application "System Events"
          keystroke "w" using {shift down}
        end tell
        """
    )


def _press_escape() -> None:
    _run_applescript(
        """
        tell application "System Events"
          key code 53
        end tell
        """,
        timeout=5,
    )


def _wait_for_any(labels: tuple[str, ...], *, timeout_seconds: float) -> bool:
    started = time.time()
    while time.time() - started < timeout_seconds:
        for label in labels:
            if _element_exists(label):
                return True
        time.sleep(0.2)
    return False


def _wait_for_element(label: str, *, timeout_seconds: float) -> bool:
    return _wait_for_any((label,), timeout_seconds=timeout_seconds)


def _wait_for_window_ready(*, timeout_seconds: float) -> bool:
    started = time.time()
    while time.time() - started < timeout_seconds:
        try:
            title = _get_window_title()
        except RuntimeError:
            time.sleep(0.2)
            continue
        if title:
            return True
        time.sleep(0.2)
    return False


def _press_named_if_exists(label: str) -> bool:
    try:
        _press_named_element(label)
        return True
    except RuntimeError:
        return False


def _press_named_element(label: str) -> None:
    script = f"""
    on value_matches(elementRef, targetText)
      try
        if (name of elementRef as text) is targetText then return true
      end try
      try
        if (value of elementRef as text) is targetText then return true
      end try
      try
        if (description of elementRef as text) is targetText then return true
      end try
      return false
    end value_matches

    tell application "TradingView" to activate
    delay 0.1
    tell application "System Events"
      tell process "TradingView"
        set frontmost to true
        if not (exists window 1) then error "TradingView window is not ready."
        set targetElement to missing value
        repeat with elementRef in entire contents of window 1
          if my value_matches(elementRef, {_as_apple_string(label)}) then
            set targetElement to elementRef
            exit repeat
          end if
        end repeat
        if targetElement is missing value then error "Element not found: " & {_as_apple_string(label)}
        try
          perform action "AXPress" of targetElement
        on error
          click targetElement
        end try
      end tell
    end tell
    """
    _run_applescript(script, timeout=20)


def _element_exists(label: str) -> bool:
    script = f"""
    on value_matches(elementRef, targetText)
      try
        if (name of elementRef as text) is targetText then return true
      end try
      try
        if (value of elementRef as text) is targetText then return true
      end try
      try
        if (description of elementRef as text) is targetText then return true
      end try
      return false
    end value_matches

    tell application "System Events"
      tell process "TradingView"
        if not (exists window 1) then return "false"
        repeat with elementRef in entire contents of window 1
          if my value_matches(elementRef, {_as_apple_string(label)}) then
            return "true"
          end if
        end repeat
      end tell
    end tell
    return "false"
    """
    try:
        return _run_applescript(script, timeout=15).strip().lower() == "true"
    except RuntimeError:
        return False


def _get_window_title() -> str:
    return _run_applescript(
        """
        tell application "System Events"
          tell process "TradingView"
            if not (exists window 1) then error "TradingView window is not available to Accessibility."
            return name of window 1
          end tell
        end tell
        """,
        timeout=10,
    ).strip()


def _is_app_running() -> bool:
    script = """
    tell application "System Events"
      return exists process "TradingView"
    end tell
    """
    return _run_applescript(script, timeout=10).strip().lower() == "true"


def _launch_repaired_tradingview() -> None:
    if TV_DEBUG_LAUNCHER.exists():
        subprocess.run(
            ["bash", str(TV_DEBUG_LAUNCHER), "9222"],
            check=False,
            capture_output=True,
            text=True,
            timeout=45,
        )
        return
    subprocess.run(["open", "-a", APP_NAME], check=False, capture_output=True)


def _run_applescript(script: str, *, timeout: int = 15) -> str:
    try:
        completed = subprocess.run(
            ["osascript", "-"],
            input=script,
            text=True,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise RuntimeError(f"osascript timed out after {timeout} seconds.") from error
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip() or "unknown osascript error"
        raise RuntimeError(detail)
    return completed.stdout.strip()


def _as_apple_string(value: str) -> str:
    return json.dumps(value)
