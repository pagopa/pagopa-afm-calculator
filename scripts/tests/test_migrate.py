import pytest

from binmgr import backup, migrate
from conftest import FakeContainerClient, FakeTableClient

TABLE = "pagopapweuafmsaissuerrangetable"


def ent(pk, abi, low=None, high=None, rk=None, **extra):
    row = {"PartitionKey": pk, "RowKey": rk or pk, "ABI": abi, "ISSUER_ID": "100",
           "LOW_RANGE": (low or pk).ljust(19, "0"), "HIGH_RANGE": (high or pk).ljust(19, "9"),
           "CIRCUIT": "VISA", "PRODUCT_CATEGORY": "C", "PRODUCT_TYPE": "1", "PRODUCT_CODE": "I"}
    row.update(extra)
    return row


def mig(bin_, frm="36081", to="07601"):
    return {"BIN": bin_, "ABI_FROM": frm, "ABI_TO": to}


def test_happy_path_plans_an_update():
    plan = migrate.plan_migrate([mig("402360")], [ent("402360", "36081")])
    (update,) = plan.updates
    assert update["abi_from"] == "36081" and update["abi_to"] == "07601" and update["row_key"] == "402360"
    assert not plan.has_errors and plan.range_events == []


def test_not_found():
    plan = migrate.plan_migrate([mig("402360")], [])
    assert plan.updates == [] and plan.not_found[0]["bin"] == "402360"


def test_partition_key_shared_by_several_rows_updates_every_matching_row_and_warns():
    current = [ent("441794", "36081", rk="1"), ent("441794", "36081", rk="2")]
    plan = migrate.plan_migrate([mig("441794")], current)
    assert [u["row_key"] for u in plan.updates] == ["1", "2"]
    assert len(plan.multi_row) == 1 and plan.multi_row[0]["bin"] == "441794"
    assert plan.multi_row[0]["updated"] == 2 and plan.multi_row[0]["total"] == 2
    warnings = [f for f in plan.findings if f.level == "warning"]
    assert any("441794" in f.message and "2 rows" in f.message for f in warnings)
    assert not plan.has_errors


def test_shared_partition_key_updates_only_rows_with_the_expected_abi():
    current = [ent("441794", "36081", rk="1"), ent("441794", "11111", rk="2")]
    plan = migrate.plan_migrate([mig("441794")], current)
    assert [u["row_key"] for u in plan.updates] == ["1"]
    assert [m["row_key"] for m in plan.abi_mismatches] == ["2"] and plan.abi_mismatches[0]["actual_abi"] == "11111"
    assert plan.multi_row[0]["updated"] == 1 and plan.multi_row[0]["total"] == 2


def test_shared_partition_key_is_applied_to_every_row():
    current = [ent("441794", "36081", rk="1"), ent("441794", "36081", rk="2")]
    table, container = FakeTableClient(current), FakeContainerClient()
    plan = migrate.plan_migrate([mig("441794")], current)
    migrate.apply_migrate(table, container, TABLE, plan)
    assert {r["RowKey"]: r["ABI"] for r in table.list_entities()} == {"1": "07601", "2": "07601"}


def test_abi_mismatch_including_leading_zero():
    plan = migrate.plan_migrate([mig("402360", frm="7601")], [ent("402360", "07601")])
    assert plan.updates == [] and plan.abi_mismatches[0]["actual_abi"] == "07601"


def test_additional_owner_is_reported_without_blocking():
    current = [ent("402360", "36081"), ent("999999", "11111", low="4023", high="4023", rk="x")]
    plan = migrate.plan_migrate([mig("402360")], current)
    assert len(plan.updates) == 1
    (event,) = plan.range_events
    assert event["source_in_range"] is True and event["additional_entities"][0]["abi"] == "11111"


def test_source_row_not_covering_its_own_bin_is_an_event():
    current = [ent("402360", "36081", low="500000", high="500000")]
    plan = migrate.plan_migrate([mig("402360")], current)
    assert plan.range_events[0]["source_in_range"] is False and len(plan.updates) == 1


