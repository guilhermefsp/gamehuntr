from src.ean import normalize_ean


def test_ean13_padded_to_gtin14():
    assert normalize_ean("4006381333931") == "04006381333931"


def test_formats_of_same_item_compare_equal():
    # UPC-A 036000291452 == EAN-13 0036000291452
    assert normalize_ean("036000291452") == normalize_ean("0036000291452") == "00036000291452"


def test_strips_formatting_and_ints():
    assert normalize_ean("4 006381-333931") == "04006381333931"
    assert normalize_ean(4006381333931) == "04006381333931"


def test_ean8():
    assert normalize_ean("96385074") == "00000096385074"


def test_rejects_bad_check_digit_length_and_empty():
    assert normalize_ean("4006381333932") is None
    assert normalize_ean("12345") is None
    assert normalize_ean("") is None
    assert normalize_ean(None) is None
    assert normalize_ean("00000000000000") is None
