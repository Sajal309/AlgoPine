from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any, Protocol

from .chartink_watchlists import list_watchlists
from .models import ChartinkWatchlistState, ManagedAlertConfigPayload, ManagedAlertRecord, ManagedAlertSummary
from .tradingview_strategy_alerts import (
    DEFAULT_MESSAGE,
    NiftyVwapRegime,
    StrategyAlert,
    StrategyAlertSpec,
    TradingViewStrategyAlertClient,
    configured_dhan_webhook_url,
)


ROOT = Path("/Users/sajal/Documents/AlgoPine")
DB_PATH = ROOT / "data/sqlite/algopine_platform.db"
CONFIG_PATH = Path(os.environ.get("ALGOPINE_MANAGED_ALERT_CONFIG", ROOT / "data/chartink_watchlists/managed_alert_config.json"))
REGIME_STATUS_PATH = ROOT / "data/chartink_watchlists/managed_alert_regime_status.json"
DEFAULT_CAPITAL_PER_TRADE = float(os.environ.get("ALGOPINE_STOCK_CAPITAL_PER_TRADE", "10000"))
DEFAULT_WEBHOOK_URL = os.environ.get("DHAN_WEBHOOK_URL", "").strip()


@dataclass(frozen=True)
class StrategyVariant:
    slug: str
    direction: str
    strategy_name: str
    source_path: Path
    capital_per_trade: float
    webhook_url: str
    timeframe: str = "3"

    @property
    def strategy_hash(self) -> str:
        source_hash = sha256(self.source_path.read_bytes()).hexdigest() if self.source_path.exists() else "missing"
        config_payload = json.dumps(
            {
                "strategy_name": self.strategy_name,
                "source_path": str(self.source_path),
                "capital_per_trade": self.capital_per_trade,
                "timeframe": self.timeframe,
            },
            sort_keys=True,
        )
        return sha256(f"{source_hash}:{config_payload}".encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ManagedAlertConfig:
    enabled: bool
    variants: dict[str, StrategyVariant]
    config_path: Path = CONFIG_PATH

    def to_payload(self) -> ManagedAlertConfigPayload:
        return ManagedAlertConfigPayload(
            enabled=self.enabled,
            config_path=str(self.config_path),
            dhan_webhook_url_configured=any(variant.webhook_url for variant in self.variants.values()),
            variants={
                slug: {
                    "direction": variant.direction,
                    "strategy_name": variant.strategy_name,
                    "source_path": str(variant.source_path),
                    "capital_per_trade": variant.capital_per_trade,
                    "timeframe": variant.timeframe,
                    "webhook_url_configured": bool(variant.webhook_url),
                    "strategy_hash": variant.strategy_hash,
                }
                for slug, variant in self.variants.items()
            },
        )


class StrategyAlertClient(Protocol):
    def list_alerts(self) -> list[StrategyAlert]:
        ...

    def create_strategy_alert(self, spec: StrategyAlertSpec) -> StrategyAlert:
        ...

    def delete_alert(self, *, alert_id: str | None = None, alert_name: str | None = None) -> bool:
        ...

    def is_strategy_flat(self, spec: StrategyAlertSpec) -> bool:
        ...


class VwapRegimeProvider(Protocol):
    def get_nifty_vwap_regime(self) -> NiftyVwapRegime:
        ...


class ManagedAlertRegistry:
    def __init__(self, path: Path = DB_PATH) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                """
                create table if not exists managed_tradingview_alerts (
                    slug text not null,
                    symbol text not null,
                    direction text not null,
                    strategy_name text not null,
                    strategy_hash text not null,
                    capital_per_trade real not null,
                    alert_id text,
                    alert_name text not null,
                    status text not null,
                    desired_present integer not null,
                    last_created_at text,
                    last_checked_at text,
                    last_error text,
                    primary key (slug, symbol)
                )
                """
            )
            conn.commit()

    def list_records(self) -> list[ManagedAlertRecord]:
        with closing(self._connect()) as conn:
            rows = conn.execute("select * from managed_tradingview_alerts order by slug, symbol").fetchall()
        return [self._hydrate(dict(row)) for row in rows]

    def list_actionable_records(self) -> list[ManagedAlertRecord]:
        return [
            record
            for record in self.list_records()
            if record.desired_present or record.status in {"active", "hold_open_trade", "pending_create", "pending_delete", "failed"}
        ]

    def get_record(self, slug: str, symbol: str) -> ManagedAlertRecord | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "select * from managed_tradingview_alerts where slug = ? and symbol = ?",
                (slug, symbol),
            ).fetchone()
        return self._hydrate(dict(row)) if row else None

    def upsert_desired(self, *, slug: str, symbol: str, variant: StrategyVariant) -> ManagedAlertRecord:
        existing = self.get_record(slug, symbol)
        alert_name = managed_alert_name(slug, symbol, variant.direction)
        status = "pending_create"
        alert_id = None
        last_created_at = None
        last_error = None
        if existing and existing.strategy_hash == variant.strategy_hash and existing.alert_id and existing.status == "active":
            status = "active"
            alert_id = existing.alert_id
            last_created_at = existing.last_created_at
        elif (
            existing
            and existing.strategy_hash == variant.strategy_hash
            and existing.status == "failed"
            and existing.desired_present
            and _is_alert_limit_error(existing.last_error)
        ):
            status = "failed"
            alert_id = existing.alert_id
            last_created_at = existing.last_created_at
            last_error = existing.last_error
        elif existing:
            alert_id = existing.alert_id
            last_created_at = existing.last_created_at
            last_error = existing.last_error

        record = ManagedAlertRecord(
            slug=slug,
            symbol=symbol,
            direction=variant.direction,  # type: ignore[arg-type]
            strategy_name=variant.strategy_name,
            strategy_hash=variant.strategy_hash,
            capital_per_trade=variant.capital_per_trade,
            alert_id=alert_id,
            alert_name=alert_name,
            status=status,  # type: ignore[arg-type]
            desired_present=True,
            last_created_at=last_created_at,
            last_checked_at=utcnow(),
            last_error=last_error,
        )
        self.save(record)
        return record

    def mark_not_desired(self, record: ManagedAlertRecord) -> ManagedAlertRecord:
        updated = record.model_copy(update={"desired_present": False, "last_checked_at": utcnow()})
        self.save(updated)
        return updated

    def mark_created(self, record: ManagedAlertRecord, alert: StrategyAlert) -> ManagedAlertRecord:
        updated = record.model_copy(
            update={
                "alert_id": alert.alert_id or record.alert_id,
                "status": "active",
                "desired_present": True,
                "last_created_at": utcnow(),
                "last_checked_at": utcnow(),
                "last_error": None,
            }
        )
        self.save(updated)
        return updated

    def mark_deleted(self, record: ManagedAlertRecord) -> ManagedAlertRecord:
        updated = record.model_copy(
            update={
                "alert_id": None,
                "status": "deleted",
                "desired_present": False,
                "last_checked_at": utcnow(),
                "last_error": None,
            }
        )
        self.save(updated)
        return updated

    def mark_hold(self, record: ManagedAlertRecord) -> ManagedAlertRecord:
        updated = record.model_copy(
            update={
                "status": "hold_open_trade",
                "desired_present": False,
                "last_checked_at": utcnow(),
                "last_error": None,
            }
        )
        self.save(updated)
        return updated

    def mark_failed(self, record: ManagedAlertRecord, error: str) -> ManagedAlertRecord:
        updated = record.model_copy(update={"status": "failed", "last_checked_at": utcnow(), "last_error": error})
        self.save(updated)
        return updated

    def save(self, record: ManagedAlertRecord) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                """
                insert into managed_tradingview_alerts (
                    slug, symbol, direction, strategy_name, strategy_hash, capital_per_trade,
                    alert_id, alert_name, status, desired_present, last_created_at, last_checked_at, last_error
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                on conflict(slug, symbol) do update set
                    direction = excluded.direction,
                    strategy_name = excluded.strategy_name,
                    strategy_hash = excluded.strategy_hash,
                    capital_per_trade = excluded.capital_per_trade,
                    alert_id = excluded.alert_id,
                    alert_name = excluded.alert_name,
                    status = excluded.status,
                    desired_present = excluded.desired_present,
                    last_created_at = excluded.last_created_at,
                    last_checked_at = excluded.last_checked_at,
                    last_error = excluded.last_error
                """,
                (
                    record.slug,
                    record.symbol,
                    record.direction,
                    record.strategy_name,
                    record.strategy_hash,
                    record.capital_per_trade,
                    record.alert_id,
                    record.alert_name,
                    record.status,
                    1 if record.desired_present else 0,
                    _format_dt(record.last_created_at),
                    _format_dt(record.last_checked_at),
                    record.last_error,
                ),
            )
            conn.commit()

    def summary(self) -> ManagedAlertSummary:
        records = self.list_records()
        counts = {status: 0 for status in ("active", "pending_create", "hold_open_trade", "pending_delete", "deleted", "failed")}
        last_error = None
        for record in records:
            counts[record.status] = counts.get(record.status, 0) + 1
            if record.last_error:
                last_error = record.last_error
        return ManagedAlertSummary(total=len(records), last_error=last_error, **counts, **_read_regime_status())

    @staticmethod
    def _hydrate(payload: dict) -> ManagedAlertRecord:
        return ManagedAlertRecord(
            slug=payload["slug"],
            symbol=payload["symbol"],
            direction=payload["direction"],
            strategy_name=payload["strategy_name"],
            strategy_hash=payload["strategy_hash"],
            capital_per_trade=float(payload["capital_per_trade"]),
            alert_id=payload.get("alert_id"),
            alert_name=payload["alert_name"],
            status=payload["status"],
            desired_present=bool(payload["desired_present"]),
            last_created_at=_parse_dt(payload.get("last_created_at")),
            last_checked_at=_parse_dt(payload.get("last_checked_at")),
            last_error=payload.get("last_error"),
        )


