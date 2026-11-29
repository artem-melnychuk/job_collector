"""T7: candidate countries in their own field, `eligible_countries`.

Djinni ("Countries where we consider candidates") and Himalayas
(``locationRestrictions``) used to write these into `city_region`, next to
the job's own place. They now go to `eligible_countries`, the last JobRecord
column; the candidate-countries filter, cross-source dedup and the
availability check (T7b, Himalayas) read it from there.
"""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from collectors.himalayas import CompanyListing, fetch_company_job_urls, record_from_job, refresh_eligible_countries
from core.analyzer import analyze_record, move_saved_eligible_countries
from core.cross_dedup import assign_duplicate_groups
from core.models import JOB_RECORD_COLUMNS, JobRecord
import pandas as pd
from openpyxl import load_workbook

from core.cv_draft import build_cv_draft_prompt
from core.fit_score import build_fit_score_prompt
from core.storage import MANUAL_REVIEW_COLUMNS, merge_records, save_records
from scripts.active_near_fit_report import COLUMNS as NEAR_FIT_COLUMNS
from scripts.collector import exclusion_reason
from tests.test_djinni_collector import SAMPLE_DETAIL_PAGE, run_collect

QUERY = {"query": "Data Analyst", "category": "data"}
EXCLUSION = {"disallowed_onsite_countries": ["Ukraine", "India"]}


def himalayas_job(slug: str, restrictions: list[str]) -> dict:
    return {
        "title": "Data Analyst",
        "companyName": "Flex Databases",
        "guid": f"https://himalayas.app/companies/flex/jobs/{slug}",
        "description": "<p>Data</p>",
        "pubDate": 1790746600,
        "locationRestrictions": restrictions,
    }


def reason(record: JobRecord) -> str:
    return exclusion_reason(record, record.source, {}, EXCLUSION, [], set())


class FakeResponse:
    ok = True
    status = 200

    def __init__(self, payload) -> None:
        self._payload = payload

    async def json(self):
        return self._payload


class CompanyRequest:
    """Company search answering ``jobs`` on page 1, nothing later."""

    def __init__(self, jobs: list[dict]) -> None:
        self.jobs = jobs

    async def get(self, url: str, timeout: int) -> FakeResponse:
        page = int(parse_qs(urlsplit(url).query)["page"][0])
        return FakeResponse({"jobs": self.jobs if page == 1 else [], "totalCount": len(self.jobs)})


class FakeContext:
    def __init__(self, request) -> None:
        self.request = request


class FieldTests(unittest.TestCase):
    def test_eligible_countries_is_the_last_column(self) -> None:
        self.assertEqual(JOB_RECORD_COLUMNS[-1], "eligible_countries")

    def test_near_fit_sheet_shows_eligible_countries_next_to_city_region(self) -> None:
        index = NEAR_FIT_COLUMNS.index("city_region")
        self.assertEqual(NEAR_FIT_COLUMNS[index + 1], "eligible_countries")


class CollectorTests(unittest.TestCase):
    def test_djinni_writes_candidate_countries_to_eligible_countries(self) -> None:
        result = run_collect("Data Analyst", detail_page=SAMPLE_DETAIL_PAGE)
        record = result.records[0]
        self.assertEqual(record.eligible_countries, "Ukraine")
        self.assertEqual(record.city_region, "")

    def test_himalayas_writes_full_restriction_list_to_eligible_countries(self) -> None:
        many = [f"Country{i}" for i in range(10)]
        record = record_from_job(himalayas_job("a", many), QUERY)
        self.assertEqual(record.eligible_countries, ", ".join(many))  # not shortened to 6
        self.assertEqual(record.city_region, "")
        self.assertEqual(record.country, "")

    def test_himalayas_single_country_and_worldwide(self) -> None:
        single = record_from_job(himalayas_job("a", ["Germany"]), QUERY)
        self.assertEqual((single.eligible_countries, single.country, single.city_region), ("Germany", "Germany", ""))
        anywhere = record_from_job(himalayas_job("b", []), QUERY)
        self.assertEqual((anywhere.eligible_countries, anywhere.country, anywhere.city_region), ("Worldwide", "", ""))


