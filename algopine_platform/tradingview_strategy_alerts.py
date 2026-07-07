from __future__ import annotations

import json
import os
import subprocess
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha1
from pathlib import Path
from typing import Any


ROOT = Path("/Users/sajal/Documents/AlgoPine")
TV_CLI = Path("/Users/sajal/tradingview-mcp-jackson/src/cli/index.js")
TV_CONNECTION = Path("/Users/sajal/tradingview-mcp-jackson/src/connection.js")
DEFAULT_MESSAGE = "{{strategy.order.alert_message}}"
DEFAULT_NIFTY_VWAP_MAX_AGE_SECONDS = int(os.environ.get("ALGOPINE_NIFTY_VWAP_MAX_AGE_SECONDS", "900"))


class TradingViewStrategyAlertError(RuntimeError):
    pass


@dataclass(frozen=True)
class StrategyAlertSpec:
    alert_name: str
    symbol: str
    strategy_name: str
    strategy_source_path: Path
    webhook_url: str
    message: str = DEFAULT_MESSAGE
    timeframe: str = "1"


@dataclass(frozen=True)
class StrategyAlert:
    alert_id: str | None
    name: str
    symbol: str | None = None
    message: str | None = None
    active: bool = True
    raw: dict[str, Any] | None = None


@dataclass(frozen=True)
class NiftyVwapRegime:
    status: str
    regime: int = 0
    close: float | None = None
    vwap: float | None = None
    diff_pct: float | None = None
    completed_at: datetime | None = None
    source: str = "tradingview_probe"
    error: str | None = None

    @property
    def available(self) -> bool:
        return self.status in {"long", "short", "neutral"}

    @property
    def long_allowed(self) -> bool:
        return self.status == "long"

    @property
    def short_allowed(self) -> bool:
        return self.status == "short"

    def to_payload(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "regime": self.regime,
            "close": self.close,
            "vwap": self.vwap,
            "diff_pct": self.diff_pct,
            "completed_at": self.completed_at.isoformat().replace("+00:00", "Z") if self.completed_at else None,
            "source": self.source,
            "error": self.error,
        }


NIFTY_VWAP_PROBE_NAME = "AlgoPine NIFTY VWAP Regime Probe"
NIFTY_VWAP_PROBE_SOURCE_PATH = ROOT / "strategies/pinescript/live_dhan_alerts/algopine_nifty_vwap_regime_probe.pine"
NIFTY_VWAP_REGIME_LABEL = "AlgoPine Regime"
NIFTY_VWAP_CLOSE_LABEL = "AlgoPine NIFTY Close"
NIFTY_VWAP_VALUE_LABEL = "AlgoPine NIFTY VWAP"
NIFTY_VWAP_DIFF_LABEL = "AlgoPine NIFTY VWAP Diff %"
NIFTY_VWAP_CANDLE_TIME_LABEL = "AlgoPine NIFTY Candle Time"


