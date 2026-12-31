from app.ingestion.cdr import CanonicalDocument, Element
from app.ingestion.render import to_html


def _html(*elements):
    return to_html(CanonicalDocument(provider="test", provider_version="1", elements=list(elements)))


def test_table_cells_render_header_body_spans_caption_and_escape_content():
    table = Element(
        element_type="table", page=2, reading_order=1, block_id="tbl",
        attributes={
            "header_rows": 1,
            "cells": [
                {"row": 1, "col": 0, "text": "body <x>", "rowspan": 2, "colspan": 1},
                {"row": 0, "col": 0, "text": "head & title", "rowspan": 1, "colspan": 2},
                {"row": 1, "col": 1, "text": "second", "rowspan": 1, "colspan": 1},
            ],
        },
    )
    caption = Element(element_type="caption", page=2, reading_order=0, text=" Caption <safe> ",
                      parent_block_id="tbl")
    out = _html(caption, table)
    assert '<table data-page="2" data-block="tbl">' in out
    assert "<caption>Caption &lt;safe&gt;</caption>" in out
    assert "<th colspan=2>head &amp; title</th>" in out
    assert "<td rowspan=2>body &lt;x&gt;</td>" in out
    assert "<td>second</td>" in out
    assert out.index("<th") < out.index("<td")
    assert out.count("Caption") == 1


def test_table_without_cells_uses_rows_and_escapes_values():
    table = Element(element_type="table", page=1, reading_order=0, block_id="fallback",
                    text="ignored", attributes={"rows": [["A&B", None], ["<cell>", "tail"]]})
    out = _html(table)
    assert "<tr><td>A&amp;B</td><td></td></tr>" in out
    assert "<tr><td>&lt;cell&gt;</td><td>tail</td></tr>" in out


def test_figure_has_caption_and_uninterpreted_notice():
    figure = Element(element_type="figure", page=3, reading_order=1, block_id="fig",
                     attributes={"interpreted": False})
    caption = Element(element_type="caption", page=3, reading_order=0, text=" Figure 1 ",
                      parent_block_id="fig")
    out = _html(caption, figure)
    assert '<figure data-page="3" data-block="fig">' in out
    assert "<figcaption>Figure 1</figcaption>" in out
    assert '<p class="not-interpreted">Figure not interpreted.</p>' in out


def test_recognised_equation_and_code_use_expected_html_and_escape_text():
    equation = Element(element_type="equation_display", page=1, reading_order=0, text="E=mc^2",
                       block_id="eq", attributes={"latex": "x < y", "recognised": True})
    code = Element(element_type="code", page=1, reading_order=1, text="<script>", block_id="code")
    out = _html(equation, code)
    assert '<div class="math display" data-page="1" data-block="eq">\\[x &lt; y\\]</div>' in out
    assert '<pre data-page="1" data-block="code"><code>&lt;script&gt;</code></pre>' in out


def test_unrecognised_equation_is_labeled_as_plain_text():
    equation = Element(element_type="equation_display", page=1, reading_order=0, text="a < b",
                       block_id="eq", attributes={"latex": "a < b", "recognised": False})
    out = _html(equation)
    assert '<div class="equation-unrecognised" data-page="1" data-block="eq"><code>a &lt; b</code></div>' in out
    assert "math display" not in out


def test_heading_level_is_promoted_and_clamped_to_six():
    headings = [
        Element(element_type="title", page=1, reading_order=0, text="Title"),
        Element(element_type="heading", page=1, reading_order=1, text="First", level=1),
        Element(element_type="heading", page=1, reading_order=2, text="Deep", level=9),
    ]
    out = _html(*headings)
    assert "<h1" in out and "<h2" in out and "<h6" in out
    assert "<h10" not in out


def test_list_item_and_generic_element_escape_attributes_and_text():
    evil = '"><script>alert(1)</script>'
    item = Element(element_type="list_item", page=1, reading_order=0, text="item <one>",
                   block_id='id" onmouseover="x', direction=evil, language=evil)
    out = _html(item)
    assert "<ul><li" in out and "item &lt;one&gt;</li></ul>" in out
    assert 'onmouseover="x' not in out
    assert "<script>" not in out
    assert "&lt;script&gt;" in out


def test_furniture_is_omitted_but_reported():
    paragraph = Element(element_type="paragraph", page=1, reading_order=1, text="Body")
    header = Element(element_type="header", page=1, reading_order=0, text="Running header")
    out = _html(header, paragraph)
    assert "Body" in out
    assert "Running header" not in out
    assert "1 running header/footer/page-number element(s) omitted from this rendering" in out
