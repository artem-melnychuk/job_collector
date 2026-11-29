"""active_near_fit: how many applications already went to the same company
in the last 30 days (IDEAS 2026-11-27, priority row 5 of 29.11)."""

from __future__ import annotations

import unittest
from datetime import date, datetime

from openpyxl import Workbook

from scripts import active_near_fit_report as report

TODAY = date(2026, 11, 29)
COLUMN = "company_sent_30d"

MASTER_HEADERS = ["job_id", "title", "company", "source", "url", "availability_status", "date_published"]
REVIEW_HEADERS = ["job_id", "decision", "should_be_filtered", "applied"]
APPLICATION_HEADERS = ["company", "title", "status", "date_sent", "url", "job_id"]


def _workbook(master_rows, review_rows, application_rows):
    workbook = Workbook()
    workbook.remove(workbook.active)
    for name, headers, rows in (
        ("jobs_master", MASTER_HEADERS, master_rows),
        ("manual_review", REVIEW_HEADERS, review_rows),
        ("applications", APPLICATION_HEADERS, application_rows),
    ):
        sheet = workbook.create_sheet(name)
        sheet.append(headers)
        for row in rows:
            sheet.append([row.get(header, "") for header in headers])
    return workbook


def _open(job_id, company):
    return {
        "job_id": job_id, "title": f"Analyst {job_id}", "company": company, "source": "Djinni",
        "url": f"https://example.com/{job_id}", "availability_status": "active", "date_published": "2026-11-25",
    }


def _sheet_values(workbook):
    sheet = workbook[report.SHEET_NAME]
    headers = [cell.value for cell in sheet[1]]
    return headers, {
        sheet.cell(row, headers.index("job_id") + 1).value: sheet.cell(row, headers.index(COLUMN) + 1)
        for row in range(2, sheet.max_row + 1)
    }


class CompanySentCountTests(unittest.TestCase):
    def test_counts_sent_applications_to_same_company_in_last_30_days(self) -> None:
        master = [_open("new_evo", "EVOPLAY"), _open("new_other", "Other Co"), _open("old_evo1", "EVOPLAY"), _open("old_evo2", "Evoplay LLC")]
        review = [{"job_id": "new_evo", "decision": "Подходит"}, {"job_id": "new_other", "decision": "Возможно"}]
        applications = [
            {"company": "EVOPLAY", "status": "sent", "date_sent": "2026-11-03", "job_id": "old_evo1"},
            # Different spelling, same company after normalize_company.
            {"company": "Evoplay LLC", "status": "sent", "date_sent": "2026-11-26", "job_id": "old_evo2"},
        ]
        workbook = _workbook(master, review, applications)
        rows = report.refresh_active_near_fit(workbook, today=TODAY)
        by_id = {row["job_id"]: row for row in rows}
        self.assertEqual(by_id["new_evo"][COLUMN], 2)
        self.assertEqual(by_id["new_other"][COLUMN], "")
        headers, cells = _sheet_values(workbook)
        self.assertEqual(headers.index(COLUMN), headers.index("company") + 1)
        self.assertEqual(cells["new_evo"].value, 2)

    def test_two_or_more_is_highlighted_one_is_not(self) -> None:
        master = [_open("a", "Alpha"), _open("b", "Beta"), _open("a_old1", "Alpha"), _open("a_old2", "Alpha"), _open("b_old", "Beta")]
        review = [{"job_id": "a", "decision": "Подходит"}, {"job_id": "b", "decision": "Подходит"}]
        applications = [
            {"company": "Alpha", "status": "sent", "date_sent": "2026-11-20", "job_id": "a_old1"},
            {"company": "Alpha", "status": "sent", "date_sent": "2026-11-21", "job_id": "a_old2"},
            {"company": "Beta", "status": "sent", "date_sent": "2026-11-21", "job_id": "b_old"},
        ]
        workbook = _workbook(master, review, applications)
        report.refresh_active_near_fit(workbook, today=TODAY)
        _, cells = _sheet_values(workbook)
        self.assertEqual(cells["a"].value, 2)
        self.assertTrue(cells["a"].font.bold)
        self.assertEqual(cells["a"].fill.start_color.rgb[-6:], report.REPEAT_COMPANY_FILL.start_color.rgb[-6:])
        self.assertEqual(cells["b"].value, 1)
        self.assertFalse(cells["b"].font.bold)
        self.assertNotEqual(cells["b"].fill.start_color.rgb[-6:], report.REPEAT_COMPANY_FILL.start_color.rgb[-6:])

    def test_window_status_and_dates(self) -> None:
        counts = report.company_sent_counts(
            [
                {"company": "Alpha", "status": "sent", "date_sent": "2026-10-30"},  # 30 days ago: counted
                {"company": "Alpha", "status": "sent", "date_sent": "2026-10-29"},  # 31 days ago: not
                {"company": "Alpha", "status": "sent", "date_sent": datetime(2026, 11, 28)},  # real Excel date
                {"company": "Alpha", "status": "rejected", "date_sent": "2026-11-20"},  # not sent
                {"company": "Alpha", "status": "approved", "date_sent": ""},
                {"company": "Alpha", "status": "sent", "date_sent": ""},  # date unknown: not placed in the window
                {"company": "", "status": "sent", "date_sent": "2026-11-20"},  # no company, no job_id
            ],
            {},
            TODAY,
        )
        self.assertEqual(counts, {"alpha": 2})

    def test_blank_company_taken_from_jobs_master_by_job_id(self) -> None:
        counts = report.company_sent_counts(
            [
                {"company": "", "status": "sent", "date_sent": "2026-11-20", "job_id": "x1"},
                {"company": None, "status": "sent", "date_sent": "2026-11-21", "job_id": "x2"},
            ],
            {"x1": {"company": "Gamma Inc."}, "x2": {"company": "GAMMA"}},
            TODAY,
        )
        self.assertEqual(counts, {"gamma": 2})

    def test_manual_review_and_applications_unchanged(self) -> None:
        master = [_open("a", "Alpha"), _open("a_old", "Alpha")]
        review = [{"job_id": "a", "decision": "Подходит"}]
        applications = [{"company": "Alpha", "status": "sent", "date_sent": "2026-11-20", "job_id": "a_old"}]
        workbook = _workbook(master, review, applications)

        def dump(name):
            return [list(row) for row in workbook[name].iter_rows(values_only=True)]

        before = (dump("manual_review"), dump("applications"))
        report.refresh_active_near_fit(workbook, today=TODAY)
        self.assertEqual((dump("manual_review"), dump("applications")), before)


if __name__ == "__main__":
    unittest.main()