class TradingViewStrategyAlertClient:
    def __init__(self, *, tv_cli: Path = TV_CLI) -> None:
        self.tv_cli = tv_cli

    def list_alerts(self) -> list[StrategyAlert]:
        payload = self._fetch_alerts_raw()
        alerts = []
        for item in payload.get("alerts") or []:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or item.get("alert_name") or item.get("message") or "")
            symbol = _normalize_symbol_value(item.get("symbol"))
            alerts.append(
                StrategyAlert(
                    alert_id=str(item.get("alert_id")) if item.get("alert_id") is not None else None,
                    name=name,
                    symbol=str(symbol) if symbol else None,
                    message=str(item.get("message")) if item.get("message") else None,
                    active=bool(item.get("active", True)),
                    raw=item,
                )
            )
        return alerts

    def create_strategy_alert(self, spec: StrategyAlertSpec) -> StrategyAlert:
        if not spec.webhook_url:
            raise TradingViewStrategyAlertError("Dhan webhook URL is not configured.")
        if not spec.strategy_source_path.exists():
            raise TradingViewStrategyAlertError(f"Strategy source file does not exist: {spec.strategy_source_path}")

        self._switch_chart_symbol(spec.symbol)
        self._run_tv("timeframe", spec.timeframe, timeout=60)
        self._apply_strategy_to_chart(spec)

        try:
            created = self._create_strategy_alert_via_dom(spec)
        finally:
            if NIFTY_VWAP_PROBE_SOURCE_PATH.exists():
                self._apply_probe_to_chart()
        alert_id = created.get("alert_id") or created.get("id")
        return StrategyAlert(
            alert_id=str(alert_id) if alert_id else None,
            name=spec.alert_name,
            symbol=spec.symbol,
            message=spec.message,
            active=True,
            raw=created,
        )

    def delete_alert(self, *, alert_id: str | None = None, alert_name: str | None = None) -> bool:
        if alert_id:
            result = self._delete_alert_by_id(alert_id)
            if result:
                return True
        if alert_name:
            return self._delete_alert_by_name(alert_name)
        return False

    def is_strategy_flat(self, spec: StrategyAlertSpec) -> bool:
        self._switch_chart_symbol(spec.symbol)
        self._run_tv("timeframe", spec.timeframe, timeout=60)
        self._apply_strategy_to_chart(spec)
        time.sleep(1.5)
        payload = self._run_tv("data", "trades", "--max", "1", timeout=45)
        if payload.get("error"):
            raise TradingViewStrategyAlertError(str(payload["error"]))
        trades = payload.get("trades") or []
        if not trades:
            return True
        latest = trades[0] if isinstance(trades[0], dict) else {}
        text = json.dumps(latest).lower()
        return "open" not in text and "exit" in text

    def get_nifty_vwap_regime(self) -> NiftyVwapRegime:
        payload = self._run_tv("values", timeout=45)
        regime = parse_nifty_vwap_regime_values(payload)
        if regime.available:
            return regime

        fallback_regime = parse_nifty_vwap_regime_values(self._fetch_nifty_vwap_probe_raw_values())
        if fallback_regime.available or not NIFTY_VWAP_PROBE_SOURCE_PATH.exists():
            return fallback_regime if fallback_regime.available else regime

        self._apply_probe_to_chart()
        time.sleep(1.5)
        regime = parse_nifty_vwap_regime_values(self._run_tv("values", timeout=45))
        if regime.available:
            return regime
        fallback_regime = parse_nifty_vwap_regime_values(self._fetch_nifty_vwap_probe_raw_values())
        return fallback_regime if fallback_regime.available else regime

    def _apply_strategy_to_chart(self, spec: StrategyAlertSpec) -> dict[str, Any]:
        self._close_alert_dialog_if_open()
        self._remove_strategy_studies(prefix="Liquidity Sweep Confirm Stock50")
        self._remove_strategy_studies(prefix="AlgoPine NIFTY VWAP Regime Probe")
        self._run_tv("ui", "panel", "pine-editor", "open", timeout=30)
        self._run_tv("pine", "set", "--file", str(spec.strategy_source_path), timeout=90)

        last_result: dict[str, Any] = {}
        for attempt in range(3):
            compile_result = self._run_tv("pine", "compile", timeout=120)
            last_result = compile_result
            if compile_result.get("has_errors"):
                raise TradingViewStrategyAlertError(f"TradingView rejected strategy source: {compile_result.get('errors')}")

            dialog = self._handle_save_script_dialog(spec, attempt=attempt)
            if dialog.get("handled"):
                time.sleep(1.5)
                continue
            if not self._study_present(spec.strategy_name):
                add_result = self._click_add_or_update_to_chart()
                if add_result.get("clicked"):
                    time.sleep(2.0)
                    compile_result["button_clicked"] = add_result["clicked"]
                    compile_result["forced_add_to_chart"] = True
                    if self._study_present(spec.strategy_name):
                        return compile_result
                compile_result["add_to_chart_error"] = add_result.get("error") or "Add to chart did not add the strategy."
                last_result = compile_result
                continue
            if str(compile_result.get("button_clicked") or "").lower() == "pine save":
                add_result = self._click_add_or_update_to_chart()
                if add_result.get("clicked"):
                    time.sleep(2.0)
                    compile_result["button_clicked"] = add_result["clicked"]
                    compile_result["forced_add_to_chart"] = True
                    return compile_result
            return compile_result

        raise TradingViewStrategyAlertError(f"TradingView did not add {spec.strategy_name} to the chart: {last_result}")

    def _close_alert_dialog_if_open(self) -> None:
        try:
            self._eval_ui(_close_alert_dialog_dom_script(), timeout=15)
        except TradingViewStrategyAlertError:
            return

    def _study_present(self, name: str) -> bool:
        try:
            state = self._run_tv("state", timeout=30)
        except TradingViewStrategyAlertError:
            return False
        target = name.lower()
        for study in state.get("studies") or []:
            if not isinstance(study, dict):
                continue
            if target in str(study.get("name") or "").lower():
                return True
        return False

    def _handle_save_script_dialog(self, spec: StrategyAlertSpec, *, attempt: int = 0) -> dict[str, Any]:
        script_name = _script_save_name(spec, attempt=attempt)
        script = _save_script_dialog_dom_script(script_name=script_name)
        result = self._eval_ui(script, timeout=45)
        if isinstance(result, dict):
            return result
        return {"handled": False, "raw": result}

    def _click_add_or_update_to_chart(self) -> dict[str, Any]:
        script = _add_or_update_to_chart_dom_script()
        result: Any = None
        for _ in range(30):
            result = self._eval_ui_sync(script, timeout=15)
            if isinstance(result, dict) and result.get("clicked"):
                if result == {}:
                    return {"clicked": "Add to chart", "inferred": True}
                return result
            self._sleep(0.2)
        if isinstance(result, dict):
            return result
        return {"clicked": None, "raw": result}

    def _apply_probe_to_chart(self) -> dict[str, Any]:
        self._run_tv("ui", "panel", "pine-editor", "open", timeout=30)
        self._run_tv("pine", "set", "--file", str(NIFTY_VWAP_PROBE_SOURCE_PATH), timeout=90)

        last_result: dict[str, Any] = {}
        for attempt in range(3):
            compile_result = self._run_tv("pine", "compile", timeout=120)
            last_result = compile_result
            if compile_result.get("has_errors"):
                raise TradingViewStrategyAlertError(f"TradingView rejected VWAP regime probe: {compile_result.get('errors')}")

            dialog = self._eval_ui(_save_script_dialog_dom_script(script_name=f"{NIFTY_VWAP_PROBE_NAME} {attempt + 1}"), timeout=45)
            if isinstance(dialog, dict) and dialog.get("handled"):
                time.sleep(1.5)
                continue
            if str(compile_result.get("button_clicked") or "").lower() == "pine save":
                add_result = self._click_add_or_update_to_chart()
                if add_result.get("clicked"):
                    time.sleep(2.0)
                    compile_result["button_clicked"] = add_result["clicked"]
                    compile_result["forced_add_to_chart"] = True
                    return compile_result
            return compile_result

        raise TradingViewStrategyAlertError(f"TradingView kept the Save Script dialog open while applying {NIFTY_VWAP_PROBE_NAME}: {last_result}")

    def _create_strategy_alert_via_dom(self, spec: StrategyAlertSpec) -> dict[str, Any]:
        before = self.list_alerts()
        before_ids = {alert.alert_id for alert in before if alert.alert_id}

        opened = self._eval_ui(_open_create_alert_dialog_dom_script(), timeout=45)
        if not isinstance(opened, dict) or not opened.get("success"):
            raise TradingViewStrategyAlertError(str(opened.get("error") if isinstance(opened, dict) else opened))

        selection = self._select_strategy_condition(spec.strategy_name)
        if not selection.get("success"):
            raise TradingViewStrategyAlertError(str(selection.get("error") or "Could not switch alert to strategy mode."))

        message_result = self._eval_ui(
            _configure_message_dialog_dom_script(alert_name=spec.alert_name, message=spec.message),
            timeout=45,
        )
        if not isinstance(message_result, dict) or not message_result.get("success"):
            raise TradingViewStrategyAlertError(
                str(message_result.get("error") if isinstance(message_result, dict) else message_result)
            )

        notifications_result = self._eval_ui(
            _configure_notifications_dialog_dom_script(webhook_url=spec.webhook_url),
            timeout=45,
        )
        if not isinstance(notifications_result, dict) or not notifications_result.get("success"):
            raise TradingViewStrategyAlertError(
                str(notifications_result.get("error") if isinstance(notifications_result, dict) else notifications_result)
            )

        expiration_result = self._eval_ui(_configure_expiration_dom_script(), timeout=30)
        if isinstance(expiration_result, dict) and expiration_result.get("success") is False:
            raise TradingViewStrategyAlertError(str(expiration_result.get("error") or "Could not configure expiration."))

        submit_result = self._eval_ui(_submit_alert_dialog_dom_script(), timeout=45)
        if not isinstance(submit_result, dict) or not submit_result.get("success"):
            raise TradingViewStrategyAlertError(str(submit_result.get("error") if isinstance(submit_result, dict) else submit_result))

        for _ in range(10):
            self._sleep(1.0)
            after = self.list_alerts()
            created = _detect_created_alert(before_ids=before_ids, after=after, alert_name=spec.alert_name)
            if created:
                payload = dict(created.raw or {})
                payload.setdefault("alert_id", created.alert_id)
                payload.setdefault("alert_name", created.name)
                payload.setdefault("name", created.name)
                payload["success"] = True
                return payload

        raise TradingViewStrategyAlertError(
            f"TradingView did not report a created alert for {spec.alert_name}. "
            "The account may have reached its active alert limit."
        )

    def _delete_alert_by_id(self, alert_id: str) -> bool:
        script = f"""
        (function(){{
          return fetch('https://pricealerts.tradingview.com/delete_alert', {{
            method: 'POST',
            credentials: 'include',
            headers: {{ 'Content-Type': 'application/x-www-form-urlencoded' }},
            body: new URLSearchParams({{ alert_id: {json.dumps(alert_id)} }})
          }}).then(function(r) {{ return r.json(); }}).then(function(data) {{
            return {{ success: data && data.s === 'ok', raw: data }};
          }}).catch(function(e) {{ return {{ success: false, error: e.message }}; }});
        }})()
        """
        result = self._eval_ui(script, timeout=45)
        return bool(isinstance(result, dict) and result.get("success"))

    def _delete_alert_by_name(self, alert_name: str) -> bool:
        matches = [alert for alert in self.list_alerts() if alert.name == alert_name or alert.message == alert_name]
        deleted = False
        for alert in matches:
            if alert.alert_id and self._delete_alert_by_id(alert.alert_id):
                deleted = True
        return deleted

    def _fetch_alerts_raw(self) -> dict[str, Any]:
        script = """
        (function(){
          return fetch('https://pricealerts.tradingview.com/list_alerts', { credentials: 'include' })
            .then(function(r) { return r.json(); })
            .then(function(data) {
              if (data && data.s === 'ok' && Array.isArray(data.r)) {
                return {
                  success: true,
                  alerts: data.r.map(function(item) {
                    return {
                      alert_id: item.alert_id,
                      name: item.name,
                      alert_name: item.name,
                      symbol: item.pro_symbol || item.symbol,
                      message: item.message,
                      active: item.active,
                      resolution: item.resolution,
                      created: item.create_time,
                      last_fired: item.last_fire_time,
                      expiration: item.expiration,
                    };
                  })
                };
              }
              return { success: false, alerts: [], error: (data && data.errmsg) || 'Unexpected alert list response' };
            })
            .catch(function(e) { return { success: false, alerts: [], error: e.message }; });
        })()
        """
        result = self._eval_ui(script, timeout=45)
        if isinstance(result, dict) and result.get("success"):
            return result
        payload = self._run_tv("alert", "list", timeout=45)
        return {"success": True, "alerts": payload.get("alerts") or []}

    def _fetch_nifty_vwap_probe_raw_values(self) -> dict[str, Any]:
        script = f"""
        (function(){{
          const probeName = {json.dumps(NIFTY_VWAP_PROBE_NAME)};
          const chart = window.TradingViewApi?._activeChartWidgetWV?.value()?._chartWidget;
          const sources = chart?.model?.()?.model?.()?.dataSources?.() || [];
          for (const source of sources) {{
            try {{
              const meta = source.metaInfo?.();
              const name = meta?.description || meta?.shortDescription || '';
              if (!name.toLowerCase().includes(probeName.toLowerCase())) continue;
              const items = source._data?._items || source._lastBarValues?._items || [];
              const latest = items.length ? items[items.length - 1]?.value : null;
              if (!Array.isArray(latest) || latest.length < 6) continue;
              return {{
                success: true,
                study_count: 1,
                studies: [{{
                  name,
                  values: {{
                    {json.dumps(NIFTY_VWAP_REGIME_LABEL)}: latest[1],
                    {json.dumps(NIFTY_VWAP_CLOSE_LABEL)}: latest[2],
                    {json.dumps(NIFTY_VWAP_VALUE_LABEL)}: latest[3],
                    {json.dumps(NIFTY_VWAP_DIFF_LABEL)}: latest[4],
                    {json.dumps(NIFTY_VWAP_CANDLE_TIME_LABEL)}: latest[5],
                  }},
                }}],
              }};
            }} catch (e) {{}}
          }}
          return {{ success: false, study_count: 0, studies: [], error: probeName + ' raw values are unavailable.' }};
        }})()
        """
        result = self._eval_ui_sync(script, timeout=45)
        if isinstance(result, dict):
            return result
        return {"success": False, "studies": [], "error": "Unexpected VWAP raw probe response."}

    def _select_strategy_condition(self, strategy_name: str) -> dict[str, Any]:
        current = self._eval_ui(_strategy_condition_state_dom_script(strategy_name=strategy_name), timeout=20)
        if isinstance(current, dict) and current.get("strategy_selected"):
            return {"success": True, "method": "already-selected", "text": current.get("text")}

        reopen = self._eval_ui(_open_main_series_selector_dom_script(), timeout=30)
        if isinstance(reopen, dict) and reopen.get("success"):
            direct = self._eval_ui(_click_strategy_condition_option_dom_script(strategy_name=strategy_name), timeout=30)
            if isinstance(direct, dict) and direct.get("success"):
                self._sleep(0.6)
                state = self._eval_ui(_strategy_condition_state_dom_script(strategy_name=strategy_name), timeout=20)
                if isinstance(state, dict) and state.get("strategy_selected"):
                    return {"success": True, "method": "direct-click", "text": state.get("text")}

        for steps in range(1, 10):
            if steps > 1:
                reopen = self._eval_ui(_open_main_series_selector_dom_script(), timeout=30)
                if not isinstance(reopen, dict) or not reopen.get("success"):
                    continue
            for _ in range(steps):
                self._run_tv("ui", "keyboard", "ArrowDown", timeout=15)
                self._sleep(0.08)
            self._run_tv("ui", "keyboard", "Enter", timeout=15)
            self._sleep(0.6)
            state = self._eval_ui(_strategy_condition_state_dom_script(strategy_name=strategy_name), timeout=20)
            if isinstance(state, dict) and state.get("strategy_selected"):
                return {"success": True, "method": f"keyboard:{steps}", "text": state.get("text")}

        return {"success": False, "error": "Strategy condition was not selectable."}

    def _eval_ui(self, expression: str, *, timeout: int) -> Any:
        return self._eval_ui_with_function(expression, timeout=timeout, function_name="evaluateAsync")

    def _eval_ui_sync(self, expression: str, *, timeout: int) -> Any:
        return self._eval_ui_with_function(expression, timeout=timeout, function_name="evaluate")

    def _eval_ui_with_function(self, expression: str, *, timeout: int, function_name: str) -> Any:
        if not TV_CONNECTION.exists():
            raise TradingViewStrategyAlertError(f"TradingView connection module is unavailable: {TV_CONNECTION}")
        env = os.environ.copy()
        env["TV_EVAL_EXPRESSION"] = expression
        script = f"""
import {{ {function_name} }} from {json.dumps(TV_CONNECTION.as_uri())};

const expression = process.env.TV_EVAL_EXPRESSION || "";

try {{
  const result = await {function_name}(expression);
  console.log(JSON.stringify({{ success: true, result }}));
  process.exit(0);
}} catch (error) {{
  console.log(JSON.stringify({{
    success: false,
    error: error?.message || String(error),
  }}));
  process.exit(1);
}}
"""
        payload = self._run_process(["node", "--input-type=module", "-e", script], timeout=timeout, env=env)
        return payload.get("result")

    def _run_process(self, cmd: list[str], *, timeout: int, env: dict[str, str] | None = None) -> dict[str, Any]:
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
                env=env,
            )
        except subprocess.TimeoutExpired as error:
            raise TradingViewStrategyAlertError(f"TradingView command timed out: {' '.join(cmd)}") from error

        raw = (proc.stdout or proc.stderr or "").strip()
        if not raw:
            raise TradingViewStrategyAlertError(f"TradingView command returned no output: {' '.join(cmd)}")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as error:
            raise TradingViewStrategyAlertError(f"TradingView command returned non-JSON output: {raw}") from error
        if proc.returncode != 0 or payload.get("success") is False:
            raise TradingViewStrategyAlertError(str(payload.get("error") or raw))
        return payload

    def _sleep(self, seconds: float) -> None:
        time.sleep(seconds)

    def _run_tv(self, *args: str, timeout: int) -> dict[str, Any]:
        if not self.tv_cli.exists():
            raise TradingViewStrategyAlertError(f"TradingView CLI is unavailable: {self.tv_cli}")
        return self._run_process(["node", str(self.tv_cli), *args], timeout=timeout)

    def _remove_strategy_studies(self, *, prefix: str) -> None:
        try:
            state = self._run_tv("state", timeout=30)
        except TradingViewStrategyAlertError:
            return
        for study in state.get("studies") or []:
            if not isinstance(study, dict):
                continue
            study_id = str(study.get("id") or "")
            name = str(study.get("name") or "")
            if study_id and name.startswith(prefix):
                try:
                    self._run_tv("indicator", "remove", study_id, timeout=20)
                except TradingViewStrategyAlertError:
                    continue

    def _switch_chart_symbol(self, symbol: str, *, timeout: int = 90, max_retries: int = 3) -> None:
        for attempt in range(max_retries):
            result = self._run_tv("symbol", symbol, timeout=timeout)
            if result.get("chart_ready") or result.get("success"):
                if not result.get("chart_ready"):
                    self._sleep(2.0)
                return
            if attempt < max_retries - 1:
                self._sleep(2.0)

        current = self._get_current_chart_symbol()
        if current and _normalize_symbol(current) == _normalize_symbol(symbol):
            return

        raise TradingViewStrategyAlertError(
            f"Chart did not switch to {symbol} after {max_retries} attempts. "
            f"Current chart symbol: {current or 'unknown'}"
        )

    def _get_current_chart_symbol(self) -> str | None:
        script = """
        (function() {
            var symbolEl = document.querySelector('[data-name=\"legend-source-title\"]')
                || document.querySelector('[class*=\"title\"] [class*=\"apply-common-tooltip\"]');
            return symbolEl ? symbolEl.textContent.trim() : null;
        })()
        """
        result = self._eval_ui(script, timeout=15)
        if isinstance(result, str) and result.strip():
            return result.strip()
        return None

    def cleanup_duplicate_alerts(self) -> dict[str, Any]:
        alerts = self.list_alerts()
        managed_prefix = "AlgoPine|"
        managed = [a for a in alerts if a.name and managed_prefix in a.name]

        by_name: dict[str, list[StrategyAlert]] = {}
        for a in managed:
            by_name.setdefault(a.name, []).append(a)

        deleted_count = 0
        errors: list[str] = []
        for alert_name, group in sorted(by_name.items()):
            parts = alert_name.split("|")
            intended_symbol = parts[2] if len(parts) >= 4 else None

            # Keep alerts where chart symbol matches intended symbol
            matching = [a for a in group if intended_symbol and _normalize_symbol(a.symbol) == _normalize_symbol(intended_symbol)]

            # Keep only the most recent matching alert (highest alert_id)
            if matching:
                keep = max(matching, key=lambda a: int(a.alert_id) if a.alert_id and a.alert_id.isdigit() else 0)
            else:
                keep = None

            for a in group:
                if keep and a.alert_id == keep.alert_id:
                    continue
                try:
                    self.delete_alert(alert_id=a.alert_id)
                    deleted_count += 1
                except Exception as exc:
                    errors.append(f"delete {a.alert_id}: {exc}")

        return {"deleted": deleted_count, "errors": errors, "total_managed": len(managed)}


