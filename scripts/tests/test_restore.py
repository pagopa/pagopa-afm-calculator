import pytest
from azure.core.exceptions import HttpResponseError

from binmgr import backup, restore
from binmgr.model import normalize_entity
from conftest import FakeContainerClient, FakeTableClient

TABLE = "pagopapweuafmsaissuerrangetable"


def ent(pk, rk, abi="01030", **extra):
    row = {"PartitionKey": pk, "RowKey": rk, "ABI": abi, "ISSUER_ID": abi, "CIRCUIT": "VISA",
           "LOW_RANGE": "1" * 19, "HIGH_RANGE": "2" * 19, "PRODUCT_CATEGORY": "C",
           "PRODUCT_TYPE": "1", "PRODUCT_CODE": "I"}
    row.update(extra)
    return row


def backup_rows(*entities):
    return [normalize_entity(e) for e in entities]


def keys(rows):
    return sorted((r["PartitionKey"], r["RowKey"]) for r in rows)


def test_diff_buckets():
    current = [ent("a", "1"), ent("b", "1", abi="OLD"), ent("c", "1")]
    target = backup_rows(ent("a", "1"), ent("b", "1", abi="NEW"), ent("d", "1"))
    diff = restore.compute_restore_diff(current, target)
    assert keys(diff.unchanged_rows) == [("a", "1")] and diff.unchanged == 1
    assert keys(diff.to_replace) == [("b", "1")]
    assert keys(diff.to_insert) == [("d", "1")]
    assert keys(diff.to_delete) == [("c", "1")]
    assert not diff.is_noop


def test_row_missing_a_schema_column_is_replaced_and_healed():
    legacy = ent("a", "1")
    del legacy["PRODUCT_TYPE"]
    diff = restore.compute_restore_diff([legacy], backup_rows(ent("a", "1", PRODUCT_TYPE="")))
    assert keys(diff.to_replace) == [("a", "1")]
    table = FakeTableClient([legacy])
    restore.apply_restore(table, FakeContainerClient(), TABLE, diff)
    assert table.rows[("a", "1")]["PRODUCT_TYPE"] == ""


def test_empty_string_in_table_equals_empty_in_backup():
    current = [ent("a", "1", PRODUCT_TYPE="")]
    diff = restore.compute_restore_diff(current, backup_rows(ent("a", "1", PRODUCT_TYPE="")))
    assert diff.is_noop and diff.unchanged == 1


def test_property_present_in_table_but_not_in_backup_is_replaced_and_removed():
    current = [ent("a", "1", EXTRA="x")]
    target = backup_rows(ent("a", "1"))
    diff = restore.compute_restore_diff(current, target)
    assert keys(diff.to_replace) == [("a", "1")]
    table = FakeTableClient(current)
    restore.apply_restore(table, FakeContainerClient(), TABLE, diff)
    assert "EXTRA" not in table.rows[("a", "1")]


def test_empty_rowkey_restores_correctly():
    table = FakeTableClient()
    diff = restore.compute_restore_diff([], backup_rows(ent("a", "")))
    restore.apply_restore(table, FakeContainerClient(), TABLE, diff)
    assert ("a", "") in table.rows


def test_apply_restores_exact_state_and_is_idempotent():
    table = FakeTableClient([ent("a", "1"), ent("b", "1", abi="OLD"), ent("c", "1")])
    target = backup_rows(ent("a", "1"), ent("b", "1", abi="NEW"), ent("d", "1"))
    container = FakeContainerClient()
    diff = restore.compute_restore_diff(table.list_entities(), target)
    restore.apply_restore(table, container, TABLE, diff, label="back to friday")
    assert restore.verify_restore(table, target) == []
    again = restore.compute_restore_diff(table.list_entities(), target)
    assert again.is_noop


def test_pre_restore_backup_is_taken_first_with_the_current_state():
    table = FakeTableClient([ent("c", "1")])
    container = FakeContainerClient()
    diff = restore.compute_restore_diff(table.list_entities(), backup_rows(ent("d", "1")))
    restore.apply_restore(table, container, TABLE, diff, label="why")
    (info,) = backup.list_backups(container, TABLE)
    assert info.operation == "pre-restore" and info.label == "why" and info.row_count == 1


def test_large_partition_is_restored_in_batches():
    target = backup_rows(*[ent("441794", str(i)) for i in range(362)])
    table = FakeTableClient()
    restore.apply_restore(table, FakeContainerClient(), TABLE, restore.compute_restore_diff([], target))
    assert len(table.rows) == 362 and table.transactions == 4


def test_table_is_never_empty_while_applying():
    table = FakeTableClient([ent("a", "1"), ent("b", "1")])
    target = backup_rows(ent("c", "1"), ent("d", "1"))
    diff = restore.compute_restore_diff(table.list_entities(), target)
    restore.apply_restore(table, FakeContainerClient(), TABLE, diff)
    assert min(table.row_counts) > 0


def test_interrupted_apply_can_be_rerun_to_completion():
    table = FakeTableClient([ent("a", "1")])
    target = backup_rows(*[ent(pk, "1") for pk in ("x", "y", "z")])
    container = FakeContainerClient()
    diff = restore.compute_restore_diff(table.list_entities(), target)
    table.fail_after_transactions = 1
    with pytest.raises(HttpResponseError):
        restore.apply_restore(table, container, TABLE, diff)
    table.fail_after_transactions = None
    rerun = restore.compute_restore_diff(table.list_entities(), target)
    restore.apply_restore(table, FakeContainerClient(), TABLE, rerun)
    assert restore.verify_restore(table, target) == []


