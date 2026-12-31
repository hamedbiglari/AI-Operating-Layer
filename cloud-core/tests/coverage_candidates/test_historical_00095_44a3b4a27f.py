import base64
from pathlib import Path

import pytest

from app.ingestion import orchestrator
from app.ingestion.cdr import CanonicalDocument, Confidence, Element
from app.ingestion.providers.base import (
    Availability,
    DocumentExtractionProvider,
    ProviderCapabilities,
    ProviderFailed,
    ProviderUnavailable,
)


class FakeProvider(DocumentExtractionProvider):
    capabilities = ProviderCapabilities(formats=(".pdf",))

    def __init__(self, *, available=True, result=None, error=None, version="test-1"):
        self._available = available
        self.result = result
        self.error = error
        self._version = version
        self.extract_calls = 0

    @property
    def version(self):
        return self._version

    def availability(self):
        return Availability(self._available, None if self._available else "not configured")

    def extract(self, path, *, options=None):
        self.extract_calls += 1
        if self.error:
            raise self.error
        return self.result


class ImageProvider(FakeProvider):
    capabilities = ProviderCapabilities(formats=(".png",))


def document(provider, text="A consistent result", *, confidence=None, unprocessed_pages=None):
    return CanonicalDocument(
        provider=provider,
        provider_version="1",
        elements=[Element("paragraph", 1, 0, text=text)],
        confidence=Confidence(text=confidence),
        unprocessed_pages=list(unprocessed_pages or []),
    ).finalize()


def pdf_path(tmp_path):
    path = tmp_path / "input.pdf"
    path.write_bytes(b"%PDF-1.4")
    return path


def png_path(tmp_path):
    path = tmp_path / "scan.png"
    path.write_bytes(
        base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        )
    )
    return path


def test_unknown_or_unsupported_providers_are_handled_as_configuration_contract(tmp_path):
    unsupported = FakeProvider()
    unsupported.capabilities = ProviderCapabilities(formats=(".docx",))

    outcome = orchestrator.run(
        pdf_path(tmp_path),
        providers={"unsupported": unsupported},
        order=["missing", "unsupported"],
    )

    assert [(candidate.provider, candidate.status) for candidate in outcome.candidates] == [
        ("missing", "skipped")
    ]
    assert outcome.candidates[0].reason == "unknown provider name in configuration"
    assert unsupported.extract_calls == 0
    assert outcome.selected is None
    assert outcome.review_reasons == ["no_provider_succeeded"]
    assert outcome.processing_state == "failed"


def test_unavailable_provider_is_recorded_without_calling_extract(tmp_path):
    unavailable = FakeProvider(available=False)

    outcome = orchestrator.run(pdf_path(tmp_path), providers={"offline": unavailable}, order=["offline"])

    assert [(c.status, c.reason) for c in outcome.candidates] == [("skipped", "not configured")]
    assert unavailable.extract_calls == 0
    assert outcome.selected is None
    assert outcome.processing_state == "failed"


@pytest.mark.parametrize(
    "error,expected_status,expected_reason,expected_retryable",
    [
        (ProviderUnavailable("service not configured"), "skipped", "service not configured", False),
        (ProviderFailed("transient outage", retryable=True), "failed", "transient outage", True),
        (RuntimeError("provider bug"), "failed", "RuntimeError: provider bug", False),
    ],
)
def test_provider_exceptions_are_recorded_and_fallback_continues(
    tmp_path, error, expected_status, expected_reason, expected_retryable
):
    fallback = FakeProvider(result=document("fallback"))
    first = FakeProvider(error=error)

    outcome = orchestrator.run(
        pdf_path(tmp_path),
        providers={"first": first, "fallback": fallback},
        order=["first", "fallback"],
    )

    assert [(candidate.provider, candidate.status) for candidate in outcome.candidates] == [
        ("first", expected_status),
        ("fallback", "succeeded"),
    ]
    assert outcome.candidates[0].reason == expected_reason
    assert outcome.candidates[0].retryable is expected_retryable
    assert outcome.selected.provider == "fallback"
    assert outcome.processing_state == "processed"


def test_candidate_reason_for_provider_failure_is_capped(tmp_path):
    provider = FakeProvider(error=ProviderFailed("x" * 700, retryable=False))

    outcome = orchestrator.run(pdf_path(tmp_path), providers={"p": provider}, order=["p"])

    assert outcome.candidates[0].status == "failed"
    assert len(outcome.candidates[0].reason) == 500
    assert outcome.selected is None
    assert "no_provider_succeeded" in outcome.review_reasons


def test_exhaustive_mode_retains_candidates_and_selects_best_without_merging(tmp_path):
    first_doc = document("first", text="first reading", confidence=0.6)
    second_doc = document("second", text="second, more confident reading", confidence=0.95)
    first = FakeProvider(result=first_doc)
    second = FakeProvider(result=second_doc)

    outcome = orchestrator.run(
        pdf_path(tmp_path),
        providers={"first": first, "second": second},
        order=["first", "second"],
        min_confidence=0.5,
        exhaustive=True,
    )

    assert [candidate.status for candidate in outcome.candidates] == ["succeeded", "succeeded"]
    assert first.extract_calls == second.extract_calls == 1
    assert outcome.selected.provider == "second"
    assert outcome.selected.document is second_doc
    assert outcome.selected.document.text_content() == "second, more confident reading"
    assert "providers_disagree" in outcome.review_reasons
    assert outcome.processing_state == "needs_review"


