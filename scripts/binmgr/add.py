"""``add``: insert the BINs of an Excel file, optionally replacing whole ABIs first.

The file is atomic: if even one row cannot be inserted (a blocking check fails, see ``checks.py``)
the whole file is rejected and nothing is planned, backed up or written.

Flow: ``read_excel_rows`` -> ``plan_add`` (pure, simulates everything in memory against a
snapshot of the table) -> ``apply_add`` (backup, then writes). The dry-run only plans.
"""
from dataclasses import dataclass, field
from collections.abc import Callable, Sequence
from typing import Optional

from azure.core.exceptions import ResourceExistsError

from .backup import create_backup
from .checks import CheckFailed
from .model import (
    Finding,
    entity_key,
    pad_bin,
    range_contains,
    ranges_overlap,
)
from .validation import check_bin_columns, check_range_columns, check_range_precision, require_columns

# Values used in the table (and listed in the comment of the PSP template): P prepaid, C credit,
# D debit, R revolving. Anything else is accepted but reported.
PRODUCT_CATEGORIES = ("P", "C", "D", "R")

ADD_COLUMNS = ("BIN", "ABI", "CIRCUIT", "HIGH_RANGE", "LOW_RANGE", "PRODUCT_CATEGORY")


@dataclass
class AddPlan:
    to_insert: list[dict] = field(default_factory=list)
    insert_rows: list[int] = field(default_factory=list)   # spreadsheet line of each insert
    to_delete: list[dict] = field(default_factory=list)    # only with --update
    findings: list[Finding] = field(default_factory=list)  # blocking errors / warnings
    abis_replaced: list[str] = field(default_factory=list)

    @property
    def has_errors(self) -> bool:
        return any(f.level == "error" for f in self.findings)

    @property
    def is_noop(self) -> bool:
        return not self.to_insert and not self.to_delete


# Columns whose digits matter: they MUST be text cells in Excel. A numeric cell is stored by
# Excel as a float, so 4023609999999999999 comes back as 4023610000000000000 (silently
# extending the range to the next BIN) and 07601 comes back as 7601.
TEXT_ONLY_COLUMNS = ("BIN", "ABI", "LOW_RANGE", "HIGH_RANGE")


ExcelReadError = CheckFailed  # the Excel cannot be used as input; ``.code`` says which check failed


def _is_blank(value) -> bool:
    return value is None or (isinstance(value, float) and value != value)  # None or NaN


def read_excel_rows(path: str) -> list[dict]:
    """Read the Excel keeping the real cell types, so numeric cells can be refused.

    Raises ``ValueError`` when required columns are missing, or when a digit-carrying column
    (``TEXT_ONLY_COLUMNS``) holds a numeric/date cell instead of text. Blank cells -> "".
    """
    import pandas as pd

    frame = pd.read_excel(path, dtype=object)
    missing = [name for name in ADD_COLUMNS if name not in [str(c) for c in frame.columns]]
    if missing:
        raise ExcelReadError("ADD-E02", "Missing required column(s): %s" % ", ".join(missing))

    rows, problems = [], []
    for index, record in enumerate(frame.to_dict("records")):
        row, bad = {}, []
        for name, value in record.items():
            name = str(name)
            if _is_blank(value):
                row[name] = ""
            elif isinstance(value, str):
                row[name] = value.strip()
            elif name in TEXT_ONLY_COLUMNS:
                bad.append(name)
                row[name] = ""
            elif isinstance(value, float) and value.is_integer():
                row[name] = str(int(value))  # e.g. PRODUCT_TYPE 2 read as 2.0
            else:
                row[name] = str(value).strip()
        if bad:
            problems.append("row %d: %s" % (index + 2, ", ".join(bad)))
        rows.append(row)
    if problems:
        raise ExcelReadError(
            "ADD-E03",
            "Numeric cells found where text is required: %s. Excel stores numbers as floats and "
            "loses digits (and leading zeros): format these columns as Text and re-enter the "
            "values." % "; ".join(problems[:10]) + (" ..." if len(problems) > 10 else ""))
    return rows


