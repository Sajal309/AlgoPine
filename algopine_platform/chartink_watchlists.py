from __future__ import annotations

import fcntl
import json
import os
import re
import socket
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .models import ChartinkWatchlistState, ChartinkWebhookPayload

DATA_DIR = Path("/Users/sajal/Documents/AlgoPine/data/chartink_watchlists")
STATE_DIR = DATA_DIR / "state"
LOCK_DIR = Path.home() / "Library" / "Caches" / "AlgoPine" / "chartink_watchlists"
STATE_LOCK_PATH = LOCK_DIR / "state.lock"
APPLYING_STALE_AFTER = timedelta(minutes=2)
RECONCILE_SETTLE_AFTER = timedelta(
    seconds=max(0, int(os.environ.get("ALGOPINE_WATCHLIST_RECONCILE_SETTLE_SECONDS", "20")))
)
RECONCILE_FAILURE_RETRY_BASE = timedelta(
    seconds=max(1, int(os.environ.get("ALGOPINE_WATCHLIST_FAILURE_RETRY_BASE_SECONDS", "60")))
)
RECONCILE_FAILURE_RETRY_MAX = timedelta(
    seconds=max(1, int(os.environ.get("ALGOPINE_WATCHLIST_FAILURE_RETRY_MAX_SECONDS", "600")))
)
APPLY_TO_TRADINGVIEW = os.environ.get("ALGOPINE_WATCHLIST_APPLY_TO_TRADINGVIEW", "").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}
MARKET_TZ = ZoneInfo("Asia/Kolkata")
MARKET_OPEN_HOUR = 9
MARKET_OPEN_MINUTE = 15
MARKET_CLOSE_HOUR = 15
MARKET_CLOSE_MINUTE = 30

DEFAULT_WATCHLISTS: dict[str, dict[str, str]] = {
    "intra-day-long": {
        "watchlist_name": "Intra-day-long",
        "screener_url": "https://chartink.com/screener/intra-day-screener-47",
    },
    "intra-day-short": {
        "watchlist_name": "Intra-day-short",
        "screener_url": "https://chartink.com/screener/intra-day-screener-47",
    },
}


def list_watchlists() -> list[ChartinkWatchlistState]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    states: list[ChartinkWatchlistState] = []
    for slug in sorted(_all_known_slugs()):
        state = load_watchlist_state(slug)
        if state:
            states.append(state)
    return states


def load_watchlist_state(slug: str) -> ChartinkWatchlistState | None:
    path = _state_path(slug)
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return None
    return ChartinkWatchlistState.model_validate(payload)


def save_watchlist_state(state: ChartinkWatchlistState) -> ChartinkWatchlistState:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    _txt_path(state.slug).write_text("".join(f"{symbol}\n" for symbol in state.symbols), encoding="utf-8")
    _state_path(state.slug).write_text(json.dumps(state.model_dump(mode="json"), indent=2))
    return state


def export_watchlist_text(slug: str) -> str:
    path = _txt_path(slug)
    if not path.exists():
        return ""
    return path.read_text()


def utcnow() -> datetime:
    return datetime.now(UTC)


def is_market_hours(timestamp: datetime | None = None) -> bool:
    local = (timestamp or utcnow()).astimezone(MARKET_TZ)
    if local.weekday() >= 5:
        return False
    minutes = local.hour * 60 + local.minute
    market_open = MARKET_OPEN_HOUR * 60 + MARKET_OPEN_MINUTE
    market_close = MARKET_CLOSE_HOUR * 60 + MARKET_CLOSE_MINUTE
    return market_open <= minutes <= market_close


