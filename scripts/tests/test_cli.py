from datetime import datetime, timezone

import pandas as pd
import pytest

from binmgr import backup, cli, config
from conftest import FakeContainerClient, FakeTableClient

TABLE = "pagopapweuafmsaissuerrangetable"
ENV = {config.CONNECTION_STRING_ENV: "DefaultEndpointsProtocol=https;AccountName=stprod;AccountKey=x"}


def ent(pk, abi="36081", **extra):
    row = {"PartitionKey": pk, "RowKey": pk, "ABI": abi, "ISSUER_ID": "1", "CIRCUIT": "VISA",
           "LOW_RANGE": pk.ljust(19, "0"), "HIGH_RANGE": pk.ljust(19, "9"), "PRODUCT_CATEGORY": "D",
           "PRODUCT_TYPE": "1", "PRODUCT_CODE": ""}
    row.update(extra)
    return row


class Env:
    """Wires fakes into cli.main and records prompts."""

    def __init__(self, entities=None, tty=True, answer=True, environ=ENV):
        self.table = FakeTableClient(entities or [])
        self.container = FakeContainerClient()
        self.prompts = []
        self.tty, self.answer, self.environ = tty, answer, environ

    def run(self, *argv):
        def confirm(text):
            self.prompts.append(text)
            return self.answer

        return cli.main(list(argv), environ=self.environ,
                        table_factory=lambda cs, name: self.table,
                        container_factory=lambda cs, name: self.container,
                        confirm=confirm, is_tty=lambda: self.tty)


def excel(tmp_path, rows):
    path = tmp_path / "in.xlsx"
    pd.DataFrame(rows).to_excel(path, index=False)
    return str(path)


def good_row(bin_="402360", **extra):
    row = {"BIN": bin_, "ABI": "07601", "CIRCUIT": "VISA", "LOW_RANGE": bin_.ljust(19, "0"),
           "HIGH_RANGE": bin_.ljust(19, "9"), "PRODUCT_CATEGORY": "D - Debit"}
    row.update(extra)
    return row


def test_missing_env_is_an_argparse_error():
    with pytest.raises(SystemExit) as exc:
        Env().run("backup")
    assert exc.value.code == 2


def test_missing_connection_string_exits_1(capsys):
    assert Env(environ={}).run("backup", "--env", "prod") == config.EXIT_ERROR
    assert "AZURE_STORAGE_CONNECTION_STRING" in capsys.readouterr().err


def test_add_dry_run_writes_nothing_and_does_not_ask(tmp_path):
    env = Env([ent("500000")])
    code = env.run("add", "--env", "prod", "--excel-file", excel(tmp_path, [good_row()]), "--dry-run")
    assert code == 0 and env.container.blobs == {} and ("402360", "402360") not in env.table.rows
    assert env.prompts == []


def test_add_with_invalid_range_exits_2_and_writes_nothing(tmp_path):
    env = Env()
    rows = [good_row(LOW_RANGE="4" * 20)]
    assert env.run("add", "--env", "prod", "--excel-file", excel(tmp_path, rows), "--yes") == config.EXIT_INVALID_INPUT
    assert env.container.blobs == {} and env.table.rows == {}


def test_add_plan_shows_check_codes_and_a_summary_of_the_blocking_ones(tmp_path, capsys):
    env = Env([ent("402360")])
    rows = [good_row("402360"), good_row("402361", LOW_RANGE="402361"), good_row("402362", LOW_RANGE="402362")]
    assert env.run("add", "--env", "prod", "--excel-file", excel(tmp_path, rows), "--dry-run") == config.EXIT_INVALID_INPUT
    out = capsys.readouterr().out
    assert "ERROR [ADD-E12] row 2:" in out and "ERROR [ADD-E08] row 3:" in out
    assert "Blocking errors: 3" in out and "ADD-E08 x2" in out and "ADD-E12 x1" in out
    assert "Rows skipped" not in out


