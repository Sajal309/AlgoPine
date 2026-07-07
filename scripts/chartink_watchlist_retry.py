from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path


LOG_PATH = Path("/Users/sajal/Documents/AlgoPine/data/chartink_watchlists/retry.log")


def main() -> int:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(UTC).isoformat()
    _append_log(f"{timestamp} periodic_retry_disabled sync_is_webhook_driven")
    return 0


def _append_log(line: str) -> None:
    with LOG_PATH.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")


if __name__ == "__main__":
    raise SystemExit(main())
