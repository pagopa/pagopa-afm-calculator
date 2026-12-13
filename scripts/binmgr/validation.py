"""Pure syntactic checks on the rows read from the input files."""
from collections.abc import Iterable, Sequence
from typing import Optional

from .model import (
    LONG_MAX,
    MAX_SIGNIFICANT_DIGITS,
    RANGE_LENGTH,
    Finding,
    fits_in_long,
    pad_high,
    pad_low,
    significant_digits_high,
    significant_digits_low,
)


def require_columns(columns: Iterable[str], required: Sequence[str]) -> list[Finding]:
    """One error listing every required column that is missing."""
    present = set(columns)
    missing = [name for name in required if name not in present]
    if not missing:
        return []
    return [Finding("error", None, "Missing required column(s): %s" % ", ".join(missing))]


def check_range_columns(
    rows: Sequence[dict],
    low_col: str,
    high_col: str,
    skip_if_empty: Optional[str] = None,
) -> list[Finding]:
    """Validate LOW/HIGH range values of every row.

    Errors (the run must stop): not digits only (e.g. ``402360.0`` or ``4.0236e+18``), longer
    than 19 chars, above Java's Long.MAX_VALUE once padded (afm-calculator parses the ranges as
    long: one bigger value breaks the load of the whole table), or LOW > HIGH.
    Warnings (never block): more than 6 significant digits, because AFM never has more
    than 6 card digits so such a range can never match.

    Row numbers are ``index + 2`` so they match the line in Excel/CSV (header is line 1).
    ``skip_if_empty`` names a column (e.g. ``BIN``): rows where it is blank are ignored,
    like the legacy script did, without shifting the row numbers.
    """
    findings: list[Finding] = []
    for index, row in enumerate(rows):
        line = index + 2
        if skip_if_empty and not str(row.get(skip_if_empty, "")).strip():
            continue
        values = {}
        row_ok = True
        for column in (low_col, high_col):
            value = str(row.get(column, "")).strip()
            if not value.isdigit() or not value.isascii():
                findings.append(Finding(
                    "error", line,
                    "%s %r is not a plain digit string (numeric Excel cell? format it as text)" % (column, value)))
                row_ok = False
            elif len(value) > RANGE_LENGTH:
                findings.append(Finding(
                    "error", line,
                    "%s %r is longer than %d characters (%d)" % (column, value, RANGE_LENGTH, len(value))))
                row_ok = False
            elif not fits_in_long(pad_low(value) if column == low_col else pad_high(value)):
                findings.append(Finding(
                    "error", line,
                    "%s %r (padded to %d digits) is above Java Long.MAX_VALUE (%d): afm-calculator parses ranges "
                    "as long and could not load the table" % (column, value, RANGE_LENGTH, LONG_MAX)))
                row_ok = False
            values[column] = value
        if not row_ok:
            continue
        low, high = pad_low(values[low_col]), pad_high(values[high_col])
        if low > high:
            findings.append(Finding("error", line, "%s is greater than %s" % (low_col, high_col)))
            continue
        for column, digits in ((low_col, significant_digits_low(low)), (high_col, significant_digits_high(high))):
            if digits > MAX_SIGNIFICANT_DIGITS:
                findings.append(Finding(
                    "warning", line,
                    "%s has %d significant digits (max %d): AFM can never match this range"
                    % (column, digits, MAX_SIGNIFICANT_DIGITS)))
    return findings
