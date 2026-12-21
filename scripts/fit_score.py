"""Score undecided postings for candidate fit via an LLM call (plan item 8.1).

Each call costs real money, so this is a deliberately separate, explicitly
run script - not part of the free collect/analyze pass. By default it only
scores postings nobody has manually decided on yet (skips anything with a
`decision` already in `manual_review`) and skips anything already scored,
so a rerun only pays for genuinely new postings unless told otherwise.

`--calibrate N` (T14) scores N postings the owner has already graded, split
evenly across Подходит / Возможно / Не подходит, prints "score - decision"
and how many of each pass a range of thresholds, and writes nothing to the
workbook: it is how the threshold for "show this one first" is chosen.

Requires ANTHROPIC_API_KEY in the environment.
"""

from __future__ import annotations

import argparse
import csv
import os
import statistics
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.fit_score import DEFAULT_MODEL, load_master_cv_text, score_record
from core.storage import load_manual_review, load_records, save_records

DATA_PATH = PROJECT_ROOT / "data" / "processed" / "jobs_clean_v1.xlsx"
DEFAULT_CV_PATH = PROJECT_ROOT / "CV" / "resume_improved.html"
CALIBRATION_REPORT = PROJECT_ROOT / "reports" / "fit_calibration.csv"
CALIBRATION_DECISIONS = ("Подходит", "Возможно", "Не подходит")
CALIBRATION_THRESHOLDS = (30, 40, 50, 60, 70)
# A posting with almost no text gives the model nothing to judge.
MIN_CALIBRATION_TEXT = 300


def _decision(manual_review: dict, record) -> str:
    return str(manual_review.get(record.job_id, {}).get("decision", "")).strip()


def select_candidates(records, manual_review: dict, rescore: bool) -> list:
    candidates = []
    for record in records:
        if _decision(manual_review, record):
            continue
        if str(record.fit_score or "").strip() and not rescore:
            continue
        candidates.append(record)
    return candidates


def select_calibration_sample(records, manual_review: dict, size: int) -> list[tuple[str, object]]:
    """(decision, record) pairs for postings already graded by hand: `size`
    split evenly across the three decisions (the remainder goes to the first
    ones), newest first within each. Postings with little text are skipped,
    and copies of one job (`duplicate_group`) count once, since a copy
    inherits its grade. A decision with fewer postings gives what it has."""
    buckets: dict[str, list] = {decision: [] for decision in CALIBRATION_DECISIONS}
    for record in records:
        decision = _decision(manual_review, record)
        if decision in buckets and len(str(record.full_text or "")) >= MIN_CALIBRATION_TEXT:
            buckets[decision].append(record)
    base, extra = divmod(max(size, 0), len(CALIBRATION_DECISIONS))
    seen_groups: set[str] = set()
    sample = []
    for index, decision in enumerate(CALIBRATION_DECISIONS):
        wanted = base + (1 if index < extra else 0)
        taken = 0
        for record in sorted(buckets[decision], key=lambda r: str(r.date_collected or ""), reverse=True):
            if taken >= wanted:
                break
            group = str(getattr(record, "duplicate_group", "") or "").strip()
            if group and group in seen_groups:
                continue
            if group:
                seen_groups.add(group)
            sample.append((decision, record))
            taken += 1
    return sample


def calibration_summary(rows: list[tuple[str, int]], thresholds=CALIBRATION_THRESHOLDS) -> list[str]:
    """Text lines: score spread per decision, then for each threshold how
    many postings of each decision score at or above it."""
    lines = []
    by_decision = {decision: sorted(score for d, score in rows if d == decision) for decision in CALIBRATION_DECISIONS}
    for decision, scores in by_decision.items():
        if scores:
            lines.append(
                f"{decision}: n={len(scores)}, min {scores[0]}, median {statistics.median(scores):g}, max {scores[-1]}"
            )
        else:
            lines.append(f"{decision}: n=0")
    lines.append("Threshold: passes (Подходит / Возможно / Не подходит)")
    for threshold in thresholds:
        passed = [sum(1 for score in by_decision[d] if score >= threshold) for d in CALIBRATION_DECISIONS]
        totals = [len(by_decision[d]) for d in CALIBRATION_DECISIONS]
        lines.append(f"  >= {threshold}: " + " / ".join(f"{p} of {t}" for p, t in zip(passed, totals)))
    return lines