def process_webhook(slug: str, payload: ChartinkWebhookPayload) -> ChartinkWatchlistState:
    config = _watchlist_config(slug)
    incoming_symbols = normalize_chartink_symbols(payload.stocks)
    updated_at = utcnow()

    with state_lock():
        previous_state = load_watchlist_state(slug)
        symbols, window_started_at, window_expires_at, alert_count_in_window = _merge_regime_window(
            previous_state,
            incoming_symbols,
            updated_at,
        )
        desired_revision = (previous_state.desired_revision if previous_state else 0) + 1
        export_only_detail = (
            "Watchlist desired state updated from webhook and exported locally. "
            "TradingView desktop auto-apply is disabled; set ALGOPINE_WATCHLIST_APPLY_TO_TRADINGVIEW=1 to enable it."
        )
        state = ChartinkWatchlistState(
            slug=slug,
            watchlist_name=config["watchlist_name"],
            screener_url=payload.scan_url or config.get("screener_url"),
            txt_path=str(_txt_path(slug)),
            symbols=symbols,
            symbol_count=len(symbols),
            raw_symbols=symbols,
            desired_revision=desired_revision,
            applied_revision=desired_revision if not APPLY_TO_TRADINGVIEW else (previous_state.applied_revision if previous_state else 0),
            applied_symbols=list(symbols) if not APPLY_TO_TRADINGVIEW else (list(previous_state.applied_symbols) if previous_state else []),
            latest_alert_symbols=incoming_symbols,
            latest_alert_symbol_count=len(incoming_symbols),
            window_started_at=window_started_at,
            window_expires_at=window_expires_at,
            alert_count_in_window=alert_count_in_window,
            updated_at=updated_at,
            last_payload=payload.model_dump(),
            reconcile_status="synced" if not APPLY_TO_TRADINGVIEW else "pending",
            reconcile_requested_at=None if not APPLY_TO_TRADINGVIEW else updated_at,
            last_attempt_at=previous_state.last_attempt_at if previous_state else None,
            last_success_at=updated_at if not APPLY_TO_TRADINGVIEW else (previous_state.last_success_at if previous_state else None),
            last_error=None if not APPLY_TO_TRADINGVIEW else (previous_state.last_error if previous_state else None),
            consecutive_failures=0 if not APPLY_TO_TRADINGVIEW else (previous_state.consecutive_failures if previous_state else 0),
            worker_owner=current_worker_owner() if not APPLY_TO_TRADINGVIEW else (previous_state.worker_owner if previous_state else None),
            runner_mode="manifest_only" if not APPLY_TO_TRADINGVIEW else (previous_state.runner_mode if previous_state else None),
            regime_status=previous_state.regime_status if previous_state else None,
            regime_allowed=previous_state.regime_allowed if previous_state else None,
            regime_blocked_reason=previous_state.regime_blocked_reason if previous_state else None,
            last_regime_checked_at=previous_state.last_regime_checked_at if previous_state else None,
            tradingview_sync_status="synced" if not APPLY_TO_TRADINGVIEW else "pending",
            tradingview_sync_detail=(
                export_only_detail
                if not APPLY_TO_TRADINGVIEW
                else (
                    "Watchlist desired state updated from webhook and queued for background reconcile."
                    if is_market_hours(updated_at)
                    else "Watchlist desired state updated from webhook. Reconcile will run during NSE market hours."
                )
            ),
        )
        saved = save_watchlist_state(state)
        try:
            from .daily_reports import record_chartink_candidates

            record_chartink_candidates(slug, saved)
        except Exception:
            pass
        return saved


def mark_watchlist_regime(
    slug: str,
    *,
    regime_status: str,
    allowed: bool,
    reason: str | None,
    worker_owner: str | None = None,
) -> ChartinkWatchlistState:
    with state_lock():
        state = load_watchlist_state(slug)
        if not state:
            raise FileNotFoundError(slug)
        regime_changed = _is_regime_transition(state.regime_status, regime_status)
        update = {
            "regime_status": regime_status,
            "regime_allowed": allowed,
            "regime_blocked_reason": reason,
            "last_regime_checked_at": utcnow(),
            "worker_owner": worker_owner or state.worker_owner,
            "runner_mode": "regime_filter",
        }
        if regime_changed:
            update.update(
                {
                    "tradingview_sync_detail": (
                        f"VWAP regime changed from {state.regime_status} to {regime_status}; "
                        "existing watchlist accumulation was retained."
                    ),
                }
            )
        if allowed:
            update.update(
                {
                    "reconcile_status": "pending"
                    if state.desired_revision != state.applied_revision or state.tradingview_sync_status == "blocked"
                    else state.reconcile_status,
                    "tradingview_sync_status": "pending"
                    if state.desired_revision != state.applied_revision or state.tradingview_sync_status == "blocked"
                    else state.tradingview_sync_status,
                    "tradingview_sync_detail": f"VWAP regime {regime_status} allows TradingView reconcile.",
                }
            )
        else:
            update.update(
                {
                    "reconcile_status": "blocked",
                    "tradingview_sync_status": "blocked",
                    "tradingview_sync_detail": reason or f"VWAP regime {regime_status} blocks TradingView reconcile.",
                }
            )
        saved = save_watchlist_state(state.model_copy(update=update))
        try:
            from .daily_reports import record_regime_audit

            record_regime_audit(
                slug,
                regime_status=regime_status,
                allowed=allowed,
                changed=regime_changed,
                reason=reason,
                checked_at=saved.last_regime_checked_at,
            )
        except Exception:
            pass
        return saved