def _normalize_symbol(value: str | None) -> str:
    if not value or not isinstance(value, str):
        return ""
    return value.strip().upper().replace(" ", "")


def _script_save_name(spec: StrategyAlertSpec, *, attempt: int) -> str:
    if attempt == 0:
        return spec.strategy_name
    digest = sha1(f"{spec.strategy_source_path}:{spec.alert_name}".encode("utf-8")).hexdigest()[:8]
    return f"{spec.strategy_name} {digest}"


def _save_script_dialog_dom_script(*, script_name: str) -> str:
    return f"""
    (async function(){{
      const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
      const visible = (node) => {{
        if (!node) return false;
        const rect = node.getBoundingClientRect();
        const style = window.getComputedStyle(node);
        return rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden';
      }};
      const textOf = (node) => (node.textContent || node.getAttribute('aria-label') || '').trim();
      const setValue = (node, value) => {{
        if (!node) return false;
        const proto = node instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
        const setter = Object.getOwnPropertyDescriptor(proto, 'value').set;
        setter.call(node, value);
        node.dispatchEvent(new Event('input', {{ bubbles: true }}));
        node.dispatchEvent(new Event('change', {{ bubbles: true }}));
        return true;
      }};
      const dialogs = Array.from(document.querySelectorAll('[role="dialog"], [class*="dialog"], [class*="modal"], [data-dialog-name]')).filter(visible);
      const dialog = dialogs.find((node) => /Save Script/i.test(textOf(node)));
      if (!dialog) return {{ handled: false }};

      const input = Array.from(dialog.querySelectorAll('input')).filter(visible)[0];
      if (input) setValue(input, {json.dumps(script_name)});

      const buttons = Array.from(dialog.querySelectorAll('button, [role="button"]')).filter(visible);
      const saveButton = buttons.find((node) => /^Save$/i.test(textOf(node)));
      if (!saveButton) return {{ handled: true, success: false, error: 'Save Script dialog is open but Save button was not found' }};
      saveButton.click();

      for (let i = 0; i < 30; i += 1) {{
        await sleep(500);
        const stillOpen = Array.from(document.querySelectorAll('[role="dialog"], [class*="dialog"], [class*="modal"], [data-dialog-name]'))
          .filter(visible)
          .some((node) => /Save Script/i.test(textOf(node)));
        if (!stillOpen) return {{ handled: true, saved: true, script_name: {json.dumps(script_name)} }};
      }}

      const remainingText = textOf(dialog);
      return {{ handled: true, saved: false, script_name: {json.dumps(script_name)}, error: remainingText || 'Save Script dialog did not close' }};
    }})()
    """


