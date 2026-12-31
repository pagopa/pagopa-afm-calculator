"""Plain-text reports (no colours, so they are readable in pipeline logs too)."""
from collections.abc import Sequence

from .model import Finding

_EXAMPLES = 10  # how many keys to list per bucket before summarising


def format_findings(findings: Sequence[Finding]) -> str:
    lines = []
    for finding in findings:
        where = "row %d: " % finding.row if finding.row else ""
        code = "[%s] " % finding.code if finding.code else ""
        lines.append("  %s %s%s%s" % (finding.level.upper(), code, where, finding.message))
    return "\n".join(lines)


def _section(title: str, lines: list[str]) -> list[str]:
    return ["", "%s: %d" % (title, len(lines))] + ["  " + line for line in lines[:_EXAMPLES]] + (
        ["  ... and %d more" % (len(lines) - _EXAMPLES)] if len(lines) > _EXAMPLES else [])


def format_add_plan(plan) -> str:
    out = ["=== Plan: add BINs ==="]
    if plan.abis_replaced:
        out.append("ABIs replaced (--update): %s" % ", ".join(plan.abis_replaced))
        out += _section("Rows to delete", ["%s/%s ABI %s" % (e["PartitionKey"], e["RowKey"], e.get("ABI", "")) for e in plan.to_delete])
    out += _section("Rows to insert", [
        "row %d: BIN %s ABI %s range [%s, %s]" % (line, e["PartitionKey"], e["ABI"], e["LOW_RANGE"], e["HIGH_RANGE"])
        for e, line in zip(plan.to_insert, plan.insert_rows)])
    out += _findings_blocks(plan.findings, "the whole file is rejected, nothing is written")
    return "\n".join(out)


def _findings_blocks(findings: Sequence[Finding], blocking_note: str) -> list[str]:
    """``Blocking errors`` and ``Warnings`` blocks, each closed by a per-code summary."""
    out: list[str] = []
    errors = [f for f in findings if f.level == "error"]
    warnings = [f for f in findings if f.level == "warning"]
    if errors:
        out += ["", "Blocking errors: %d (%s)" % (len(errors), blocking_note),
                format_findings(errors), "  Summary: " + _count_by_code(errors)]
    if warnings:
        out += ["", "Warnings: %d" % len(warnings), format_findings(warnings), "  Summary: " + _count_by_code(warnings)]
    return out


def _count_by_code(findings: Sequence[Finding]) -> str:
    counts: dict[str, int] = {}
    for finding in findings:
        counts[finding.code or "-"] = counts.get(finding.code or "-", 0) + 1
    return ", ".join("%s x%d" % (code, counts[code]) for code in sorted(counts))


def format_migrate_plan(plan) -> str:
    out = ["=== Plan: migrate BINs ==="]
    out += _section("Rows to update", ["BIN %(bin)s: ABI %(abi_from)s -> %(abi_to)s (PartitionKey=%(partition_key)s, RowKey=%(row_key)s)" % u for u in plan.updates])
    out += _section("BINs not found [MIG-W01]", ["BIN %(bin)s (expected ABI %(expected_abi)s)" % i for i in plan.not_found])
    out += _section("ABI_FROM mismatch [MIG-W02]", ["BIN %(bin)s: expected %(expected_abi)s, found %(actual_abi)r" % i for i in plan.abi_mismatches])
    out += _section("BINs shared by several rows [MIG-W03]",
                    ["BIN %(bin)s: %(total)d rows, %(updated)d updated" % i for i in plan.multi_row])
    # One entry per BIN (a header line plus one line per other owner), so the count and the
    # "... and N more" refer to BINs, not to text lines.
    events = []
    for item in plan.range_events:
        lines = ["BIN %s (padded %s): %s the range of the row being updated"
                 % (item["bin"], item["padded_bin"], "inside" if item["source_in_range"] else "NOT inside")]
        for extra in item["additional_entities"]:
            lines.append("   also covered by PartitionKey=%(partition_key)s RowKey=%(row_key)s [%(low_range)s, %(high_range)s] ABI %(abi)s" % extra)
        events.append(lines)
    out += ["", "BINs outside their own range or covered by other rows [MIG-W04]: %d" % len(events)]
    for lines in events[:_EXAMPLES]:
        out += ["  " + line for line in lines]
    if len(events) > _EXAMPLES:
        out.append("  ... and %d more" % (len(events) - _EXAMPLES))
    out += _findings_blocks(plan.findings, "nothing is written")
    return "\n".join(out)


def format_restore_diff(diff, info, findings: Sequence[Finding] = ()) -> str:
    out = ["=== Plan: restore ===",
           "Backup: %s (taken %s UTC, operation %s, label %r, %s rows)"
           % (info.blob_name, info.created_utc.strftime("%Y-%m-%d %H:%M:%S"), info.operation, info.label, info.row_count)]
    if info.operation != "manual":
        # Backups are taken just BEFORE the write they are named after, so restoring one undoes
        # that operation: say it explicitly, it is the usual source of "wrong backup" surprises.
        out.append("NOTE: this backup is the state just BEFORE the '%s' operation; restoring it undoes that operation."
                   % info.operation)
    out += _section("Rows to insert", ["%s/%s" % (r["PartitionKey"], r["RowKey"]) for r in diff.to_insert])
    out += _section("Rows to replace", ["%s/%s" % (r["PartitionKey"], r["RowKey"]) for r in diff.to_replace])
    out += _section("Rows to delete", ["%s/%s" % (r["PartitionKey"], r["RowKey"]) for r in diff.to_delete])
    out.append("\nRows unchanged: %d" % diff.unchanged)
    out += _findings_blocks(findings, "this backup cannot be restored, nothing is written")
    return "\n".join(out)


def format_backups(backups) -> str:
    if not backups:
        return "No backups found."
    header = "%-20s %-20s %-11s %6s  %-30s %-30s %s" % (
        "UTC", "Local", "Operation", "Rows", "Label", "Source file", "Blob name")
    lines = [header]
    for b in backups:
        lines.append("%-20s %-20s %-11s %6s  %-30s %-30s %s" % (
            b.created_utc.strftime("%Y-%m-%d %H:%M:%S"),
            b.created_utc.astimezone().strftime("%Y-%m-%d %H:%M:%S"),
            b.operation, "-" if b.row_count is None else b.row_count, b.label[:30],
            b.source_file[:30] or "-", b.blob_name))
    return "\n".join(lines)
