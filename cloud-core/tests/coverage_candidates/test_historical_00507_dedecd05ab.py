import pytest

from app.ingestion.cdr import normalize_text


@pytest.mark.parametrize("value", [None])
def test_normalize_text_preserves_none(value):
    """Absent source text stays absent instead of becoming an empty string."""
    assert normalize_text(value) is None
