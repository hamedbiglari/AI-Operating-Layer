import pytest

from app.ingestion.cdr import guess_language


@pytest.mark.parametrize(
    "text,script,expected",
    [
        (None, "Arab", None),
        ("", "Arab", None),
        ("پ", None, None),
        ("پچژگیک", "Arab", "fa"),
        ("سلام", "Arab", None),
        ("ة", "Arab", "ar"),
        ("ي", "Arab", "ar"),
        ("ك", "Arab", "ar"),
        ("پة", "Arab", "fa"),
        ("hello", "Latn", None),
        ("שלום", "Hebr", None),
        ("привет", "Cyrl", None),
        ("پ", "Arabic", "fa"),
        ("ة", "Arabic", "ar"),
        ("پ", "Latn+Arab", None),
    ],
)
def test_guess_language_is_conservative_and_uses_script_prefix(text, script, expected):
    assert guess_language(text, script) == expected