class FilterTests(unittest.TestCase):
    def test_filter_reads_eligible_countries_not_city_region(self) -> None:
        self.assertEqual(reason(JobRecord(source="Djinni", eligible_countries="Ukraine")), "candidate_countries")
        # A saved row whose countries are still in city_region is not judged by it.
        self.assertEqual(reason(JobRecord(source="Djinni", city_region="Ukraine")), "")

    def test_filter_applies_to_himalayas_too(self) -> None:
        self.assertEqual(reason(JobRecord(source="Himalayas", eligible_countries="Ukraine, India")), "candidate_countries")
        self.assertEqual(reason(JobRecord(source="Himalayas", eligible_countries="Ukraine, France")), "")
        self.assertEqual(reason(JobRecord(source="Himalayas", eligible_countries="Worldwide")), "")


class SavedRowTests(unittest.TestCase):
    def test_saved_djinni_and_himalayas_rows_move_countries_out_of_city_region(self) -> None:
        djinni = move_saved_eligible_countries(
            JobRecord(source="Djinni", city_region="Countries of Europe or Ukraine", country="Ukraine"))
        self.assertEqual((djinni.city_region, djinni.eligible_countries), ("", "Countries of Europe or Ukraine"))
        himalayas = move_saved_eligible_countries(JobRecord(source="Himalayas", city_region="Worldwide"))
        self.assertEqual((himalayas.city_region, himalayas.eligible_countries), ("", "Worldwide"))

    def test_move_leaves_other_sources_and_filled_rows_alone(self) -> None:
        jobicy = JobRecord(source="Jobicy", city_region="Anywhere")
        self.assertEqual(move_saved_eligible_countries(jobicy), jobicy)
        done = JobRecord(source="Djinni", city_region="", eligible_countries="Ukraine")
        self.assertEqual(move_saved_eligible_countries(done), done)
        old_djinni = JobRecord(source="Djinni")  # collected before 2026-11-01: nothing to move
        self.assertEqual(move_saved_eligible_countries(old_djinni), old_djinni)

    def test_analyzer_pass_moves_them_and_clears_city(self) -> None:
        analyzed = analyze_record(JobRecord(source="Djinni", city_region="Ukraine", country="Ukraine", title="Data Analyst"))
        self.assertEqual((analyzed.city_region, analyzed.city, analyzed.eligible_countries), ("", "", "Ukraine"))

    def test_recollect_without_countries_keeps_the_saved_ones(self) -> None:
        # A Djinni detail page that failed to load gives no countries; that
        # is "unknown", not "anyone", so the saved value stays.
        url = "https://djinni.co/jobs/1-data-analyst/"
        previous = JobRecord(source="Djinni", url=url, title="Data Analyst", eligible_countries="Ukraine")
        incoming = JobRecord(source="Djinni", url=url, title="Data Analyst")
        merged, _ = merge_records([previous], [incoming])
        self.assertEqual(merged[0].eligible_countries, "Ukraine")
        newer = JobRecord(source="Djinni", url=url, title="Data Analyst", eligible_countries="Worldwide")
        merged, _ = merge_records([previous], [newer])
        self.assertEqual(merged[0].eligible_countries, "Worldwide")


class CrossDedupTests(unittest.TestCase):
    def test_worldwide_himalayas_copy_still_groups_with_jobicy(self) -> None:
        # Canonical on Jobicy ("Anywhere") and Himalayas, which now has a
        # blank city_region and "Worldwide" in eligible_countries.
        jobicy = JobRecord(job_id="jobicy_b", source="Jobicy", company="Canonical", title="Python Engineer",
                           city_region="Anywhere")
        himalayas = JobRecord(job_id="himalayas_a", source="Himalayas", company="Canonical", title="Python Engineer",
                              eligible_countries="Worldwide")
        groups = {r.job_id: r.duplicate_group for r in assign_duplicate_groups([jobicy, himalayas])}
        self.assertEqual(groups, {"jobicy_b": "himalayas_a", "himalayas_a": "himalayas_a"})

    def test_eligible_countries_still_keep_different_places_apart(self) -> None:
        a = JobRecord(job_id="a", source="Jobicy", company="Acme", title="Data Analyst", city_region="USA")
        b = JobRecord(job_id="b", source="Himalayas", company="Acme", title="Data Analyst", eligible_countries="Germany")
        groups = {r.job_id: r.duplicate_group for r in assign_duplicate_groups([a, b])}
        self.assertEqual(groups, {"a": "", "b": ""})


