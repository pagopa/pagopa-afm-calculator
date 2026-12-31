"""The check codes shown in the plans are the ones documented in the README."""
from pathlib import Path

from binmgr import add, checks, migrate, restore

README = Path(__file__).resolve().parents[1] / "README.md"


def test_every_check_code_is_documented_in_the_readme():
    text = README.read_text(encoding="utf-8")
    missing = [code for code in checks.ALL_CHECKS if code not in text]
    assert not missing, "codes missing from scripts/README.md: %s" % missing


def test_codes_match_their_command_and_level():
    for prefix, catalogue in (("ADD", checks.ADD_CHECKS), ("MIG", checks.MIGRATE_CHECKS), ("RST", checks.RESTORE_CHECKS)):
        assert catalogue
        for code, check in catalogue.items():
            assert code.startswith("%s-%s" % (prefix, "E" if check.blocking else "W"))
            assert check.description
    assert len(checks.ALL_CHECKS) == len(checks.ADD_CHECKS) + len(checks.MIGRATE_CHECKS) + len(checks.RESTORE_CHECKS)


def test_every_code_the_add_plan_can_emit_is_registered():
    plan = add.plan_add([
        {"BIN": "40236x", "ABI": "", "CIRCUIT": "", "LOW_RANGE": "1", "HIGH_RANGE": "x", "PRODUCT_CATEGORY": "?"}], [])
    assert {f.code for f in plan.findings} <= set(checks.ADD_CHECKS)


def test_every_code_the_migrate_plan_can_emit_is_registered():
    rows = [{"BIN": "40236x", "ABI_FROM": "1", "ABI_TO": "2"}, {"BIN": "1", "ABI_FROM": "", "ABI_TO": "2"}]
    plan = migrate.plan_migrate(rows, [])
    assert plan.findings and {f.code for f in plan.findings} <= set(checks.MIGRATE_CHECKS)


def test_every_code_the_restore_checks_can_emit_is_registered():
    row = {"PartitionKey": "401820", "RowKey": "1", "LOW_RANGE": "4018202080000000000", "HIGH_RANGE": "9300000000000000000"}
    findings = restore.check_long_limit([row]) + restore.summarize_warnings([row])
    assert findings and {f.code for f in findings} <= set(checks.RESTORE_CHECKS)
