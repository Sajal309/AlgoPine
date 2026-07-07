from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path

from backend.db import init_db
from backend.models import Track
from worker.jobs import import_chartink_csv


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="chartink-csv-import")
    parser.add_argument("csv_path", type=Path)
    parser.add_argument("--track", choices=[track.value for track in Track], required=True)
    parser.add_argument("--scan-name", default=None)
    parser.add_argument("--detected-only", action="store_true", help="Do not mark imported rows as review_ready.")
    parser.add_argument("--latest-only", action="store_true", help="Import only rows from the latest date present in the CSV.")
    parser.add_argument("--replace-scan", action="store_true", help="Delete existing candidates for the same track and scan name before import.")
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    init_db()
    result = import_chartink_csv(
        args.csv_path,
        track=Track(args.track),
        scan_name=args.scan_name,
        mark_ready=not args.detected_only,
        latest_only=args.latest_only,
        replace_scan=args.replace_scan,
    )
    print(json.dumps(asdict(result), indent=2))


if __name__ == "__main__":
    main()