def _add_or_update_to_chart_dom_script() -> str:
    return """
    (function(){
      const visible = (node) => {
        if (!node) return false;
        const rect = node.getBoundingClientRect();
        const style = window.getComputedStyle(node);
        return rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden';
      };
      const textOf = (node) => (node.textContent || node.getAttribute('aria-label') || '').trim();
      const explicit =
        document.querySelector('[data-qa-id="add-script-to-chart"]') ||
        document.querySelector('[data-qa-id="update-script-on-chart"]');
      const nodes = Array.from(document.querySelectorAll('button, [role="button"], div, span')).filter(visible);
      const target = (explicit && visible(explicit))
        ? explicit
        : nodes.find((node) => /^(Add to chart|Update on chart)(\\1)?$/i.test(textOf(node)));
      if (!target) return { clicked: null, error: 'Add to chart/Update on chart control not found' };
      const label = textOf(target) || target.getAttribute('data-qa-id') || 'Add to chart';
      target.click();
      return { clicked: label };
    })()
    """


def _open_create_alert_dialog_dom_script() -> str:
    return """
    (async function(){
      const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
      const visible = (node) => {
        if (!node) return false;
        const rect = node.getBoundingClientRect();
        const style = window.getComputedStyle(node);
        return rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden';
      };
      const existing = document.querySelector('[data-qa-id="alerts-create-edit-dialog"]');
      if (visible(existing)) {
        const closeButton = existing.querySelector('[data-name="close"]') || existing.querySelector('[aria-label="Close"]');
        if (closeButton) closeButton.click();
        await sleep(500);
      }
      const button =
        document.querySelector('[aria-label="Create alert"]') ||
        document.querySelector('[aria-label="Create Alert"]') ||
        document.querySelector('[data-name="alerts"]');
      if (!button) return { success: false, error: 'Create alert button not found' };
      button.click();
      for (let i = 0; i < 30; i += 1) {
        await sleep(200);
        const dialog = document.querySelector('[data-qa-id="alerts-create-edit-dialog"]');
        if (visible(dialog)) return { success: true };
      }
      return { success: false, error: 'Alert dialog did not open' };
    })()
    """


