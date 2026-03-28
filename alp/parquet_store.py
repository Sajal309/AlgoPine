from __future__ import annotations

from pathlib import Path
from typing import Iterable


def ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def write_parquet(path: Path, rows: Iterable[dict]) -> None:
    rows = list(rows)
    ensure_parent(path)
    if not rows:
        path.touch()
        return
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ModuleNotFoundError as error:  # pragma: no cover - dependency guard
        raise RuntimeError("pyarrow is required to write parquet files") from error

    table = pa.Table.from_pylist(rows)
    pq.write_table(table, path)


def read_parquet(path: Path) -> list[dict]:
    try:
        import pyarrow.parquet as pq
    except ModuleNotFoundError as error:  # pragma: no cover - dependency guard
        raise RuntimeError("pyarrow is required to read parquet files") from error
    table = pq.read_table(path)
    return table.to_pylist()
