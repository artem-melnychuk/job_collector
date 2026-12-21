"""The words a person picks from the dropdowns in the workbook.

English since 2026-12-21, so that anyone can use the tool. A workbook graded
before that holds Russian values: `english_values` translates them whenever
a sheet is read, so old grades keep working and the next save writes them
back in English.
"""

from __future__ import annotations

FITS = "Fits"
MAYBE = "Maybe"
NOT_FIT = "Does not fit"
DECISIONS = (FITS, MAYBE, NOT_FIT)
NEAR_FIT = frozenset({FITS, MAYBE})

YES = "Yes"
NO = "No"
UNCLEAR = "Unclear"

# What the employer did with a sent application; blank = still waiting.
RESPONSE_OPTIONS = ("no reply", "rejection", "interview", "offer")

_OLD_VALUES = {
    "Подходит": FITS, "Возможно": MAYBE, "Не подходит": NOT_FIT,
    "Да": YES, "Нет": NO, "Неясно": UNCLEAR, "Частично": "Partly",
    "Низкая": "Low", "Средняя": "Medium", "Высокая": "High",
    "нет ответа": "no reply", "отказ": "rejection", "интервью": "interview", "оффер": "offer",
}
# Only columns with a fixed set of values; notes and reasons are free text.
_CHOICE_COLUMNS = frozenset({
    "decision", "applied", "should_be_filtered", "french_required", "work_mode", "location_fit",
    "seniority_manual", "coding_intensity", "experience_fit", "response", "pdf_ready", "below_floor",
})


def english_values(row: dict) -> dict:
    """The same row with old Russian dropdown values replaced by English ones."""
    return {
        column: _OLD_VALUES.get(value.strip(), value) if column in _CHOICE_COLUMNS and isinstance(value, str) else value
        for column, value in row.items()
    }
