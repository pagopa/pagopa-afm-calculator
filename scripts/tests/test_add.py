import pytest

from binmgr import add, backup
from binmgr.model import SCHEMA_COLUMNS
from conftest import FakeContainerClient, FakeTableClient

TABLE = "pagopauweuafmsaissuerrangetable"


def file_row(bin_, abi="07601", low=None, high=None, category="D - Debit", **extra):
    row = {
        "BIN": bin_, "ABI": abi, "CIRCUIT": "VISA",
        "LOW_RANGE": low if low is not None else bin_,
        "HIGH_RANGE": high if high is not None else bin_,
        "PRODUCT_CATEGORY": category,
    }
    row.update(extra)
    return row


def existing(pk, abi, low, high, rk=None, **extra):
    row = {"PartitionKey": pk, "RowKey": rk or pk, "ABI": abi, "ISSUER_ID": abi,
           "LOW_RANGE": low.ljust(19, "0"), "HIGH_RANGE": high.ljust(19, "9"),
           "CIRCUIT": "VISA", "PRODUCT_CATEGORY": "D", "PRODUCT_TYPE": "1", "PRODUCT_CODE": ""}
    row.update(extra)
    return row


def messages(findings):
    return " | ".join(f.message for f in findings)


def test_plain_row_is_inserted_with_all_schema_columns():
    plan = add.plan_add([file_row("402360", low="402360", high="402360")], [])
    (entity,) = plan.to_insert
    assert entity["PartitionKey"] == entity["RowKey"] == "402360"
    assert entity["LOW_RANGE"] == "4023600000000000000"
    assert entity["HIGH_RANGE"] == "4023609999999999999"
    assert entity["PRODUCT_CATEGORY"] == "D"
    assert entity["ISSUER_ID"] == entity["ABI"] == "07601"
    for column in SCHEMA_COLUMNS:
        assert isinstance(entity[column], str)
    assert entity["PRODUCT_TYPE"] == "" and entity["PRODUCT_CODE"] == ""


def test_product_type_and_code_come_from_the_excel_when_present():
    plan = add.plan_add([file_row("402360", PRODUCT_TYPE="2", PRODUCT_CODE="N")], [])
    assert plan.to_insert[0]["PRODUCT_TYPE"] == "2" and plan.to_insert[0]["PRODUCT_CODE"] == "N"


def test_bin_inside_existing_range_is_skipped_and_names_the_owner():
    current = [existing("402360", "36081", "402360", "402360")]
    plan = add.plan_add([file_row("402360")], current)
    assert plan.to_insert == []
    assert "36081" in messages(plan.skipped)
    assert not plan.has_errors


def test_same_bin_twice_in_file_skips_the_second():
    plan = add.plan_add([file_row("402360"), file_row("402360", abi="99999")], [])
    assert len(plan.to_insert) == 1 and len(plan.skipped) == 1
    assert plan.skipped[0].row == 3


def test_overlapping_ranges_in_file_skip_the_second_row():
    rows = [file_row("402360", low="4023", high="4023"), file_row("402361", low="402361", high="402361")]
    plan = add.plan_add(rows, [])
    assert [e["PartitionKey"] for e in plan.to_insert] == ["402360"]  # 4023 covers 402361


def test_existing_key_is_reported_not_overwritten():
    current = [existing("402360", "36081", "500000", "500000")]
    plan = add.plan_add([file_row("402360")], current)
    assert plan.to_insert == [] and "already exists" in messages(plan.skipped)


def test_update_deletes_the_abis_in_the_file_and_simulation_ignores_them():
    current = [existing("402360", "07601", "402360", "402360"), existing("402361", "07601", "402361", "402361"),
               existing("500000", "11111", "500000", "500000")]
    plan = add.plan_add([file_row("402360", abi="07601")], current, update=True)
    assert sorted(e["PartitionKey"] for e in plan.to_delete) == ["402360", "402361"]
    assert [e["PartitionKey"] for e in plan.to_insert] == ["402360"]
    assert plan.abis_replaced == ["07601"]


def test_range_longer_than_19_is_an_error_and_nothing_is_planned():
    plan = add.plan_add([file_row("402360", low="40236000000000000000"), file_row("402361")], [])
    assert plan.has_errors and plan.to_insert == [] and plan.to_delete == []


def test_numeric_excel_cell_is_an_error():
    plan = add.plan_add([file_row("402360", low="402360.0")], [])
    assert plan.has_errors