def test_invalid_rows_are_errors():
    plan = migrate.plan_migrate([mig(""), mig("40x"), {"BIN": "402360", "ABI_FROM": "", "ABI_TO": "1"}], [])
    assert [f.row for f in plan.findings if f.level == "error"] == [2, 3, 4]


def test_fully_blank_rows_are_ignored():
    plan = migrate.plan_migrate([{"BIN": "", "ABI_FROM": "", "ABI_TO": ""}], [])
    assert plan.is_noop and not plan.has_errors


def test_same_bin_twice_is_processed_in_order():
    current = [ent("402360", "36081")]
    plan = migrate.plan_migrate([mig("402360", "36081", "07601"), mig("402360", "07601", "11111")], current)
    assert [u["abi_to"] for u in plan.updates] == ["07601", "11111"]


def test_more_than_six_significant_digits_warns():
    current = [ent("401820", "36081", low="4018202080000000000", high="4018202089999999999")]
    plan = migrate.plan_migrate([mig("401820")], current)
    assert any(f.level == "warning" for f in plan.findings) and len(plan.updates) == 1


def test_apply_changes_only_the_abi_and_writes_backup():
    table, container = FakeTableClient([ent("402360", "36081", PRODUCT_CODE="Z")]), FakeContainerClient()
    plan = migrate.plan_migrate([mig("402360")], table.list_entities())
    findings = migrate.apply_migrate(table, container, TABLE, plan, label="Nexi to Poste")
    row = table.rows[("402360", "402360")]
    assert row["ABI"] == "07601" and row["PRODUCT_CODE"] == "Z" and row["ISSUER_ID"] == "100"
    (info,) = backup.list_backups(container, TABLE)
    assert info.operation == "migrate" and info.label == "Nexi to Poste"
    assert not any(f.level == "error" for f in findings)


def test_noop_writes_no_backup():
    container = FakeContainerClient()
    migrate.apply_migrate(FakeTableClient(), container, TABLE, migrate.plan_migrate([], []))
    assert container.blobs == {}


def test_upload_failure_leaves_table_untouched():
    table, container = FakeTableClient([ent("402360", "36081")]), FakeContainerClient()
    container.fail_upload = True
    plan = migrate.plan_migrate([mig("402360")], table.list_entities())
    with pytest.raises(backup.BackupError):
        migrate.apply_migrate(table, container, TABLE, plan)
    assert table.rows[("402360", "402360")]["ABI"] == "36081"


def test_update_failure_is_reported_and_processing_continues():
    table, container = FakeTableClient([ent("402360", "36081"), ent("402361", "36081")]), FakeContainerClient()
    plan = migrate.plan_migrate([mig("402360"), mig("402361")], table.list_entities())
    table.fail_on = {"update"}
    findings = migrate.apply_migrate(table, container, TABLE, plan)
    assert len([f for f in findings if f.level == "error"]) == 2


def test_read_migration_rows(tmp_path):
    path = tmp_path / "m.csv"
    path.write_text("BIN;ABI_FROM;ABI_TO\n040236;36081;07601\n", encoding="utf-8")
    assert migrate.read_migration_rows(str(path)) == [{"BIN": "040236", "ABI_FROM": "36081", "ABI_TO": "07601"}]
    path.write_text("BIN;ABI_FROM\n1;2\n", encoding="utf-8")
    with pytest.raises(ValueError):
        migrate.read_migration_rows(str(path))


def test_apply_announces_the_backup():
    table, container, seen = FakeTableClient([ent("402360", "36081")]), FakeContainerClient(), []
    plan = migrate.plan_migrate([mig("402360")], table.list_entities())
    migrate.apply_migrate(table, container, TABLE, plan, announce=seen.append)
    assert len(seen) == 1 and "_migrate.csv" in seen[0]