class AvailabilityRefreshTests(unittest.TestCase):
    """T7b: the company listing the check already reads carries the countries."""

    def listing(self, jobs: list[dict]) -> CompanyListing:
        return asyncio.run(fetch_company_job_urls(FakeContext(CompanyRequest(jobs)), "flex", timeout_ms=1000,
                                                  delay_min_seconds=0, delay_max_seconds=0))

    def test_listing_keeps_the_countries_of_each_posting(self) -> None:
        listing = self.listing([himalayas_job("a", ["Germany", "France"]), himalayas_job("b", [])])
        self.assertEqual(listing.eligible_of("https://himalayas.app/companies/flex/jobs/a"), ("Germany, France", ""))
        self.assertEqual(listing.eligible_of("https://himalayas.app/companies/flex/jobs/b/"), ("Worldwide", ""))
        self.assertIsNone(listing.eligible_of("https://himalayas.app/companies/flex/jobs/gone"))

    def test_refresh_updates_a_listed_posting(self) -> None:
        listing = self.listing([himalayas_job("a", ["Portugal"])])
        record = JobRecord(source="Himalayas", url="https://himalayas.app/companies/flex/jobs/a",
                           eligible_countries="Worldwide", country="")
        self.assertTrue(refresh_eligible_countries(record, listing))
        self.assertEqual((record.eligible_countries, record.country), ("Portugal", "Portugal"))
        self.assertFalse(refresh_eligible_countries(record, listing))  # no change the second time

    def test_job_object_without_restrictions_does_not_refresh(self) -> None:
        job = himalayas_job("a", [])
        del job["locationRestrictions"]
        listing = self.listing([job])
        record = JobRecord(source="Himalayas", url="https://himalayas.app/companies/flex/jobs/a",
                           eligible_countries="Germany", country="Germany")
        self.assertEqual(listing.status_of(record.url), "active")
        self.assertFalse(refresh_eligible_countries(record, listing))
        self.assertEqual(record.eligible_countries, "Germany")

    def test_refresh_leaves_an_unlisted_posting_alone(self) -> None:
        listing = self.listing([himalayas_job("a", ["Portugal"])])
        record = JobRecord(source="Himalayas", url="https://himalayas.app/companies/flex/jobs/gone",
                           eligible_countries="Germany", country="Germany")
        self.assertFalse(refresh_eligible_countries(record, listing))
        self.assertEqual((record.eligible_countries, record.country), ("Germany", "Germany"))


if __name__ == "__main__":
    unittest.main()


