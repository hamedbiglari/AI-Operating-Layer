from __future__ import annotations

import pytest

from app.ingestion import render
from app.ingestion.cdr import CanonicalDocument, Element


def _document(*elements: Element, unprocessed_pages: list[int] | None = None) -> CanonicalDocument:
    return CanonicalDocument(
        provider="unit-test",
        provider_version="1",
        elements=list(elements),
        unprocessed_pages=unprocessed_pages or [],
    ).finalize()


@pytest.mark.parametrize(
    ("element", "expected"),
    [
        (Element("paragraph", 1, 0, text="  normalized source  ", normalized_text="  normalized form  "), "normalized form"),
        (Element("paragraph", 1, 0, text="  source fallback  "), "source fallback"),
        (Element("heading", 1, 0, text="Overview", level=5), "###### Overview"),
        (Element("list_item", 1, 0, text="2. second"), "2. second"),
        (Element("list_item", 1, 0, text="item"), "- item"),
    ],
)
def test_markdown_renders_text_and_heading_or_list_rules(element: Element, expected: str) -> None:
    assert expected in render.to_markdown(_document(element))


def test_markdown_renders_unrecognised_equation_as_printed_text() -> None:
    equation = Element("equation_display", 1, 0, text="x = 2", attributes={"equation_number": "4"})

    markdown = render.to_markdown(_document(equation))

    assert "> *Equation (not recognised — text as printed, no. 4):* `x = 2`" in markdown
    assert "$$" not in markdown


def test_markdown_renders_captioned_and_uncaptioned_figures_and_ocr() -> None:
    figure = Element("figure", 2, 0, block_id="fig-a")
    caption = Element("caption", 2, 1, text="Figure A", parent_block_id="fig-a")
    uncaptioned = Element("figure", None, 2, block_id="fig-b")
    ocr_figure = Element(
        "figure", 3, 3, block_id="fig-c",
        attributes={"ocr_text": "Sign text", "ocr_engine": "fixture-engine"},
    )

    markdown = render.to_markdown(_document(figure, caption, uncaptioned, ocr_figure))

    assert "![Figure A](#fig-a)" in markdown
    assert "Figure A" not in markdown.replace("![Figure A](#fig-a)", "")
    assert "![Figure (no page)](#fig-b)" in markdown
    assert "Figure present (no page); not interpreted" in markdown
    assert "*[Image OCR — page 3, engine fixture-engine]*" in markdown
    assert "Sign text" in markdown and "*[End OCR]*" in markdown


def test_markdown_renders_reference_fallback_footnote_and_transcript() -> None:
    elements = [
        Element("reference", 1, 0, text="Ref fallback"),
        Element("reference", 1, 1, text="Ignored", attributes={"references": ["Ref A", "Ref B"]}),
        Element("footnote", 1, 2, text="Footnote text"),
        Element("transcript_segment", None, 3, text="Hello", attributes={"start_ms": 10, "end_ms": 25}),
    ]

    markdown = render.to_markdown(_document(*elements))

    assert "Ref fallback" in markdown and "Ref A" in markdown and "Ref B" in markdown
    assert "Ignored" not in markdown
    assert "> Footnote text" in markdown
    assert "[10–25 ms] Hello" in markdown


def test_markdown_reports_omitted_furniture_and_unprocessed_pages() -> None:
    elements = [
        Element("header", 1, 0, text="Running head"),
        Element("footer", 1, 1, text="Footer"),
        Element("page_number", 1, 2, text="1"),
        Element("page_break", 1, 3),
        Element("link", 1, 4, text="linked text"),
        Element("paragraph", 1, 5, text="Body"),
    ]

    markdown = render.to_markdown(_document(*elements, unprocessed_pages=[2, 4]))

    assert markdown.startswith("Body\n\n")
    assert "<!-- 4 running header/footer/page-number element(s) are omitted" in markdown
    assert "> **Pages not processed:** 2, 4." in markdown
    assert "Running head" not in markdown and "linked text" not in markdown


def test_caption_is_inline_only_when_its_parent_is_in_rendered_body() -> None:
    child_caption = Element("caption", 1, 0, text="Table caption", parent_block_id="table-a")
    parent_table = Element(
        "table", 1, 1, block_id="table-a", attributes={"rows": [["A"], ["value"]]}
    )
    unrelated_caption = Element("caption", 1, 2, text="Standalone caption", parent_block_id="missing")

    markdown = render.to_markdown(_document(child_caption, parent_table, unrelated_caption))

    assert "**Table caption**" in markdown
    assert markdown.count("Table caption") == 1
    assert "Standalone caption" in markdown
    assert "| A |\n| --- |\n| value |" in markdown


def test_empty_or_whitespace_text_is_not_rendered() -> None:
    document = _document(
        Element("paragraph", 1, 0, text="   "),
        Element("paragraph", 1, 1, text="Visible"),
    )

    markdown = render.to_markdown(document)

    assert "Visible" in markdown
    assert "   " not in markdown


def test_empty_renderable_body_returns_empty_markdown() -> None:
    # The renderer appends a newline even when every body element is omitted.
    document = _document(Element("link", 1, 0, text="omitted link"))

    assert render.to_markdown(document) == "\n"


def test_empty_equation_uses_printed_text_fallback() -> None:
    equation = Element("equation_display", 1, 0, text="   ")

    markdown = render.to_markdown(_document(equation))

    # The equation branch emits its explanatory quote even when the trimmed text is empty.
    assert "Equation (not recognised — text as printed" in markdown
    assert "> *Equation (not recognised — text as printed):* ``" in markdown
    assert "$$" not in markdown


def test_markdown_handles_table_without_rows() -> None:
    # The table helper emits an empty string for absent rows; the renderer then filters it out.
    table = Element("table", 1, 0, block_id="empty-table", attributes={"rows": []})

    assert render.to_markdown(_document(table)) == "\n"


def test_markdown_reports_unprocessed_pages_without_body_elements() -> None:
    markdown = render.to_markdown(_document(unprocessed_pages=[3]))

    assert markdown == "> **Pages not processed:** 3. Their content is not in this rendering.\n"


def test_markdown_renders_recognised_latex_equation() -> None:
    equation = Element(
        "equation_display", 1, 0,
        attributes={"latex": "x^2 = 4", "recognised": True, "equation_number": "2"},
    )

    assert render.to_markdown(_document(equation)) == "$$\nx^2 = 4 \\tag{2}\n$$\n"
    assert render.to_markdown(_document(equation), mmd=True) == "\\[\nx^2 = 4 \\tag{2}\n\\]\n"


def test_markdown_does_not_duplicate_existing_latex_tag() -> None:
    equation = Element(
        "equation_display", 1, 0,
        attributes={"latex": r"x^2 = 4 \\tag{2}", "recognised": True, "equation_number": "2"},
    )

    markdown = render.to_markdown(_document(equation))

    assert markdown.count(r"\tag{") == 1
