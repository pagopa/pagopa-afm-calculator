"""``migrate``: move BINs from one ABI to another, one table row at a time.

Same plan/apply split as ``add``. Only the ``ABI`` property of the matching row is
changed; everything else (ISSUER_ID, ranges, ...) is preserved.
"""
import csv
from dataclasses import dataclass, field
from collections.abc import Callable, Sequence
from typing import Optional

from azure.data.tables import UpdateMode

from .backup import create_backup
from .checks import CheckFailed
from .model import (
    Finding,
    columns_more_precise_than_bin,
    entity_key,
    pad_bin,
    pad_high,
    pad_low,
    range_contains,
)
from .validation import MAX_BIN_LENGTH, precision_message, require_columns

MIGRATE_COLUMNS = ("BIN", "ABI_FROM", "ABI_TO")


@dataclass
class MigratePlan:
    updates: list[dict] = field(default_factory=list)
    not_found: list[dict] = field(default_factory=list)
    abi_mismatches: list[dict] = field(default_factory=list)
    multi_row: list[dict] = field(default_factory=list)   # BINs whose PartitionKey is shared by several rows
    range_events: list[dict] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)

    @property
    def has_errors(self) -> bool:
        return any(f.level == "error" for f in self.findings)

    @property
    def is_noop(self) -> bool:
        return not self.updates


def read_migration_rows(path: str) -> list[dict]:
    """Read the ``;``-delimited CSV (BIN is kept as text to preserve leading zeros)."""
    with open(path, newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle, delimiter=";")
        findings = require_columns(reader.fieldnames or [], MIGRATE_COLUMNS, "MIG-E02")
        if findings:
            raise CheckFailed("MIG-E02", findings[0].message)
        return [{k: (v or "").strip() for k, v in row.items() if k} for row in reader]


def _summary(entity: dict) -> dict:
    return {
        "partition_key": entity.get("PartitionKey", ""),
        "row_key": entity.get("RowKey", ""),
        "low_range": entity.get("LOW_RANGE", ""),
        "high_range": entity.get("HIGH_RANGE", ""),
        "abi": entity.get("ABI", ""),
    }


def plan_migrate(rows: Sequence[dict], current: Sequence[dict]) -> MigratePlan:
    """Decide what ``migrate`` would do. Pure: works on the snapshot ``current``.

    Updates are applied to the in-memory working set in file order, so a row sees the
    effect of the rows before it (exactly as the real run does).
    """
    plan = MigratePlan()
    working = [dict(entity) for entity in current]

    for index, row in enumerate(rows):
        line = index + 2
        bin_ = str(row.get("BIN", "")).strip()
        abi_from = str(row.get("ABI_FROM", "")).strip()
        abi_to = str(row.get("ABI_TO", "")).strip()
        if not (bin_ or abi_from or abi_to):
            continue  # completely blank line
        if not bin_ or not abi_from or not abi_to:
            plan.findings.append(Finding(
                "error", line, "BIN, ABI_FROM and ABI_TO are mandatory (BIN %r, ABI_FROM %r, ABI_TO %r)"
                % (bin_, abi_from, abi_to), "MIG-E03"))
            continue
        if not (bin_.isdigit() and bin_.isascii()) or len(bin_) > MAX_BIN_LENGTH:
            plan.findings.append(Finding(
                "error", line, "BIN %r must be digits only (max %d)" % (bin_, MAX_BIN_LENGTH), "MIG-E04"))
            continue

        # PartitionKey is NOT unique (a BIN may have many rows): every row of the BIN is considered.
        sources = [e for e in working if e.get("PartitionKey") == bin_]
        if not sources:
            plan.not_found.append({"bin": bin_, "expected_abi": abi_from, "partition_key": bin_})
            continue

        updated = 0
        for source in sources:
            actual_abi = str(source.get("ABI", "")).strip()
            if actual_abi != abi_from:
                plan.abi_mismatches.append({
                    "bin": bin_, "expected_abi": abi_from, "actual_abi": actual_abi,
                    "partition_key": source.get("PartitionKey", ""), "row_key": source.get("RowKey", "")})
                continue

            # Informational only: does the row's own range contain the BIN, and does any other row?
            padded = pad_bin(bin_)
            containing = [e for e in working if range_contains(e, padded)]
            source_in_range = any(entity_key(e) == entity_key(source) for e in containing)
            additional = [_summary(e) for e in containing if entity_key(e) != entity_key(source)]
            if not source_in_range or additional:
                plan.range_events.append({
                    "bin": bin_, "padded_bin": padded, "source": _summary(source),
                    "source_in_range": source_in_range, "additional_entities": additional})

            low, high = str(source.get("LOW_RANGE", "")), str(source.get("HIGH_RANGE", ""))
            if low.isdigit() and high.isdigit():
                low, high = pad_low(low), pad_high(high)
                for name in columns_more_precise_than_bin(bin_, low, high):
                    value, padding = (low, "0") if name == "LOW_RANGE" else (high, "9")
                    plan.findings.append(Finding(
                        "warning", line, precision_message(bin_, name, value, padding), "MIG-W05"))

            plan.updates.append({
                "bin": bin_, "partition_key": source["PartitionKey"], "row_key": source["RowKey"],
                "abi_from": abi_from, "abi_to": abi_to, "row": line})
            source["ABI"] = abi_to
            updated += 1

        if len(sources) > 1:
            # Several rows share the PartitionKey: they are all processed, but the operator must know.
            plan.multi_row.append({"bin": bin_, "total": len(sources), "updated": updated})
            plan.findings.append(Finding(
                "warning", line, "BIN %s is shared by %d rows: %d row(s) with ABI %s updated"
                % (bin_, len(sources), updated, abi_from), "MIG-W03"))
    return plan


def apply_migrate(table_client, container_client, table_name: str, plan: MigratePlan,
                  label: str = "", announce: Optional[Callable[[str], None]] = None,
                  source_file: str = "") -> list[Finding]:
    """Upload the backup (raises ``BackupError`` before any write if it fails), then update."""
    if plan.is_noop:
        return []
    info = create_backup(table_client, container_client, table_name, "migrate", label, source_file=source_file)
    if announce:
        announce("Backup uploaded: %s" % info.blob_name)

    findings: list[Finding] = []
    for update in plan.updates:
        try:
            # MERGE: only the ABI property changes, all other properties are preserved.
            table_client.update_entity(
                entity={"PartitionKey": update["partition_key"], "RowKey": update["row_key"], "ABI": update["abi_to"]},
                mode=UpdateMode.MERGE)
            findings.append(Finding("info", update["row"], "BIN %s: ABI %s -> %s" % (update["bin"], update["abi_from"], update["abi_to"])))
        except Exception as error:
            findings.append(Finding("error", update["row"], "BIN %s: update failed: %s" % (update["bin"], error)))
    return findings