def _clean(row: dict, column: str) -> str:
    return str(row.get(column, "")).strip()


def plan_add(rows: Sequence[dict], current: Sequence[dict], update: bool = False) -> AddPlan:
    """Decide what ``add`` would do, without touching anything.

    ``current`` is the table snapshot. The simulation reproduces the real run exactly:
    with ``update`` the rows of the replaced ABIs are removed from the working set BEFORE
    the checks against the table (they will be deleted before inserting), and every planned
    insert joins the working set so later rows of the same file are checked against earlier ones.

    The file is atomic: when any blocking finding exists the plan is emptied (no insert, no
    delete). Every blocking problem is still reported, so the operator fixes them in one go.
    """
    plan = AddPlan()
    if rows:
        plan.findings += require_columns(rows[0].keys(), ADD_COLUMNS)
        if plan.has_errors:
            return plan

    # --- checks that only need the file --------------------------------------------------
    plan.findings += check_bin_columns(rows)
    plan.findings += check_range_columns(rows, "LOW_RANGE", "HIGH_RANGE", skip_if_empty="BIN")
    plan.findings += check_range_precision(rows)
    broken_lines = {f.row for f in plan.findings if f.level == "error"}

    working = [dict(entity) for entity in current]
    if update:
        # --update replaces whole ABIs: every row of an ABI present in the file is deleted first.
        plan.abis_replaced = sorted({_clean(r, "ABI") for r in rows if _clean(r, "ABI")})
        replaced = set(plan.abis_replaced)
        plan.to_delete = [e for e in working if str(e.get("ABI", "")).strip() in replaced]
        # Rows without a BIN can't be recreated from a file: the operator must see they are going.
        orphans = [e for e in plan.to_delete if not str(e.get("PartitionKey", "")).strip()]
        if orphans:
            examples = ", ".join("%s (ABI %s)" % (e.get("RowKey", ""), e.get("ABI", "")) for e in orphans[:5])
            plan.findings.append(Finding(
                "warning", None, "--update deletes %d row(s) with an empty BIN (PartitionKey). RowKey: %s%s"
                % (len(orphans), examples, ", ..." if len(orphans) > 5 else ""), "ADD-W03"))
        working = [e for e in working if str(e.get("ABI", "")).strip() not in replaced]

    existing_keys = {entity_key(e) for e in working}
    file_lines: dict[int, int] = {}  # id(entity planned from the file) -> its spreadsheet line
    for index, row in enumerate(rows):
        bin_ = _clean(row, "BIN")
        line = index + 2
        if not bin_ or line in broken_lines:
            continue  # blank line in the spreadsheet, or a row that already has its own error
        padded = pad_bin(bin_)

        # --- checks against the table and the earlier rows of the file --------------------
        owners = [e for e in working if range_contains(e, padded)]
        if owners:
            where = sorted({"row %d of this file" % file_lines[id(e)] if id(e) in file_lines
                            else "existing ABI %s" % str(e.get("ABI", "")) for e in owners})
            # The PSP overlapping itself is the "replace the PSP" case: point to --update. Not when the
            # overlap is with another ABI or with an earlier row of the same file (update would not help).
            hint = ""
            if all(id(e) not in file_lines and str(e.get("ABI", "")).strip() == _clean(row, "ABI") for e in owners):
                hint = ". Same ABI as the file: use --update to replace the rows of this ABI"
            plan.findings.append(Finding(
                "error", line, "BIN %s (padded %s) is already inside an existing range (%s)%s"
                % (bin_, padded, ", ".join(where), hint), "ADD-E12"))
            continue
        if (bin_, bin_) in existing_keys:
            plan.findings.append(Finding(
                "error", line, "BIN %s: a row with this key already exists in the table" % bin_, "ADD-E13"))
            continue

        category = _clean(row, "PRODUCT_CATEGORY")
        # Excel cells look like "D - Debito": only the text before the dash is stored.
        category = category.split("-")[0].strip() if "-" in category else category
        if category not in PRODUCT_CATEGORIES:
            plan.findings.append(Finding(
                "warning", line, "BIN %s: PRODUCT_CATEGORY %s is not one of %s (stored as given)"
                % (bin_, "is empty" if not category else repr(category), "/".join(PRODUCT_CATEGORIES)), "ADD-W01"))
        entity = {
            "PartitionKey": bin_,
            "RowKey": bin_,
            "ISSUER_ID": _clean(row, "ABI"),
            "ABI": _clean(row, "ABI"),
            "CIRCUIT": _clean(row, "CIRCUIT"),
            "HIGH_RANGE": _clean(row, "HIGH_RANGE"),
            "LOW_RANGE": _clean(row, "LOW_RANGE"),
            "PRODUCT_CATEGORY": category,
            # AFM fails on missing properties, so these two are always written (empty if unknown).
            "PRODUCT_TYPE": _clean(row, "PRODUCT_TYPE"),
            "PRODUCT_CODE": _clean(row, "PRODUCT_CODE"),
        }
        # The BIN itself is free, but the whole range may still touch other rows: warn.
        others = sorted({str(e.get("ABI", "")) for e in working if ranges_overlap(e, entity)})
        if others:
            plan.findings.append(Finding(
                "warning", line, "BIN %s: the range overlaps existing rows of ABI %s" % (bin_, ", ".join(others)),
                "ADD-W02"))
        plan.to_insert.append(entity)
        plan.insert_rows.append(line)
        file_lines[id(entity)] = line
        working.append(entity)
        existing_keys.add((bin_, bin_))

    if plan.has_errors:  # atomic file: one bad row and nothing is done
        plan.to_insert, plan.insert_rows, plan.to_delete, plan.abis_replaced = [], [], [], []
    plan.findings.sort(key=lambda f: (f.row is not None, f.row or 0))
    return plan


