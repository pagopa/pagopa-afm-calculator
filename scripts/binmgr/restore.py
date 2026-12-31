"""``restore``: bring the WHOLE table back to the state stored in a backup.

Why a diff and not "delete everything, then re-import": the end state is identical, but
with a diff the table is never empty (AFM may reload its cache at any time), only the
rows that really differ are written, and re-running an interrupted restore is safe
(idempotent). A ``pre-restore`` backup of the current state is always taken first, so
even a restore of the wrong backup can be undone.
"""
from dataclasses import dataclass, field
from collections.abc import Callable, Sequence
from typing import Optional

from .backup import create_backup
from .model import (
    LONG_MAX,
    Finding,
    columns_more_precise_than_bin,
    entity_key,
    pad_high,
    pad_low,
    to_number,
)
from .tableio import apply_operations, delete_op, read_snapshot, upsert_op


@dataclass
class RestoreDiff:
    to_insert: list[dict] = field(default_factory=list)    # in the backup, not in the table
    to_replace: list[dict] = field(default_factory=list)   # in both, content differs (backup version)
    to_delete: list[dict] = field(default_factory=list)    # in the table, not in the backup
    unchanged_rows: list[dict] = field(default_factory=list)

    @property
    def unchanged(self) -> int:
        return len(self.unchanged_rows)

    @property
    def is_noop(self) -> bool:
        return not (self.to_insert or self.to_replace or self.to_delete)


def compute_restore_diff(current: Sequence[dict], backup_rows: Sequence[dict]) -> RestoreDiff:
    """Compare the table with the backup, keyed by (PartitionKey, RowKey). Pure.

    ``current`` is the RAW snapshot (a row lacking a schema column stays incomplete) and
    ``backup_rows`` are normalised (every schema column present, ``""`` when empty). A raw
    row that lacks a property therefore differs from its backup version and is rewritten:
    a restore also repairs rows with missing (null) properties.
    """
    table = {entity_key(row): row for row in current}
    target = {entity_key(row): row for row in backup_rows}
    diff = RestoreDiff()
    for key, wanted in target.items():
        have = table.get(key)
        if have is None:
            diff.to_insert.append(wanted)
        elif have != wanted:
            diff.to_replace.append(wanted)
        else:
            diff.unchanged_rows.append(wanted)
    for key, have in table.items():
        if key not in target:
            diff.to_delete.append(have)
    return diff


def summarize_warnings(backup_rows: Sequence[dict]) -> list[Finding]:
    """One warning with a count (and a few examples) for rows whose range is more precise than their BIN.

    The BIN of a row is its ``PartitionKey`` (rows with a non-numeric key are skipped). Legacy
    production data has ~1800 such rows, so a warning per row would drown the report.
    """
    offenders = []
    for row in backup_rows:
        bin_, low, high = str(row.get("PartitionKey", "")), str(row.get("LOW_RANGE", "")), str(row.get("HIGH_RANGE", ""))
        if not (bin_.isdigit() and bin_.isascii() and low.isdigit() and high.isdigit()):
            continue
        if columns_more_precise_than_bin(bin_, pad_low(low), pad_high(high)):
            offenders.append(row)
    if not offenders:
        return []
    examples = ", ".join("%s/%s" % entity_key(r) for r in offenders[:5])
    return [Finding("warning", None,
                    "%d row(s) of the backup have a range more precise than their BIN, "
                    "so AFM can never match them (%s). Examples: %s"
                    % (len(offenders), "digits after the first len(BIN) ones must be padding", examples), "RST-W01")]


def check_long_limit(backup_rows: Sequence[dict]) -> list[Finding]:
    """ERROR (blocking) if any range of the backup is above Java's Long.MAX_VALUE.

    afm-calculator parses LOW_RANGE/HIGH_RANGE as long: restoring such a value would put the
    table in a state the calculator cannot load. One summarised finding, like the warnings.
    """
    offenders = [row for row in backup_rows
                 if any((to_number(row.get(name)) or 0) > LONG_MAX for name in ("LOW_RANGE", "HIGH_RANGE"))]
    if not offenders:
        return []
    examples = ", ".join("%s/%s" % entity_key(r) for r in offenders[:5])
    return [Finding("error", None,
                    "%d row(s) of the backup have a range above Java Long.MAX_VALUE (%d): afm-calculator could not "
                    "load the table. Examples: %s" % (len(offenders), LONG_MAX, examples), "RST-E04")]


def apply_restore(table_client, container_client, table_name: str, diff: RestoreDiff, label: str = "",
                  announce: Optional[Callable[[str], None]] = None) -> None:
    """Take the ``pre-restore`` backup (raises ``BackupError`` before any write), then align.

    Upserts come first (REPLACE mode, so removed properties disappear), deletions last.
    Both go through ``apply_operations`` which respects Azure's 100-operation/partition limit.
    """
    info = create_backup(table_client, container_client, table_name, "pre-restore", label)
    if announce:
        # Announced before any write so that, if the apply fails halfway, the operator knows
        # which blob holds the state to go back to.
        announce("Backup uploaded: %s" % info.blob_name)
    upserts = [upsert_op(row) for row in diff.to_insert + diff.to_replace]
    deletes = [delete_op(row) for row in diff.to_delete]
    apply_operations(table_client, upserts)
    apply_operations(table_client, deletes)


def verify_restore(table_client, backup_rows: Sequence[dict]) -> list[Finding]:
    """Re-read the table and make sure it equals the backup; any difference is an error."""
    diff = compute_restore_diff(read_snapshot(table_client), backup_rows)
    if diff.is_noop:
        return []
    differing = [entity_key(r) for r in diff.to_insert + diff.to_replace + diff.to_delete]
    return [Finding("error", None, "Verification failed: %d row(s) differ from the backup, e.g. %s"
                    % (len(differing), ", ".join("%s/%s" % key for key in differing[:5])))]
