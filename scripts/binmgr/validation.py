"""Pure syntactic checks on the rows read from the ``add`` input file.

Row numbers are ``index + 2`` so they match the line in Excel (header is line 1). Every finding
carries the code of ``checks.py``. Rows whose ``BIN`` is blank are skipped by the value checks
without shifting the row numbers; ``check_bin_columns`` rejects the ones that carry data.
"""
from collections.abc import Iterable, Sequence
from typing import Optional

from .model import LONG_MAX, RANGE_LENGTH, Finding, columns_more_precise_than_bin, fits_in_long

MAX_BIN_LENGTH = 8


def precision_message(bin_: str, column: str, value: str, padding: str) -> str:
    """Wording shared by the blocking check of ``add`` and the warnings of ``migrate``/``restore``."""
    return "%s %s is more precise than BIN %s: after its first %d digit(s) only %r is allowed (padding)" % (
        column, value, bin_, len(bin_), padding)


def _text(row: dict, column: str) -> str:
    return str(row.get(column, "")).strip()


def _is_digits(value: str) -> bool:
    return value.isdigit() and value.isascii()


def require_columns(columns: Iterable[str], required: Sequence[str], code: str = "ADD-E02") -> list[Finding]:
    """One error listing every required column that is missing."""
    present = set(columns)
    missing = [name for name in required if name not in present]
    if not missing:
        return []
    return [Finding("error", None, "Missing required column(s): %s" % ", ".join(missing), code)]


def check_bin_columns(rows: Sequence[dict]) -> list[Finding]:
    """BIN: digits only and at most 8 of them. ABI: not empty. No BIN on a row with data."""
    findings: list[Finding] = []
    for index, row in enumerate(rows):
        bin_ = _text(row, "BIN")
        line = index + 2
        if not bin_:
            # A blank spreadsheet line is fine; a line with data and no BIN is not. Its ABI would
            # still count for --update, deleting every row of that ABI without inserting anything.
            filled = [column for column in ("ABI", "LOW_RANGE", "HIGH_RANGE") if _text(row, column)]
            if filled:
                findings.append(Finding(
                    "error", line, "BIN is empty but %s is filled" % ", ".join(filled), "ADD-E14"))
            continue
        if not _is_digits(bin_):
            findings.append(Finding("error", line, "BIN %r is not a plain digit string" % bin_, "ADD-E04"))
        elif len(bin_) > MAX_BIN_LENGTH:
            findings.append(Finding(
                "error", line, "BIN %r has %d digits (max %d)" % (bin_, len(bin_), MAX_BIN_LENGTH), "ADD-E05"))
        if not _text(row, "ABI"):
            findings.append(Finding("error", line, "ABI is empty", "ADD-E06"))
    return findings


def check_range_columns(
    rows: Sequence[dict],
    low_col: str,
    high_col: str,
    skip_if_empty: Optional[str] = None,
) -> list[Finding]:
    """Validate LOW/HIGH range values of every row. All findings are errors.

    Each value must be digits only (E07: e.g. ``402360.0`` or ``4.0236e+18`` are refused),
    exactly 19 characters long (E08: ranges are never padded for you), and not above Java's
    Long.MAX_VALUE (E09: afm-calculator parses the ranges as long, so one bigger value breaks the
    load of the whole table). Then LOW must not be greater than HIGH (E10).
    ``skip_if_empty`` names a column (e.g. ``BIN``) whose blank rows are ignored.
    """
    findings: list[Finding] = []
    for index, row in enumerate(rows):
        line = index + 2
        if skip_if_empty and not _text(row, skip_if_empty):
            continue
        row_ok = True
        for column in (low_col, high_col):
            value = _text(row, column)
            if not value or not _is_digits(value):
                detail = "is empty" if not value else "%r is not a plain digit string (numeric Excel cell? format it as text)" % value
                findings.append(Finding("error", line, "%s %s" % (column, detail), "ADD-E07"))
                row_ok = False
            elif len(value) != RANGE_LENGTH:
                findings.append(Finding(
                    "error", line, "%s %r has %d characters: it must have exactly %d"
                    % (column, value, len(value), RANGE_LENGTH), "ADD-E08"))
                row_ok = False
            elif not fits_in_long(value):
                findings.append(Finding(
                    "error", line,
                    "%s %r is above Java Long.MAX_VALUE (%d): afm-calculator parses ranges as long and could "
                    "not load the table" % (column, value, LONG_MAX), "ADD-E09"))
                row_ok = False
        if row_ok and int(_text(row, low_col)) > int(_text(row, high_col)):
            findings.append(Finding("error", line, "%s is greater than %s" % (low_col, high_col), "ADD-E10"))
    return findings


def check_range_precision(rows: Sequence[dict], low_col: str = "LOW_RANGE", high_col: str = "HIGH_RANGE") -> list[Finding]:
    """E11: the ranges must not be more precise than the BIN.

    AFM only knows the first ``len(BIN)`` digits of a card and pads the rest with zeros, so
    everything after position ``len(BIN)`` of a range must be padding: only ``0`` in LOW_RANGE,
    only ``9`` in HIGH_RANGE. Checking the tail (instead of counting digits without trailing
    zeros/nines) keeps the BINs that themselves end with 0 or 9 valid. Rows whose BIN or ranges
    are already invalid are skipped: they have their own finding.
    """
    findings: list[Finding] = []
    for index, row in enumerate(rows):
        bin_ = _text(row, "BIN")
        if not bin_ or not _is_digits(bin_) or len(bin_) > MAX_BIN_LENGTH:
            continue
        low, high = _text(row, low_col), _text(row, high_col)
        if any(not _is_digits(v) or len(v) != RANGE_LENGTH for v in (low, high)):
            continue
        for column in columns_more_precise_than_bin(bin_, low, high):
            value, padding = (low, "0") if column == "LOW_RANGE" else (high, "9")
            findings.append(Finding("error", index + 2, precision_message(bin_, column, value, padding), "ADD-E11"))
    return findings
