"""Regression tests for DOCX conversion through the normalization boundary."""

from pathlib import Path

import pytest

from app.ingestion.converter import ConversionStatus, MarkItDownConverter

FIXTURE = Path(__file__).parent / "fixtures" / "persian.docx"


@pytest.mark.skipif(not FIXTURE.exists(), reason="DOCX fixture not generated")
def test_docx_namespace_failure_falls_back_and_records_actual_converter(monkeypatch):
    import markitdown

    class NamespaceFailure:
        def __init__(self, **_kwargs):
            pass

        def convert(self, _path):
            raise ValueError("Could not find the body element: are you sure this is a docx file?")

    monkeypatch.setattr(markitdown, "MarkItDown", NamespaceFailure)
    result = MarkItDownConverter().convert(FIXTURE)

    assert result.status == ConversionStatus.SUCCEEDED
    assert result.converter_name == "mammoth"
    assert result.converter_version != "unknown"
    assert "ترنجبین" in result.markdown
    assert "Taranjabin" in result.markdown
    assert "۴۲" in result.markdown
    assert result.conversion_options["fallback"] == "mammoth_after_markitdown_docx_namespace_error"


def test_unrelated_docx_conversion_errors_remain_failed(monkeypatch):
    import markitdown

    class UnrelatedFailure:
        def __init__(self, **_kwargs):
            pass

        def convert(self, _path):
            raise RuntimeError("unrelated conversion failure")

    monkeypatch.setattr(markitdown, "MarkItDown", UnrelatedFailure)
    result = MarkItDownConverter().convert(FIXTURE)

    assert result.status == ConversionStatus.FAILED
    assert result.markdown is None
    assert result.converter_name == "markitdown"
