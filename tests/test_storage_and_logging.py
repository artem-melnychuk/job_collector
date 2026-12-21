from __future__ import annotations

import json
import shutil
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from openpyxl import Workbook, load_workbook
from openpyxl.utils import get_column_letter

from collectors.himalayas import CompanyListing
from core.applications import apply_applied_marks
from core.logging import RunStats, write_run_log
from core.models import JobRecord
from core.storage import (
    MANUAL_REVIEW_COLUMNS,
    compute_personal_fit,
    load_manual_review,
    load_records,
    merge_records,
    save_records,
    workbook_lock_path,
    workbook_open_message,
)
from scripts.collector import (
    ats_job_is_present,
    backfill_saved_metadata,
    detect_generic_availability,
    apply_check_result,
    exclusion_reason,
    keep_known_closed,
    parse_ats_board,
    select_records_to_check,
)


def make_record(**overrides: str) -> JobRecord:
    values = {
        "source": "LinkedIn",
        "title": "Trading Analyst",
        "company": "Example Exchange",
        "city_region": "Paris",
        "url": "https://example.com/jobs/123",
        "full_text": "SQL and market data",
    }
    values.update(overrides)
    return JobRecord(**values)


class StorageTests(unittest.TestCase):
    def test_save_deletes_obsolete_view_and_text_sheets(self) -> None:
        # jobs_view/jobs_text were dropped 2026-09-30; an existing workbook
        # still has them, and append mode would otherwise keep them forever.
        path = Path("data/raw/_test_storage_obsolete.xlsx")
        try:
            workbook = Workbook()
            workbook.active.title = "jobs_view"
            workbook.create_sheet("jobs_text")
            workbook.create_sheet("skills_gap")
            workbook.save(path)

            save_records([make_record()], path)

            names = load_workbook(path).sheetnames
            self.assertNotIn("jobs_view", names)
            self.assertNotIn("jobs_text", names)
            self.assertIn("skills_gap", names)  # other scripts' sheets survive
        finally:
            path.unlink(missing_ok=True)
            path.with_suffix(".csv").unlink(missing_ok=True)

    def test_workbook_open_message_reports_excel_owner_file(self) -> None:
        path = Path("data/raw/_test_lock_run.xlsx")
        lock = workbook_lock_path(path)
        self.assertEqual(lock.name, "~$_test_lock_run.xlsx")
        try:
            self.assertIsNone(workbook_open_message(path))
            lock.write_text("", encoding="utf-8")
            message = workbook_open_message(path)
            self.assertIn("open in Excel", message)
            self.assertIn(str(lock), message)
        finally:
            lock.unlink(missing_ok=True)

    def test_save_records_leaves_csv_alone_when_workbook_save_fails(self) -> None:
        # The workbook is written before the CSV, so a workbook open in Excel
        # does not leave a CSV that is newer than the workbook.
        path = Path("data/raw/_test_locked_save.xlsx")
        try:
            with mock.patch("core.storage.pd.ExcelWriter", side_effect=PermissionError("locked")):
                with self.assertRaises(PermissionError):
                    save_records([make_record()], path)
            self.assertFalse(path.with_suffix(".csv").exists())
        finally:
            path.unlink(missing_ok=True)
            path.with_suffix(".csv").unlink(missing_ok=True)

    def test_save_and_load_round_trip(self) -> None:
        path = Path("data/raw/_test_storage_run.xlsx")
        try:
            save_records([make_record()], path)

            loaded = load_records(path)

            self.assertEqual(len(loaded), 1)
            self.assertEqual(loaded[0].title, "Trading Analyst")
            self.assertTrue(path.exists())
            self.assertTrue(path.with_suffix(".csv").exists())
            workbook = load_workbook(path)
            # Working tab first and visible; pipeline data hidden (see
            # core/storage.py:arrange_workbook_tabs).
            self.assertEqual(workbook.sheetnames, ["manual_review", "jobs_master"])
            self.assertEqual(workbook["manual_review"].sheet_state, "visible")
            self.assertEqual(workbook["jobs_master"].sheet_state, "hidden")
            self.assertEqual(workbook.active.title, "manual_review")
            workbook.close()
        finally:
            path.unlink(missing_ok=True)
            path.with_suffix(".csv").unlink(missing_ok=True)

    def test_whole_numbers_in_a_column_with_blanks_survive_a_load_and_save(self) -> None:
        # Regression: pandas read a whole-number column with a blank as
        # float64, so "3" came back as "3.0". Every script that saves without
        # re-analyzing stored "3.0" and analyzer.py stored "3" again, flipping
        # 224 cells on alternating saves with no value actually changing.
        path = Path("data/raw/_test_storage_whole_numbers.xlsx")
        try:
            records = [
                make_record(years_experience_min="3", years_experience_max="5"),
                make_record(url="https://example.com/jobs/456"),
            ]
            save_records(records, path)
            save_records(load_records(path), path)

            for loaded in (load_records(path), load_records(path.with_suffix(".csv"))):
                self.assertEqual(loaded[0].years_experience_min, "3")
                self.assertEqual(loaded[0].years_experience_max, "5")
                self.assertEqual(loaded[1].years_experience_min, "")
                self.assertEqual(loaded[1].years_experience_max, "")
        finally:
            path.unlink(missing_ok=True)
            path.with_suffix(".csv").unlink(missing_ok=True)

    def test_manual_review_shows_category_and_preserves_should_be_filtered(self) -> None:
        path = Path("data/raw/_test_manual_review_run.xlsx")
        try:
            record = make_record(job_id="linkedin_test123", job_category="crypto")
            save_records([record], path)

            workbook = load_workbook(path)
            sheet = workbook["manual_review"]
            headers = [cell.value for cell in sheet[1]]
            self.assertIn("job_category", headers)
            self.assertIn("should_be_filtered", headers)
            row = dict(zip(headers, (cell.value for cell in sheet[2])))
            self.assertEqual(row["job_category"], "crypto")

            flag_column = headers.index("should_be_filtered") + 1
            sheet.cell(2, flag_column).value = "Да"
            workbook.save(path)
            workbook.close()

            save_records([record], path)

            reloaded = load_workbook(path)
            reloaded_sheet = reloaded["manual_review"]
            reloaded_headers = [cell.value for cell in reloaded_sheet[1]]
            reloaded_row = dict(zip(reloaded_headers, (cell.value for cell in reloaded_sheet[2])))
            self.assertEqual(reloaded_row["should_be_filtered"], "Да")
            self.assertEqual(reloaded_row["job_category"], "crypto")
            reloaded.close()
        finally:
            path.unlink(missing_ok=True)
            path.with_suffix(".csv").unlink(missing_ok=True)

    def test_save_records_preserves_sheets_it_does_not_own(self) -> None:
        # Regression: save_records used to rebuild the workbook from scratch
        # on every call, silently deleting any sheet it doesn't itself write
        # (e.g. skills_gap_report.py's "skills_gap" sheet) on every later
        # analyzer.py run or --check-availability pass.
        path = Path("data/raw/_test_preserves_extra_sheet.xlsx")
        try:
            save_records([make_record(job_id="preserve_test")], path)

            workbook = load_workbook(path)
            workbook.create_sheet("skills_gap").append(["some", "report", "data"])
            workbook.save(path)
            workbook.close()

            save_records([make_record(job_id="preserve_test")], path)

            reloaded = load_workbook(path, read_only=True)
            self.assertIn("skills_gap", reloaded.sheetnames)
            reloaded.close()
        finally:
            path.unlink(missing_ok=True)
            path.with_suffix(".csv").unlink(missing_ok=True)

    def test_compute_personal_fit_folds_decision_and_reason(self) -> None:
        self.assertEqual(compute_personal_fit("Подходит", "irrelevant"), "Подходит")
        self.assertEqual(compute_personal_fit("Возможно", "нужно больше опыта"), "Возможно — нужно больше опыта")
        self.assertEqual(compute_personal_fit("Не подходит", "офис в Украине"), "Не подходит — офис в Украине")
        self.assertEqual(compute_personal_fit("Возможно", ""), "Возможно")
        self.assertEqual(compute_personal_fit("", ""), "")

    def test_blank_applied_cells_stay_blank_when_every_mark_is_a_date(self) -> None:
        # Regression (2026-12-21): with only real dates in `applied`, pandas
        # reads the column as datetime64 and its blank cells as NaT, which is
        # not a float. NaT counted as a mark, so one application logged every
        # posting as sent. A single text mark ("Да") in the column hid it.
        path = Path("data/raw/_test_manual_review_nat_cells.xlsx")
        try:
            records = [
                make_record(job_id="linkedin_applied", title="Applied Analyst", url="https://example.com/jobs/1"),
                make_record(job_id="linkedin_untouched", title="Untouched Analyst", url="https://example.com/jobs/2"),
            ]
            save_records(records, path)
            workbook = load_workbook(path)
            sheet = workbook["manual_review"]
            headers = [cell.value for cell in sheet[1]]
            for row in range(2, sheet.max_row + 1):
                if sheet.cell(row, headers.index("job_id") + 1).value == "linkedin_applied":
                    sheet.cell(row, headers.index("applied") + 1).value = datetime(2026, 12, 21)
            workbook.save(path)

            manual = load_manual_review(path)
            self.assertEqual(manual["linkedin_untouched"]["applied"], "")
            marks = {job_id: values["applied"] for job_id, values in manual.items()}
            self.assertEqual(list(apply_applied_marks({}, marks)), ["linkedin_applied"])
        finally:
            path.unlink(missing_ok=True)
            path.with_suffix(".csv").unlink(missing_ok=True)

    def test_load_manual_review_returns_empty_string_not_nan_for_blank_cells(self) -> None:
        # Regression: pd.read_excel reads an untouched blank cell as float
        # NaN, not "". Left unconverted, str(nan) is the literal text "nan" -
        # truthy and non-empty - which broke both compute_personal_fit
        # (folded into "nan — nan" for postings nobody reviewed yet) and
        # scripts/fit_score.py's undecided-postings filter (treated "nan" as
        # an already-made decision and skipped scoring brand-new postings).
        path = Path("data/raw/_test_manual_review_nan_cells.xlsx")
        try:
            record = make_record(job_id="linkedin_never_reviewed")
            save_records([record], path)
            # A second save (e.g. a later analyzer.py rerun) is what actually
            # exercises the bug: it reads the still-blank cells back off disk
            # via load_manual_review/pd.read_excel (NaN), not the in-memory
            # "" the first save started from.
            save_records([record], path)

            manual = load_manual_review(path)
            row = manual["linkedin_never_reviewed"]
            self.assertEqual(row["decision"], "")
            self.assertEqual(row["main_reason"], "")

            workbook = load_workbook(path)
            headers = [cell.value for cell in workbook["manual_review"][1]]
            personal_fit = dict(zip(headers, (cell.value for cell in workbook["manual_review"][2])))["personal_fit"]
            # openpyxl reads a written-as-"" cell back as None, not "" - that's
            # normal Excel round-tripping, not the bug under test here. The
            # bug this test guards against is the literal text "nan — nan".
            self.assertIn(personal_fit, (None, ""))
            workbook.close()
        finally:
            path.unlink(missing_ok=True)
            path.with_suffix(".csv").unlink(missing_ok=True)

    def test_manual_review_personal_fit_is_recomputed_from_saved_decision(self) -> None:
        path = Path("data/raw/_test_manual_review_personal_fit.xlsx")
        try:
            record = make_record(job_id="linkedin_personal_fit_test")
            save_records([record], path)

            workbook = load_workbook(path)
            sheet = workbook["manual_review"]
            headers = [cell.value for cell in sheet[1]]
            decision_col = headers.index("decision") + 1
            reason_col = headers.index("main_reason") + 1
            sheet.cell(2, decision_col).value = "Не подходит"
            sheet.cell(2, reason_col).value = "language_other_than_english"
            workbook.save(path)
            workbook.close()

            # Recompute on the next save (e.g. after an analyzer rerun) - not
            # just left over from the manual edit above.
            save_records([record], path)

            reloaded = load_workbook(path)
            reloaded_sheet = reloaded["manual_review"]
            reloaded_headers = [cell.value for cell in reloaded_sheet[1]]
            reloaded_row = dict(zip(reloaded_headers, (cell.value for cell in reloaded_sheet[2])))
            self.assertEqual(reloaded_row["personal_fit"], "Не подходит — language_other_than_english")
            reloaded.close()
        finally:
            path.unlink(missing_ok=True)
            path.with_suffix(".csv").unlink(missing_ok=True)

    def test_applied_date_survives_a_rebuild_and_shows_without_time(self) -> None:
        path = Path("data/raw/_test_manual_review_applied_date.xlsx")
        try:
            record = make_record(job_id="linkedin_applied_date_test")
            save_records([record], path)

            # What Ctrl+; in Excel leaves in the cell: a real date, not text.
            workbook = load_workbook(path)
            sheet = workbook["manual_review"]
            applied_col = MANUAL_REVIEW_COLUMNS.index("applied") + 1
            sheet.cell(2, applied_col).value = datetime(2026, 10, 5)
            workbook.save(path)
            workbook.close()

            save_records([record], path)

            reloaded = load_workbook(path)
            cell = reloaded["manual_review"].cell(2, applied_col)
            self.assertEqual(cell.value, datetime(2026, 10, 5))
            self.assertEqual(cell.number_format, "YYYY-MM-DD")
            reloaded.close()
        finally:
            path.unlink(missing_ok=True)
            path.with_suffix(".csv").unlink(missing_ok=True)

    def test_manual_review_has_conditional_formatting_for_each_decision(self) -> None:
        path = Path("data/raw/_test_manual_review_colors.xlsx")
        try:
            save_records([make_record(job_id="linkedin_color_test")], path)

            workbook = load_workbook(path)
            sheet = workbook["manual_review"]
            formulas = {
                formula
                for cf_range in sheet.conditional_formatting
                for rule in cf_range.rules
                for formula in rule.formula
            }
            # Locate the decision column by name: it moves whenever a column is
            # added before it (duplicate_group was, on 2026-10-02).
            letter = get_column_letter(MANUAL_REVIEW_COLUMNS.index("decision") + 1)
            self.assertIn(f'${letter}2="Подходит"', formulas)
            self.assertIn(f'${letter}2="Возможно"', formulas)
            self.assertIn(f'${letter}2="Не подходит"', formulas)
            workbook.close()
        finally:
            path.unlink(missing_ok=True)
            path.with_suffix(".csv").unlink(missing_ok=True)

    def test_merge_classifies_new_existing_and_updated(self) -> None:
        original = make_record()
        merged, first_counts = merge_records([], [original])
        self.assertEqual(first_counts, {"new": 1, "existing": 0, "updated": 0})

        same, same_counts = merge_records(merged, [make_record()])
        self.assertEqual(same_counts, {"new": 0, "existing": 1, "updated": 0})
        self.assertEqual(same[0].job_id, merged[0].job_id)

        _, updated_counts = merge_records(merged, [make_record(full_text="Updated text")])
        self.assertEqual(updated_counts, {"new": 0, "existing": 0, "updated": 1})

    def test_recollecting_a_posting_does_not_erase_prior_analysis(self) -> None:
        analyzed = make_record(
            role_family="Data Analytics",
            seniority="Junior",
            skills_all="SQL; Python",
            required_skills="SQL",
            preferred_skills="Python",
            analysis_note="Rule-based first pass; review before using for decisions.",
            availability_status="active",
        )
        merged, _ = merge_records([], [analyzed])

        # A plain re-collect never carries analysis fields (analyzer.py runs
        # separately) and always sets availability_status="active" by default.
        rescraped = make_record(availability_status="active")
        remerged, counts = merge_records(merged, [rescraped])

        self.assertEqual(counts, {"new": 0, "existing": 1, "updated": 0})
        self.assertEqual(remerged[0].role_family, "Data Analytics")
        self.assertEqual(remerged[0].skills_all, "SQL; Python")
        self.assertEqual(remerged[0].analysis_note, "Rule-based first pass; review before using for decisions.")

    def test_recollecting_keeps_the_first_seen_date_and_a_known_publish_date(self) -> None:
        first = make_record(date_collected="2026-10-01T10:00:00+02:00", date_published="2026-09-30")
        merged, _ = merge_records([], [first])

        later = make_record(date_collected="2026-10-04T10:00:00+02:00", date_published="")
        remerged, counts = merge_records(merged, [later])

        self.assertEqual(counts, {"new": 0, "existing": 1, "updated": 0})
        self.assertEqual(remerged[0].date_collected, "2026-10-01T10:00:00+02:00")
        self.assertEqual(remerged[0].date_published, "2026-09-30")

    def test_a_bumped_posting_keeps_its_first_publish_date(self) -> None:
        # Djinni re-raises a posting with a new RSS pubDate; Greenhouse used
        # to give updated_at before first_published. The earlier date wins.
        merged, _ = merge_records([], [make_record(date_published="Mon, 31 Aug 2026 10:00:00")])
        bumped, counts = merge_records(merged, [make_record(date_published="Wed, 30 Sep 2026 10:00:00")])
        self.assertEqual(bumped[0].date_published, "Mon, 31 Aug 2026 10:00:00")
        self.assertEqual(counts["updated"], 0)

        corrected, _ = merge_records(bumped, [make_record(date_published="2026-08-13T04:21:27-04:00")])
        self.assertEqual(corrected[0].date_published, "2026-08-13T04:21:27-04:00")

    def test_recollecting_does_not_downgrade_a_checked_availability_status(self) -> None:
        checked_closed = make_record(availability_status="closed")
        merged, _ = merge_records([], [checked_closed])

        rescraped = make_record(availability_status="active")
        remerged, _ = merge_records(merged, [rescraped])

        self.assertEqual(remerged[0].availability_status, "closed")

    def test_a_real_content_change_still_reports_as_updated_and_keeps_analysis(self) -> None:
        analyzed = make_record(role_family="Data Analytics", availability_status="active")
        merged, _ = merge_records([], [analyzed])

        changed = make_record(full_text="Updated text", availability_status="active")
        remerged, counts = merge_records(merged, [changed])

        self.assertEqual(counts, {"new": 0, "existing": 0, "updated": 1})
        self.assertEqual(remerged[0].full_text, "Updated text")
        self.assertEqual(remerged[0].role_family, "Data Analytics")