def write_calibration_report(path: Path, scored: list[tuple[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(["decision", "fit_score", "title", "company", "source", "job_id", "fit_reasoning"])
        for decision, record in scored:
            writer.writerow([decision, record.fit_score, record.title, record.company, record.source, record.job_id, record.fit_reasoning])


def run_calibration(client, records, manual_review: dict, cv_text: str, args: argparse.Namespace) -> int:
    sample = select_calibration_sample(records, manual_review, args.calibrate)
    print(f"Calibration: {len(sample)} graded postings, model {args.model}. Nothing is written to the workbook.")
    scored = []
    errors = 0
    for decision, record in sample:
        try:
            updated = score_record(client, record, cv_text, model=args.model)
        except Exception as error:  # noqa: BLE001 - one bad call shouldn't stop the sample
            errors += 1
            print(f"  ERROR scoring {record.job_id} ({record.title}): {error}")
            time.sleep(args.delay)
            continue
        scored.append((decision, updated))
        print(f"  [{updated.fit_score:>3}] {decision:<11} {record.title} — {record.company}")
        time.sleep(args.delay)
    print()
    for line in calibration_summary([(decision, int(record.fit_score)) for decision, record in scored]):
        print(line)
    if scored:
        write_calibration_report(CALIBRATION_REPORT, scored)
        print(f"Report with the model's reasons: {CALIBRATION_REPORT}")
    print(f"Scored: {len(scored)}, Errors: {errors}")
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=20, help="Max API calls this run (cost safety cap)")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--cv", type=Path, default=DEFAULT_CV_PATH, help="Path to the master CV (HTML)")
    parser.add_argument("--rescore", action="store_true", help="Re-score postings that already have a fit_score")
    parser.add_argument("--delay", type=float, default=0.5, help="Seconds between API calls")
    parser.add_argument(
        "--calibrate", type=int, default=0, metavar="N",
        help="Score N hand-graded postings and print score vs decision; writes nothing to the workbook",
    )
    return parser.parse_args(argv)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = parse_args()

    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        print("ANTHROPIC_API_KEY is not set - export it before running this script.")
        return 1
    if not args.cv.exists():
        print(f"Master CV not found: {args.cv}")
        return 1

    import anthropic

    client = anthropic.Anthropic(api_key=api_key)

    records = load_records(DATA_PATH)
    manual_review = load_manual_review(DATA_PATH)
    cv_text = load_master_cv_text(args.cv)

    if args.calibrate:
        return run_calibration(client, records, manual_review, cv_text, args)

    by_id = {record.job_id: record for record in records}
    candidates = select_candidates(records, manual_review, args.rescore)[: args.limit]

    print(f"Total records: {len(records)}")
    print(f"Undecided + unscored candidates this run: {len(candidates)} (limit {args.limit})")

    scored = 0
    errors = 0
    for record in candidates:
        try:
            updated = score_record(client, record, cv_text, model=args.model)
        except Exception as error:  # noqa: BLE001 - report and keep going, one bad call shouldn't kill the batch
            errors += 1
            print(f"  ERROR scoring {record.job_id} ({record.title}): {error}")
            time.sleep(args.delay)
            continue
        by_id[record.job_id] = updated
        scored += 1
        print(f"  [{updated.fit_score:>3}] {record.title} — {record.company}")
        time.sleep(args.delay)

    if scored:
        save_records(by_id.values(), DATA_PATH)
        print(f"Processed XLSX: {DATA_PATH}")
    print(f"Scored: {scored}, Errors: {errors}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
