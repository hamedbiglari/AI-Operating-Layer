from app.ingestion.benchmark import evaluate
from app.ingestion.cdr import CanonicalDocument, Confidence, Element


def make_doc(*elements, confidence=None, unprocessed_pages=None):
    return CanonicalDocument(
        provider="fixture-provider",
        provider_version="1",
        elements=list(elements),
        confidence=confidence or Confidence(),
        unprocessed_pages=unprocessed_pages or [],
    ).finalize()


def test_evaluate_records_text_and_order_for_matching_blocks():
    doc = make_doc(
        Element("paragraph", None, 0, text="First sentence."),
        Element("paragraph", None, 1, text="Second sentence."),
    )

    result = evaluate(doc, {"blocks": [{"text": "First sentence."}, {"text": "Second sentence."}]}, name="sample")

    assert result.name == "sample"
    assert result.provider == "fixture-provider"
    assert result.metrics["text_cer"] == 0.0
    assert result.metrics["text_wer"] == 0.0
    assert result.metrics["information_loss"] == 0.0
    assert result.metrics["blocks_matched"] == "2/2"
    assert result.metrics["reading_order_tau"] == 1.0
    assert result.metrics["confidence_calibration"] is None


def test_evaluate_skips_non_body_elements_and_reports_textless_truth():
    doc = make_doc(
        Element("paragraph", None, 0, text="Visible body"),
        Element("header", None, 1, text="Ignored header"),
        Element("footer", None, 2, text="Ignored footer"),
        Element("page_number", None, 3, text="99"),
        Element("page_break", None, 4, text="break"),
        Element("link", None, 5, text="ignored link"),
    )

    result = evaluate(doc, {})

    assert result.metrics["text_cer"] is None
    assert result.metrics["text_wer"] is None
    assert result.metrics["information_loss"] is None
    assert result.metrics["blocks_matched"] == "0/0"
    assert result.metrics["reading_order_tau"] is None
    assert result.metrics["heading_f1"] is None
    assert result.metrics["table_cell_accuracy"] is None
    assert result.metrics["equation_recall"] is None
    assert result.metrics["caption_association"] is None
    assert result.metrics["provenance_completeness"] is None
    assert "no ground-truth text" in result.notes
    assert "not paginated: page/box provenance does not apply" in result.notes


def test_evaluate_scores_headings_with_no_extracted_heading_as_zero():
    doc = make_doc(Element("paragraph", None, 0, text="A title"))

    result = evaluate(doc, {"headings": ["A title"]})

    assert result.metrics["heading_f1"] == 0.0


def test_evaluate_scores_heading_f1_with_normalized_match_and_extra_heading():
    doc = make_doc(
        Element("title", None, 0, text="  Café  "),
        Element("heading", None, 1, text="Results"),
        Element("heading", None, 2, text="Extra"),
    )

    result = evaluate(doc, {"headings": ["café", "Missing"]})

    assert result.metrics["heading_f1"] == 0.4


def test_evaluate_counts_only_cells_at_matching_coordinates():
    doc = make_doc(
        Element("table", None, 0, attributes={"rows": [["Name", "Value"], ["A", "10"]]}),
    )

    result = evaluate(doc, {"tables": [[["Name", "Value"], ["A", "wrong"]]]})

    assert result.metrics["table_cell_accuracy"] == 0.75


def test_evaluate_returns_none_for_truth_table_with_no_cells():
    result = evaluate(make_doc(), {"tables": [[]]})

    assert result.metrics["table_cell_accuracy"] is None


def test_evaluate_checks_equations_in_text_or_latex_and_counts_recognition():
    doc = make_doc(
        Element("equation_display", None, 0, text="a + b = g", attributes={"recognised": True}),
        Element("equation_inline", None, 1, text="other", attributes={"latex": "x+y=z", "recognised": False}),
        Element("paragraph", None, 2, text="a + b = g"),
    )

    result = evaluate(doc, {"equations": ["a+b=g", "x + y = z", "missing"]})

    assert result.metrics["equation_recall"] == round(2 / 3, 4)
    assert result.metrics["equations_recognised_as_latex"] == 1


def test_evaluate_associates_captions_only_with_parent_of_expected_type():
    doc = make_doc(
        Element("table", None, 0, text="", block_id="table-1"),
        Element("figure", None, 1, text="", block_id="figure-1"),
        Element("caption", None, 2, text="Table 1: measurements", parent_block_id="table-1"),
        Element("caption", None, 3, text="Figure 1: diagram", parent_block_id="table-1"),
        Element("caption", None, 4, text="Table 2: orphan", parent_block_id="unknown"),
    )

    result = evaluate(doc, {"captions": {
        "Table 1: measurements": "table",
        "Figure 1: diagram": "figure",
        "Table 2: orphan": "table",
        "Missing caption": "table",
    }})

    assert result.metrics["caption_association"] == 0.25


def test_evaluate_reports_paginated_provenance_and_confidence_calibration():
    doc = make_doc(
        Element("paragraph", 1, 0, text="exact block", bbox=[0, 0, 10, 10], confidence=0.8),
        Element("paragraph", 1, 1, text="unmatched unrelated material", confidence=0.9),
        confidence=Confidence(text=0.8, layout=0.6),
        unprocessed_pages=[3],
    )

    result = evaluate(doc, {"blocks": [{"text": "exact block"}]})

    assert result.metrics["provenance_completeness"] == 0.5
    assert result.metrics["confidence_calibration"] == 0.2
    assert result.metrics["overall_confidence_stated"] == 0.6
    assert result.metrics["unprocessed_pages"] == [3]


def test_evaluate_counts_pages_without_boxes_in_provenance_denominator():
    doc = make_doc(
        Element("paragraph", 1, 0, text="one", bbox=None),
        Element("paragraph", 2, 1, text="two", bbox=[0, 0, 1, 1]),
    )

    result = evaluate(doc, {})

    assert result.metrics["provenance_completeness"] == 0.5
    assert result.metrics["confidence_calibration"] is None


def test_evaluate_ignores_unmatched_truth_blocks_when_scoring_reading_order():
    doc = make_doc(
        Element("paragraph", None, 0, text="First block"),
        Element("paragraph", None, 1, text="Second block"),
    )

    result = evaluate(doc, {"blocks": [
        {"text": "First block"},
        {"text": "No corresponding extracted text"},
        {"text": "Second block"},
    ]})

    assert result.metrics["blocks_matched"] == "2/3"
    assert result.metrics["reading_order_tau"] == 1.0


def test_evaluate_skips_empty_extracted_elements_during_block_matching():
    doc = make_doc(
        Element("paragraph", None, 0, text=""),
        Element("paragraph", None, 1, text="First non-empty body"),
        Element("paragraph", None, 2, text="Second non-empty body"),
    )

    result = evaluate(doc, {"blocks": [
        {"text": "First non-empty body"},
        {"text": "Second non-empty body"},
    ]})

    assert result.metrics["blocks_matched"] == "2/2"
    assert result.metrics["reading_order_tau"] == 1.0
