from binmgr import validation


def row(low, high):
    return {"LOW_RANGE": low, "HIGH_RANGE": high}


def levels(findings):
    return [(f.level, f.row) for f in findings]


def test_valid_row_has_no_findings():
    assert validation.check_range_columns([row("4023600000000000000", "4023609999999999999")], "LOW_RANGE", "HIGH_RANGE") == []


def test_header_only_has_no_findings():
    assert validation.check_range_columns([], "LOW_RANGE", "HIGH_RANGE") == []


def test_float_looking_excel_cell_is_an_error_naming_the_value():
    findings = validation.check_range_columns([row("402360.0", "4023609999999999999")], "LOW_RANGE", "HIGH_RANGE")
    assert levels(findings) == [("error", 2)]
    assert "402360.0" in findings[0].message


def test_scientific_notation_is_an_error():
    findings = validation.check_range_columns([row("4023600000000000000", "4.0236e+18")], "LOW_RANGE", "HIGH_RANGE")
    assert levels(findings) == [("error", 2)]


def test_range_longer_than_19_is_an_error():
    findings = validation.check_range_columns([row("40236000000000000000", "4023609999999999999")], "LOW_RANGE", "HIGH_RANGE")
    assert ("error", 2) in levels(findings)


def test_low_greater_than_high_is_an_error():
    findings = validation.check_range_columns([row("4023619999999999999", "4023609999999999999")], "LOW_RANGE", "HIGH_RANGE")
    assert levels(findings) == [("error", 2)]


def test_more_than_six_significant_digits_is_only_a_warning():
    findings = validation.check_range_columns([row("4018202080000000000", "4018202089999999999")], "LOW_RANGE", "HIGH_RANGE")
    assert {f.level for f in findings} == {"warning"}
    assert findings


def test_row_numbers_follow_spreadsheet_lines():
    rows = [row("4023600000000000000", "4023609999999999999"), row("x", "4023609999999999999")]
    findings = validation.check_range_columns(rows, "LOW_RANGE", "HIGH_RANGE")
    assert levels(findings) == [("error", 3)]


def test_require_columns():
    assert validation.require_columns(["BIN", "ABI"], ["BIN", "ABI"]) == []
    findings = validation.require_columns(["BIN"], ["BIN", "ABI", "CIRCUIT"])
    assert len(findings) == 1 and findings[0].level == "error"
    assert "ABI" in findings[0].message and "CIRCUIT" in findings[0].message


def test_value_above_long_max_is_an_error_because_the_calculator_parses_long():
    # IssuerRangeEntity maps LOW_RANGE/HIGH_RANGE to Long: one value above 9223372036854775807
    # would make the whole table unloadable for afm-calculator.
    findings = validation.check_range_columns([row("9300000000000000000", "9399999999999999999")], "LOW_RANGE", "HIGH_RANGE")
    assert [f.level for f in findings] == ["error", "error"] and "Long" in findings[0].message


def test_padded_high_range_above_long_max_is_an_error():
    # "92337" is padded with nines to 9233799999999999999 > Long.MAX
    findings = validation.check_range_columns([row("9223000000000000000", "92337")], "LOW_RANGE", "HIGH_RANGE")
    assert [f.level for f in findings] == ["error"]


def test_long_max_itself_is_accepted():
    findings = validation.check_range_columns([row("9223372036854775000", "9223372036854775807")], "LOW_RANGE", "HIGH_RANGE")
    assert not [f for f in findings if f.level == "error"]
