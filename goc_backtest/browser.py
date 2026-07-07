from __future__ import annotations

import json
import os
import re
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .models import Candle, ExtractedOptionTrade, NormalizedTrade, ResolvedInstrument, TradeException
from .snippets import change_duration_script, chart_state_script, set_root_default_interval_script


class PlaywrightCliError(RuntimeError):
    pass


class ChartExtractionError(RuntimeError):
    pass


class EdgeBridgeError(RuntimeError):
    pass


def default_pwcli() -> Path:
    codex_home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
    return codex_home / "skills" / "playwright" / "scripts" / "playwright_cli.sh"


@dataclass
class GoChartingBrowser:
    session: str
    headful: bool = False
    auth_state: Path | None = None
    pwcli: Path = default_pwcli()
    gocharting_url: str = "https://gocharting.com/terminal"

    def ensure_open(self) -> None:
        args = [str(self.pwcli), "--session", self.session, "open", self.gocharting_url]
        if self.headful:
            args.append("--headed")
        self._run(args, expect_result=False)
        if self.auth_state and self.auth_state.exists():
            self._run(
                [str(self.pwcli), "--session", self.session, "state-load", str(self.auth_state)],
                expect_result=False,
            )

    def capture_auth(self, auth_state: Path) -> None:
        self.ensure_open()
        print("Complete GoCharting login in the opened browser, then press Enter to save auth state.")
        input()
        auth_state.parent.mkdir(parents=True, exist_ok=True)
        self._run(
            [str(self.pwcli), "--session", self.session, "state-save", str(auth_state)],
            expect_result=False,
        )

    def extract_trade(
        self,
        trade: NormalizedTrade,
        contract: ResolvedInstrument,
        desired_interval: str = "5m",
    ) -> ExtractedOptionTrade:
        self.ensure_open()
        self._goto(contract.exchange, contract.symbol)
        state = self._chart_state(expected_symbol=contract.symbol)
        notes: list[str] = []

        if state["mainInterval"] != desired_interval:
            notes.extend(self._attempt_interval_change(desired_interval))
            state = self._chart_state()

        if state["mainInterval"] != desired_interval:
            raise ChartExtractionError(
                f"GoCharting stayed on {state['mainInterval']} instead of {desired_interval}"
            )

        bars = [candle_from_json(item) for item in state["bars"]]
        entry_candle, entry_note = pick_trade_candle(bars, trade.entry_time, "entry")
        exit_candle, exit_note = pick_trade_candle(bars, trade.exit_time, "exit")
        if entry_note:
            notes.append(entry_note)
        if exit_note:
            notes.append(exit_note)

        window = [bar for bar in bars if entry_candle.date_str <= bar.date_str < exit_candle.date_str]
        if not window:
            window = [entry_candle]

        option_entry_price = entry_candle.open
        option_exit_price = exit_candle.open
        high_water = max(bar.high for bar in window)
        low_water = min(bar.low for bar in window)
        option_points_captured = round(option_exit_price - option_entry_price, 4)
        option_points_mfe = round(high_water - option_entry_price, 4)
        option_points_mae = round(low_water - option_entry_price, 4)
        option_pnl_per_unit = option_points_captured
        option_gross_pnl = round(option_pnl_per_unit * trade.quantity, 4)

        return ExtractedOptionTrade(
            trade=trade,
            contract=contract,
            chart_interval=state["mainInterval"],
            entry_candle=entry_candle,
            exit_candle=exit_candle,
            option_entry_price=option_entry_price,
            option_exit_price=option_exit_price,
            option_points_captured=option_points_captured,
            option_points_mfe=option_points_mfe,
            option_points_mae=option_points_mae,
            option_pnl_per_unit=option_pnl_per_unit,
            option_gross_pnl=option_gross_pnl,
            option_profitable=option_points_captured > 0,
            notes="; ".join(notes),
        )

    def _attempt_interval_change(self, desired_interval: str) -> list[str]:
        notes: list[str] = []

        interval_map = {
            "1m": ("1 Minute", 1, 60, 1),
            "5m": ("5 Minutes", 5, 300, 4),
        }
        title, units, interval_seconds, resolution_id = interval_map[desired_interval]
        strategies: list[tuple[str, list[str]]] = [
            (
                "persist_default_interval",
                [
                    "eval",
                    set_root_default_interval_script(desired_interval),
                ],
            ),
            ("reload_after_persist", ["reload"]),
            (
                "change_duration_action",
                [
                    "eval",
                    change_duration_script(
                        interval=desired_interval,
                        title=title,
                        units=units,
                        interval_seconds=interval_seconds,
                        resolution_id=resolution_id,
                    ),
                ],
            ),
        ]

        for name, command in strategies:
            try:
                self._run([str(self.pwcli), "--session", self.session, *command], expect_result=False)
                notes.append(f"{name}:ok")
                time.sleep(1.2)
                current = self._chart_state()
                if current["mainInterval"] == desired_interval:
                    notes.append("interval_switch:success")
                    return notes
            except Exception as error:  # noqa: BLE001
                notes.append(f"{name}:failed:{error}")

        notes.append("interval_switch:failed")
        return notes

    def _goto(self, exchange: str, ticker: str) -> None:
        url = f"{self.gocharting_url}?ticker={exchange}:{ticker}"
        self._run([str(self.pwcli), "--session", self.session, "goto", url], expect_result=False)

    def _chart_state(self, expected_symbol: str | None = None) -> dict[str, Any]:
        result = self._run(
            [str(self.pwcli), "--session", self.session, "eval", chart_state_script()],
            expect_result=True,
        )
        if result.get("timeout"):
            raise ChartExtractionError(f"Chart did not load: {result}")
        if expected_symbol is not None and result.get("securitySymbol") not in {None, expected_symbol}:
            raise ChartExtractionError(
                f"Loaded {result.get('securitySymbol')} instead of expected {expected_symbol}"
            )
        return result

    def _run(self, args: list[str], expect_result: bool) -> dict[str, Any]:
        proc = subprocess.run(args, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise PlaywrightCliError(proc.stderr.strip() or proc.stdout.strip())
        if not expect_result:
            return {}
        return parse_playwright_result(proc.stdout)


def candle_from_json(payload: dict[str, Any]) -> Candle:
    return Candle(
        date_str=payload["date_str"],
        open=float(payload["open"]),
        high=float(payload["high"]),
        low=float(payload["low"]),
        close=float(payload["close"]),
        volume=float(payload["volume"]) if payload.get("volume") is not None else None,
        open_interest=float(payload["open_interest"]) if payload.get("open_interest") is not None else None,
    )


def format_trade_timestamp(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:00+05:30")


def pick_trade_candle(bars: list[Candle], target_time: datetime, label: str) -> tuple[Candle, str]:
    target_key = format_trade_timestamp(target_time)
    exact = next((bar for bar in bars if bar.date_str == target_key), None)
    if exact:
        return exact, ""

    target_dt = datetime.fromisoformat(target_key)
    forward_limit = target_dt + timedelta(minutes=5)
    next_bar = next(
        (
            bar
            for bar in bars
            if target_dt < datetime.fromisoformat(bar.date_str) <= forward_limit
        ),
        None,
    )
    if next_bar:
        return next_bar, f"{label}_candle_fallback:{target_key}->{next_bar.date_str}"

    backward_limit = target_dt - timedelta(minutes=5)
    previous_candidates = [
        bar
        for bar in bars
        if backward_limit <= datetime.fromisoformat(bar.date_str) < target_dt
    ]
    if previous_candidates:
        previous_bar = previous_candidates[-1]
        return previous_bar, f"{label}_candle_fallback:{target_key}->{previous_bar.date_str}"

    raise ChartExtractionError(f"Missing {label} candle for {target_key}")


def parse_playwright_result(stdout: str) -> dict[str, Any]:
    match = re.search(r"### Result\n(?P<body>.*?)(?:\n### |\Z)", stdout, re.S)
    if not match:
        raise PlaywrightCliError(f"Unable to parse Playwright result from:\n{stdout}")
    body = match.group("body").strip()
    return json.loads(body)


def build_trade_exception(
    trade: NormalizedTrade,
    requested_strike: int,
    stage: str,
    error: Exception,
) -> TradeException:
    return TradeException(
        trade_no=trade.trade_no,
        underlying=trade.underlying,
        entry_time=trade.entry_time,
        direction=trade.direction,
        option_side=trade.option_side,
        requested_strike=requested_strike,
        stage=stage,
        reason=type(error).__name__,
        details=str(error),
    )


@dataclass
class EdgeLiveBrowser:
    app_name: str = "Microsoft Edge"
    gocharting_url: str = "https://gocharting.com/terminal"

    def ensure_open(self) -> None:
        script = f'''
        tell application "{self.app_name}"
            if (count of windows) is 0 then
                make new window
            end if
            set targetWindow to front window
            if URL of active tab of targetWindow contains "gocharting.com/terminal" then
                activate
                return URL of active tab of targetWindow
            end if
            repeat with tabIndex from 1 to count of tabs of targetWindow
                if URL of tab tabIndex of targetWindow contains "gocharting.com/terminal" then
                    set active tab index of targetWindow to tabIndex
                    activate
                    return URL of active tab of targetWindow
                end if
            end repeat
            tell targetWindow
                make new tab with properties {{URL:"{self.gocharting_url}"}}
                set active tab index to (count of tabs)
            end tell
            activate
            return URL of active tab of targetWindow
        end tell
        '''
        self._osascript(script)
        time.sleep(2)

    def extract_trade(
        self,
        trade: NormalizedTrade,
        contract: ResolvedInstrument,
        desired_interval: str = "5m",
    ) -> ExtractedOptionTrade:
        self.ensure_open()
        errors: list[str] = []
        for attempt in range(1, 4):
            self._set_active_url(f"{self.gocharting_url}?ticker={contract.exchange}:{contract.symbol}")
            time.sleep(2)
            try:
                return self._extract_trade_once(
                    trade=trade,
                    contract=contract,
                    desired_interval=desired_interval,
                    attempt=attempt,
                )
            except (ChartExtractionError, EdgeBridgeError, json.JSONDecodeError) as error:
                errors.append(f"attempt_{attempt}:{type(error).__name__}:{error}")
                time.sleep(1.5)
        raise ChartExtractionError("; ".join(errors))

    def _extract_trade_once(
        self,
        trade: NormalizedTrade,
        contract: ResolvedInstrument,
        desired_interval: str,
        attempt: int,
    ) -> ExtractedOptionTrade:
        state = self._chart_state(expected_symbol=contract.symbol)
        if state["mainInterval"] != desired_interval:
            notes = self._attempt_live_interval_change(desired_interval)
            state = self._chart_state(expected_symbol=contract.symbol)
            if state["mainInterval"] != desired_interval:
                raise ChartExtractionError(
                    f"Live Edge GoCharting tab stayed on {state['mainInterval']} instead of {desired_interval}"
                    f" after {'; '.join(notes)}"
                )

        notes = [f"edge_live_attempt_{attempt}"]
        bars = [candle_from_json(item) for item in state["bars"]]

        entry_note = ""
        exit_note = ""
        try:
            entry_candle, entry_note = pick_trade_candle(bars, trade.entry_time, "entry")
            exit_candle, exit_note = pick_trade_candle(bars, trade.exit_time, "exit")
        except ChartExtractionError as initial_error:
            if self._needs_goto_backfill(bars, trade):
                goto_result = self._goto_trade_datetime(trade.entry_time)
                notes.append(goto_result)
                state = self._chart_state(expected_symbol=contract.symbol)
                bars = [candle_from_json(item) for item in state["bars"]]
                entry_candle, entry_note = pick_trade_candle(bars, trade.entry_time, "entry")
                exit_candle, exit_note = pick_trade_candle(bars, trade.exit_time, "exit")
            else:
                raise initial_error
        if entry_note:
            notes.append(entry_note)
        if exit_note:
            notes.append(exit_note)

        window = [bar for bar in bars if entry_candle.date_str <= bar.date_str < exit_candle.date_str]
        if not window:
            window = [entry_candle]

        option_entry_price = entry_candle.open
        option_exit_price = exit_candle.open
        option_points_captured = round(option_exit_price - option_entry_price, 4)
        option_points_mfe = round(max(bar.high for bar in window) - option_entry_price, 4)
        option_points_mae = round(min(bar.low for bar in window) - option_entry_price, 4)
        option_pnl_per_unit = option_points_captured
        option_gross_pnl = round(option_pnl_per_unit * trade.quantity, 4)

        return ExtractedOptionTrade(
            trade=trade,
            contract=contract,
            chart_interval=state["mainInterval"],
            entry_candle=entry_candle,
            exit_candle=exit_candle,
            option_entry_price=option_entry_price,
            option_exit_price=option_exit_price,
            option_points_captured=option_points_captured,
            option_points_mfe=option_points_mfe,
            option_points_mae=option_points_mae,
            option_pnl_per_unit=option_pnl_per_unit,
            option_gross_pnl=option_gross_pnl,
            option_profitable=option_points_captured > 0,
            notes="; ".join(notes),
        )

    def _needs_goto_backfill(self, bars: list[Candle], trade: NormalizedTrade) -> bool:
        if not bars:
            return True
        entry_key = format_trade_timestamp(trade.entry_time)
        exit_key = format_trade_timestamp(trade.exit_time)
        return entry_key < bars[0].date_str or exit_key > bars[-1].date_str

    def _goto_trade_datetime(self, target_time: datetime) -> str:
        target_value = target_time.strftime("%Y-%m-%dT%H:%M")
        result = self._execute_js(
            f"""
            (function(){{
              const btn = document.getElementById('go-to-date-btn');
              if (!btn) return 'goto:missing_button';
              btn.click();
              const input = document.querySelector('input[name="datetime"]');
              if (!input) return 'goto:missing_input';
              input.value = {target_value!r};
              input.dispatchEvent(new Event('input', {{ bubbles: true }}));
              input.dispatchEvent(new Event('change', {{ bubbles: true }}));
              const apply = Array.from(document.querySelectorAll('button'))
                .find((el) => (el.innerText || '').trim() === 'Apply');
              if (!apply) return 'goto:missing_apply';
              apply.click();
              return 'goto:applied:{target_value}';
            }})()
            """
        )
        time.sleep(4)
        return result or f"goto:applied:{target_value}"

    def _attempt_live_interval_change(self, desired_interval: str) -> list[str]:
        notes: list[str] = []
        interval_map = {
            "1m": ("1 Minute", 1, 60, 1),
            "5m": ("5 Minutes", 5, 300, 4),
        }
        title, units, interval_seconds, resolution_id = interval_map[desired_interval]
        try:
            open_result = self._execute_js(
                "(() => { const btn = document.getElementById('interval-selector-btn');"
                " if (!btn) return 'missing_button'; btn.click(); return 'opened'; })()"
            )
            notes.append(f"ui_open:{open_result or 'ok'}")
            time.sleep(0.4)
            select_result = self._execute_js(
                f"(() => {{ const item = [...document.querySelectorAll('#interval-selector-menu *')]"
                f".find((el) => ((el.innerText || '').trim().startsWith({title!r})));"
                " if (!item) return 'missing_item'; item.click(); return 'clicked'; })()"
            )
            notes.append(f"ui_select:{select_result or 'ok'}")
            time.sleep(1.2)
            current = self._chart_state()
            if current["mainInterval"] == desired_interval:
                notes.append("interval_switch:success")
                return notes
        except Exception as error:  # noqa: BLE001
            notes.append(f"ui_select:failed:{error}")

        strategies = [
            ("persist_default_interval", set_root_default_interval_script(desired_interval)),
            (
                "change_duration_action",
                change_duration_script(
                    interval=desired_interval,
                    title=title,
                    units=units,
                    interval_seconds=interval_seconds,
                    resolution_id=resolution_id,
                ),
            ),
        ]

        for name, script in strategies:
            try:
                result = self._execute_js(f"({script})()")
                notes.append(f"{name}:{result or 'ok'}")
                time.sleep(1.2)
                current = self._chart_state()
                if current["mainInterval"] == desired_interval:
                    notes.append("interval_switch:success")
                    return notes
            except Exception as error:  # noqa: BLE001
                notes.append(f"{name}:failed:{error}")

        notes.append("interval_switch:failed")
        return notes

    def _chart_state(self, expected_symbol: str | None = None) -> dict[str, Any]:
        bridge_script = """
        (function(){
          var s=document.createElement("script");
          s.textContent="(function(){var rs=window.rootReduxStore&&window.rootReduxStore.getState?window.rootReduxStore.getState():null;var c=rs&&rs.chartComponentList&&rs.chartComponentList[0]||null;var main=c&&c.dataStore&&c.dataStore.getState?c.dataStore.getState().main:null;document.documentElement.dataset.codexBridge=JSON.stringify({title:document.title||null,defaultInterval:rs&&rs.defaultInterval||null,interval:c&&c.store&&c.store.getState?c.store.getState().interval:null,mainInterval:main&&main.interval||null,securitySymbol:main&&main.security&&main.security.symbol||null,bars:main&&main.mainChartData?main.mainChartData.map(function(bar){return {date_str:bar.date_str,open:bar.open,high:bar.high,low:bar.low,close:bar.close,volume:bar.volume,open_interest:bar.open_interest};}):null});})();";
          document.documentElement.appendChild(s);
          s.remove();
          return document.documentElement.dataset.codexBridge;
        })()
        """

        for _ in range(60):
            payload = self._execute_js(bridge_script)
            if not payload:
                time.sleep(1)
                continue
            try:
                data = json.loads(payload)
            except json.JSONDecodeError:
                time.sleep(1)
                continue
            if data.get("bars") and (expected_symbol is None or data.get("securitySymbol") == expected_symbol):
                return data
            time.sleep(1)
        raise ChartExtractionError("Timed out waiting for Edge live chart bars")

    def _get_active_url(self) -> str:
        return self._osascript(f'tell application "{self.app_name}" to get URL of active tab of front window')

    def _set_active_url(self, url: str) -> None:
        self._osascript(
            f'tell application "{self.app_name}" to set URL of active tab of front window to "{url}"'
        )

    def _execute_js(self, script: str) -> str:
        one_line = " ".join(line.strip() for line in script.strip().splitlines())
        escaped = one_line.replace("\\", "\\\\").replace('"', '\\"')
        return self._osascript(
            f'tell application "{self.app_name}" to execute active tab of front window javascript "{escaped}"'
        )

    def _osascript(self, script: str) -> str:
        proc = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise EdgeBridgeError(proc.stderr.strip() or proc.stdout.strip())
        return proc.stdout.strip()