def _close_alert_dialog_dom_script() -> str:
    return """
    (async function(){
      const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
      const visible = (node) => {
        if (!node) return false;
        const rect = node.getBoundingClientRect();
        const style = window.getComputedStyle(node);
        return rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden';
      };
      const dialog = document.querySelector('[data-qa-id="alerts-create-edit-dialog"]');
      if (!visible(dialog)) return { closed: false };
      const closeButton = dialog.querySelector('[data-name="close"]') || dialog.querySelector('[aria-label="Close"]');
      if (closeButton) closeButton.click();
      await sleep(500);
      return { closed: true };
    })()
    """


def _open_main_series_selector_dom_script() -> str:
    return """
    (async function(){
      const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
      const visible = (node) => {
        if (!node) return false;
        const rect = node.getBoundingClientRect();
        const style = window.getComputedStyle(node);
        return rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden';
      };
      const dialog = document.querySelector('[data-qa-id="alerts-create-edit-dialog"]');
      if (!visible(dialog)) return { success: false, error: 'Alert dialog is not open' };
      const control = dialog.querySelector('[data-qa-id="ui-kit-disclosure-control main-series-select"]');
      if (!visible(control)) return { success: false, error: 'Condition selector not found' };
      control.click();
      await sleep(300);
      return { success: true };
    })()
    """