def test_upload_failure_leaves_table_untouched():
    table = FakeTableClient([ent("a", "1")])
    container = FakeContainerClient()
    container.fail_upload = True
    before = dict(table.rows)
    diff = restore.compute_restore_diff(table.list_entities(), backup_rows(ent("b", "1")))
    with pytest.raises(backup.BackupError):
        restore.apply_restore(table, container, TABLE, diff)
    assert table.rows == before


def test_restoring_an_empty_backup_plans_all_deletes():
    current = [ent(str(i), "1") for i in range(5)]
    diff = restore.compute_restore_diff(current, [])
    assert len(diff.to_delete) == 5 and diff.to_insert == [] and diff.to_replace == []


def test_verify_reports_mismatch():
    table = FakeTableClient([ent("a", "1")])
    findings = restore.verify_restore(table, backup_rows(ent("a", "1", abi="OTHER")))
    assert findings and findings[0].level == "error"


def test_warnings_are_summarised_not_one_per_row():
    many = [ent(str(i), "1", LOW_RANGE="4018202080000000000", HIGH_RANGE="4018202089999999999") for i in range(50)]
    findings = restore.summarize_warnings(backup_rows(*many, ent("402361", "1", LOW_RANGE="4023610000000000000", HIGH_RANGE="4023619999999999999")))
    assert len(findings) == 1 and findings[0].level == "warning" and "50" in findings[0].message
    assert restore.summarize_warnings([]) == []


def test_apply_announces_the_pre_restore_backup_before_writing():
    table, container, seen = FakeTableClient([ent("a", "1")]), FakeContainerClient(), []
    diff = restore.compute_restore_diff(table.list_entities(), backup_rows(ent("b", "1")))
    table.fail_after_transactions = 0
    with pytest.raises(HttpResponseError):
        restore.apply_restore(table, container, TABLE, diff, announce=seen.append)
    assert len(seen) == 1 and "_pre-restore.csv" in seen[0]   # known even though the apply failed


def test_restore_header_explains_that_a_backup_is_the_state_before_the_operation():
    from binmgr import report
    info = backup.BackupInfo("t/20261209T100000Z_add.csv", backup.parse_when("2026-12-09T10:00"), "add", "x", 1)
    text = report.format_restore_diff(restore.RestoreDiff(), info)
    assert "BEFORE" in text and "add" in text
    manual = backup.BackupInfo("t/20261209T100000Z_manual.csv", backup.parse_when("2026-12-09T10:00"), "manual", "", 1)
    assert "BEFORE" not in report.format_restore_diff(restore.RestoreDiff(), manual)


def test_backup_with_a_range_above_long_max_is_an_error_summarised_once():
    bad = [ent(str(i), "1", HIGH_RANGE="9300000000000000000") for i in range(30)]
    ok = ent("ok", "1", LOW_RANGE="4023600000000000000", HIGH_RANGE="4023609999999999999")
    findings = restore.check_long_limit(backup_rows(*bad, ok))
    assert len(findings) == 1 and findings[0].level == "error"
    assert "30" in findings[0].message and "Long" in findings[0].message


def test_backup_at_exactly_long_max_is_fine():
    row = ent("a", "1", LOW_RANGE="9223372036854775000", HIGH_RANGE="9223372036854775807")
    assert restore.check_long_limit(backup_rows(row)) == []
    assert restore.check_long_limit([]) == []


def test_blocking_and_warning_findings_carry_restore_codes():
    (blocked,) = restore.check_long_limit(backup_rows(ent("401820", "1", HIGH_RANGE="9300000000000000000")))
    assert blocked.level == "error" and blocked.code == "RST-E04"
    (warned,) = restore.summarize_warnings(backup_rows(ent("401820", "1", LOW_RANGE="4018202080000000000")))
    assert warned.level == "warning" and warned.code == "RST-W01"


def test_precision_warning_follows_the_bin_length_and_ignores_non_numeric_keys():
    precise = dict(LOW_RANGE="4018202100000000000", HIGH_RANGE="4018202199999999999")
    assert restore.summarize_warnings(backup_rows(ent("40182021", "1", **precise))) == []  # 8-digit BIN: fine
    assert len(restore.summarize_warnings(backup_rows(ent("4018", "1", **precise)))) == 1
    assert restore.summarize_warnings(backup_rows(ent("not-a-bin", "1", **precise))) == []
    ends_with_0_and_9 = backup_rows(ent("402360", "1", LOW_RANGE="4023600000000000000", HIGH_RANGE="4023609999999999999"),
                                    ent("370249", "1", LOW_RANGE="3702490000000000000", HIGH_RANGE="3702499999999999999"))
    assert restore.summarize_warnings(ends_with_0_and_9) == []
    legacy_short = backup_rows(ent("10306", "1", LOW_RANGE="1030600000000001", HIGH_RANGE="1030699999999999"))
    assert len(restore.summarize_warnings(legacy_short)) == 1  # the 16-char rows of production are odd: reported