def load_managed_alert_config(path: Path = CONFIG_PATH) -> ManagedAlertConfig:
    payload = _read_json(path)
    enabled = bool(payload.get("enabled", os.environ.get("ALGOPINE_MANAGED_ALERTS_ENABLED", "1") != "0"))
    raw_variants = payload.get("variants") or {}
    variants = {
        "intra-day-long": _variant_from_payload(
            "intra-day-long",
            raw_variants.get("intra-day-long") or {},
            default_direction="long",
            default_strategy_name="Liquidity Sweep Confirm Stock50 Long Live",
            default_source_path=ROOT / "strategies/pinescript/live_dhan_alerts/liquidity_sweep_confirm_stocks_long_live.pine",
        ),
        "intra-day-short": _variant_from_payload(
            "intra-day-short",
            raw_variants.get("intra-day-short") or {},
            default_direction="short",
            default_strategy_name="Liquidity Sweep Confirm Stock50 Short Live",
            default_source_path=ROOT / "strategies/pinescript/live_dhan_alerts/liquidity_sweep_confirm_stocks_short_live.pine",
        ),
    }
    return ManagedAlertConfig(enabled=enabled, variants=variants, config_path=path)


def get_managed_alert_config_payload() -> ManagedAlertConfigPayload:
    return load_managed_alert_config().to_payload()