def request_watchlist_reconcile(slug: str) -> ChartinkWatchlistState:
    with state_lock():
        state = load_watchlist_state(slug)
        if not state:
            raise FileNotFoundError(slug)
        now = utcnow()
        if not APPLY_TO_TRADINGVIEW:
            refreshed = state.model_copy(
                update={
                    "updated_at": now,
                    "applied_revision": state.desired_revision,
                    "applied_symbols": list(state.symbols),
                    "reconcile_status": "synced",
                    "reconcile_requested_at": None,
                    "last_success_at": now,
                    "last_error": None,
                    "consecutive_failures": 0,
                    "worker_owner": current_worker_owner(),
                    "runner_mode": "manifest_only",
                    "tradingview_sync_status": "synced",
                    "tradingview_sync_detail": (
                        "Manual reconcile completed as local export only. TradingView desktop auto-apply is disabled; "
                        "set ALGOPINE_WATCHLIST_APPLY_TO_TRADINGVIEW=1 to enable it."
                    ),
                }
            )
            return save_watchlist_state(refreshed)
        refreshed = state.model_copy(
            update={
                "updated_at": now,
                "reconcile_status": "pending",
                "reconcile_requested_at": now,
                "tradingview_sync_status": "pending",
                "tradingview_sync_detail": "Manual reconcile requested and queued for the background worker.",
            }
        )
        return save_watchlist_state(refreshed)


def mark_watchlist_applying(
    slug: str,
    *,
    worker_owner: str,
    runner_mode: str,
) -> ChartinkWatchlistState:
    with state_lock():
        state = load_watchlist_state(slug)
        if not state:
            raise FileNotFoundError(slug)
        now = utcnow()
        refreshed = state.model_copy(
            update={
                "updated_at": now,
                "reconcile_status": "applying",
                "last_attempt_at": now,
                "worker_owner": worker_owner,
                "runner_mode": runner_mode,
                "tradingview_sync_status": "pending",
                "tradingview_sync_detail": f"Background worker {worker_owner} is applying the desired watchlist state.",
            }
        )
        return save_watchlist_state(refreshed)


def finalize_watchlist_reconcile(
    slug: str,
    *,
    attempted_revision: int,
    attempted_symbols: list[str],
    success: bool,
    detail: str,
    runner_mode: str,
    worker_owner: str,
    partial: bool = False,
    applied_symbols_override: list[str] | None = None,
) -> ChartinkWatchlistState:
    with state_lock():
        state = load_watchlist_state(slug)
        if not state:
            raise FileNotFoundError(slug)

        now = utcnow()
        if success and partial:
            refreshed = state.model_copy(
                update={
                    "updated_at": now,
                    "applied_symbols": applied_symbols_override or state.applied_symbols,
                    "reconcile_status": "pending",
                    "last_error": None,
                    "worker_owner": worker_owner,
                    "runner_mode": runner_mode,
                    "tradingview_sync_status": "pending",
                    "tradingview_sync_detail": detail,
                }
            )
            saved = save_watchlist_state(refreshed)
            _record_watchlist_audit_best_effort(saved)
            return saved

        if success:
            applied_revision = attempted_revision
            applied_symbols = attempted_symbols
            pending_more = state.desired_revision > attempted_revision or (
                state.reconcile_requested_at is not None
                and state.last_attempt_at is not None
                and state.reconcile_requested_at > state.last_attempt_at
            )
            refreshed = state.model_copy(
                update={
                    "updated_at": now,
                    "applied_revision": applied_revision,
                    "applied_symbols": applied_symbols,
                    "reconcile_status": "pending" if pending_more else "synced",
                    "last_success_at": now,
                    "last_error": None,
                    "consecutive_failures": 0,
                    "worker_owner": worker_owner,
                    "runner_mode": runner_mode,
                    "tradingview_sync_status": "pending" if pending_more else "synced",
                    "tradingview_sync_detail": (
                        "Desired state changed during apply. A follow-up reconcile is queued."
                        if pending_more
                        else detail
                    ),
                }
            )
            if not pending_more:
                refreshed.reconcile_requested_at = None
            saved = save_watchlist_state(refreshed)
            _record_watchlist_audit_best_effort(saved)
            return saved

        refreshed = state.model_copy(
            update={
                "updated_at": now,
                "reconcile_status": "degraded",
                "last_error": detail,
                "consecutive_failures": state.consecutive_failures + 1,
                "worker_owner": worker_owner,
                "runner_mode": runner_mode,
                "tradingview_sync_status": "failed",
                "tradingview_sync_detail": detail,
            }
        )
        saved = save_watchlist_state(refreshed)
        _record_watchlist_audit_best_effort(saved)
        return saved


