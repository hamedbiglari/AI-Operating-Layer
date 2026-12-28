import pytest

from app.ingestion.providers.mathpix import normalize_lines_json


@pytest.mark.parametrize("payload", [None, [], "pages", {"pages": None}, {"pages": {"page": 1}}])
def test_missing_or_non_list_pages_is_flagged(payload):
    doc = normalize_lines_json(payload)

    assert doc.provider == "mathpix"
    assert doc.elements == []
    assert "provider_output_unrecognised" in doc.review_reasons
    assert any("no `pages` list" in warning for warning in doc.warnings)


def test_empty_pages_and_pages_without_lines_are_reviewed_as_no_text():
    doc = normalize_lines_json({"pages": [{"page": 4, "page_width": 600}, {}]})

    assert [page.number for page in doc.pages] == [4, 2]
    assert doc.pages[0].width == 600
    assert doc.page_count == 2
    assert doc.elements == []
    assert "no_text_extracted" in doc.review_reasons


def test_page_lines_normalize_types_text_geometry_confidence_and_metadata():
    doc = normalize_lines_json(
        {
            "pages": [
                {
                    "page": 3,
                    "page_width": 612,
                    "page_height": 792,
                    "lines": [
                        {"type": "TEXT", "text": r"Value \(x+1\)", "confidence": 0.8,
                         "region": {"top_left_x": 2, "top_left_y": 5, "width": 8, "height": 4},
                         "id": "txt", "parent_id": "group", "column": 1, "custom": "kept"},
                        {"type": "math", "text": r"\[ a \tag{7} \]", "confidence_rate": 0.9},
                        {"type": "table", "text": "tabular", "confidence": 0.7},
                        {"type": "figure", "confidence": 0.6},
                        {"type": "text", "text": "handwritten", "is_handwritten": True},
                        None,
                        42,
                    ],
                }
            ]
        },
        provider_version="fixture-version",
    )

    assert doc.provider_version == "fixture-version"
    assert doc.page_count == 1
    assert (doc.pages[0].number, doc.pages[0].width, doc.pages[0].height) == (3, 612, 792)
    assert [element.reading_order for element in doc.elements] == [0, 1, 2, 3, 4]
    text, equation, table, figure, handwritten = doc.elements
    assert text.element_type == "paragraph"
    assert text.text == r"Value \(x+1\)"
    assert text.attributes["inline_math"] == ["x+1"]
    assert text.bbox == [2.0, 5.0, 10.0, 9.0]
    assert text.block_id == "txt" and text.parent_block_id == "group"
    assert text.attributes["provider_raw"] == {"custom": "kept"}
    assert equation.element_type == "equation_display"
    assert equation.attributes["latex"] == r"a \tag{7}"
    assert equation.attributes["equation_number"] == "7"
    assert equation.confidence == 0.9
    assert table.element_type == "table"
    assert table.attributes["strategy"] == "mathpix"
    assert table.attributes["source_markup"] == "tabular"
    assert figure.element_type == "figure" and figure.attributes["interpreted"] is False
    assert handwritten.attributes["is_handwritten"] is True
    assert doc.confidence.text == 0.8
    assert doc.confidence.equation == 0.9
    assert doc.confidence.table == 0.7
    assert doc.confidence.figure == 0.6
    assert doc.warnings == ["1 handwritten line(s); recognition of handwriting is less certain"]


def test_polygon_bbox_and_unknown_type_are_preserved():
    doc = normalize_lines_json(
        {"pages": [{"lines": [
            {"type": "spaceship", "text": "odd", "cnt": [[8, 9], [2, 5], [6, 12]],
             "extra": True},
            {"text": "no geometry", "cnt": []},
        ]}]}
    )

    unknown, plain = doc.elements
    assert unknown.element_type == "unclassified"
    assert unknown.attributes["original_type"] == "spaceship"
    assert unknown.attributes["provider_raw"] == {"extra": True}
    assert unknown.bbox == [2.0, 5.0, 8.0, 12.0]
    assert plain.bbox is None
    assert plain.block_id == "p1-l1"


def test_pages_with_null_or_falsy_lines_produce_pages_without_elements():
    doc = normalize_lines_json({"pages": [{"lines": None}, {"lines": []}]})

    assert [page.number for page in doc.pages] == [1, 2]
    assert doc.elements == []
    assert "no_text_extracted" in doc.review_reasons


@pytest.mark.parametrize("lines", ["not-a-line-list", {"text": "not iterated"}])
def test_iterable_lines_containing_non_dict_entries_are_skipped(lines):
    doc = normalize_lines_json({"pages": [{"lines": lines}]})

    assert doc.elements == []
    assert "no_text_extracted" in doc.review_reasons


def test_non_iterable_truthy_lines_value_raises_type_error():
    with pytest.raises(TypeError):
        normalize_lines_json({"pages": [{"lines": 7}]})


def test_non_dict_page_is_not_supported_by_normalizer():
    with pytest.raises(AttributeError):
        normalize_lines_json({"pages": [None, {"page": 9, "lines": [{"text": "kept"}]}]})


def test_non_string_text_and_false_handwriting_do_not_add_text_or_handwriting_warning():
    doc = normalize_lines_json({"pages": [{"lines": [
        {"text": 123, "is_handwritten": False, "confidence": 0.5},
    ]}]})

    assert len(doc.elements) == 1
    assert doc.elements[0].text is None
    assert doc.elements[0].attributes.get("is_handwritten") is False
    assert doc.warnings == []


def test_missing_confidence_is_averaged_as_zero_for_equation_and_table():
    doc = normalize_lines_json({"pages": [{"lines": [
        {"type": "math", "text": "x"},
        {"type": "table", "text": "grid", "confidence_rate": 0.6},
        {"type": "figure"},
    ]}]})

    assert doc.confidence.equation == 0.0
    assert doc.confidence.table == 0.6
    assert doc.confidence.figure == 0.0


def test_all_falsy_type_defaults_to_text_and_unknown_type_is_retained():
    doc = normalize_lines_json({"pages": [{"lines": [
        {"type": "", "text": "ordinary", "id": "line-a"},
        {"type": "alien", "text": "unknown"},
    ]}]})

    ordinary, unknown = doc.elements
    assert ordinary.element_type == "paragraph"
    assert ordinary.attributes["provider_type"] == "text"
    assert ordinary.block_id == "line-a"
    assert unknown.element_type == "unclassified"
    assert unknown.attributes["provider_type"] == "alien"
    assert unknown.attributes["original_type"] == "alien"


def test_equation_without_delimiters_or_tag_keeps_plain_latex():
    doc = normalize_lines_json({"pages": [{"lines": [
        {"type": "math", "text": "x^2", "confidence": 0.8},
    ]}]})

    equation = doc.elements[0]
    assert equation.element_type == "equation_display"
    assert equation.attributes["latex"] == "x^2"
    assert equation.attributes["recognised"] is True
    assert "equation_number" not in equation.attributes
    assert doc.confidence.equation == 0.8
    assert doc.confidence.text is None


def test_equation_without_text_falls_through_to_text_confidence():
    doc = normalize_lines_json({"pages": [{"lines": [
        {"type": "math", "confidence": 0.9},
    ]}]})

    assert len(doc.elements) == 1
    assert doc.elements[0].text is None
    assert doc.confidence.equation is None
    assert doc.confidence.text == 0.9
    assert "no_text_extracted" not in doc.review_reasons
