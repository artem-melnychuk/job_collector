from __future__ import annotations

import unittest

from core.models import JobRecord
from scripts.fit_score import calibration_summary, select_calibration_sample, select_candidates

TEXT = "SQL and Python analyst role. " * 20


class SelectCandidatesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.records = [
            JobRecord(job_id="a", title="Decided"),
            JobRecord(job_id="b", title="Undecided, unscored"),
            JobRecord(job_id="c", title="Undecided, already scored", fit_score="60"),
        ]
        self.manual_review = {
            "a": {"decision": "Подходит"},
            "b": {"decision": ""},
            "c": {"decision": ""},
        }

    def test_skips_decided_and_already_scored_by_default(self) -> None:
        candidates = select_candidates(self.records, self.manual_review, rescore=False)
        self.assertEqual([r.job_id for r in candidates], ["b"])

    def test_rescore_includes_already_scored_undecided_records(self) -> None:
        candidates = select_candidates(self.records, self.manual_review, rescore=True)
        self.assertEqual([r.job_id for r in candidates], ["b", "c"])

    def test_never_includes_decided_records_even_with_rescore(self) -> None:
        candidates = select_candidates(self.records, self.manual_review, rescore=True)
        self.assertNotIn("a", [r.job_id for r in candidates])


class CalibrationSampleTests(unittest.TestCase):
    def test_even_split_newest_first_graded_only(self) -> None:
        records = [
            JobRecord(job_id="fit_old", full_text=TEXT, date_collected="2026-10-01"),
            JobRecord(job_id="fit_new", full_text=TEXT, date_collected="2026-11-20"),
            JobRecord(job_id="maybe", full_text=TEXT, date_collected="2026-11-01"),
            JobRecord(job_id="no_1", full_text=TEXT, date_collected="2026-11-02"),
            JobRecord(job_id="no_2", full_text=TEXT, date_collected="2026-11-03"),
            JobRecord(job_id="no_short", full_text="tiny", date_collected="2026-11-28"),
            JobRecord(job_id="ungraded", full_text=TEXT, date_collected="2026-11-28"),
        ]
        review = {
            "fit_old": {"decision": "Подходит"}, "fit_new": {"decision": "Подходит"},
            "maybe": {"decision": "Возможно"},
            "no_1": {"decision": "Не подходит"}, "no_2": {"decision": "Не подходит"},
            "no_short": {"decision": "Не подходит"}, "ungraded": {"decision": ""},
        }
        sample = select_calibration_sample(records, review, 4)
        # 4 = 2 + 1 + 1: the remainder goes to Подходит; Возможно has only one.
        self.assertEqual(
            [(decision, record.job_id) for decision, record in sample],
            [("Подходит", "fit_new"), ("Подходит", "fit_old"), ("Возможно", "maybe"), ("Не подходит", "no_2")],
        )

    def test_copies_of_one_job_count_once(self) -> None:
        records = [
            JobRecord(job_id="a", full_text=TEXT, date_collected="2026-11-02", duplicate_group="g1"),
            JobRecord(job_id="b", full_text=TEXT, date_collected="2026-11-01", duplicate_group="g1"),
            JobRecord(job_id="c", full_text=TEXT, date_collected="2026-10-01"),
        ]
        review = {job_id: {"decision": "Подходит"} for job_id in ("a", "b", "c")}
        sample = select_calibration_sample(records, review, 6)
        self.assertEqual([record.job_id for _, record in sample], ["a", "c"])

    def test_summary_counts_passes_per_threshold(self) -> None:
        rows = [("Подходит", 80), ("Подходит", 55), ("Возможно", 45), ("Не подходит", 20), ("Не подходит", 60)]
        lines = calibration_summary(rows, thresholds=(50,))
        self.assertIn("Подходит: n=2, min 55, median 67.5, max 80", lines)
        self.assertIn("  >= 50: 2 of 2 / 0 of 1 / 1 of 2", lines)


if __name__ == "__main__":
    unittest.main()