class LoggingTests(unittest.TestCase):
    def test_report_contains_source_and_totals(self) -> None:
        stats = RunStats()
        source = stats.for_source("LinkedIn")
        source.queries = ["Trading Analyst"]
        source.found = 3
        source.unique = 2
        source.duplicates = 1
        source.filtered_out = 1
        source.errors = 0

        report = "\n".join(stats.report_lines())

        self.assertIn("Source: LinkedIn", report)
        self.assertIn("Total found: 3", report)
        self.assertIn("Unique jobs: 2", report)
        self.assertIn("Filtered out (off-context or overqualified): 1", report)

    def test_to_dict_serializes_every_source(self) -> None:
        stats = RunStats()
        stats.for_source("LinkedIn").found = 3
        stats.for_source("Djinni").found = 1
        as_dict = stats.to_dict()
        self.assertEqual(as_dict["LinkedIn"]["found"], 3)
        self.assertEqual(as_dict["Djinni"]["found"], 1)

    def test_report_and_log_carry_seconds_and_filter_reasons(self) -> None:
        stats = RunStats()
        source = stats.for_source("LinkedIn")
        source.seconds = 12.5
        source.filtered_by = {"overqualified": 2, "title_off_query": 5}
        report = "\n".join(stats.report_lines())
        self.assertIn("Seconds: 12.5", report)
        self.assertIn("Filtered by rule: overqualified 2, title_off_query 5", report)
        self.assertEqual(stats.to_dict()["LinkedIn"]["filtered_by"], {"overqualified": 2, "title_off_query": 5})


