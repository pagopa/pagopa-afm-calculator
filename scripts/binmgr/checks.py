"""Catalogue of the checks of ``add`` (``ADD-``), ``migrate`` (``MIG-``) and ``restore`` (``RST-``).

Every finding of the plan carries one of these codes, shown as ``[ADD-E08]`` and documented with
the same code in ``scripts/README.md`` (a test keeps the two aligned). ``E`` = blocking: nothing is
written. ``W`` = warning: reported only. Failures while writing (Azure errors, a failed update, a
failed verification) are runtime errors and have no code.
"""
from dataclasses import dataclass


class CheckFailed(ValueError):
    """An input cannot be used; ``code`` is the blocking check of this catalogue that failed."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Check:
    code: str
    blocking: bool
    description: str


_CHECKS = (
    Check("ADD-E01", True, "The file cannot be read or is not a valid Excel file"),
    Check("ADD-E02", True, "A required column is missing"),
    Check("ADD-E03", True, "A numeric cell is found in BIN, ABI, LOW_RANGE or HIGH_RANGE (must be text)"),
    Check("ADD-E04", True, "BIN is not made of digits only"),
    Check("ADD-E05", True, "BIN is longer than 8 digits"),
    Check("ADD-E06", True, "ABI is empty"),
    Check("ADD-E07", True, "LOW_RANGE or HIGH_RANGE is empty or not made of digits only"),
    Check("ADD-E08", True, "LOW_RANGE or HIGH_RANGE is not exactly 19 characters long"),
    Check("ADD-E09", True, "LOW_RANGE or HIGH_RANGE is above Java Long.MAX_VALUE"),
    Check("ADD-E10", True, "LOW_RANGE is greater than HIGH_RANGE"),
    Check("ADD-E11", True, "LOW_RANGE or HIGH_RANGE has more significant digits than the BIN is long"),
    Check("ADD-E12", True, "The BIN is already inside an existing range (table or earlier row of the file)"),
    Check("ADD-E13", True, "A row with the same key (PartitionKey and RowKey equal to the BIN) already exists"),
    Check("ADD-E14", True, "BIN is empty on a row that has an ABI or a range"),
    Check("ADD-W01", False, "PRODUCT_CATEGORY is not one of P, C, D, R"),
    Check("ADD-W02", False, "The range of a new row overlaps rows of other ABIs"),
    Check("ADD-W03", False, "--update deletes rows of the table that have an empty BIN (PartitionKey)"),
)

_MIGRATE = (
    Check("MIG-E01", True, "The CSV cannot be read"),
    Check("MIG-E02", True, "A required column (BIN, ABI_FROM, ABI_TO) is missing"),
    Check("MIG-E03", True, "BIN, ABI_FROM or ABI_TO is empty"),
    Check("MIG-E04", True, "BIN is not made of digits only, or is longer than 8 digits"),
    Check("MIG-W01", False, "The BIN is not in the table: nothing to update"),
    Check("MIG-W02", False, "The ABI of the row is not ABI_FROM: the row is left untouched"),
    Check("MIG-W03", False, "The BIN is shared by several rows: every row with ABI_FROM is updated"),
    Check("MIG-W04", False, "The BIN is outside the range of the row being updated, or also covered by the range of other rows"),
    Check("MIG-W05", False, "A range of the row is more precise than the BIN (digits after len(BIN) are not padding)"),
)

_RESTORE = (
    Check("RST-E01", True, "No backup with the given name"),
    Check("RST-E02", True, "The backup does not match the sha256 or the row count stored when it was taken"),
    Check("RST-E03", True, "The backup cannot be downloaded or is malformed (encoding, header, duplicate keys)"),
    Check("RST-E04", True, "A range of the backup is above Java Long.MAX_VALUE"),
    Check("RST-W01", False, "Rows of the backup have ranges more precise than their BIN (the PartitionKey)"),
    Check("RST-W02", False, "The backup has no integrity metadata: the sha256 and row count check is skipped"),
)

ADD_CHECKS = {check.code: check for check in _CHECKS}
MIGRATE_CHECKS = {check.code: check for check in _MIGRATE}
RESTORE_CHECKS = {check.code: check for check in _RESTORE}
ALL_CHECKS = {**ADD_CHECKS, **MIGRATE_CHECKS, **RESTORE_CHECKS}
