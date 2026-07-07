from __future__ import annotations

from datetime import UTC, datetime
import json

from sqlalchemy.orm import Session

from ..config import Settings, get_settings
from ..models import AppSetting, Candidate, WatchlistSyncRun
from ..schemas import ConnectorHealthResponse, ConnectorStatus, WatchlistSyncResponse
from .candidates import approved_candidates, mark_watchlisted


KILL_SWITCH_KEY = "kill_switch_enabled"


def is_kill_switch_enabled(db: Session) -> bool:
    row = db.get(AppSetting, KILL_SWITCH_KEY)
    return row.value == "true" if row else False


def set_kill_switch(db: Session, enabled: bool) -> bool:
    row = db.get(AppSetting, KILL_SWITCH_KEY)
    if row is None:
        row = AppSetting(key=KILL_SWITCH_KEY, value="true" if enabled else "false")
        db.add(row)
    else:
        row.value = "true" if enabled else "false"
    db.flush()
    return enabled


def connector_health(db: Session, settings: Settings | None = None) -> ConnectorHealthResponse:
    cfg = settings or get_settings()
    if cfg.paper_trading:
        dhan_healthy = True
        dhan_detail = "Bypassed in paper mode"
    elif cfg.dhan_webhook_url:
        dhan_healthy = True
        dhan_detail = "Execution webhook configured. DHAN_WEBHOOK_SECRET is optional."
    else:
        dhan_healthy = False
        dhan_detail = "Missing DHAN_WEBHOOK_URL. Not needed if TradingView posts directly to Dhan."

    connectors = [
        ConnectorStatus(
            name="chartink",
            healthy=bool(cfg.chartink_webhook_secret),
            detail="Webhook secret configured" if cfg.chartink_webhook_secret else "Missing CHARTINK_WEBHOOK_SECRET",
        ),
        ConnectorStatus(
            name="tradingview",
            healthy=bool(cfg.tradingview_webhook_secret),
            detail=(
                "Webhook secret configured"
                if cfg.tradingview_webhook_secret
                else "Missing TRADINGVIEW_WEBHOOK_SECRET. Only needed if TradingView posts to this app."
            ),
        ),
        ConnectorStatus(
            name="dhan",
            healthy=dhan_healthy,
            detail=dhan_detail,
        ),
        ConnectorStatus(
            name="cloudflare_tunnel",
            healthy=bool(cfg.cloudflare_tunnel_token),
            detail=(
                "Tunnel token configured"
                if cfg.cloudflare_tunnel_token
                else "Missing CLOUDFLARE_TUNNEL_TOKEN. Optional unless ChartInk/TradingView must reach this local machine."
            ),
        ),
        ConnectorStatus(
            name="browser_profiles",
            healthy=cfg.browser_profiles_dir.exists(),
            detail=str(cfg.browser_profiles_dir),
        ),
    ]
    return ConnectorHealthResponse(
        connectors=connectors,
        paper_trading=cfg.paper_trading,
        kill_switch_enabled=is_kill_switch_enabled(db),
    )


def export_watchlists(db: Session, use_fallback_symbol_alerts: bool = False) -> WatchlistSyncResponse:
    candidates = approved_candidates(db)
    grouped: dict[str, list[str]] = {"SWING_LEADERS_LIVE": [], "SWING_IPO_LIVE": []}
    for candidate in candidates:
        grouped[candidate.watchlist_name or "SWING_LEADERS_LIVE"].append(candidate.symbol)

    mark_watchlisted(db, candidates)

    exported_at = datetime.now(UTC).isoformat()
    response = WatchlistSyncResponse(
        watchlists={name: sorted(set(symbols)) for name, symbols in grouped.items()},
        fallback_symbol_alerts=use_fallback_symbol_alerts,
        exported_at=exported_at,
    )
    settings = get_settings()
    export_path = settings.exports_dir / "current_watchlists.json"
    export_path.write_text(json.dumps(response.model_dump(), indent=2), encoding="utf-8")
    db.add(
        WatchlistSyncRun(
            exported_watchlists=response.model_dump()["watchlists"],
            used_fallback_symbol_alerts=use_fallback_symbol_alerts,
            notes="Manual sync requested through API.",
        )
    )
    db.flush()
    return response


def export_candidates_snapshot(candidates: list[Candidate]) -> None:
    settings = get_settings()
    export_path = settings.exports_dir / "review_queue_snapshot.json"
    payload = [
        {
            "setup_id": candidate.setup_id,
            "symbol": candidate.symbol,
            "track": candidate.track.value,
            "score": candidate.score,
            "status": candidate.status.value,
        }
        for candidate in candidates
    ]
    export_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