def _click_strategy_condition_option_dom_script(*, strategy_name: str) -> str:
    return f"""
    (async function(){{
      const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
      const visible = (node) => {{
        if (!node) return false;
        const rect = node.getBoundingClientRect();
        const style = window.getComputedStyle(node);
        return rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden';
      }};
      const targetName = {json.dumps(strategy_name)};
      const textOf = (node) => (node.textContent || node.getAttribute('aria-label') || '').trim();
      const containers = Array.from(document.querySelectorAll(
        '[data-qa-id="popup-menu-container main-series-select"], [role="listbox"], [data-name="menu-inner"]'
      )).filter(visible);
      const roots = containers.length ? containers : [document];
      for (const root of roots) {{
        const options = Array.from(root.querySelectorAll('[role="option"], [role="menuitem"], [data-role="menuitem"], div, span'))
          .filter(visible);
        const option = options.find((node) => textOf(node).includes(targetName));
        if (option) {{
          option.click();
          await sleep(350);
          return {{ success: true, text: textOf(option) }};
        }}
      }}
      return {{ success: false, error: 'Strategy option not found' }};
    }})()
    """


def _strategy_condition_state_dom_script(*, strategy_name: str) -> str:
    return f"""
    (function(){{
      const dialog = document.querySelector('[data-qa-id="alerts-create-edit-dialog"]');
      const text = (dialog?.textContent || '').trim();
      return {{
        strategy_selected: text.includes({json.dumps(strategy_name)}),
        text: text.slice(0, 500),
      }};
    }})()
    """


def _configure_message_dialog_dom_script(*, alert_name: str, message: str) -> str:
    return f"""
    (async function(){{
      const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
      const visible = (node) => {{
        if (!node) return false;
        const rect = node.getBoundingClientRect();
        const style = window.getComputedStyle(node);
        return rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden';
      }};
      const setValue = (node, value) => {{
        if (!node) return false;
        const proto = node instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
        const setter = Object.getOwnPropertyDescriptor(proto, 'value').set;
        setter.call(node, value);
        node.dispatchEvent(new Event('input', {{ bubbles: true }}));
        node.dispatchEvent(new Event('change', {{ bubbles: true }}));
        return true;
      }};

      const dialog = document.querySelector('[data-qa-id="alerts-create-edit-dialog"]');
      const button = dialog?.querySelector('[data-qa-id="alert-message-button"]');
      if (!visible(button)) return {{ success: false, error: 'Message button not found' }};
      button.click();

      let editor = null;
      for (let i = 0; i < 30; i += 1) {{
        await sleep(200);
        editor = document.querySelector('[data-qa-id="alerts-message-edit-dialog"]');
        if (visible(editor)) break;
      }}
      if (!visible(editor)) return {{ success: false, error: 'Message dialog did not open' }};

      const nameInput =
        editor.querySelector('[data-qa-id="ui-lib-Input-input alert-name-input"]') ||
        Array.from(editor.querySelectorAll('input')).find(visible);
      const textarea =
        editor.querySelector('textarea[data-qa-id="ui-lib-textarea-middle-slot"]') ||
        editor.querySelector('[data-qa-id="alert-message-textarea"] textarea') ||
        Array.from(editor.querySelectorAll('textarea')).find(visible);
      if (!setValue(nameInput, {json.dumps(alert_name)})) return {{ success: false, error: 'Alert name input not found' }};
      if (!setValue(textarea, {json.dumps(message)})) return {{ success: false, error: 'Alert message textarea not found' }};

      const submit = editor.querySelector('[data-qa-id="submit"]');
      if (!visible(submit)) return {{ success: false, error: 'Message submit button not found' }};
      submit.click();
      await sleep(400);
      return {{ success: true }};
    }})()
    """


