from __future__ import annotations

import fcntl
import json
import os
import socket
import subprocess
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from .chartink_tradingview_sync import sync_watchlist_to_tradingview
from .chartink_watchlists import (
    DATA_DIR,
    DEFAULT_WATCHLISTS,
    LOCK_DIR,
    current_worker_owner,
    finalize_watchlist_reconcile,
    is_market_hours,
    list_pending_watchlists,
    list_watchlists,
    load_watchlist_state,
    mark_watchlist_applying,
    request_watchlist_reconcile,
)
from .local_tunnel import get_tunnel_status
from .managed_alerts import ManagedAlertRegistry, reconcile_managed_alerts
from .models import ChartinkRuntimeStatus, ChartinkWorkerStatus, TradingViewRuntimeStatus


WORKER_HEARTBEAT_PATH = LOCK_DIR / "watchlist_worker_heartbeat.json"
WORKER_LOCK_PATH = LOCK_DIR / "watchlist_worker.lock"
RUNTIME_HEARTBEAT_PATH = LOCK_DIR / "tradingview_runtime_heartbeat.json"
LAUNCHCTL_DOMAIN = f"gui/{os.getuid()}"
BACKEND_LABEL = "com.algopine.backend"
TRADINGVIEW_RUNTIME_LABEL = "com.algopine.tradingview-runtime"
WATCHLIST_WORKER_LABEL = "com.algopine.chartink-watchlist-worker"


def reconcile_watchlist(slug: str, *, worker_owner: str | None = None) -> dict:
    state = load_watchlist_state(slug)
    if not state:
        raise FileNotFoundError(slug)
    owner = worker_owner or current_worker_owner()
    marked = mark_watchlist_applying(slug, worker_owner=owner, runner_mode="local_cdp")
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
        worker_owner=owner,
        partial=partial,
        applied_symbols_override=applied_symbols,
    )
    return refreshed.model_dump(mode="json")


def request_reconcile(slug: str) -> dict:
    from .chartink_tv_orchestrator.runtime import request_reconcile as request_orchestrator_reconcile

    return request_orchestrator_reconcile(slug)


def autostart_watchlist_reconcile() -> None:
    """Best-effort service nudge after webhook receipt.

    Webhook ingestion is still fast and durable: state is written first, then
    this function asks launchd to start/kick the long-running local worker.
    Any launchd failure is intentionally non-fatal because the next worker loop
    or manual kick can still reconcile the persisted desired state.
    """

    from .chartink_tv_orchestrator.runtime import autostart_watchlist_reconcile as autostart_orchestrator

    autostart_orchestrator()


def reconcile_pending_watchlists() -> list[dict]:
    from .chartink_tv_orchestrator.runtime import reconcile_orchestrator_cycle

    result = reconcile_orchestrator_cycle()
    return list(result.get("watchlists") or [])


def write_worker_heartbeat(*, current_slug: str | None = None, detail: str | None = None) -> None:
    payload = {
        "status": "running",
        "pid": os.getpid(),
        "owner": current_worker_owner(),
        "heartbeat_at": datetime.now(UTC).isoformat(),
        "current_slug": current_slug,
        "detail": detail,
    }
    _atomic_write_json(WORKER_HEARTBEAT_PATH, payload)


def write_runtime_heartbeat(
    *,
    status: TradingViewRuntimeStatus | None = None,
    detail: str | None = None,
) -> None:
    payload = {
        "status": status.status if status else "running",
        "pid": os.getpid(),
        "owner": f"{socket.gethostname()}:{os.getpid()}",
        "heartbeat_at": datetime.now(UTC).isoformat(),
        "window_title": status.window_title if status else None,
        "accessibility_ready": status.accessibility_ready if status else False,
        "detail": detail or (status.detail if status else None),
    }
    _atomic_write_json(RUNTIME_HEARTBEAT_PATH, payload)


def get_runtime_status() -> ChartinkRuntimeStatus:
    from .chartink_tv_orchestrator.runtime import get_runtime_status as get_orchestrator_status

    return get_orchestrator_status()


@contextmanager
def worker_lock():
    WORKER_LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    handle = WORKER_LOCK_PATH.open("a+", encoding="utf-8")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as error:
        handle.close()
        raise RuntimeError("ChartInk watchlist worker is already running.") from error
    try:
        yield
    finally:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()


def _read_worker_status(path: Path) -> ChartinkWorkerStatus:
    if not path.exists():
        return ChartinkWorkerStatus(status="stopped", detail="No worker heartbeat has been written yet.")
    try:
        payload = json.loads(path.read_text())
    except json.JSONDecodeError:
        return ChartinkWorkerStatus(status="unavailable", detail="Worker heartbeat file is unreadable.")
    heartbeat_at = _parse_dt(payload.get("heartbeat_at"))
    if not heartbeat_at:
        return ChartinkWorkerStatus(status="unavailable", detail="Worker heartbeat is missing a timestamp.")
    age_seconds = (datetime.now(UTC) - heartbeat_at).total_seconds()
    status = "running" if age_seconds <= 300 else "stale"
    return ChartinkWorkerStatus(
        status=status,
        pid=payload.get("pid"),
        owner=payload.get("owner"),
        heartbeat_at=heartbeat_at,
        current_slug=payload.get("current_slug"),
        detail=payload.get("detail"),
    )


def _read_tradingview_status(path: Path) -> TradingViewRuntimeStatus:
    if not path.exists():
        return TradingViewRuntimeStatus(status="stopped", detail="No TradingView runtime heartbeat has been written yet.")
    try:
        payload = json.loads(path.read_text())
    except json.JSONDecodeError:
        return TradingViewRuntimeStatus(status="unavailable", detail="TradingView runtime heartbeat file is unreadable.")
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


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _atomic_write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tmp_path.replace(path)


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
