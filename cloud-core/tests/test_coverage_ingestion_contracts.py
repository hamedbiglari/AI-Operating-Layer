"""Regression tests for ingestion and publication verification boundaries."""
import pytest

from app.ingestion.providers.vision import VisionInterpretationProvider
from app.services.chunking import chunk_text
from app.integrations.publication_integrity.base import VerificationQuery


@pytest.mark.parametrize("field,value", [
    ("doi", "10.1000/example"),
    ("pmid", "123456"),
    ("pmcid", "PMC123456"),
])
def test_publication_identifier_can_resolve_without_title(field, value):
    assert VerificationQuery(**{field: value}).has_identifier() is True


def test_bibliographic_metadata_is_not_a_persistent_identifier():
    query = VerificationQuery(title="Example study", authors=("A. Author",),
                              journal="Example Journal", publication_date="2026")
    assert query.has_identifier() is False


def test_chunking_without_overlap_preserves_sentence_boundaries():
    assert chunk_text("Alpha. Beta. Gamma.", target_chars=7, overlap_chars=0) == [
        "Alpha.", "Beta.", "Gamma."
    ]


def test_chunking_preserves_oversized_indivisible_unit():
    assert chunk_text("indivisible", target_chars=4, overlap_chars=0) == [
        "indivisible"
    ]


def test_chunking_recognizes_persian_question_boundary():
    assert chunk_text("چرا؟ بله.", target_chars=4, overlap_chars=0) == [
        "چرا؟", "بله."
    ]


def test_vision_reports_unavailable_and_refuses_to_return_an_interpretation():
    provider = VisionInterpretationProvider()
    availability = provider.availability()

    assert availability.available is False
    assert "text-only" in availability.reason
    with pytest.raises(NotImplementedError, match="vision interpretation is not built"):
        provider.interpret_figure(b"uninterpreted figure", caption="Example figure")