def _configure_notifications_dialog_dom_script(*, webhook_url: str) -> str:
    return f"""
    (async function(){{
      const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
      const visible = (node) => {{
        if (!node) return false;
        const rect = node.getBoundingClientRect();
        const style = window.getComputedStyle(node);
        return rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden';
      }};
      const setValue = (node, value) => {{
        if (!node) return false;
        const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
        setter.call(node, value);
        node.dispatchEvent(new Event('input', {{ bubbles: true }}));
        node.dispatchEvent(new Event('change', {{ bubbles: true }}));
        return true;
      }};
      const checked = (node) => {{
        if (!node) return false;
        const input = node.matches?.('input[type="checkbox"]') ? node : node.querySelector?.('input[type="checkbox"]');
        if (input) return !!input.checked;
        const aria = node.getAttribute?.('aria-checked');
        if (aria === 'true') return true;
        if (aria === 'false') return false;
        return node.getAttribute?.('data-state') === 'checked';
      }};
      const ensureToggle = (editor, qa, desired) => {{
        const target = editor.querySelector('[data-qa-id="' + qa + '"]');
        if (!visible(target)) return qa === 'webhook' ? false : true;
        if (checked(target) !== desired) target.click();
        return true;
      }};

      const dialog = document.querySelector('[data-qa-id="alerts-create-edit-dialog"]');
      const button = dialog?.querySelector('[data-qa-id="alert-notifications-button"]');
      if (!visible(button)) return {{ success: false, error: 'Notifications button not found' }};
      button.click();

      let editor = null;
      for (let i = 0; i < 30; i += 1) {{
        await sleep(200);
        editor = document.querySelector('[data-qa-id="alerts-notifications-edit-dialog"]');
        if (visible(editor)) break;
      }}
      if (!visible(editor)) return {{ success: false, error: 'Notifications dialog did not open' }};

      if (!ensureToggle(editor, 'webhook', true)) return {{ success: false, error: 'Webhook toggle not found' }};
      ensureToggle(editor, 'notify-on-app', false);
      ensureToggle(editor, 'show-popup', false);
      ensureToggle(editor, 'send-email', false);
      ensureToggle(editor, 'play-sound', false);
      ensureToggle(editor, 'send-email-to-sms', false);
      await sleep(250);

      const webhookInput =
        editor.querySelector('[data-qa-id="ui-lib-Input-input webhook-input-input"]') ||
        Array.from(editor.querySelectorAll('input')).find((node) => visible(node) && /webhook/i.test(node.getAttribute('data-qa-id') || node.placeholder || ''));
      if (!setValue(webhookInput, {json.dumps(webhook_url)})) return {{ success: false, error: 'Webhook input not found' }};

      const submit = editor.querySelector('[data-qa-id="submit"]');
      if (!visible(submit)) return {{ success: false, error: 'Notifications submit button not found' }};
      submit.click();
      await sleep(400);
      return {{ success: true }};
    }})()
    """


def _configure_expiration_dom_script() -> str:
    return """
    (async function(){
      const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
      const visible = (node) => {
        if (!node) return false;
        const rect = node.getBoundingClientRect();
        const style = window.getComputedStyle(node);
        return rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden';
      };
      const textOf = (node) => (node.textContent || '').trim();
      const dialog = document.querySelector('[data-qa-id="alerts-create-edit-dialog"]');
      const button = dialog?.querySelector('[data-qa-id="expiration-time-dropdown-button"]');
      if (!visible(button)) return { success: true, skipped: true };
      button.click();
      await sleep(350);
      const nodes = Array.from(document.querySelectorAll('button, [role="button"], [role="option"], [role="menuitem"], div, span')).filter(visible);
      const option = nodes.find((node) => /open.?ended|maximum|max/i.test(textOf(node)));
      if (option) {
        option.click();
        await sleep(250);
      } else {
        button.click();
      }
      return { success: true };
    })()
    """


def _submit_alert_dialog_dom_script() -> str:
    return """
    (async function(){
      const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
      const visible = (node) => {
        if (!node) return false;
        const rect = node.getBoundingClientRect();
        const style = window.getComputedStyle(node);
        return rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden';
      };
      const dialog = document.querySelector('[data-qa-id="alerts-create-edit-dialog"]');
      if (!visible(dialog)) return { success: false, error: 'Alert dialog is not open' };
      const submit = dialog.querySelector('[data-qa-id="submit"]');
      if (!visible(submit)) return { success: false, error: 'Create button not found' };
      submit.click();
      await sleep(700);
      return { success: true };
    })()
    """