def apply_add(table_client, container_client, table_name: str, plan: AddPlan,
              update: bool, label: str = "", announce: Optional[Callable[[str], None]] = None,
              source_file: str = "") -> list[Finding]:
    """Upload the backup, then delete (``update``) and insert. Returns the outcome messages.

    ``create_backup`` raises ``BackupError`` on failure: nothing has been written then.
    A failed delete aborts before any insert so the table is never left half replaced
    with new rows mixed in.
    """
    if plan.is_noop:
        return []
    info = create_backup(table_client, container_client, table_name, "add-update" if update else "add", label,
                         source_file=source_file)
    if announce:
        announce("Backup uploaded: %s" % info.blob_name)  # the operator's way back if something fails later

    findings: list[Finding] = []
    for entity in plan.to_delete:
        try:
            table_client.delete_entity(partition_key=entity["PartitionKey"], row_key=entity["RowKey"])
        except Exception as error:
            findings.append(Finding("error", None, "Delete of %s/%s failed: %s. Stopping before any insert."
                                    % (entity["PartitionKey"], entity["RowKey"], error)))
            return findings
    if plan.to_delete:
        findings.append(Finding("info", None, "Deleted %d rows of ABI(s) %s" % (len(plan.to_delete), ", ".join(plan.abis_replaced))))

    for entity, line in zip(plan.to_insert, plan.insert_rows):
        try:
            table_client.create_entity(entity)
            findings.append(Finding("info", line, "BIN %s inserted" % entity["PartitionKey"]))
        except ResourceExistsError:
            findings.append(Finding("warning", line, "BIN %s: the entity already exists" % entity["PartitionKey"]))
        except Exception as error:
            findings.append(Finding("error", line, "BIN %s: insert failed: %s" % (entity["PartitionKey"], error)))
    return findings
