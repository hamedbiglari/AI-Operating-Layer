import pytest

from app.ingestion.cdr import CanonicalDocument
from app.ingestion.render import FORMATS, UnsupportedFormat, render


@pytest.fixture
def empty_document():
    return CanonicalDocument(provider="test", provider_version="1")


@pytest.mark.parametrize("fmt", FORMATS)
def test_render_supports_declared_formats(empty_document, fmt):
    result = render(empty_document, fmt)

    assert isinstance(result, str)
    assert result


@pytest.mark.parametrize(
    ("fmt", "reason"),
    [
        ("docx", "no DOCX writer"),
        ("pdf", "no PDF writer"),
    ],
)
def test_render_refuses_unavailable_formats(empty_document, fmt, reason):
    with pytest.raises(UnsupportedFormat, match=reason):
        render(empty_document, fmt)


def test_render_refuses_unknown_format_and_lists_available_formats(empty_document):
    with pytest.raises(UnsupportedFormat) as exc_info:
        render(empty_document, "csv")

    message = str(exc_info.value)
    assert "unknown format 'csv'" in message
    assert ", ".join(FORMATS) in message
