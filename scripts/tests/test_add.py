import pytest

from binmgr import add, backup
from binmgr.model import SCHEMA_COLUMNS
from conftest import FakeContainerClient, FakeTableClient

TABLE = "pagopauweuafmsaissuerrangetable"


def file_row(bin_, abi="07601", low=None, high=None, category="D - Debit", **extra):
    row = {
        "BIN": bin_, "ABI": abi, "CIRCUIT": "VISA",
        "LOW_RANGE": low if low is not None else bin_.ljust(19, "0"),
        "HIGH_RANGE": high if high is not None else bin_.ljust(19, "9"),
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


def codes(plan):
    return sorted(f.code for f in plan.findings if f.level == "error")


def warning_codes(plan):
    return sorted(f.code for f in plan.findings if f.level == "warning")


def test_plain_row_is_inserted_with_all_schema_columns():
    plan = add.plan_add([file_row("402360")], [])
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


def test_bin_inside_existing_range_blocks_the_file_and_names_the_owner():
    current = [existing("402360", "36081", "402360", "402360")]
    plan = add.plan_add([file_row("402360")], current)
    assert codes(plan) == ["ADD-E12"] and "36081" in messages(plan.findings)
    assert plan.to_insert == []


def test_same_bin_twice_in_file_blocks_the_file_on_the_second_row():
    plan = add.plan_add([file_row("402360"), file_row("402360", abi="99999")], [])
    (finding,) = [f for f in plan.findings if f.level == "error"]
    assert finding.code == "ADD-E12" and finding.row == 3 and "row 2 of this file" in finding.message
    assert plan.to_insert == []


def test_overlapping_ranges_in_file_block_the_file():
    rows = [file_row("402360", low="4023000000000000000", high="4023999999999999999"), file_row("402361")]
    plan = add.plan_add(rows, [])
    assert codes(plan) == ["ADD-E12"] and plan.to_insert == []  # the range of row 2 covers BIN 402361


def test_existing_key_blocks_the_file():
    current = [existing("402360", "36081", "500000", "500000")]
    plan = add.plan_add([file_row("402360")], current)
    assert codes(plan) == ["ADD-E13"] and plan.to_insert == []


def test_one_bad_row_rejects_the_whole_file_even_if_the_others_are_fine():
    current = [existing("402360", "36081", "402360", "402360")]
    plan = add.plan_add([file_row("402361"), file_row("402360"), file_row("402362")], current)
    assert plan.has_errors and plan.to_insert == [] and plan.insert_rows == []


def test_every_blocking_row_is_reported_at_once():
    current = [existing("402360", "36081", "402360", "402360")]
    rows = [file_row("402360"), file_row("40236x", low="4023600000000000000", high="4023609999999999999"),
            file_row("402363", low="4023630000000000")]
    plan = add.plan_add(rows, current)
    assert [(f.row, f.code) for f in plan.findings if f.level == "error"] == [
        (2, "ADD-E12"), (3, "ADD-E04"), (4, "ADD-E08")]


def test_update_deletes_the_abis_in_the_file_and_simulation_ignores_them():
    current = [existing("402360", "07601", "402360", "402360"), existing("402361", "07601", "402361", "402361"),
               existing("500000", "11111", "500000", "500000")]
    plan = add.plan_add([file_row("402360", abi="07601")], current, update=True)
    assert sorted(e["PartitionKey"] for e in plan.to_delete) == ["402360", "402361"]
    assert [e["PartitionKey"] for e in plan.to_insert] == ["402360"]
    assert plan.abis_replaced == ["07601"]


def test_range_longer_than_19_is_an_error_and_nothing_is_planned():
    plan = add.plan_add([file_row("402360", low="40236000000000000000"), file_row("402361")], [])
    assert codes(plan) == ["ADD-E08"] and plan.to_insert == [] and plan.to_delete == []


def test_range_shorter_than_19_is_an_error_too():
    plan = add.plan_add([file_row("402360", low="402360", high="402360")], [])
    assert codes(plan) == ["ADD-E08", "ADD-E08"] and plan.to_insert == []


def test_update_plan_is_empty_when_the_file_has_errors():
    current = [existing("402361", "07601", "402361", "402361")]
    plan = add.plan_add([file_row("402360", abi="07601", low="402360")], current, update=True)
    assert plan.has_errors and plan.to_delete == [] and plan.to_insert == []


def test_bin_up_to_8_digits_is_accepted_and_9_is_an_error():
    ok = add.plan_add([file_row("40236012")], [])
    assert not ok.has_errors and len(ok.to_insert) == 1
    too_long = add.plan_add([file_row("402360123")], [])
    assert codes(too_long) == ["ADD-E05"] and too_long.to_insert == []


def test_range_with_more_digits_than_the_bin_is_an_error():
    plan = add.plan_add([file_row("401820", low="4018202080000000000", high="4018202089999999999")], [])
    assert codes(plan) == ["ADD-E11", "ADD-E11"] and plan.to_insert == []
    assert "LOW_RANGE" in plan.findings[0].message and "HIGH_RANGE" in plan.findings[1].message


def test_only_padding_after_the_bin_digits_is_accepted_even_when_the_bin_ends_with_0_or_9():
    rows = [file_row("402360"), file_row("370249")]  # LOW ends with the BIN's own 0, HIGH with the BIN's own 9
    plan = add.plan_add(rows, [])
    assert not plan.has_errors and len(plan.to_insert) == 2


def test_range_wider_than_the_bin_is_accepted_when_it_is_padding_only():
    plan = add.plan_add([file_row("370000", low="3700000000000000000", high="3702459999999999999")], [])
    assert not plan.has_errors and len(plan.to_insert) == 1


def test_non_padding_digit_after_the_bin_is_reported_per_column():
    only_high = add.plan_add([file_row("402360", high="4023609999999999990")], [])
    (finding,) = [f for f in only_high.findings if f.level == "error"]
    assert finding.code == "ADD-E11" and "HIGH_RANGE" in finding.message and finding.row == 2


def test_precision_check_is_skipped_for_rows_whose_bin_or_ranges_are_already_invalid():
    plan = add.plan_add([file_row("40236x", low="4023602080000000000", high="4023609999999999999")], [])
    assert codes(plan) == ["ADD-E04"]


def test_blocking_findings_carry_their_code_and_the_row():
    plan = add.plan_add([file_row("402360", abi=""), file_row("402361", low="4023610000000000000x")], [])
    assert [(f.row, f.code) for f in plan.findings if f.level == "error"] == [(2, "ADD-E06"), (3, "ADD-E07")]


def test_numeric_looking_range_is_an_error():
    plan = add.plan_add([file_row("402360", low="402360.0")], [])
    assert "ADD-E07" in codes(plan)


def test_non_digit_bin_and_empty_abi_are_errors():
    bad_bin = file_row("40236x", low="4023600000000000000", high="4023609999999999999")
    assert codes(add.plan_add([bad_bin], [])) == ["ADD-E04"]
    assert codes(add.plan_add([file_row("402360", abi="")], [])) == ["ADD-E06"]


def test_missing_columns_is_an_error():
    plan = add.plan_add([{"BIN": "402360"}], [])
    assert codes(plan) == ["ADD-E02"]


def test_overlap_with_other_rows_is_a_warning_and_the_row_is_inserted():
    current = [existing("402399", "36081", "402399", "402399")]
    plan = add.plan_add([file_row("402360", low="4023000000000000000", high="4023999999999999999")], current)
    assert warning_codes(plan) == ["ADD-W02"] and not plan.has_errors and len(plan.to_insert) == 1
    assert "36081" in messages(plan.findings)


def test_blank_bin_rows_are_ignored_and_header_only_is_noop():
    assert add.plan_add([file_row("", abi="", low="", high="")], []).is_noop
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
    assert error.value.code == "ADD-E03"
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
    with pytest.raises(ValueError) as error:
        add.read_excel_rows(str(path))
    assert error.value.code == "ADD-E02"


def test_overlap_check_is_numeric_like_the_calculator():
    # An existing legacy row with a short LOW_RANGE ("9" = the number 9) covers every 19-digit BIN up to its HIGH_RANGE.
    current = [existing("999999", "11111", "9", "5", rk="legacy")]
    current[0]["LOW_RANGE"], current[0]["HIGH_RANGE"] = "9", "5000000000000000000"
    plan = add.plan_add([file_row("402360")], current)
    assert codes(plan) == ["ADD-E12"] and "11111" in messages(plan.findings)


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
    assert finding.code == "ADD-W01"


def test_empty_product_category_is_a_warning_and_stored_as_empty_string():
    plan = add.plan_add([file_row("402360", category="")], [])
    assert plan.to_insert[0]["PRODUCT_CATEGORY"] == "" and not plan.has_errors
    assert any(f.level == "warning" and "PRODUCT_CATEGORY" in f.message for f in plan.findings)


def test_e12_suggests_update_only_when_every_owner_has_the_same_abi_as_the_row():
    same = add.plan_add([file_row("402360", abi="07601")], [existing("402360", "07601", "402360", "402360")])
    assert "--update" in same.findings[0].message and same.findings[0].code == "ADD-E12"
    other = add.plan_add([file_row("402360", abi="07601")], [existing("402360", "36081", "402360", "402360")])
    assert "--update" not in other.findings[0].message
    mixed = add.plan_add([file_row("402360", abi="07601")], [existing("402360", "36081", "402360", "402360"),
                                                              existing("999999", "07601", "4023", "4023", rk="x")])
    assert "--update" not in mixed.findings[0].message
    twice = add.plan_add([file_row("402360"), file_row("402360")], [])
    assert "--update" not in twice.findings[0].message  # the overlap is inside the file: update would not help


@pytest.mark.parametrize("filled", [{"abi": "22222"}, {"low": "4023600000000000000"}, {"high": "4023609999999999999"}])
def test_row_with_data_but_no_bin_blocks_the_file(filled):
    row = file_row("", **{"abi": "", "low": "", "high": "", **filled})
    plan = add.plan_add([file_row("402360"), row], [])
    (finding,) = [f for f in plan.findings if f.level == "error"]
    assert finding.code == "ADD-E14" and finding.row == 3 and plan.to_insert == []


def test_update_never_deletes_the_abi_of_a_row_without_bin():
    current = [existing("600000", "22222", "600000", "600000")]
    plan = add.plan_add([file_row("402360"), file_row("", abi="22222", low="", high="")], current, update=True)
    assert codes(plan) == ["ADD-E14"] and plan.to_delete == []


def test_update_warns_about_deleted_rows_that_have_no_bin():
    current = [existing("402361", "07601", "402361", "402361"),
               existing("", "07601", "500000", "500000", rk="orphan")]
    current[1]["PartitionKey"] = ""
    plan = add.plan_add([file_row("402360")], current, update=True)
    (finding,) = [f for f in plan.findings if f.code == "ADD-W03"]
    assert finding.level == "warning" and "1 row(s)" in finding.message and "orphan (ABI 07601)" in finding.message
    assert len(plan.to_delete) == 2 and not plan.has_errors


def test_no_w03_without_update_or_for_other_abis():
    orphan = existing("", "99999", "500000", "500000", rk="orphan")
    orphan["PartitionKey"] = ""
    assert "ADD-W03" not in warning_codes(add.plan_add([file_row("402360")], [orphan], update=True))
    assert "ADD-W03" not in warning_codes(add.plan_add([file_row("402360")], [dict(orphan, ABI="07601")]))