def reconcile_managed_alerts(
    *,
    registry: ManagedAlertRegistry | None = None,
    client: StrategyAlertClient | None = None,
    regime_provider: VwapRegimeProvider | None = None,
    watchlists: list[ChartinkWatchlistState] | None = None,
    config: ManagedAlertConfig | None = None,
    write_status: bool = True,
) -> dict:
    cfg = config or load_managed_alert_config()
    store = registry or ManagedAlertRegistry()
    if not cfg.enabled:
        return {
            "enabled": False,
            "status": "disabled",
            "degraded": False,
            "attempted": 0,
            "created": 0,
            "deleted": 0,
            "held": 0,
            "failed": 0,
        }

    tv = client or TradingViewStrategyAlertClient()
    regime = _load_vwap_regime(regime_provider=regime_provider, client=tv)
    states = watchlists if watchlists is not None else list_watchlists()
    states_by_slug = {state.slug: state for state in states}
    desired_keys: set[tuple[str, str]] = set()
    watchlist_keys: set[tuple[str, str]] = set()
    creation_blocked_keys: set[tuple[str, str]] = set()
    regime_counts = {
        "regime_blocked_long": 0,
        "regime_blocked_short": 0,
        "regime_blocked_neutral": 0,
        "regime_blocked_unavailable": 0,
    }
    for slug, variant in cfg.variants.items():
        state = states_by_slug.get(slug)
        symbols = state.symbols if state else []
        for symbol in symbols:
            key = (slug, symbol)
            watchlist_keys.add(key)
            if _variant_allowed_by_regime(variant, regime):
                desired_keys.add(key)
                store.upsert_desired(slug=slug, symbol=symbol, variant=variant)
            elif not regime.available:
                creation_blocked_keys.add(key)
                regime_counts["regime_blocked_unavailable"] += 1
                existing = store.get_record(slug, symbol)
                if existing and existing.status == "active" and existing.desired_present:
                    desired_keys.add(key)
            else:
                regime_counts[_blocked_count_key(variant, regime)] += 1

    for record in store.list_records():
        key = (record.slug, record.symbol)
        if record.slug not in cfg.variants or not record.desired_present:
            continue
        if key not in watchlist_keys:
            store.mark_not_desired(record)

    counts: dict[str, Any] = {
        "enabled": True,
        "attempted": 0,
        "created": 0,
        "deleted": 0,
        "held": 0,
        "failed": 0,
        "status": "ok" if regime.available else "degraded",
        "degraded": not regime.available,
        "vwap_regime": regime.to_payload(),
        **regime_counts,
    }
    actionable_records = sorted(
        store.list_actionable_records(),
        key=lambda record: (not record.desired_present, record.slug, record.symbol),
    )
    for record in actionable_records:
        variant = cfg.variants.get(record.slug)
        if not variant:
            continue
        if record.desired_present and not regime.available:
            counts["attempted"] += 1
            continue
        if record.desired_present and record.status == "failed" and _is_alert_limit_error(record.last_error):
            counts["attempted"] += 1
            counts["failed"] += 1
            continue
        if (record.slug, record.symbol) in creation_blocked_keys and record.desired_present:
            counts["attempted"] += 1
            continue
        counts["attempted"] += 1
        try:
            _reconcile_one_record(store, tv, record, variant, counts)
        except Exception as error:  # pragma: no cover - defensive guard around external automation.
            counts["failed"] += 1
            store.mark_failed(record, str(error))
    if write_status:
        _write_regime_status(counts)
    return counts


