from __future__ import annotations

import csv
import json
from dataclasses import asdict
from pathlib import Path

from .models import BacktestResult


def write_backtest_report(output_dir: Path, result: BacktestResult) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "metadata.json").write_text(
        json.dumps(result.metadata, indent=2, default=str),
        encoding="utf-8",
    )
    _write_csv(output_dir / "trades.csv", [asdict(trade) for trade in result.trades])
    _write_csv(
        output_dir / "signals.csv",
        [
            {
                "signal_type": signal.signal_type,
                "timestamp": signal.timestamp.isoformat(),
                "underlying_price": signal.underlying_price,
                "details": json.dumps(signal.details, default=str),
            }
            for signal in result.signals
        ],
    )
    _write_csv(output_dir / "equity_curve.csv", result.equity_curve)
    _write_csv(output_dir / "bars.csv", result.bars)


def _write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