def _detect_created_alert(
    *,
    before_ids: set[str | None],
    after: list[StrategyAlert],
    alert_name: str,
) -> StrategyAlert | None:
    for alert in after:
        if alert.alert_id and alert.alert_id not in before_ids:
            return alert
    for alert in after:
        if alert.name == alert_name:
            return alert
    return None


def _normalize_symbol_value(value: Any) -> str | None:
    if isinstance(value, str) and value.startswith("="):
        try:
            decoded = json.loads(value[1:])
        except json.JSONDecodeError:
            return value
        if isinstance(decoded, dict):
            return str(decoded.get("symbol") or value)
    if value is None:
        return None
    return str(value)


def parse_nifty_vwap_regime_values(
    payload: dict[str, Any],
    *,
    now: datetime | None = None,
    max_age_seconds: int | None = DEFAULT_NIFTY_VWAP_MAX_AGE_SECONDS,
) -> NiftyVwapRegime:
    if isinstance(payload, dict) and payload.get("success") is False:
        return NiftyVwapRegime(
            status="unavailable",
            error=str(payload.get("error") or "TradingView data-window read failed."),
        )

    studies = payload.get("studies") if isinstance(payload, dict) else None
    if not isinstance(studies, list):
        return NiftyVwapRegime(status="unavailable", error="TradingView data-window values are unavailable.")

    values = _find_nifty_vwap_probe_values(studies)
    if not values:
        return NiftyVwapRegime(status="unavailable", error=f"{NIFTY_VWAP_PROBE_NAME} is missing from the chart.")

    regime_value = _parse_float_value(values.get(NIFTY_VWAP_REGIME_LABEL))
    close_value = _parse_float_value(values.get(NIFTY_VWAP_CLOSE_LABEL))
    vwap_value = _parse_float_value(values.get(NIFTY_VWAP_VALUE_LABEL))
    diff_value = _parse_float_value(values.get(NIFTY_VWAP_DIFF_LABEL))
    completed_at = _parse_timestamp_value(values.get(NIFTY_VWAP_CANDLE_TIME_LABEL))
    if completed_at is None:
        return NiftyVwapRegime(
            status="unavailable",
            close=close_value,
            vwap=vwap_value,
            diff_pct=diff_value,
            error=f"{NIFTY_VWAP_CANDLE_TIME_LABEL} is missing from the probe data window.",
        )

    if max_age_seconds is not None:
        reference_now = now or datetime.now(UTC)
        age_seconds = (reference_now - completed_at).total_seconds()
        if age_seconds > max_age_seconds:
            return NiftyVwapRegime(
                status="stale",
                close=close_value,
                vwap=vwap_value,
                diff_pct=diff_value,
                completed_at=completed_at,
                error=f"{NIFTY_VWAP_PROBE_NAME} is stale: latest completed candle is {int(age_seconds)} seconds old.",
            )

    if regime_value is None:
        return NiftyVwapRegime(
            status="unavailable",
            close=close_value,
            vwap=vwap_value,
            diff_pct=diff_value,
            completed_at=completed_at,
            error=f"{NIFTY_VWAP_REGIME_LABEL} is missing from the probe data window.",
        )

    regime = 1 if regime_value > 0.5 else -1 if regime_value < -0.5 else 0
    status = "long" if regime == 1 else "short" if regime == -1 else "neutral"
    return NiftyVwapRegime(
        status=status,
        regime=regime,
        close=close_value,
        vwap=vwap_value,
        diff_pct=diff_value,
        completed_at=completed_at,
    )


def _find_nifty_vwap_probe_values(studies: list[Any]) -> dict[str, Any] | None:
    fallback = None
    for study in studies:
        if not isinstance(study, dict):
            continue
        values = study.get("values")
        if not isinstance(values, dict):
            continue
        name = str(study.get("name") or "")
        if NIFTY_VWAP_PROBE_NAME.lower() in name.lower():
            return values
        if NIFTY_VWAP_REGIME_LABEL in values and NIFTY_VWAP_VALUE_LABEL in values:
            fallback = values
    return fallback


def _parse_float_value(value: Any) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    if value is None:
        return None
    text = str(value).strip().replace(",", "").replace("−", "-")
    if not text or text == "∅":
        return None
    number = ""
    for char in text:
        if char.isdigit() or char in ".-":
            number += char
        elif number:
            break
    try:
        return float(number)
    except ValueError:
        return None


def _parse_timestamp_value(value: Any) -> datetime | None:
    numeric = _parse_float_value(value)
    if numeric is not None:
        seconds = numeric / 1000.0 if numeric > 10_000_000_000 else numeric
        try:
            return datetime.fromtimestamp(seconds, UTC)
        except (OverflowError, OSError, ValueError):
            return None

    if value is None:
        return None
    text = str(value).strip()
    if not text or text == "∅":
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def configured_dhan_webhook_url() -> str:
    explicit = os.environ.get("DHAN_WEBHOOK_URL", "").strip()
    if explicit:
        return explicit

    try:
        alerts = TradingViewStrategyAlertClient().list_alerts()
    except Exception:
        return ""

    preferred_symbols = {"NSE:NIFTY", "NSE:BANKNIFTY", "BSE:SENSEX"}
    fallback = ""
    for alert in alerts:
        raw = alert.raw or {}
        webhook = str(raw.get("web_hook") or raw.get("webhook_url") or "").strip()
        if not webhook:
            continue
        symbol = alert.symbol or _normalize_symbol_value(raw.get("symbol"))
        if "tv-webhook.dhan.co/" in webhook:
            if symbol in preferred_symbols:
                return webhook
            if not fallback:
                fallback = webhook
    return fallback