def test_non_digit_bin_and_empty_abi_are_errors():
    assert add.plan_add([file_row("40236x")], []).has_errors
    assert add.plan_add([file_row("402360", abi="")], []).has_errors


def test_missing_columns_is_an_error():
    plan = add.plan_add([{"BIN": "402360"}], [])
    assert plan.has_errors


def test_more_than_six_significant_digits_warns_but_inserts():
    plan = add.plan_add([file_row("401820", low="4018202080000000000", high="4018202089999999999")], [])
    assert len(plan.to_insert) == 1 and not plan.has_errors
    assert any(f.level == "warning" for f in plan.findings)


def test_blank_bin_rows_are_ignored_and_header_only_is_noop():
    assert add.plan_add([file_row("", low="", high="")], []).is_noop
    assert add.plan_add([], []).is_noop


def test_apply_uploads_backup_then_inserts():
    table, container = FakeTableClient([existing("500000", "11111", "500000", "500000")]), FakeContainerClient()
    plan = add.plan_add([file_row("402360")], table.list_entities())
    add.apply_add(table, container, TABLE, plan, update=False, label="Unicredit")
    assert ("402360", "402360") in table.rows
    (info,) = backup.list_backups(container, TABLE)
    assert info.operation == "add" and info.label == "Unicredit" and info.row_count == 1


def test_apply_update_uses_add_update_operation():
    table, container = FakeTableClient([existing("402361", "07601", "402361", "402361")]), FakeContainerClient()
    plan = add.plan_add([file_row("402360", abi="07601")], table.list_entities(), update=True)
    add.apply_add(table, container, TABLE, plan, update=True)
    assert ("402361", "402361") not in table.rows and ("402360", "402360") in table.rows
    assert backup.list_backups(container, TABLE)[0].operation == "add-update"


def test_noop_plan_writes_no_backup():
    table, container = FakeTableClient(), FakeContainerClient()
    add.apply_add(table, container, TABLE, add.plan_add([], []), update=False)
    assert container.blobs == {}


def test_upload_failure_leaves_table_untouched():
    table, container = FakeTableClient([existing("500000", "11111", "500000", "500000")]), FakeContainerClient()
    container.fail_upload = True
    before = dict(table.rows)
    plan = add.plan_add([file_row("402360")], table.list_entities())
    with pytest.raises(backup.BackupError):
        add.apply_add(table, container, TABLE, plan, update=False)
    assert table.rows == before


def test_delete_failure_stops_before_any_insert():
    table, container = FakeTableClient([existing("402361", "07601", "402361", "402361")]), FakeContainerClient()
    table.fail_on = {"delete"}
    plan = add.plan_add([file_row("402360", abi="07601")], table.list_entities(), update=True)
    findings = add.apply_add(table, container, TABLE, plan, update=True)
    assert any(f.level == "error" for f in findings)
    assert ("402360", "402360") not in table.rows


def test_existing_entity_on_insert_is_a_warning_not_a_crash():
    table, container = FakeTableClient(), FakeContainerClient()
    plan = add.plan_add([file_row("402360")], [])
    table.rows[("402360", "402360")] = {"PartitionKey": "402360", "RowKey": "402360"}  # appeared after planning
    findings = add.apply_add(table, container, TABLE, plan, update=False)
    assert any(f.level == "warning" for f in findings) and not any(f.level == "error" for f in findings)


def test_read_excel_rows_reads_strings(tmp_path):
    import pandas as pd
    path = tmp_path / "in.xlsx"
    pd.DataFrame([{"BIN": "040236", "ABI": "07601", "CIRCUIT": "VISA", "LOW_RANGE": "040236",
                   "HIGH_RANGE": "040236", "PRODUCT_CATEGORY": "D"}]).to_excel(path, index=False)
    (row,) = add.read_excel_rows(str(path))
    assert row["BIN"] == "040236" and row["ABI"] == "07601"


def _write_numeric_xlsx(path, **overrides):
    import openpyxl
    row = {"BIN": 402360, "ABI": 7601, "CIRCUIT": "VISA", "LOW_RANGE": 4023600000000000000,
           "HIGH_RANGE": 4023609999999999999, "PRODUCT_CATEGORY": "D"}
    row.update(overrides)
    workbook = openpyxl.Workbook()
    workbook.active.append(list(row))
    workbook.active.append(list(row.values()))
    workbook.save(path)