def test_add_warnings_are_listed_apart_with_their_code(tmp_path, capsys):
    env = Env()
    rows = [good_row("402360", PRODUCT_CATEGORY="DEBIT")]
    assert env.run("add", "--env", "prod", "--excel-file", excel(tmp_path, rows), "--dry-run") == 0
    out = capsys.readouterr().out
    assert "Warnings: 1" in out and "WARNING [ADD-W01] row 2:" in out and "Blocking errors" not in out


def test_unreadable_excel_reports_its_code(tmp_path, capsys):
    path = tmp_path / "broken.xlsx"
    path.write_text("not an excel file")
    assert Env().run("add", "--env", "prod", "--excel-file", str(path), "--dry-run") == config.EXIT_INVALID_INPUT
    assert "[ADD-E01]" in capsys.readouterr().err


def test_numeric_excel_cells_report_their_code(tmp_path, capsys):
    import openpyxl
    path = str(tmp_path / "numeric.xlsx")
    workbook = openpyxl.Workbook()
    workbook.active.append(["BIN", "ABI", "CIRCUIT", "LOW_RANGE", "HIGH_RANGE", "PRODUCT_CATEGORY"])
    workbook.active.append([402360, "07601", "VISA", "4023600000000000000", "4023609999999999999", "D"])
    workbook.save(path)
    assert Env().run("add", "--env", "prod", "--excel-file", path, "--dry-run") == config.EXIT_INVALID_INPUT
    assert "[ADD-E03]" in capsys.readouterr().err


def test_add_happy_path_backs_up_then_inserts(tmp_path, capsys):
    env = Env([ent("500000")])
    excel_path = excel(tmp_path, [good_row()])
    code = env.run("add", "--env", "prod", "--excel-file", excel_path, "--label", "Unicredit")
    assert code == 0 and ("402360", "402360") in env.table.rows
    (info,) = backup.list_backups(env.container, TABLE)
    assert info.operation == "add" and info.label == "Unicredit" and info.row_count == 1
    assert env.container.blobs[info.blob_name][1]["source_file"] == "in.xlsx"
    assert env.run("backups", "list", "--env", "prod") == 0
    output = capsys.readouterr().out
    assert "Source file" in output and "in.xlsx" in output
    assert "stprod" in env.prompts[0] and "prod" in env.prompts[0].lower()


def test_add_update_flag_uses_add_update_backup(tmp_path):
    env = Env([ent("402361", abi="07601")])
    env.run("add", "--env", "prod", "--excel-file", excel(tmp_path, [good_row()]), "--update", "--yes")
    assert backup.list_backups(env.container, TABLE)[0].operation == "add-update"
    assert ("402361", "402361") not in env.table.rows


def test_no_tty_and_no_yes_refuses(tmp_path):
    env = Env(tty=False)
    assert env.run("add", "--env", "prod", "--excel-file", excel(tmp_path, [good_row()])) == config.EXIT_ERROR
    assert env.table.rows == {} and env.container.blobs == {}


def test_declined_confirmation_exits_130(tmp_path):
    env = Env(answer=False)
    assert env.run("add", "--env", "prod", "--excel-file", excel(tmp_path, [good_row()])) == config.EXIT_ABORTED
    assert env.table.rows == {}


def test_migrate_end_to_end(tmp_path):
    csv_path = tmp_path / "m.csv"
    csv_path.write_text("BIN;ABI_FROM;ABI_TO\n402360;36081;07601\n", encoding="utf-8")
    env = Env([ent("402360")])
    assert env.run("migrate", "--env", "prod", str(csv_path), "--yes") == 0
    assert env.table.rows[("402360", "402360")]["ABI"] == "07601"
    info = backup.list_backups(env.container, TABLE)[0]
    assert info.operation == "migrate"
    assert env.container.blobs[info.blob_name][1]["source_file"] == "m.csv"


def test_migrate_bad_csv_exits_2(tmp_path):
    csv_path = tmp_path / "m.csv"
    csv_path.write_text("BIN;ABI_FROM\n1;2\n", encoding="utf-8")
    assert Env().run("migrate", "--env", "prod", str(csv_path), "--yes") == config.EXIT_INVALID_INPUT


def test_manual_backup_with_label():
    env = Env([ent("402360")])
    assert env.run("backup", "--env", "prod", "--label", "before release") == 0
    (info,) = backup.list_backups(env.container, TABLE)
    assert info.operation == "manual" and info.label == "before release"