class RunLogTests(unittest.TestCase):
    def test_write_run_log_appends_a_json_line_and_creates_the_directory(self) -> None:
        logs_dir = Path("data/raw/_test_logs")
        shutil.rmtree(logs_dir, ignore_errors=True)
        try:
            log_path = write_run_log(logs_dir, "collect", {"sources": {"LinkedIn": {"found": 3}}})
            self.assertTrue(log_path.exists())
            lines = log_path.read_text(encoding="utf-8").strip().splitlines()
            self.assertEqual(len(lines), 1)
            record = json.loads(lines[0])
            self.assertEqual(record["run_type"], "collect")
            self.assertEqual(record["sources"]["LinkedIn"]["found"], 3)
            self.assertIn("timestamp", record)

            write_run_log(logs_dir, "collect", {"sources": {}})
            lines = log_path.read_text(encoding="utf-8").strip().splitlines()
            self.assertEqual(len(lines), 2)
        finally:
            shutil.rmtree(logs_dir, ignore_errors=True)


class AvailabilityTests(unittest.TestCase):
    def test_generic_availability_detects_http_closed_page(self) -> None:
        self.assertEqual(detect_generic_availability(404, "Not found"), "closed")
        self.assertEqual(detect_generic_availability(200, "Open role"), "active")
        self.assertEqual(detect_generic_availability(None, ""), "unknown")

    def test_backfill_does_not_guess_salary_for_structured_salary_sources(self) -> None:
        # Regression (2026-10-01): the availability check re-filled Jobicy
        # salaries from description text ("10 Eur" meal allowance) after the
        # collector had deliberately left them empty.
        text = "Meal allowance 10 EUR per day. Remote."
        jobicy = make_record(source="Jobicy", salary="", full_text=text)
        backfill_saved_metadata(jobicy)
        self.assertEqual(jobicy.salary, "")
        djinni = make_record(source="Djinni", salary="", full_text="Зарплата 50 000 грн")
        backfill_saved_metadata(djinni)
        self.assertEqual(djinni.salary, "50 000 грн")

    def test_inconclusive_recheck_keeps_a_known_closed_status(self) -> None:
        self.assertEqual(keep_known_closed("closed", "unknown"), "closed")
        self.assertEqual(keep_known_closed("active", "unknown"), "unknown")
        self.assertEqual(keep_known_closed("closed", "active"), "active")
        self.assertEqual(keep_known_closed("", "closed"), "closed")

    def test_himalayas_recheck_reopens_a_posting_closed_by_a_truncated_listing(self) -> None:
        # micro1's Data Analyst was saved "closed" while open (a 200-posting
        # cap). Found in a listing, it must come back "active" despite
        # keep_known_closed; an incomplete listing that misses it says
        # nothing, so the saved status stays.
        url = "https://himalayas.app/companies/micro1/jobs/data-analyst-6163999369"
        found = CompanyListing(urls={url}, complete=False)
        self.assertEqual(keep_known_closed("closed", found.status_of(url)), "active")
        missing = CompanyListing(urls=set(), complete=False)
        self.assertEqual(keep_known_closed("closed", missing.status_of(url)), "closed")
        self.assertEqual(keep_known_closed("active", missing.status_of(url)), "unknown")
        self.assertEqual(keep_known_closed("active", CompanyListing(complete=True).status_of(url)), "closed")

    def test_select_records_to_check_scopes_to_one_source(self) -> None:
        records = [make_record(source="LinkedIn"), make_record(source="Himalayas"),
                   make_record(source="We Work Remotely"), make_record(source="Himalayas")]
        self.assertEqual([r.source for r in select_records_to_check(records, "himalayas", 50)], ["Himalayas"] * 2)
        self.assertEqual(len(select_records_to_check(records, "himalayas", 1)), 1)
        self.assertEqual([r.source for r in select_records_to_check(records, "weworkremotely", 50)], ["We Work Remotely"])
        self.assertEqual(len(select_records_to_check(records, "all", 3)), 3)
        # "http" is the daily scheduled run: every source but LinkedIn.
        self.assertEqual(
            [r.source for r in select_records_to_check(records, "http", 50)],
            ["Himalayas", "We Work Remotely", "Himalayas"],
        )

    def test_check_result_records_when_a_posting_was_first_found_closed(self) -> None:
        record = make_record(availability_status="active")
        apply_check_result(record, "active", "2026-11-01T10:00:00+01:00")
        self.assertEqual((record.last_checked, record.date_closed), ("2026-11-01T10:00:00+01:00", ""))
        apply_check_result(record, "closed", "2026-11-03T10:00:00+01:00")
        self.assertEqual(record.date_closed, "2026-11-03T10:00:00+01:00")
        # Later checks move last_checked but keep the first closed date, and
        # an inconclusive one does not reopen the posting.
        apply_check_result(record, "unknown", "2026-11-05T10:00:00+01:00")
        self.assertEqual(record.availability_status, "closed")
        self.assertEqual(record.last_checked, "2026-11-05T10:00:00+01:00")
        self.assertEqual(record.date_closed, "2026-11-03T10:00:00+01:00")

    def test_exclusion_reason_names_the_first_rule_a_record_fails(self) -> None:
        exclusion = {"title_markers": ["senior"], "low_quality_phrases": ["no experience needed"]}
        queries = {"data": ["Data Analyst"]}
        def reason(**overrides: str) -> str:
            record = make_record(job_category="data", search_query="Data Analyst", **overrides)
            return exclusion_reason(record, overrides.get("source", "LinkedIn"), queries, exclusion, [], {"data"})
        self.assertEqual(reason(title="Data Analyst"), "")
        self.assertEqual(reason(title="Sales Manager"), "title_off_query")
        self.assertEqual(reason(title="Senior Data Analyst"), "overqualified")
        self.assertEqual(reason(title="Data Analyst", full_text="No experience needed!"), "low_quality")
        # The title check applies only to the broad-search sources.
        self.assertEqual(reason(title="Sales Manager", source="Djinni"), "")

    def test_select_records_to_check_skips_closed_and_rejected_newest_first(self) -> None:
        # Regression: the check used to take the first --check-limit rows in
        # file order, i.e. the oldest postings, most of them already closed.
        records = [
            make_record(job_id="old", date_collected="2026-09-01"),
            make_record(job_id="closed", date_collected="2026-10-30", availability_status="closed"),
            make_record(job_id="rejected", date_collected="2026-10-31"),
            make_record(job_id="new", date_collected="2026-11-01"),
        ]
        selected = select_records_to_check(records, "all", 50, rejected_ids={"rejected"})
        self.assertEqual([record.job_id for record in selected], ["new", "old"])
        newest = select_records_to_check(records, "all", 1, rejected_ids={"rejected"})
        self.assertEqual([record.job_id for record in newest], ["new"])
        everything = select_records_to_check(records, "all", 50, rejected_ids={"rejected"}, recheck_all=True)
        self.assertEqual(len(everything), 4)

    def test_generic_availability_detects_closed_djinni_banner(self) -> None:
        # Regression: Djinni returns HTTP 200 for a closed posting, only the
        # banner text says so. Both UI languages seen live on 2026-09-30.
        self.assertEqual(detect_generic_availability(200, "Data Analyst\n  The job ad is no longer active\n"), "closed")
        self.assertEqual(detect_generic_availability(200, "Data Analyst\n  Ця вакансія зараз неактивна.\n"), "closed")

    def test_generic_availability_detects_closed_dou_title(self) -> None:
        # Regression: DOU returns HTTP 200 for a closed posting and only
        # appends a suffix to the title (live page, 2026-11-01).
        body = "5 жовтня 2026\nMiddle Financial BI Analyst (Office/Relocation to EU) (вакансія неактивна)\nза кордоном"
        self.assertEqual(detect_generic_availability(200, body), "closed")
        self.assertEqual(detect_generic_availability(200, "Data Analyst\nвакансія для аналітика"), "active")

    def test_ats_reference_and_job_matching(self) -> None:
        self.assertEqual(parse_ats_board("ATS: Greenhouse; board: coinbase"), ("greenhouse", "coinbase"))
        jobs = [{"id": 123, "absolute_url": "https://www.coinbase.com/careers/positions/123?gh_jid=123"}]
        self.assertTrue(ats_job_is_present("https://www.coinbase.com/careers/positions/123?gh_jid=123", "greenhouse", jobs))
        self.assertFalse(ats_job_is_present("https://www.coinbase.com/careers/positions/999?gh_jid=999", "greenhouse", jobs))

    def test_bamboohr_job_is_matched_by_the_id_in_its_url(self) -> None:
        # The BambooHR list has no URL field, only the id from /careers/<id>.
        self.assertEqual(parse_ats_board("ATS: BambooHR; board: iwconnect"), ("bamboohr", "iwconnect"))
        jobs = [{"id": "163", "jobOpeningName": "B2B Technical Business Analyst*"}]
        self.assertTrue(ats_job_is_present("https://iwconnect.bamboohr.com/careers/163", "bamboohr", jobs))
        self.assertFalse(ats_job_is_present("https://iwconnect.bamboohr.com/careers/16", "bamboohr", jobs))
