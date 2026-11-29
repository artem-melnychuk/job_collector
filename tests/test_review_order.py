"""T10: fresh, ungraded postings on top of manual_review; active_near_fit
sorted by freshness; a "days since published" column in both."""

from __future__ import annotations

import tempfile
import unittest
from datetime import date
from pathlib import Path

import pandas as pd
from openpyxl import Workbook

from core.models import JobRecord
from core.storage import _manual_review_dataframe, save_records
from scripts.active_near_fit_report import COLUMNS, build_active_near_fit, refresh_active_near_fit

TODAY = date(2026, 11, 29)


def record(job_id: str, published: str = "", status: str = "active", collected: str = "2026-11-01") -> JobRecord:
    return JobRecord(
        job_id=job_id, source="Djinni", url=f"https://example.com/{job_id}", title=job_id,
        date_published=published, date_collected=collected, availability_status=status,
    )


class ManualReviewOrderTests(unittest.TestCase):
    def test_active_ungraded_first_newest_first_rest_keep_order(self) -> None:
        records = [
            record("graded_old", "2026-11-01"),
            record("closed_new", "2026-11-28", status="closed"),
            record("waiting_old", "2026-11-10"),
            record("graded_new", "2026-11-27"),
            record("waiting_undated", "", collected="2026-11-20"),
            record("waiting_new", "2026-11-25"),
            record("unknown_status", "2026-11-26", status="unknown"),
        ]
        existing = {
            "graded_old": {"decision": "Не подходит", "main_reason": "Senior"},
            "graded_new": {"decision": "Возможно"},
        }
        frame = _manual_review_dataframe(records, existing, TODAY)
        self.assertEqual(
            list(frame["job_id"]),
            [
                # active and ungraded, newest first (undated: date first seen)
                "waiting_new", "waiting_undated", "waiting_old",
                # everything else in the order it came
                "graded_old", "closed_new", "graded_new", "unknown_status",
            ],
        )

    def test_days_since_published_column(self) -> None:
        records = [record("a", "2026-11-19T08:00:00+00:00"), record("b", ""), record("c", "2026-11-30")]
        frame = _manual_review_dataframe(records, {}, TODAY).set_index("job_id")
        self.assertEqual(frame.loc["a", "days_since_published"], "10")
        self.assertEqual(frame.loc["b", "days_since_published"], "")
        self.assertEqual(frame.loc["c", "days_since_published"], "0")
        self.assertNotIn("availability_status", frame.columns)
        self.assertNotIn("_fresh", frame.columns)

    def test_reordering_never_loses_manual_columns(self) -> None:
        # The rows move, so each grade must stay with its own job_id across saves.
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "jobs.xlsx"
            records = [record("old", "2026-11-01"), record("new", "2026-11-20")]
            save_records(records, path)
            sheet = pd.read_excel(path, sheet_name="manual_review", dtype=str)
            self.assertEqual(list(sheet["job_id"]), ["new", "old"])
            sheet.loc[sheet["job_id"] == "old", ["decision", "review_notes", "applied"]] = [
                "Подходит", "note for old", "Да",
            ]
            with pd.ExcelWriter(path, engine="openpyxl", mode="a", if_sheet_exists="replace") as writer:
                sheet.to_excel(writer, sheet_name="manual_review", index=False)

            save_records(records, path)
            saved = pd.read_excel(path, sheet_name="manual_review", dtype=str).fillna("").set_index("job_id")
            self.assertEqual(saved.loc["old", "decision"], "Подходит")
            self.assertEqual(saved.loc["old", "review_notes"], "note for old")
            self.assertEqual(saved.loc["old", "applied"], "Да")
            self.assertEqual(saved.loc["new", "decision"], "")


class ActiveNearFitFreshnessTests(unittest.TestCase):
    base = {"should_be_filtered": "Нет", "availability_status": "active"}

    def test_sorted_newest_first_undated_last(self) -> None:
        rows = [
            {**self.base, "decision": "Подходит", "title": "old", "date_published": "2026-11-01"},
            {**self.base, "decision": "Возможно", "title": "undated", "date_published": "", "date_collected": ""},
            {**self.base, "decision": "Возможно", "title": "new", "date_published": "2026-11-25"},
            {**self.base, "decision": "Подходит", "title": "seen", "date_published": "", "date_collected": "2026-11-10"},
        ]
        kept = build_active_near_fit(rows)
        self.assertEqual([row["title"] for row in kept], ["new", "seen", "old", "undated"])

    def test_same_date_puts_подходит_first(self) -> None:
        rows = [
            {**self.base, "decision": "Возможно", "title": "maybe", "date_published": "2026-11-25"},
            {**self.base, "decision": "Подходит", "title": "fit", "date_published": "2026-11-25"},
        ]
        self.assertEqual([row["title"] for row in build_active_near_fit(rows)], ["fit", "maybe"])

    def test_sheet_has_days_since_published(self) -> None:
        workbook = Workbook()
        master = workbook.active
        master.title = "jobs_master"
        master.append(["job_id", "title", "availability_status", "date_published"])
        master.append(["j1", "A", "active", "2026-11-20"])
        review = workbook.create_sheet("manual_review")
        review.append(["job_id", "decision", "should_be_filtered", "applied"])
        review.append(["j1", "Подходит", "Нет", None])

        refresh_active_near_fit(workbook, None, TODAY)
        sheet = workbook["active_near_fit"]
        headers = [cell.value for cell in sheet[1]]
        self.assertEqual(tuple(headers), COLUMNS)
        self.assertEqual(sheet.cell(2, headers.index("days_since_published") + 1).value, "9")


if __name__ == "__main__":
    unittest.main()