def seed_backups(env):
    for stamp in [(2026, 12, 9, 10), (2026, 12, 10, 23), (2026, 12, 11, 8)]:
        backup.create_backup(env.table, env.container, TABLE, "manual", label="b%d" % stamp[2],
                             now=datetime(*stamp, tzinfo=timezone.utc))


def test_backups_list_filters_by_date(capsys):
    env = Env([ent("402360")])
    seed_backups(env)
    assert env.run("backups", "list", "--env", "prod", "--from", "2026-12-10", "--to", "2026-12-10") == 0
    out = capsys.readouterr().out
    assert "b10" in out and "b9" not in out and "b11" not in out


def test_restore_restores_the_chosen_backup_and_reminds_cache_refresh(capsys):
    env = Env([ent("402360")])
    seed_backups(env)                       # all three backups contain only 402360
    env.table.rows = {("999999", "999999"): ent("999999")}   # table drifted afterwards
    code = env.run("restore", "--env", "prod", "--backup", "20261209T100000Z_manual.csv", "--yes")
    out = capsys.readouterr().out
    assert code == 0
    assert "20261209T100000Z_manual.csv" in out and "cache-refresh" in out
    assert list(env.table.rows) == [("402360", "402360")]
    assert any(b.operation == "pre-restore" for b in backup.list_backups(env.container, TABLE))


def test_restore_dry_run_changes_nothing():
    env = Env([ent("402360")])
    seed_backups(env)
    env.table.rows = {}
    before = len(env.container.blobs)
    assert env.run("restore", "--env", "prod", "--backup", "20261209T100000Z_manual.csv", "--dry-run") == 0
    assert env.table.rows == {} and len(env.container.blobs) == before


def test_restore_of_tampered_blob_exits_1_and_keeps_table():
    env = Env([ent("402360")])
    seed_backups(env)
    name = TABLE + "/20261209T100000Z_manual.csv"
    data, meta = env.container.blobs[name]
    env.container.blobs[name] = (data.replace(b"36081", b"11111"), meta)
    env.table.rows = {("999999", "999999"): ent("999999")}
    assert env.run("restore", "--env", "prod", "--backup", name, "--yes") == config.EXIT_ERROR
    assert list(env.table.rows) == [("999999", "999999")]


def test_restore_unknown_backup_exits_1():
    assert Env().run("restore", "--env", "prod", "--backup", "nope.csv", "--yes") == config.EXIT_ERROR


def test_cache_refresh_needs_no_storage_credentials_and_calls_the_environment_url(capsys):
    calls = []

    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def opener(request, timeout=None):
        calls.append((request.get_method(), request.full_url, request.get_header("Ocp-apim-subscription-key")))
        return Response()

    prompts = []
    environ = {"AFM_CALCULATOR_SUBSCRIPTION_KEY": "SECRET"}   # no storage connection string at all
    code = cli.main(["cache-refresh", "--env", "uat"], environ=environ, confirm=lambda t: prompts.append(t) or True,
                    is_tty=lambda: True, http_opener=opener)
    assert code == 0
    assert calls == [("GET", "https://api.uat.platform.pagopa.it/afm/calculator-service/v1/configuration/cache/refresh",
                      "SECRET;product=afm-calculator")]
    assert "api.uat.platform.pagopa.it" in prompts[0] and "stprod" not in prompts[0]
    assert "SECRET" not in prompts[0] + capsys.readouterr().out


def test_cache_refresh_without_subscription_key_exits_1(capsys):
    assert Env().run("cache-refresh", "--env", "prod", "--yes") == config.EXIT_ERROR
    assert "AFM_CALCULATOR_SUBSCRIPTION_KEY" in capsys.readouterr().err


def test_restore_failure_after_the_backup_still_tells_where_the_way_back_is(capsys):
    env = Env([ent("402360")])
    seed_backups(env)
    env.table.rows = {("999999", "999999"): ent("999999")}
    env.table.fail_after_transactions = 0
    code = env.run("restore", "--env", "prod", "--backup", "20261209T100000Z_manual.csv", "--yes")
    captured = capsys.readouterr()
    assert code == config.EXIT_ERROR and "_pre-restore.csv" in captured.out + captured.err


