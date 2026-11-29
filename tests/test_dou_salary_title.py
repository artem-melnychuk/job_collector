"""T13: DOU titles with "від $X" / "до $X" salaries (a no-break space
between the word and the amount, as in the feed) used to leave the salary
glued to the company name and `salary` blank."""

from __future__ import annotations

import unittest

from collectors.dou import parse_title, split_trailing_salary
from core.metadata import normalize_salary_month_usd
from core.models import JobRecord
from scripts.collector import backfill_saved_metadata

NBSP = " "


class DouSalaryTitleTests(unittest.TestCase):
    def test_from_salary_with_places(self) -> None:
        parsed = parse_title(f"Data Analyst в Добробут, від{NBSP}$2000, Київ, віддалено")
        self.assertEqual(parsed["company"], "Добробут")
        self.assertEqual(parsed["salary"], "від $2000")
        self.assertEqual(parsed["places"], ["Київ", "віддалено"])

    def test_up_to_salary(self) -> None:
        parsed = parse_title(f"Junior Data Analyst в Trementum Research, до{NBSP}$500, віддалено")
        self.assertEqual(parsed["company"], "Trementum Research")
        self.assertEqual(parsed["salary"], "до $500")
        self.assertEqual(parsed["places"], ["віддалено"])

    def test_digits_in_company_name_and_salary_at_the_end(self) -> None:
        parsed = parse_title(
            f"Аналітик даних в 42 Studio «Північ», від{NBSP}$1200"
        )
        self.assertEqual(parsed["company"], "42 Studio «Північ»")
        self.assertEqual(parsed["salary"], "від $1200")
        self.assertEqual(parsed["places"], [])

    def test_stored_salary_reads_as_monthly_usd(self) -> None:
        self.assertEqual(normalize_salary_month_usd("від $2000/month", "DOU"), ("2000", "2000", "month"))

    def test_split_trailing_salary_leaves_other_companies_alone(self) -> None:
        for company in (
            "7 Hills Software «Orion»",
            "Nordlicht, 1 Team Kyiv",
            "Delta Labs, Studio 3",
            "Starlight Media",
        ):
            self.assertEqual(split_trailing_salary(company), (company, ""))
        self.assertEqual(split_trailing_salary(f"Центр ІТ «БРАВО», від{NBSP}$1500"), ("Центр ІТ «БРАВО»", "від $1500"))

    def test_backfill_repairs_a_saved_dou_row(self) -> None:
        record = JobRecord(source="DOU", company=f"DC Link Group, від{NBSP}$2000", salary="", full_text="SQL")
        backfill_saved_metadata(record)
        self.assertEqual(record.company, "DC Link Group")
        self.assertEqual(record.salary, "від $2000/month")

    def test_backfill_keeps_a_saved_dou_salary(self) -> None:
        record = JobRecord(source="DOU", company="Starlight Media", salary="$1300–2000/month", full_text="")
        backfill_saved_metadata(record)
        self.assertEqual(record.company, "Starlight Media")
        self.assertEqual(record.salary, "$1300–2000/month")


if __name__ == "__main__":
    unittest.main()