def test_multiple_disagreeing_providers_flag_review_reason_once(tmp_path):
    first = FakeProvider(result=document("first", text="alpha", confidence=0.9))
    second = FakeProvider(result=document("second", text="beta", confidence=0.9))
    third = FakeProvider(result=document("third", text="gamma", confidence=0.9))

    outcome = orchestrator.run(
        pdf_path(tmp_path),
        providers={"first": first, "second": second, "third": third},
        order=["first", "second", "third"],
        min_confidence=0.5,
        exhaustive=True,
    )

    assert [candidate.status for candidate in outcome.candidates] == [
        "succeeded",
        "succeeded",
        "succeeded",
    ]
    assert outcome.review_reasons.count("providers_disagree") == 1
    assert outcome.processing_state == "needs_review"


def test_non_exhaustive_mode_stops_after_good_enough_document(tmp_path):
    first = FakeProvider(result=document("first", confidence=0.8))
    later = FakeProvider(result=document("later", confidence=1.0))

    outcome = orchestrator.run(
        pdf_path(tmp_path),
        providers={"first": first, "later": later},
        order=["first", "later"],
        min_confidence=0.5,
    )

    assert [candidate.provider for candidate in outcome.candidates] == ["first"]
    assert first.extract_calls == 1
    assert later.extract_calls == 0
    assert outcome.selected.provider == "first"
    assert outcome.processing_state == "processed"


def test_partial_document_continues_fallback_and_selects_complete_result(tmp_path):
    partial_doc = document(
        "partial",
        text="same content",
        confidence=0.9,
        unprocessed_pages=[2],
    )
    partial_doc.review_reasons.append("provider_needs_review")
    complete_doc = document("complete", text="same content", confidence=0.8)
    first = FakeProvider(result=partial_doc)
    second = FakeProvider(result=complete_doc)

    outcome = orchestrator.run(
        pdf_path(tmp_path),
        providers={"first": first, "second": second},
        order=["first", "second"],
        min_confidence=0.5,
    )

    assert [candidate.provider for candidate in outcome.candidates] == ["first", "second"]
    assert second.extract_calls == 1
    assert outcome.selected.provider == "second"
    assert outcome.selected.document is complete_doc
    assert outcome.selected.document.provider == "complete"
    assert "provider_needs_review" not in outcome.review_reasons
    assert "providers_disagree" not in outcome.review_reasons
    assert outcome.processing_state == "processed"


def test_low_confidence_and_empty_extraction_are_flagged(tmp_path):
    low = document("low", text="low confidence", confidence=0.2)
    empty = CanonicalDocument(provider="empty", provider_version="1").finalize()

    outcome = orchestrator.run(
        pdf_path(tmp_path),
        providers={"low": FakeProvider(result=low)},
        order=["low"],
        min_confidence=0.5,
    )
    empty_outcome = orchestrator.run(
        pdf_path(tmp_path),
        providers={"empty": FakeProvider(result=empty)},
        order=["empty"],
        min_confidence=0.5,
    )

    assert outcome.selected.provider == "low"
    assert "low_extraction_confidence" in outcome.review_reasons
    assert outcome.processing_state == "needs_review"
    assert empty_outcome.selected.provider == "empty"
    assert "no_content_extracted" in empty_outcome.review_reasons
    assert empty_outcome.processing_state == "needs_review"


def test_unreadable_image_is_recorded_by_inventory_fallback(tmp_path):
    unavailable = ImageProvider(available=False)

    outcome = orchestrator.run(
        png_path(tmp_path),
        providers={"offline": unavailable},
        order=["offline"],
    )

    assert [(candidate.provider, candidate.status) for candidate in outcome.candidates] == [
        ("offline", "skipped"),
        ("inventory", "succeeded"),
    ]
    assert outcome.candidates[0].reason == "not configured"
    assert outcome.candidates[1].reason == (
        "no text-reading provider available; image recorded only"
    )
    assert outcome.selected is not None
    assert outcome.selected.provider == "inventory"
    assert outcome.selected.document is not None
    assert outcome.selected.document.provider == "inventory"


def test_image_inventory_unavailable_falls_through_to_no_provider_succeeded(tmp_path):
    missing_image = tmp_path / "missing-scan.png"
    unavailable = ImageProvider(available=False)

    outcome = orchestrator.run(
        missing_image,
        providers={"offline": unavailable},
        order=["offline"],
    )

    assert [(candidate.provider, candidate.status) for candidate in outcome.candidates] == [
        ("offline", "skipped")
    ]
    assert outcome.selected is None
    assert outcome.review_reasons == ["no_provider_succeeded"]
    assert outcome.processing_state == "failed"