def _reconcile_one_record(
    store: ManagedAlertRegistry,
    client: StrategyAlertClient,
    record: ManagedAlertRecord,
    variant: StrategyVariant,
    counts: dict[str, Any],
) -> None:
    spec = _spec_from_record(record, variant)
    if record.desired_present:
        if record.alert_id and (record.strategy_hash != variant.strategy_hash or record.status != "active"):
            client.delete_alert(alert_id=record.alert_id, alert_name=record.alert_name)
            record = record.model_copy(update={"alert_id": None, "status": "pending_create"})
            store.save(record)
        if record.status == "active" and record.strategy_hash == variant.strategy_hash and record.alert_id:
            return
        alert = client.create_strategy_alert(spec)
        store.mark_created(record, alert)
        counts["created"] = int(counts["created"]) + 1
        return

    if not record.alert_id:
        store.mark_deleted(record)
        return

    if record.status == "failed" and not _alert_exists(client, record):
        store.mark_deleted(record)
        return

    if client.is_strategy_flat(spec):
        if record.alert_id:
            client.delete_alert(alert_id=record.alert_id, alert_name=record.alert_name)
        store.mark_deleted(record)
        counts["deleted"] = int(counts["deleted"]) + 1
        return

    store.mark_hold(record)
    counts["held"] = int(counts["held"]) + 1


def _alert_exists(client: StrategyAlertClient, record: ManagedAlertRecord) -> bool:
    try:
        alerts = client.list_alerts()
    except Exception:
        return True
    for alert in alerts:
        if record.alert_id and alert.alert_id == record.alert_id:
            return True
        if alert.name == record.alert_name:
            return True
    return False


def _is_alert_limit_error(error: str | None) -> bool:
    return "active alert limit" in str(error or "").lower()