def test_restore_requires_a_backup_and_no_longer_accepts_at():
    with pytest.raises(SystemExit) as no_backup:
        Env().run("restore", "--env", "prod", "--yes")
    assert no_backup.value.code == 2
    with pytest.raises(SystemExit) as with_at:
        Env().run("restore", "--env", "prod", "--at", "2026-12-10T12:00", "--yes")
    assert with_at.value.code == 2


def test_restore_of_a_backup_with_range_above_long_max_is_blocked_even_in_dry_run(capsys):
    env = Env([ent("402360", HIGH_RANGE="9300000000000000000")])
    seed_backups(env)
    env.table.rows = {("999999", "999999"): ent("999999")}
    before = dict(env.table.rows)
    for extra in (["--dry-run"], ["--yes"]):
        code = env.run("restore", "--env", "prod", "--backup", "20261209T100000Z_manual.csv", *extra)
        assert code == config.EXIT_INVALID_INPUT
    assert env.table.rows == before
    assert not any(b.operation == "pre-restore" for b in backup.list_backups(env.container, TABLE))


def test_missing_backup_container_stops_before_any_write(tmp_path, capsys):
    table = FakeTableClient([])

    def no_container(connection_string, name):
        raise backup.BackupError("Backup container %r does not exist in this storage account." % name)

    code = cli.main(["add", "--env", "uat", "--excel-file", excel(tmp_path, [good_row()]), "--yes"], environ=ENV,
                    table_factory=lambda cs, name: table, container_factory=no_container, is_tty=lambda: False)
    assert code == config.EXIT_ERROR
    assert "does not exist" in capsys.readouterr().err
    assert table.rows == {}   # nothing was written


def test_migrate_plan_prints_codes_for_errors_and_exits_2(tmp_path, capsys):
    csv_path = tmp_path / "m.csv"
    csv_path.write_text("BIN;ABI_FROM;ABI_TO\n40236x;36081;07601\n", encoding="utf-8")
    assert Env().run("migrate", "--env", "prod", str(csv_path), "--dry-run") == config.EXIT_INVALID_INPUT
    out = capsys.readouterr().out
    assert "ERROR [MIG-E04] row 2:" in out and "Summary: MIG-E04 x1" in out


def test_migrate_csv_problems_report_their_code_on_stderr(tmp_path, capsys):
    csv_path = tmp_path / "m.csv"
    csv_path.write_text("BIN;ABI_FROM\n1;2\n", encoding="utf-8")
    assert Env().run("migrate", "--env", "prod", str(csv_path), "--dry-run") == config.EXIT_INVALID_INPUT
    assert "[MIG-E02]" in capsys.readouterr().err
    assert Env().run("migrate", "--env", "prod", str(tmp_path / "missing.csv"), "--dry-run") == config.EXIT_INVALID_INPUT
    assert "[MIG-E01]" in capsys.readouterr().err


def test_restore_errors_report_their_code(capsys):
    assert Env().run("restore", "--env", "prod", "--backup", "nope.csv", "--yes") == config.EXIT_ERROR
    assert "[RST-E01]" in capsys.readouterr().err
    env = Env([ent("402360")])
    seed_backups(env)
    name = TABLE + "/20261209T100000Z_manual.csv"
    data, meta = env.container.blobs[name]
    env.container.blobs[name] = (data.replace(b"36081", b"11111"), meta)
    assert env.run("restore", "--env", "prod", "--backup", name, "--yes") == config.EXIT_ERROR
    assert "[RST-E02]" in capsys.readouterr().err


def test_restore_above_long_max_prints_its_code(capsys):
    env = Env([ent("402360", HIGH_RANGE="9300000000000000000")])
    seed_backups(env)
    assert env.run("restore", "--env", "prod", "--backup", "20261209T100000Z_manual.csv", "--dry-run") == config.EXIT_INVALID_INPUT
    out = capsys.readouterr().out
    assert "ERROR [RST-E04]" in out and "Blocking errors: 1" in out
