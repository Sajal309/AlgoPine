from __future__ import annotations

import fcntl
import json
import os
import socket
import subprocess
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from ..chartink_tradingview_sync import sync_watchlist_to_tradingview
from ..chartink_watchlists import (
    DEFAULT_WATCHLISTS,
    LOCK_DIR,
    current_worker_owner,
    finalize_watchlist_reconcile,
    is_market_hours,
    list_watchlists,
    load_watchlist_state,
    mark_watchlist_applying,
    mark_watchlist_regime,
    request_watchlist_reconcile,
    utcnow,
    watchlist_needs_reconcile,
)
from ..local_tunnel import get_tunnel_status
from ..managed_alerts import ManagedAlertRegistry, reconcile_managed_alerts
from ..models import ChartinkRuntimeControl, ChartinkRuntimeStatus, ChartinkWatchlistState, ChartinkWorkerStatus, TradingViewRuntimeStatus
from ..tradingview_strategy_alerts import NiftyVwapRegime, TradingViewStrategyAlertClient


ORCHESTRATOR_LABEL = "com.algopine.chartink-tv-orchestrator"
TRADINGVIEW_RUNTIME_LABEL = "com.algopine.tradingview-runtime"
ORCHESTRATOR_HEARTBEAT_PATH = LOCK_DIR / "chartink_tv_orchestrator_heartbeat.json"
ORCHESTRATOR_LOCK_PATH = LOCK_DIR / "chartink_tv_orchestrator.lock"
ORCHESTRATOR_CONTROL_PATH = LOCK_DIR / "chartink_tv_orchestrator_control.json"
RUNTIME_HEARTBEAT_PATH = LOCK_DIR / "tradingview_runtime_heartbeat.json"
LAUNCHCTL_DOMAIN = f"gui/{os.getuid()}"
LAUNCH_AGENT_PLIST = Path.home() / "Library" / "LaunchAgents" / f"{ORCHESTRATOR_LABEL}.plist"
REPO_LAUNCH_AGENT_PLIST = Path("/Users/sajal/Documents/AlgoPine/runtime/launchd") / f"{ORCHESTRATOR_LABEL}.plist"
TRADINGVIEW_LAUNCH_AGENT_PLIST = Path.home() / "Library" / "LaunchAgents" / f"{TRADINGVIEW_RUNTIME_LABEL}.plist"
REPO_TRADINGVIEW_LAUNCH_AGENT_PLIST = Path("/Users/sajal/Documents/AlgoPine/runtime/launchd") / f"{TRADINGVIEW_RUNTIME_LABEL}.plist"
WORKER_SCRIPT_PATH = Path("/Users/sajal/Documents/AlgoPine/scripts/chartink_tv_orchestrator_worker.py")
TRADINGVIEW_RUNTIME_SCRIPT_PATH = Path("/Users/sajal/Documents/AlgoPine/scripts/tradingview_runtime_daemon.py")

MARKET_TZ = "Asia/Kolkata"
PREWARM_HOUR = 9
PREWARM_MINUTE = 15
FIRST_WEBHOOK_HOUR = 9
FIRST_WEBHOOK_MINUTE = 20
TRADINGVIEW_AUTOSTART_ENABLED = os.environ.get("ALGOPINE_TRADINGVIEW_RUNTIME_AUTOSTART", "").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}


@dataclass(frozen=True)
class StaticRegimeProvider:
    regime: NiftyVwapRegime

    def get_nifty_vwap_regime(self) -> NiftyVwapRegime:
        return self.regime