def test_real_xlsx_with_numeric_cells_is_rejected_not_silently_converted(tmp_path):
    # Excel stores a 19-digit number as a float: 4023609999999999999 is read back as 4023610000000000000,
    # which would silently extend the range to the next BIN. Numeric key cells must be refused.
    path = str(tmp_path / "numeric.xlsx")
    _write_numeric_xlsx(path)
    with pytest.raises(ValueError) as error:
        add.read_excel_rows(path)
    message = str(error.value)
    assert "Text" in message and "row 2" in message
    for column in ("BIN", "ABI", "LOW_RANGE", "HIGH_RANGE"):
        assert column in message


def test_real_xlsx_with_text_cells_keeps_leading_zeros(tmp_path):
    path = str(tmp_path / "text.xlsx")
    _write_numeric_xlsx(path, BIN="040236", ABI="07601", LOW_RANGE="040236", HIGH_RANGE="040236")
    (row,) = add.read_excel_rows(path)
    assert row["BIN"] == "040236" and row["ABI"] == "07601"


def test_real_xlsx_blank_key_cells_are_empty_strings_and_integer_product_columns_stay_integers(tmp_path):
    import openpyxl
    path = str(tmp_path / "blank.xlsx")
    workbook = openpyxl.Workbook()
    workbook.active.append(["BIN", "ABI", "CIRCUIT", "LOW_RANGE", "HIGH_RANGE", "PRODUCT_CATEGORY", "PRODUCT_TYPE"])
    workbook.active.append([None, None, None, None, None, None, None])
    workbook.active.append(["402360", "07601", "VISA", "402360", "402360", "D", 2])
    workbook.save(path)
    rows = add.read_excel_rows(path)
    assert rows[0]["BIN"] == "" and rows[1]["PRODUCT_TYPE"] == "2"


def test_apply_announces_the_backup_before_writing():
    table, container, seen = FakeTableClient(), FakeContainerClient(), []
    plan = add.plan_add([file_row("402360")], [])
    add.apply_add(table, container, TABLE, plan, update=False, announce=seen.append)
    assert len(seen) == 1 and "20" in seen[0] and "_add.csv" in seen[0]


def test_header_only_excel_with_wrong_columns_is_rejected(tmp_path):
    import pandas as pd
    path = tmp_path / "wrong.xlsx"
    pd.DataFrame(columns=["BIN", "SOMETHING"]).to_excel(path, index=False)
    with pytest.raises(ValueError):
        add.read_excel_rows(str(path))


def test_overlap_check_is_numeric_like_the_calculator():
    # An existing legacy row with a short LOW_RANGE ("9" = the number 9) covers every 19-digit BIN up to its HIGH_RANGE.
    current = [existing("999999", "11111", "9", "5", rk="legacy")]
    current[0]["LOW_RANGE"], current[0]["HIGH_RANGE"] = "9", "5000000000000000000"
    plan = add.plan_add([file_row("402360")], current)
    assert plan.to_insert == [] and "11111" in messages(plan.skipped)


def test_range_above_long_max_blocks_the_file():
    plan = add.plan_add([file_row("930000", low="9300000000000000000", high="9399999999999999999")], [])
    assert plan.has_errors and plan.to_insert == []


def test_product_category_letter_after_the_dash_is_accepted_silently():
    plan = add.plan_add([file_row("402360", category="D - Debito")], [])
    assert plan.to_insert[0]["PRODUCT_CATEGORY"] == "D"
    assert not [f for f in plan.findings if "PRODUCT_CATEGORY" in f.message]


def test_product_category_outside_pcdr_is_a_warning_and_is_stored_as_given():
    plan = add.plan_add([file_row("402360", category="DEBIT")], [])
    assert plan.to_insert[0]["PRODUCT_CATEGORY"] == "DEBIT" and not plan.has_errors
    (finding,) = [f for f in plan.findings if "PRODUCT_CATEGORY" in f.message]
    assert finding.level == "warning" and finding.row == 2 and "DEBIT" in finding.message


def test_empty_product_category_is_a_warning_and_stored_as_empty_string():
    plan = add.plan_add([file_row("402360", category="")], [])
    assert plan.to_insert[0]["PRODUCT_CATEGORY"] == "" and not plan.has_errors
    assert any(f.level == "warning" and "PRODUCT_CATEGORY" in f.message for f in plan.findings)