class ManualReviewSheetTests(unittest.TestCase):
    """Follow-up to T7: the countries are visible where postings are graded."""

    def test_manual_review_shows_eligible_countries_after_city_region(self) -> None:
        index = MANUAL_REVIEW_COLUMNS.index("city_region")
        self.assertEqual(MANUAL_REVIEW_COLUMNS[index + 1], "eligible_countries")

    def test_saved_sheet_keeps_countries_and_manual_columns_in_place(self) -> None:
        record = JobRecord(
            job_id="djinni_1",
            source="djinni",
            url="https://djinni.co/jobs/1/",
            title="Data Analyst",
            company="Acme",
            eligible_countries="Countries of Europe or Ukraine",
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "jobs.xlsx"
            save_records([record], path)
            frame = pd.read_excel(path, sheet_name="manual_review", dtype=str).fillna("")
            frame.loc[0, "decision"] = "Подходит"
            frame.loc[0, "applied"] = "Да"
            frame.loc[0, "main_reason"] = "remote, Europe"
            with pd.ExcelWriter(path, mode="a", if_sheet_exists="replace") as writer:
                frame.to_excel(writer, sheet_name="manual_review", index=False)
            save_records([record], path)

            frame = pd.read_excel(path, sheet_name="manual_review", dtype=str).fillna("")
            self.assertEqual(tuple(frame.columns), MANUAL_REVIEW_COLUMNS)
            row = frame.iloc[0]
            self.assertEqual(row["eligible_countries"], "Countries of Europe or Ukraine")
            self.assertEqual(row["decision"], "Подходит")
            self.assertEqual(row["applied"], "Да")
            self.assertEqual(row["main_reason"], "remote, Europe")

            sheet = load_workbook(path)["manual_review"]
            headers = {cell.value: cell.column_letter for cell in sheet[1]}
            dropdowns = {str(dv.sqref).split(":")[0]: dv.formula1 for dv in sheet.data_validations.dataValidation}
            self.assertEqual(dropdowns[f"{headers['decision']}2"], '"Подходит,Возможно,Не подходит"')
            self.assertEqual(dropdowns[f"{headers['applied']}2"], '"Да"')
            self.assertEqual(dropdowns[f"{headers['experience_fit']}2"], '"Да,Частично,Нет"')
            self.assertEqual(sheet[f"{headers['applied']}2"].number_format, "YYYY-MM-DD")
            # Yellow input block starts at `decision`, not one column early.
            self.assertEqual(sheet[f"{headers['decision']}1"].fill.fgColor.rgb, "00FFD966")
            self.assertNotEqual(sheet[f"{headers['personal_fit']}1"].fill.fgColor.rgb, "00FFD966")
            self.assertNotEqual(sheet[f"{headers['eligible_countries']}1"].fill.fgColor.rgb, "00FFD966")
            rules = [rule for ranges in sheet.conditional_formatting for rule in ranges.rules]
            self.assertTrue(rules)
            for rule in rules:
                self.assertTrue(rule.formula[0].startswith(f"${headers['decision']}2="))
            last = sheet.cell(1, sheet.max_column).column_letter
            ranges = {str(r.sqref) for r in sheet.conditional_formatting}
            self.assertEqual(ranges, {f"A2:{last}2"})


class PromptLocationTests(unittest.TestCase):
    """fit_score and cv_draft prompts see the candidate countries again."""

    BUILDERS = (build_fit_score_prompt, build_cv_draft_prompt)

    def location_line(self, builder, record: JobRecord) -> str:
        prompt = builder(record, "CV")
        return next(line for line in prompt.splitlines() if line.startswith("Location:"))

    def test_all_parts(self) -> None:
        record = JobRecord(city_region="Kyiv", country="Ukraine", eligible_countries="Ukraine, Portugal")
        for builder in self.BUILDERS:
            self.assertEqual(
                self.location_line(builder, record),
                "Location: Kyiv (Ukraine); candidates from: Ukraine, Portugal",
            )

    def test_djinni_row_with_blank_city_region(self) -> None:
        record = JobRecord(country="Ukraine", eligible_countries="Countries of Europe or Ukraine")
        for builder in self.BUILDERS:
            self.assertEqual(
                self.location_line(builder, record),
                "Location: Ukraine; candidates from: Countries of Europe or Ukraine",
            )

    def test_himalayas_row_with_only_countries(self) -> None:
        record = JobRecord(eligible_countries="Worldwide")
        for builder in self.BUILDERS:
            self.assertEqual(self.location_line(builder, record), "Location: candidates from: Worldwide")

    def test_no_countries_leaves_the_old_line(self) -> None:
        record = JobRecord(city_region="Paris", country="France")
        for builder in self.BUILDERS:
            self.assertEqual(self.location_line(builder, record), "Location: Paris (France)")

    def test_nothing_known(self) -> None:
        for builder in self.BUILDERS:
            self.assertEqual(self.location_line(builder, JobRecord()), "Location: not stated")
