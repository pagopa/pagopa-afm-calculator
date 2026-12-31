from binmgr import validation

LOW, HIGH = "LOW_RANGE", "HIGH_RANGE"


def row(low, high, **extra):
    return {"LOW_RANGE": low, "HIGH_RANGE": high, **extra}


def levels(findings):
    return [(f.level, f.row, f.code) for f in findings]


def test_valid_row_has_no_findings():
    assert validation.check_range_columns([row("4023600000000000000", "4023609999999999999")], LOW, HIGH) == []


def test_header_only_has_no_findings():
    assert validation.check_range_columns([], LOW, HIGH) == []


def test_float_looking_excel_cell_is_an_error_naming_the_value():
    findings = validation.check_range_columns([row("402360.0", "4023609999999999999")], LOW, HIGH)
    assert levels(findings) == [("error", 2, "ADD-E07")]
    assert "402360.0" in findings[0].message


def test_scientific_notation_is_an_error():
    findings = validation.check_range_columns([row("4023600000000000000", "4.0236e+18")], LOW, HIGH)
    assert levels(findings) == [("error", 2, "ADD-E07")]


def test_empty_range_is_an_error_that_says_it_is_empty():
    findings = validation.check_range_columns([row("", "4023609999999999999")], LOW, HIGH)
    assert levels(findings) == [("error", 2, "ADD-E07")] and "empty" in findings[0].message


def test_range_longer_than_19_is_an_error():
    findings = validation.check_range_columns([row("40236000000000000000", "4023609999999999999")], LOW, HIGH)
    assert levels(findings) == [("error", 2, "ADD-E08")]


def test_range_shorter_than_19_is_an_error_and_is_never_padded():
    findings = validation.check_range_columns([row("402360", "4023609999999999999")], LOW, HIGH)
    assert levels(findings) == [("error", 2, "ADD-E08")] and "402360" in findings[0].message


def test_low_greater_than_high_is_an_error():
    findings = validation.check_range_columns([row("4023619999999999999", "4023609999999999999")], LOW, HIGH)
    assert levels(findings) == [("error", 2, "ADD-E10")]


def test_row_numbers_follow_spreadsheet_lines():
    rows = [row("4023600000000000000", "4023609999999999999"), row("x", "4023609999999999999")]
    assert levels(validation.check_range_columns(rows, LOW, HIGH)) == [("error", 3, "ADD-E07")]


def test_rows_with_blank_key_column_are_ignored_without_shifting_row_numbers():
    rows = [row("", "", BIN=""), row("x", "4023609999999999999", BIN="402360")]
    assert levels(validation.check_range_columns(rows, LOW, HIGH, skip_if_empty="BIN")) == [("error", 3, "ADD-E07")]


def test_require_columns():
    assert validation.require_columns(["BIN", "ABI"], ["BIN", "ABI"]) == []
    findings = validation.require_columns(["BIN"], ["BIN", "ABI", "CIRCUIT"])
    assert len(findings) == 1 and findings[0].level == "error" and findings[0].code == "ADD-E02"
    assert "ABI" in findings[0].message and "CIRCUIT" in findings[0].message


def test_value_above_long_max_is_an_error_because_the_calculator_parses_long():
    # IssuerRangeEntity maps LOW_RANGE/HIGH_RANGE to Long: one value above 9223372036854775807
    # would make the whole table unloadable for afm-calculator.
    findings = validation.check_range_columns([row("9300000000000000000", "9399999999999999999")], LOW, HIGH)
    assert levels(findings) == [("error", 2, "ADD-E09"), ("error", 2, "ADD-E09")] and "Long" in findings[0].message


def test_one_above_long_max_is_an_error():
    findings = validation.check_range_columns([row("9223372036854775000", "9223372036854775808")], LOW, HIGH)
    assert levels(findings) == [("error", 2, "ADD-E09")]


def test_long_max_itself_is_accepted():
    assert validation.check_range_columns([row("9223372036854775000", "9223372036854775807")], LOW, HIGH) == []


def test_bin_must_be_digits_only():
    findings = validation.check_bin_columns([{"BIN": "40236x", "ABI": "07601"}])
    assert levels(findings) == [("error", 2, "ADD-E04")] and "40236x" in findings[0].message


def test_bin_longer_than_8_digits_is_an_error_and_8_is_fine():
    assert validation.check_bin_columns([{"BIN": "12345678", "ABI": "1"}]) == []
    findings = validation.check_bin_columns([{"BIN": "123456789", "ABI": "1"}])
    assert levels(findings) == [("error", 2, "ADD-E05")]


def test_empty_abi_is_an_error_and_blank_bin_rows_are_ignored():
    assert levels(validation.check_bin_columns([{"BIN": "402360", "ABI": " "}])) == [("error", 2, "ADD-E06")]
    assert validation.check_bin_columns([{"BIN": "", "ABI": ""}]) == []


def test_precision_ok_when_only_padding_follows_the_bin_digits():
    rows = [{"BIN": "402360", "LOW_RANGE": "4023600000000000000", "HIGH_RANGE": "4023609999999999999"},
            {"BIN": "370249", "LOW_RANGE": "3702490000000000000", "HIGH_RANGE": "3702499999999999999"}]
    assert validation.check_range_precision(rows) == []


def test_precision_error_for_each_column_that_is_more_precise_than_the_bin():
    rows = [{"BIN": "401820", "LOW_RANGE": "4018202080000000000", "HIGH_RANGE": "4018202089999999999"}]
    findings = validation.check_range_precision(rows)
    assert levels(findings) == [("error", 2, "ADD-E11"), ("error", 2, "ADD-E11")]
    assert "LOW_RANGE" in findings[0].message and "6" in findings[0].message


def test_precision_ignores_rows_with_invalid_bin_or_ranges():
    rows = [{"BIN": "40236x", "LOW_RANGE": "4023602080000000000", "HIGH_RANGE": "4023609999999999999"},
            {"BIN": "402360", "LOW_RANGE": "4023", "HIGH_RANGE": "4023609999999999999"},
            {"BIN": "123456789", "LOW_RANGE": "1234567890000000000", "HIGH_RANGE": "1234567899999999999"}]
    assert validation.check_range_precision(rows) == []
