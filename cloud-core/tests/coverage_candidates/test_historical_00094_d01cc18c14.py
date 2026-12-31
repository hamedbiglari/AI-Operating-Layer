import pytest

from app.ingestion.cdr import detect_script


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (None, (None, None)),
        ("", (None, None)),
        ("1234 !? —", (None, None)),
        ("Hello, 123!", ("Latn", "ltr")),
        ("שלום", ("Hebr", "rtl")),
        ("مرحبا", ("Arab", "rtl")),
        ("Ελλάδα", ("Grek", "ltr")),
        ("Москва", ("Cyrl", "ltr")),
        ("中文", ("Hani", "ltr")),
        ("éclair", ("Latn", "ltr")),
        ("漢a", ("Hani+Latn", "ltr")),
        ("a漢", ("Latn+Hani", "ltr")),
        ("漢漢漢漢a", ("Hani+Latn", "ltr")),
        ("a" * 4 + "漢", ("Latn+Hani", "ltr")),
        ("𐐀", ("Other", "ltr")),
    ],
)
def test_detect_script_classifies_letters_and_dominance_threshold(text, expected):
    assert detect_script(text) == expected


def test_detect_script_ignores_nonletters_when_counting_mixed_scripts():
    assert detect_script("A1!?漢漢漢漢") == ("Hani+Latn", "ltr")


def test_detect_script_preserves_first_script_order_for_equal_counts():
    assert detect_script("漢A") == ("Hani+Latn", "ltr")
    assert detect_script("A漢") == ("Latn+Hani", "ltr")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("a漢漢漢漢漢漢漢漢漢", ("Hani", "ltr")),
        ("a漢漢漢", ("Hani+Latn", "ltr")),
        ("a漢漢漢漢", ("Hani+Latn", "ltr")),
        ("a漢漢漢漢漢", ("Hani", "ltr")),
        ("漢漢a漢漢", ("Hani+Latn", "ltr")),
        ("اa", ("Arab+Latn", "rtl")),
        ("aا", ("Latn+Arab", "ltr")),
        ("אa", ("Hebr+Latn", "rtl")),
        ("1!🙂", (None, None)),
    ],
)
def test_detect_script_mixed_share_and_direction(text, expected):
    assert detect_script(text) == expected
