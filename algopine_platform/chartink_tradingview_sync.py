from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .tradingview_ax_sync import sync_watchlist_via_accessibility

PYTHON = Path("/Library/Frameworks/Python.framework/Versions/3.14/bin/python3")
NODE = Path("/opt/homebrew/bin/node")
if not NODE.exists():
    NODE = Path("/usr/local/bin/node")
if not NODE.exists():
    NODE = Path("node")
LOCAL_SYNC_WORKER = Path("/Users/sajal/Documents/AlgoPine/scripts/sync_tradingview_watchlist.mjs")
LOCAL_SYNC_TIMEOUT_SECONDS = int(os.environ.get("ALGOPINE_WATCHLIST_LOCAL_SYNC_TIMEOUT_SECONDS", "60"))
LOCAL_SYNC_MODE = os.environ.get("ALGOPINE_WATCHLIST_SYNC_MODE", "incremental").strip().lower()
ENABLE_AX_FALLBACK = os.environ.get("ALGOPINE_WATCHLIST_AX_FALLBACK", "").strip().lower() in {"1", "true", "yes", "on"}
APPLY_TO_TRADINGVIEW = os.environ.get("ALGOPINE_WATCHLIST_APPLY_TO_TRADINGVIEW", "").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}


@dataclass(slots=True)
class TradingViewWatchlistSyncResult:
    status: str
    detail: str
    mode: str
    applied_symbols: list[str] | None = None


def sync_watchlist_to_tradingview(
    watchlist_name: str,
    symbols: list[str],
    *,
    txt_path: str | None = None,
) -> TradingViewWatchlistSyncResult:
    normalized_symbols = [str(item).strip().upper() for item in symbols if str(item).strip()]
    if not APPLY_TO_TRADINGVIEW:
        return TradingViewWatchlistSyncResult(
            status="synced",
            detail=(
                f'TradingView auto-apply is disabled. Watchlist {watchlist_name} was exported locally only; '
                "set ALGOPINE_WATCHLIST_APPLY_TO_TRADINGVIEW=1 to allow desktop TradingView mutation."
            ),
            mode="manifest_only",
            applied_symbols=normalized_symbols,
        )

    local_result = _sync_watchlist_via_local_worker(watchlist_name, normalized_symbols, txt_path=txt_path)
    if local_result.status in {"synced", "partial"}:
        return TradingViewWatchlistSyncResult(
            status=local_result.status,
            detail=local_result.detail,
            mode=local_result.mode,
            applied_symbols=local_result.applied_symbols,
        )

    if not ENABLE_AX_FALLBACK:
        return TradingViewWatchlistSyncResult(
            status="failed",
            detail=f"{local_result.detail} Accessibility fallback is disabled to avoid driving a stale TradingView window.",
            mode=local_result.mode,
            applied_symbols=local_result.applied_symbols,
        )

    ax_result = sync_watchlist_via_accessibility(watchlist_name, symbols)
    if ax_result.status == "synced":
        detail = ax_result.detail
        if local_result.detail:
            detail = f"Local CDP apply failed first ({local_result.detail}). {ax_result.detail}"
        return TradingViewWatchlistSyncResult(
            status=ax_result.status,
            detail=detail,
            mode=ax_result.mode,
            applied_symbols=ax_result.applied_symbols,
        )

    detail = local_result.detail
    if ax_result.detail:
        detail = f"Local CDP apply failed ({local_result.detail}). AX apply failed ({ax_result.detail})."
    return TradingViewWatchlistSyncResult(
        status="failed",
        detail=detail,
        mode=ax_result.mode if ax_result.mode else local_result.mode,
        applied_symbols=local_result.applied_symbols or ax_result.applied_symbols,
    )


def _sync_watchlist_via_local_worker(
    watchlist_name: str,
    symbols: list[str],
    *,
    txt_path: str | None = None,
) -> TradingViewWatchlistSyncResult:
    if not LOCAL_SYNC_WORKER.exists():
        return TradingViewWatchlistSyncResult(
            status="failed",
            detail="Local TradingView sync worker is not available.",
            mode="local_cdp",
            applied_symbols=[],
        )

    use_upload_file = LOCAL_SYNC_MODE in {"upload", "upload_file", "file"} and bool(txt_path)
    if LOCAL_SYNC_WORKER.suffix == ".mjs":
        cmd = [str(NODE), str(LOCAL_SYNC_WORKER), "--name", watchlist_name]
        if use_upload_file:
            cmd.extend(["--file", str(txt_path)])
        cmd.extend(symbols)
    else:
        cmd = [str(PYTHON), str(LOCAL_SYNC_WORKER), "--name", watchlist_name, *symbols]
    try:
        completed = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=LOCAL_SYNC_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return TradingViewWatchlistSyncResult(
            status="failed",
            detail="Local TradingView sync worker timed out.",
            mode="local_cdp",
            applied_symbols=[],
        )

    raw = (completed.stdout or completed.stderr or "").strip()
    if not raw:
        return TradingViewWatchlistSyncResult(
            status="failed",
            detail="Local TradingView sync worker returned no output.",
            mode="local_cdp",
            applied_symbols=[],
        )

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return TradingViewWatchlistSyncResult(
            status="failed",
            detail=f"Local TradingView sync worker returned non-JSON output: {raw}",
            mode="local_cdp",
            applied_symbols=[],
        )

    if completed.returncode != 0 or not payload.get("success", completed.returncode == 0):
        return TradingViewWatchlistSyncResult(
            status="failed",
            detail=str(payload.get("error") or raw),
            mode="local_cdp",
            applied_symbols=[],
        )

    if payload.get("partial"):
        pending_count = int(payload.get("pending_count") or 0)
        return TradingViewWatchlistSyncResult(
            status="partial",
            detail=(
                f'TradingView watchlist {watchlist_name} applied a bounded chunk via local worker; '
                f"{pending_count} symbols remain queued to avoid overloading the TradingView window."
            ),
            mode="local_cdp",
            applied_symbols=[str(item).strip().upper() for item in payload.get("symbols", [])],
        )

    return TradingViewWatchlistSyncResult(
        status="synced",
        detail=(
            f'TradingView watchlist {watchlist_name} contains the requested symbol set via '
            f'{"file upload" if payload.get("mode") == "upload_file" else "local worker"}.'
        ),
        mode="local_cdp",
        applied_symbols=[str(item).strip().upper() for item in payload.get("symbols", [])],
    )