def _load_vwap_regime(*, regime_provider: VwapRegimeProvider | None, client: StrategyAlertClient) -> NiftyVwapRegime:
    provider = regime_provider or client
    get_regime = getattr(provider, "get_nifty_vwap_regime", None)
    if not callable(get_regime):
        return NiftyVwapRegime(status="unavailable", error="TradingView VWAP regime provider is not configured.")
    try:
        return get_regime()
    except Exception as error:  # pragma: no cover - defensive guard around external TradingView state.
        return NiftyVwapRegime(status="unavailable", error=str(error))


def _variant_allowed_by_regime(variant: StrategyVariant, regime: NiftyVwapRegime) -> bool:
    return (variant.direction == "long" and regime.long_allowed) or (variant.direction == "short" and regime.short_allowed)


def _blocked_count_key(variant: StrategyVariant, regime: NiftyVwapRegime) -> str:
    if regime.status == "neutral":
        return "regime_blocked_neutral"
    if variant.direction == "long":
        return "regime_blocked_long"
    return "regime_blocked_short"


def _write_regime_status(counts: dict[str, Any]) -> None:
    payload = {
        "vwap_regime": counts.get("vwap_regime"),
        "status": counts.get("status", "ok"),
        "degraded": bool(counts.get("degraded", False)),
        "regime_blocked_long": counts.get("regime_blocked_long", 0),
        "regime_blocked_short": counts.get("regime_blocked_short", 0),
        "regime_blocked_neutral": counts.get("regime_blocked_neutral", 0),
        "regime_blocked_unavailable": counts.get("regime_blocked_unavailable", 0),
        "updated_at": utcnow().isoformat().replace("+00:00", "Z"),
    }
    REGIME_STATUS_PATH.parent.mkdir(parents=True, exist_ok=True)
    REGIME_STATUS_PATH.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")


def _read_regime_status() -> dict[str, Any]:
    payload = _read_json(REGIME_STATUS_PATH)
    status = str(payload.get("status") or "ok")
    if status not in {"ok", "degraded", "disabled"}:
        status = "degraded"
    return {
        "vwap_regime": payload.get("vwap_regime"),
        "status": status,
        "degraded": bool(payload.get("degraded", False)),
        "regime_blocked_long": int(payload.get("regime_blocked_long") or 0),
        "regime_blocked_short": int(payload.get("regime_blocked_short") or 0),
        "regime_blocked_neutral": int(payload.get("regime_blocked_neutral") or 0),
        "regime_blocked_unavailable": int(payload.get("regime_blocked_unavailable") or 0),
    }


def managed_alert_name(slug: str, symbol: str, direction: str) -> str:
    return f"AlgoPine|{slug}|{symbol}|{direction}"


def calculate_stock_quantity(capital_per_trade: float, price: float) -> int:
    if price <= 0:
        return 1
    return max(1, int(capital_per_trade // price))


def utcnow() -> datetime:
    return datetime.now(UTC)


def _spec_from_record(record: ManagedAlertRecord, variant: StrategyVariant) -> StrategyAlertSpec:
    return StrategyAlertSpec(
        alert_name=record.alert_name,
        symbol=record.symbol,
        strategy_name=variant.strategy_name,
        strategy_source_path=variant.source_path,
        webhook_url=variant.webhook_url,
        message=DEFAULT_MESSAGE,
        timeframe=variant.timeframe,
    )


def _variant_from_payload(
    slug: str,
    payload: dict,
    *,
    default_direction: str,
    default_strategy_name: str,
    default_source_path: Path,
) -> StrategyVariant:
    return StrategyVariant(
        slug=slug,
        direction=str(payload.get("direction") or default_direction),
        strategy_name=str(payload.get("strategy_name") or default_strategy_name),
        source_path=Path(payload.get("source_path") or default_source_path),
        capital_per_trade=float(payload.get("capital_per_trade") or DEFAULT_CAPITAL_PER_TRADE),
        webhook_url=str(payload.get("webhook_url") or DEFAULT_WEBHOOK_URL or configured_dhan_webhook_url()),
        timeframe=str(payload.get("timeframe") or "3"),
    )


def _read_json(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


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
