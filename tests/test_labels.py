"""A workbook graded before 2026-12-21 holds Russian dropdown values: they
must be read as the English ones, and be saved back in English."""

import tempfile
import unittest
from pathlib import Path

import openpyxl

from core.labels import english_values
from core.models import JobRecord
from core.storage import load_manual_review, save_records
from scripts.active_near_fit_report import refresh_active_near_fit
from scripts.applications_tracker import load_existing_applications


def _records():
    return [
        JobRecord(job_id=job_id, source="Djinni", url=f"https://example.com/{job_id}", title="Data Analyst",
                  company=f"Company {job_id}", availability_status="active")
        for job_id in ("a", "b", "c")
    ]


class OldRussianWorkbookTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "jobs.xlsx"
        save_records(_records(), self.path)
        book = openpyxl.load_workbook(self.path)
        sheet = book["manual_review"]
        column = {cell.value: cell.column for cell in sheet[1]}
        grades = {"a": ("Подходит", "Нет"), "b": ("Возможно", "Да"), "c": ("Не подходит", "Неясно")}
        for row in range(2, sheet.max_row + 1):
            decision, filtered = grades[sheet.cell(row, column["job_id"]).value]
            sheet.cell(row, column["decision"]).value = decision
            sheet.cell(row, column["should_be_filtered"]).value = filtered
            sheet.cell(row, column["main_reason"]).value = "Да"
        log = book.create_sheet("applications")
        log.append(["job_id", "status", "response", "notes"])
        log.append(["z", "sent", "отказ", "отказ"])
        book.save(self.path)

    def test_old_grades_are_read_in_english_and_free_text_is_untouched(self):
        review = load_manual_review(self.path)
        self.assertEqual([review[key]["decision"] for key in "abc"], ["Fits", "Maybe", "Does not fit"])
        self.assertEqual([review[key]["should_be_filtered"] for key in "abc"], ["No", "Yes", "Unclear"])
        self.assertEqual(review["a"]["main_reason"], "Да")
        log = load_existing_applications(self.path)["z"]
        self.assertEqual((log["response"], log["notes"]), ("rejection", "отказ"))

    def test_apply_list_works_before_the_sheet_is_saved_again(self):
        rows = refresh_active_near_fit(openpyxl.load_workbook(self.path))
        self.assertEqual([(row["job_id"], row["decision"]) for row in rows], [("a", "Fits")])

    def test_next_save_writes_the_grades_in_english(self):
        save_records(_records(), self.path)
        sheet = openpyxl.load_workbook(self.path)["manual_review"]
        column = {cell.value: cell.column for cell in sheet[1]}["decision"]
        self.assertEqual({sheet.cell(row, column).value for row in range(2, 5)}, {"Fits", "Maybe", "Does not fit"})


class EnglishValuesTests(unittest.TestCase):
    def test_dates_and_blanks_pass_through(self):
        row = {"applied": "2026-12-21", "decision": "", "title": "Да"}
        self.assertEqual(english_values(row), row)


if __name__ == "__main__":
    unittest.main()
