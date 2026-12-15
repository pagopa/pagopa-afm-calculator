from binmgr import model


def test_pad_bin_right_pads_with_zeros():
    assert model.pad_bin("402360") == "4023600000000000000"


def test_pad_low_and_high():
    assert model.pad_low("4023") == "4023" + "0" * 15
    assert model.pad_high("4023") == "4023" + "9" * 15


def test_columns_more_precise_than_bin():
    more_precise = model.columns_more_precise_than_bin
    assert more_precise("402360", "4023600000000000000", "4023609999999999999") == []
    assert more_precise("370249", "3702490000000000000", "3702499999999999999") == []   # BIN ends with 0 / 9
    assert more_precise("370000", "3700000000000000000", "3702459999999999999") == []   # wider than the BIN
    assert more_precise("401820", "4018202080000000000", "4018202089999999999") == ["LOW_RANGE", "HIGH_RANGE"]
    assert more_precise("401820", "4018200000000000000", "4018209999999999990") == ["HIGH_RANGE"]
    assert more_precise("40182021", "4018202100000000000", "4018202199999999999") == []  # 8-digit BIN: 8 digits are fine
    assert more_precise("40182021", "4018202108000000000", "4018202199999999999") == ["LOW_RANGE"]


def test_normalize_entity_keeps_empty_keys_and_fills_schema_columns():
    result = model.normalize_entity({"PartitionKey": "1", "RowKey": "", "X": 5, "odata.etag": "e", "Timestamp": "t"})
    assert result["RowKey"] == ""
    assert result["X"] == "5"
    assert "odata.etag" not in result and "Timestamp" not in result
    for column in model.SCHEMA_COLUMNS:
        assert result[column] == ""
    assert all(isinstance(v, str) for v in result.values())


def test_normalize_entity_keeps_existing_values():
    result = model.normalize_entity({"PartitionKey": "1", "RowKey": "1", "ABI": "01030"})
    assert result["ABI"] == "01030"


def test_range_contains_uses_string_comparison():
    entity = {"LOW_RANGE": "4023600000000000000", "HIGH_RANGE": "4023609999999999999"}
    assert model.range_contains(entity, "4023600000000000000")
    assert not model.range_contains(entity, "4023610000000000000")


def test_entity_key():
    assert model.entity_key({"PartitionKey": "a", "RowKey": "b"}) == ("a", "b")


def test_range_contains_is_numeric_like_the_java_calculator():
    # afm-calculator parses LOW/HIGH and the padded BIN as long. A short range "9" is the number 9,
    # which a string comparison would wrongly place after "5000000000000000000".
    entity = {"LOW_RANGE": "9", "HIGH_RANGE": "5000000000000000000"}
    assert model.range_contains(entity, "4023600000000000000")


def test_range_contains_ignores_leading_zeros_numerically():
    entity = {"LOW_RANGE": "0402360000000000000", "HIGH_RANGE": "0402369999999999999"}
    assert model.range_contains(entity, model.pad_bin("040236"))


def test_range_contains_never_crashes_on_unparseable_ranges():
    assert not model.range_contains({"LOW_RANGE": "", "HIGH_RANGE": "x"}, "4023600000000000000")
    assert not model.range_contains({}, "4023600000000000000")


def test_fits_in_long():
    assert model.fits_in_long("9223372036854775807")
    assert not model.fits_in_long("9223372036854775808")
    assert model.fits_in_long("0000000000000000001")


def test_ranges_overlap_is_numeric():
    a = {"LOW_RANGE": "9", "HIGH_RANGE": "5000000000000000000"}
    b = {"LOW_RANGE": "4023600000000000000", "HIGH_RANGE": "4023609999999999999"}
    assert model.ranges_overlap(a, b)
    assert not model.ranges_overlap({"LOW_RANGE": "1", "HIGH_RANGE": "2"}, {"LOW_RANGE": "3", "HIGH_RANGE": "4"})