def reconcile_orchestrator_cycle(
    *,
    client: TradingViewStrategyAlertClient | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    current_time = now or utcnow()
    owner = current_worker_owner()

    with orchestrator_lock():
        control = get_runtime_control(now=current_time)
        if control.mode == "manual_off":
            _write_worker_status(status="stopped", stage="manual_off", detail="ChartInk TradingView orchestrator is manually turned off.")
            return {"status": "disabled", "watchlists": [], "managed_alerts": None, "control": control.model_dump(mode="json")}

        write_orchestrator_heartbeat(stage="starting", detail="orchestrator cycle starting")
        if not is_market_hours(current_time):
            write_orchestrator_heartbeat(stage="market_closed", active_regime="market_closed", detail="market_closed waiting")
            return {
                "status": "market_closed",
                "watchlists": [],
                "managed_alerts": None,
                "control": control.model_dump(mode="json"),
                "stop_after_cycle": control.mode == "auto",
            }

        _prewarm_tradingview()
        states = _production_states()
        if not _stock_work_allowed(states, current_time):
            write_orchestrator_heartbeat(
                stage="prewarm_wait",
                active_regime="waiting_for_webhook",
                queued_slugs=[state.slug for state in states if state.desired_revision != state.applied_revision],
                detail="TradingView prewarmed; waiting for first ChartInk webhook at or after 09:20 IST.",
            )
            return {"status": "prewarm_wait", "watchlists": [], "managed_alerts": None}

        tv = client or TradingViewStrategyAlertClient()
        regime = _read_regime(tv)
        write_orchestrator_heartbeat(
            stage="regime_read",
            active_regime=regime.status,
            queued_slugs=[state.slug for state in states if state.desired_revision != state.applied_revision],
            detail=regime.error or f"VWAP regime is {regime.status}.",
        )

        results: list[dict[str, Any]] = []
        for state in states:
            allowed, reason = _watchlist_allowed_by_regime(state, regime)
            refreshed = mark_watchlist_regime(
                state.slug,
                regime_status=regime.status,
                allowed=allowed,
                reason=reason,
                worker_owner=owner,
            )
            if not allowed:
                if not refreshed.symbols and _orchestrator_watchlist_needs_reconcile(refreshed, current_time):
                    results.append(_reconcile_watchlist(refreshed.slug, worker_owner=owner))
                    continue
                results.append(refreshed.model_dump(mode="json"))
                continue
            if _orchestrator_watchlist_needs_reconcile(refreshed, current_time):
                results.append(_reconcile_watchlist(refreshed.slug, worker_owner=owner))
            else:
                results.append(refreshed.model_dump(mode="json"))

        updated_states = _production_states()
        managed_result = reconcile_managed_alerts(
            client=tv,
            regime_provider=StaticRegimeProvider(regime),
            watchlists=updated_states,
        )
        status = "ok" if regime.available else "degraded"
        write_orchestrator_heartbeat(
            stage="complete",
            active_regime=regime.status,
            queued_slugs=[state.slug for state in updated_states if state.desired_revision != state.applied_revision],
            last_success_at=utcnow() if status == "ok" else None,
            last_error=regime.error if not regime.available else None,
            clear_last_error=status == "ok",
            detail=f"cycle complete; watchlists={len(results)} managed_attempted={managed_result.get('attempted', 0)}",
        )
        return {"status": status, "vwap_regime": regime.to_payload(), "watchlists": results, "managed_alerts": managed_result}


def request_reconcile(slug: str) -> dict:
    state = request_watchlist_reconcile(slug)
    autostart_watchlist_reconcile()
    return state.model_dump(mode="json")


def autostart_watchlist_reconcile() -> None:
    control = get_runtime_control()
    if not control.autostart_allowed:
        return
    _start_launch_agent()


def get_runtime_control(*, now: datetime | None = None) -> ChartinkRuntimeControl:
    current_time = now or utcnow()
    market_open = is_market_hours(current_time)
    payload = _read_json(ORCHESTRATOR_CONTROL_PATH)
    mode = str(payload.get("mode") or "auto")
    if mode not in {"auto", "manual_on", "manual_off"}:
        mode = "auto"
    enabled = mode == "manual_on" or (mode == "auto" and market_open)
    updated_at = _parse_dt(payload.get("updated_at"))
    detail = str(payload.get("detail") or "")
    if not detail:
        if mode == "manual_off":
            detail = "Runtime is manually turned off."
        elif mode == "manual_on":
            detail = "Runtime is manually turned on."
        elif market_open:
            detail = "Auto mode is enabled during market hours."
        else:
            detail = "Auto mode is idle outside market hours."
    return ChartinkRuntimeControl(
        mode=mode,  # type: ignore[arg-type]
        enabled=enabled,
        market_open=market_open,
        autostart_allowed=enabled,
        updated_at=updated_at,
        detail=detail,
    )


def start_runtime_manual() -> ChartinkRuntimeControl:
    control = _write_runtime_control("manual_on", "Runtime manually turned on.")
    _start_tradingview_launch_agent()
    _start_launch_agent()
    return control


def stop_runtime_manual() -> ChartinkRuntimeControl:
    control = _write_runtime_control("manual_off", "Runtime manually turned off.")
    _stop_launch_agent()
    _stop_tradingview_launch_agent()
    _write_worker_status(status="stopped", stage="manual_off", detail="ChartInk TradingView orchestrator was manually stopped.")
    _write_tradingview_status(status="stopped", detail="TradingView runtime automation was manually stopped.")
    return control


def set_runtime_auto() -> ChartinkRuntimeControl:
    control = _write_runtime_control("auto", "Runtime returned to auto market-hours mode.")
    if control.market_open:
        _start_tradingview_launch_agent()
        _start_launch_agent()
    else:
        _stop_launch_agent()
        _stop_tradingview_launch_agent()
        _write_worker_status(status="stopped", stage="market_closed", detail="Auto mode is idle outside market hours.")
        _write_tradingview_status(status="stopped", detail="Auto mode is idle outside market hours.")
    return control


def stop_runtime_after_market_close() -> None:
    _stop_launch_agent()
    _stop_tradingview_launch_agent()
    _write_worker_status(status="stopped", stage="market_closed", detail="Auto mode stopped the orchestrator outside market hours.")
    _write_tradingview_status(status="stopped", detail="Auto mode stopped TradingView runtime automation outside market hours.")


def get_runtime_status() -> ChartinkRuntimeStatus:
    production_slugs = set(DEFAULT_WATCHLISTS)
    watchlists = [item for item in list_watchlists() if item.slug in production_slugs]
    pending_count = sum(1 for item in watchlists if item.reconcile_status == "pending")
    degraded_count = sum(1 for item in watchlists if item.reconcile_status == "degraded")
    synced_count = sum(1 for item in watchlists if item.reconcile_status == "synced")
    return ChartinkRuntimeStatus(
        control=get_runtime_control(),
        worker=_read_worker_status(ORCHESTRATOR_HEARTBEAT_PATH),
        tradingview=_read_tradingview_status(RUNTIME_HEARTBEAT_PATH),
        tunnel=get_tunnel_status(),
        pending_watchlists=pending_count,
        degraded_watchlists=degraded_count,
        synced_watchlists=synced_count,
        managed_alerts=ManagedAlertRegistry().summary(),
    )


def write_orchestrator_heartbeat(
    *,
    stage: str,
    current_slug: str | None = None,
    active_regime: str | None = None,
    queued_slugs: list[str] | None = None,
    last_success_at: datetime | None = None,
    last_error: str | None = None,
    clear_last_error: bool = False,
    detail: str | None = None,
) -> None:
    previous = _read_json(ORCHESTRATOR_HEARTBEAT_PATH)
    payload = {
        "status": "running",
        "pid": os.getpid(),
        "owner": current_worker_owner(),
        "heartbeat_at": datetime.now(UTC).isoformat(),
        "current_slug": current_slug,
        "current_stage": stage,
        "active_regime": active_regime if active_regime is not None else previous.get("active_regime"),
        "queued_slugs": queued_slugs if queued_slugs is not None else previous.get("queued_slugs", []),
        "last_success_at": _format_dt(last_success_at) if last_success_at else previous.get("last_success_at"),
        "last_error": None if clear_last_error else (last_error if last_error is not None else previous.get("last_error")),
        "detail": detail,
    }
    _atomic_write_json(ORCHESTRATOR_HEARTBEAT_PATH, payload)


def _write_worker_status(*, status: str, stage: str, detail: str) -> None:
    previous = _read_json(ORCHESTRATOR_HEARTBEAT_PATH)
    payload = {
        "status": status,
        "pid": None,
        "owner": None,
        "heartbeat_at": datetime.now(UTC).isoformat(),
        "current_slug": None,
        "current_stage": stage,
        "active_regime": previous.get("active_regime"),
        "queued_slugs": [],
        "last_success_at": previous.get("last_success_at"),
        "last_error": None,
        "detail": detail,
    }
    _atomic_write_json(ORCHESTRATOR_HEARTBEAT_PATH, payload)


def _write_tradingview_status(*, status: str, detail: str) -> None:
    payload = {
        "status": status,
        "pid": None,
        "owner": None,
        "heartbeat_at": datetime.now(UTC).isoformat(),
        "window_title": None,
        "accessibility_ready": False,
        "detail": detail,
    }
    _atomic_write_json(RUNTIME_HEARTBEAT_PATH, payload)


@contextmanager
def orchestrator_lock():
    ORCHESTRATOR_LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    handle = ORCHESTRATOR_LOCK_PATH.open("a+", encoding="utf-8")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as error:
        handle.close()
        raise RuntimeError("ChartInk TradingView orchestrator is already running.") from error
    try:
        yield
    finally:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()


def _reconcile_watchlist(slug: str, *, worker_owner: str) -> dict[str, Any]:
    state = load_watchlist_state(slug)
    if not state:
        raise FileNotFoundError(slug)
    write_orchestrator_heartbeat(stage="watchlist_sync", current_slug=slug, detail=f"syncing {slug}")
    marked = mark_watchlist_applying(slug, worker_owner=worker_owner, runner_mode="local_cdp")
    attempted_revision = marked.desired_revision
    attempted_symbols = list(marked.symbols)
    partial = False
    applied_symbols: list[str] | None = None
    try:
        result = sync_watchlist_to_tradingview(marked.watchlist_name, attempted_symbols, txt_path=marked.txt_path)
        success = result.status in {"synced", "partial"}
        partial = result.status == "partial"
        applied_symbols = result.applied_symbols
        detail = result.detail
        runner_mode = result.mode
    except Exception as error:
        success = False
        detail = f"TradingView watchlist sync raised {type(error).__name__}: {error}"
        runner_mode = "local_cdp"
    refreshed = finalize_watchlist_reconcile(
        slug,
        attempted_revision=attempted_revision,
        attempted_symbols=attempted_symbols,
        success=success,
        detail=detail,
        runner_mode=runner_mode,
        worker_owner=worker_owner,
        partial=partial,
        applied_symbols_override=applied_symbols,
    )
    return refreshed.model_dump(mode="json")


def _read_regime(client: TradingViewStrategyAlertClient) -> NiftyVwapRegime:
    try:
        return client.get_nifty_vwap_regime()
    except Exception as error:
        return NiftyVwapRegime(status="unavailable", error=str(error))


def _watchlist_allowed_by_regime(state: ChartinkWatchlistState, regime: NiftyVwapRegime) -> tuple[bool, str | None]:
    if state.slug == "intra-day-long" and regime.long_allowed:
        return True, None
    if state.slug == "intra-day-short" and regime.short_allowed:
        return True, None
    if not regime.available:
        return False, regime.error or f"VWAP regime {regime.status} is not available; fail-closed."
    if regime.status == "neutral":
        return False, "NIFTY is at/near VWAP; neutral regime blocks new TradingView watchlist mutation."
    if state.slug == "intra-day-long":
        return False, "NIFTY is below VWAP; short regime blocks long watchlist mutation."
    if state.slug == "intra-day-short":
        return False, "NIFTY is above VWAP; long regime blocks short watchlist mutation."
    return False, f"Watchlist {state.slug} is not managed by the ChartInk TradingView orchestrator."


def _orchestrator_watchlist_needs_reconcile(state: ChartinkWatchlistState, now: datetime) -> bool:
    if state.tradingview_sync_status == "blocked" and state.regime_allowed:
        return True
    return watchlist_needs_reconcile(state, now)


def _production_states() -> list[ChartinkWatchlistState]:
    production_slugs = set(DEFAULT_WATCHLISTS)
    return [state for state in list_watchlists() if state.slug in production_slugs]


def _stock_work_allowed(states: list[ChartinkWatchlistState], now: datetime) -> bool:
    local = now.astimezone(ZoneInfo(MARKET_TZ))
    threshold_minutes = FIRST_WEBHOOK_HOUR * 60 + FIRST_WEBHOOK_MINUTE
    if local.hour * 60 + local.minute < threshold_minutes:
        return False
    for state in states:
        timestamps = [state.updated_at]
        if state.window_started_at:
            timestamps.append(state.window_started_at)
        for timestamp in timestamps:
            local_timestamp = timestamp.astimezone(ZoneInfo(MARKET_TZ))
            if local_timestamp.date() == local.date() and local_timestamp.hour * 60 + local_timestamp.minute >= threshold_minutes:
                return True
    return False


def _prewarm_tradingview() -> None:
    if not TRADINGVIEW_AUTOSTART_ENABLED:
        return
    try:
        from ..tradingview_ax_sync import ensure_tradingview_runtime

        status = ensure_tradingview_runtime()
        _atomic_write_json(
            RUNTIME_HEARTBEAT_PATH,
            {
                "status": status.status,
                "pid": os.getpid(),
                "owner": f"{socket.gethostname()}:{os.getpid()}",
                "heartbeat_at": datetime.now(UTC).isoformat(),
                "window_title": status.window_title,
                "accessibility_ready": status.accessibility_ready,
                "detail": status.detail,
            },
        )
    except Exception as error:
        _atomic_write_json(
            RUNTIME_HEARTBEAT_PATH,
            {
                "status": "degraded",
                "pid": os.getpid(),
                "owner": f"{socket.gethostname()}:{os.getpid()}",
                "heartbeat_at": datetime.now(UTC).isoformat(),
                "window_title": None,
                "accessibility_ready": False,
                "detail": f"TradingView prewarm failed: {error}",
            },
        )


def _read_worker_status(path: Path) -> ChartinkWorkerStatus:
    payload = _read_json(path)
    if not payload:
        return ChartinkWorkerStatus(status="stopped", detail="No orchestrator heartbeat has been written yet.")
    raw_status = str(payload.get("status") or "")
    if raw_status == "stopped":
        return ChartinkWorkerStatus(
            status="stopped",
            pid=payload.get("pid"),
            owner=payload.get("owner"),
            heartbeat_at=_parse_dt(payload.get("heartbeat_at")),
            current_slug=payload.get("current_slug"),
            current_stage=payload.get("current_stage"),
            active_regime=payload.get("active_regime"),
            queued_slugs=list(payload.get("queued_slugs") or []),
            last_success_at=_parse_dt(payload.get("last_success_at")),
            last_error=payload.get("last_error"),
            detail=payload.get("detail"),
        )
    heartbeat_at = _parse_dt(payload.get("heartbeat_at"))
    if not heartbeat_at:
        return ChartinkWorkerStatus(status="unavailable", detail="Orchestrator heartbeat is missing a timestamp.")
    age_seconds = (datetime.now(UTC) - heartbeat_at).total_seconds()
    status = "running" if age_seconds <= 300 else "stale"
    return ChartinkWorkerStatus(
        status=status,
        pid=payload.get("pid"),
        owner=payload.get("owner"),
        heartbeat_at=heartbeat_at,
        current_slug=payload.get("current_slug"),
        current_stage=payload.get("current_stage"),
        active_regime=payload.get("active_regime"),
        queued_slugs=list(payload.get("queued_slugs") or []),
        last_success_at=_parse_dt(payload.get("last_success_at")),
        last_error=payload.get("last_error"),
        detail=payload.get("detail"),
    )


def _read_tradingview_status(path: Path) -> TradingViewRuntimeStatus:
    payload = _read_json(path)
    if not payload:
        return TradingViewRuntimeStatus(status="stopped", detail="No TradingView runtime heartbeat has been written yet.")
    heartbeat_at = _parse_dt(payload.get("heartbeat_at"))
    if not heartbeat_at:
        return TradingViewRuntimeStatus(status="unavailable", detail="TradingView runtime heartbeat is missing a timestamp.")
    age_seconds = (datetime.now(UTC) - heartbeat_at).total_seconds()
    if age_seconds > 120:
        return TradingViewRuntimeStatus(
            status="degraded",
            detail="TradingView runtime heartbeat is stale.",
            window_title=payload.get("window_title"),
            accessibility_ready=bool(payload.get("accessibility_ready")),
        )
    raw_status = str(payload.get("status") or "running")
    status = raw_status if raw_status in {"running", "stopped", "unavailable", "degraded"} else "degraded"
    return TradingViewRuntimeStatus(
        status=status,
        pid=payload.get("pid"),
        window_title=payload.get("window_title"),
        accessibility_ready=bool(payload.get("accessibility_ready")),
        detail=payload.get("detail"),
    )


def _kick_launch_agent(label: str) -> None:
    try:
        subprocess.run(
            ["launchctl", "kickstart", "-k", f"{LAUNCHCTL_DOMAIN}/{label}"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=3,
            check=False,
        )
    except Exception:
        return


def _start_launch_agent() -> None:
    _start_launch_agent_by_label(ORCHESTRATOR_LABEL, LAUNCH_AGENT_PLIST, REPO_LAUNCH_AGENT_PLIST)


def _stop_launch_agent() -> None:
    _stop_launch_agent_by_label(ORCHESTRATOR_LABEL, LAUNCH_AGENT_PLIST, REPO_LAUNCH_AGENT_PLIST, WORKER_SCRIPT_PATH)


def _start_tradingview_launch_agent() -> None:
    _start_launch_agent_by_label(TRADINGVIEW_RUNTIME_LABEL, TRADINGVIEW_LAUNCH_AGENT_PLIST, REPO_TRADINGVIEW_LAUNCH_AGENT_PLIST)


def _stop_tradingview_launch_agent() -> None:
    _stop_launch_agent_by_label(
        TRADINGVIEW_RUNTIME_LABEL,
        TRADINGVIEW_LAUNCH_AGENT_PLIST,
        REPO_TRADINGVIEW_LAUNCH_AGENT_PLIST,
        TRADINGVIEW_RUNTIME_SCRIPT_PATH,
    )


def _start_launch_agent_by_label(label: str, user_plist: Path, repo_plist: Path) -> None:
    plist = user_plist if user_plist.exists() else repo_plist
    if plist.exists():
        try:
            subprocess.run(
                ["launchctl", "bootstrap", LAUNCHCTL_DOMAIN, str(plist)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )
        except Exception:
            pass
    _kick_launch_agent(label)


def _stop_launch_agent_by_label(label: str, user_plist: Path, repo_plist: Path, script_path: Path) -> None:
    plist = user_plist if user_plist.exists() else repo_plist
    commands = [
        ["launchctl", "bootout", LAUNCHCTL_DOMAIN, str(plist)] if plist.exists() else None,
        ["launchctl", "bootout", f"{LAUNCHCTL_DOMAIN}/{label}"],
    ]
    for command in commands:
        if not command:
            continue
        try:
            subprocess.run(
                command,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )
        except Exception:
            pass
    try:
        subprocess.run(
            ["pkill", "-f", str(script_path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=3,
            check=False,
        )
    except Exception:
        pass


def _write_runtime_control(mode: str, detail: str) -> ChartinkRuntimeControl:
    payload = {
        "mode": mode,
        "updated_at": datetime.now(UTC).isoformat(),
        "detail": detail,
    }
    _atomic_write_json(ORCHESTRATOR_CONTROL_PATH, payload)
    return get_runtime_control()


def _read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tmp_path.replace(path)


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _format_dt(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")