def watchlist_needs_reconcile(state: ChartinkWatchlistState, now: datetime | None = None) -> bool:
    current_time = now or utcnow()
    if state.reconcile_status == "blocked" or state.tradingview_sync_status == "blocked":
        return False
    if (
        APPLY_TO_TRADINGVIEW
        and state.consecutive_failures > 0
        and state.last_attempt_at is not None
        and state.desired_revision != state.applied_revision
    ):
        if current_time - state.last_attempt_at < _failure_retry_delay(state.consecutive_failures):
            return False
    if state.desired_revision != state.applied_revision:
        return _reconcile_request_has_settled(state, current_time)
    if state.reconcile_status in {"pending", "degraded"}:
        return _reconcile_request_has_settled(state, current_time)
    if state.reconcile_status == "applying":
        if state.last_attempt_at is None:
            return True
        return current_time - state.last_attempt_at > APPLYING_STALE_AFTER
    if state.reconcile_requested_at and (
        state.last_attempt_at is None or state.reconcile_requested_at > state.last_attempt_at
    ):
        return _reconcile_request_has_settled(state, current_time)
    return False


def list_pending_watchlists(now: datetime | None = None) -> list[ChartinkWatchlistState]:
    current_time = now or utcnow()
    if not is_market_hours(current_time):
        return []
    production_slugs = set(DEFAULT_WATCHLISTS)
    return [
        state
        for state in list_watchlists()
        if state.slug in production_slugs and watchlist_needs_reconcile(state, current_time)
    ]


def normalize_chartink_symbols(raw_symbols: str | list[str]) -> list[str]:
    if isinstance(raw_symbols, list):
        tokens = raw_symbols
    else:
        tokens = re.split(r"[\s,]+", raw_symbols.strip()) if raw_symbols.strip() else []
    seen: set[str] = set()
    normalized: list[str] = []
    for token in tokens:
        symbol = _normalize_symbol(token)
        if not symbol or symbol in seen:
            continue
        seen.add(symbol)
        normalized.append(symbol)
    return normalized


def current_worker_owner() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


def _reconcile_request_has_settled(state: ChartinkWatchlistState, now: datetime) -> bool:
    if RECONCILE_SETTLE_AFTER <= timedelta(0):
        return True
    newest_update = state.reconcile_requested_at or state.updated_at
    if state.updated_at > newest_update:
        newest_update = state.updated_at
    return now - newest_update >= RECONCILE_SETTLE_AFTER


def _failure_retry_delay(consecutive_failures: int) -> timedelta:
    exponent = max(0, min(consecutive_failures - 1, 6))
    delay = RECONCILE_FAILURE_RETRY_BASE * (2**exponent)
    return min(delay, RECONCILE_FAILURE_RETRY_MAX)


@contextmanager
def state_lock():
    LOCK_DIR.mkdir(parents=True, exist_ok=True)
    lock_handle = STATE_LOCK_PATH.open("a+", encoding="utf-8")
    fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX)
    try:
        yield
    finally:
        fcntl.flock(lock_handle.fileno(), fcntl.LOCK_UN)
        lock_handle.close()


def _merge_regime_window(
    previous_state: ChartinkWatchlistState | None,
    incoming_symbols: list[str],
    updated_at: datetime,
) -> tuple[list[str], datetime, datetime | None, int]:
    if not previous_state or not previous_state.window_started_at:
        return incoming_symbols, updated_at, None, 1

    merged_symbols = list(previous_state.symbols)
    seen = set(merged_symbols)
    for symbol in incoming_symbols:
        if symbol in seen:
            continue
        merged_symbols.append(symbol)
        seen.add(symbol)
    return (
        merged_symbols,
        previous_state.window_started_at,
        None,
        previous_state.alert_count_in_window + 1,
    )


def _is_regime_transition(previous: str | None, current: str) -> bool:
    if not previous or previous == current:
        return False
    if previous == "unavailable" or current == "unavailable":
        return False
    return True


def _normalize_symbol(token: str) -> str | None:
    value = token.strip().upper()
    if not value:
        return None
    value = value.replace("&AMP;", "&")
    if ":" in value:
        exchange, symbol = value.split(":", 1)
        exchange = exchange.strip().upper()
        symbol = symbol.strip().upper()
        return f"{exchange}:{symbol}" if exchange and symbol else None
    return f"NSE:{value}"


def _watchlist_config(slug: str) -> dict[str, str]:
    if slug in DEFAULT_WATCHLISTS:
        return DEFAULT_WATCHLISTS[slug]
    title = " ".join(part.capitalize() for part in slug.split("-") if part)
    return {
        "watchlist_name": title or slug,
        "screener_url": "",
    }


def _all_known_slugs() -> set[str]:
    slugs = set(DEFAULT_WATCHLISTS)
    if STATE_DIR.exists():
        for path in STATE_DIR.glob("*.json"):
            slugs.add(path.stem)
    return slugs


def _txt_path(slug: str) -> Path:
    return DATA_DIR / f"{slug}.txt"


def _state_path(slug: str) -> Path:
    return STATE_DIR / f"{slug}.json"


def _record_watchlist_audit_best_effort(state: ChartinkWatchlistState) -> None:
    try:
        from .daily_reports import record_watchlist_audit

        record_watchlist_audit(state)
    except Exception:
        pass
