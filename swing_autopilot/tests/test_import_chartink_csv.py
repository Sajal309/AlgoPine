from __future__ import annotations

from pathlib import Path

from sqlalchemy import select

from backend.db import session_scope
from backend.models import Candidate, CandidateStatus, Track
from tests.helpers import AppTestCase
from worker.jobs import import_chartink_csv


class ImportChartinkCsvTests(AppTestCase):
    def test_import_chartink_csv_marks_rows_review_ready(self) -> None:
        csv_path = Path(self.temp_dir.name) / "leaders.csv"
        csv_path.write_text(
            "date,symbol,marketcapname,sector\n"
            "21-08-2025,SARDAEN,Largecap,Metals & Mining\n"
            "21-08-2025,GABRIEL,Midcap,Auto\n",
            encoding="utf-8",
        )

        result = import_chartink_csv(csv_path, track=Track.LEADERS_52WH, scan_name="Backtest 52 weeks high")

        self.assertEqual(result.name, "chartink_csv_import")
        with session_scope() as db:
            candidates = list(db.scalars(select(Candidate).order_by(Candidate.symbol.asc())))

        self.assertEqual(len(candidates), 2)
        self.assertEqual(candidates[0].status, CandidateStatus.REVIEW_READY)
        self.assertEqual(candidates[0].track, Track.LEADERS_52WH)
        self.assertEqual(candidates[0].chartink_payload["marketcapname"], "Midcap")
        self.assertGreater(candidates[1].score, 0.0)

    def test_import_chartink_csv_latest_only_replaces_existing_scan(self) -> None:
        csv_path = Path(self.temp_dir.name) / "leaders.csv"
        csv_path.write_text(
            "date,symbol,marketcapname,sector\n"
            "15-04-2026,OLD1,Largecap,Metals & Mining\n"
            "16-04-2026,NEW1,Largecap,Auto\n"
            "16-04-2026,NEW2,Midcap,Financials\n",
            encoding="utf-8",
        )

        import_chartink_csv(csv_path, track=Track.LEADERS_52WH, scan_name="Backtest 52 weeks high")
        result = import_chartink_csv(
            csv_path,
            track=Track.LEADERS_52WH,
            scan_name="Backtest 52 weeks high",
            latest_only=True,
            replace_scan=True,
        )

        self.assertEqual(result.name, "chartink_csv_import")
        with session_scope() as db:
            candidates = list(db.scalars(select(Candidate).order_by(Candidate.symbol.asc())))

        self.assertEqual([candidate.symbol for candidate in candidates], ["NEW1", "NEW2"])
