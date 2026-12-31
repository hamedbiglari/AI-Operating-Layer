from __future__ import annotations

import pytest

from app.ingestion import render
from app.ingestion.cdr import CanonicalDocument, Element

BS = chr(92)
NL = chr(10)


def _document(*elements: Element, unprocessed_pages: list[int] | None = None) -> CanonicalDocument:
    return CanonicalDocument(
        provider='unit-test',
        provider_version='1',
        elements=list(elements),
        unprocessed_pages=unprocessed_pages or [],
    ).finalize()


@pytest.mark.parametrize(
    ('element', 'expected'),
    [
        (Element('paragraph', 1, 0, text='  normalized source  ', normalized_text='  normalized form  '), 'normalized form'),
        (Element('paragraph', 1, 0, text='  source fallback  '), 'source fallback'),
        (Element('heading', 1, 0, text='Overview', level=5), '###### Overview'),
        (Element('list_item', 1, 0, text='2. second'), '2. second'),
        (Element('list_item', 1, 0, text='item'), '- item'),
    ],
)
def test_markdown_renders_text_and_heading_or_list_rules(element: Element, expected: str) -> None:
    assert expected in render.to_markdown(_document(element))


def test_markdown_renders_unrecognised_equation_as_printed_text() -> None:
    equation = Element('equation_display', 1, 0, text='x = 2', attributes={'equation_number': '4'})

    markdown = render.to_markdown(_document(equation))

    assert '> *Equation (not recognised — text as printed, no. 4):* `x = 2`' in markdown
    assert '$$' not in markdown


def test_markdown_renders_captioned_and_uncaptioned_figures_and_ocr() -> None:
    figure = Element('figure', 2, 0, block_id='fig-a')
    caption = Element('caption', 2, 1, text='Figure A', parent_block_id='fig-a')
    uncaptioned = Element('figure', None, 2, block_id='fig-b')
    ocr_figure = Element(
        'figure', 3, 3, block_id='fig-c',
        attributes={'ocr_text': 'Sign text', 'ocr_engine': 'fixture-engine'},
    )

    markdown = render.to_markdown(_document(figure, caption, uncaptioned, ocr_figure))

    assert '![Figure A](#fig-a)' in markdown
    assert 'Figure A' not in markdown.replace('![Figure A](#fig-a)', '')
    assert '![Figure (no page)](#fig-b)' in markdown
    assert 'Figure present (no page); not interpreted' in markdown
    assert '*[Image OCR — page 3, engine fixture-engine]*' in markdown
    assert 'Sign text' in markdown and '*[End OCR]*' in markdown


def test_markdown_interpreted_figure_does_not_emit_uninterpreted_note() -> None:
    interpreted = Element(
        'figure', 4, 0, block_id='fig-interpreted',
        attributes={'interpreted': True},
    )

    markdown = render.to_markdown(_document(interpreted))

    assert '![Figure (page 4)](#fig-interpreted)' in markdown
    assert 'not interpreted' not in markdown
    assert 'Figure present' not in markdown


def test_markdown_renders_reference_fallback_footnote_and_transcript() -> None:
    elements = [
        Element('reference', 1, 0, text='Ref fallback'),
        Element('reference', 1, 1, text='Ignored', attributes={'references': ['Ref A', 'Ref B']}),
        Element('footnote', 1, 2, text='Footnote text'),
        Element('transcript_segment', None, 3, text='Hello', attributes={'start_ms': 10, 'end_ms': 25}),
    ]

    markdown = render.to_markdown(_document(*elements))

    assert 'Ref fallback' in markdown and 'Ref A' in markdown and 'Ref B' in markdown
    assert 'Ignored' not in markdown
    assert '> Footnote text' in markdown
    assert '[10–25 ms] Hello' in markdown


def test_markdown_reports_omitted_furniture_and_unprocessed_pages() -> None:
    elements = [
        Element('header', 1, 0, text='Running head'),
        Element('footer', 1, 1, text='Footer'),
        Element('page_number', 1, 2, text='1'),
        Element('page_break', 1, 3),
        Element('link', 1, 4, text='linked text'),
        Element('paragraph', 1, 5, text='Body'),
    ]

    markdown = render.to_markdown(_document(*elements, unprocessed_pages=[2, 4]))

    assert markdown.startswith('Body' + NL + NL)
    assert '<!-- 4 running header/footer/page-number element(s) are omitted' in markdown
    assert '> **Pages not processed:** 2, 4.' in markdown
    assert 'Running head' not in markdown and 'linked text' not in markdown


def test_caption_is_inline_only_when_its_parent_is_in_rendered_body() -> None:
    child_caption = Element('caption', 1, 0, text='Table caption', parent_block_id='table-a')
    parent_table = Element(
        'table', 1, 1, block_id='table-a', attributes={'rows': [['A'], ['value']]}
    )
    unrelated_caption = Element('caption', 1, 2, text='Standalone caption', parent_block_id='missing')

    markdown = render.to_markdown(_document(child_caption, parent_table, unrelated_caption))

    assert '**Table caption**' in markdown
    assert markdown.count('Table caption') == 1
    assert 'Standalone caption' in markdown
    assert '| A |' + NL + '| --- |' + NL + '| value |' in markdown


def test_empty_or_whitespace_text_is_not_rendered() -> None:
    document = _document(
        Element('paragraph', 1, 0, text='   '),
        Element('paragraph', 1, 1, text='Visible'),
    )

    markdown = render.to_markdown(document)

    assert 'Visible' in markdown
    assert '   ' not in markdown


def test_empty_renderable_body_returns_empty_markdown() -> None:
    # The renderer appends a newline even when every body element is omitted.
    document = _document(Element('link', 1, 0, text='omitted link'))

    assert render.to_markdown(document) == NL


def test_empty_equation_uses_printed_text_fallback() -> None:
    equation = Element('equation_display', 1, 0, text='   ')

    markdown = render.to_markdown(_document(equation))

    # The equation branch emits its explanatory quote even when the trimmed text is empty.
    assert 'Equation (not recognised — text as printed' in markdown
    assert '> *Equation (not recognised — text as printed):* ``' in markdown
    assert '$$' not in markdown


def test_markdown_handles_table_without_rows() -> None:
    # The table helper emits an empty string for absent rows; the renderer then filters it out.
    table = Element('table', 1, 0, block_id='empty-table', attributes={'rows': []})

    assert render.to_markdown(_document(table)) == NL


def test_markdown_reports_unprocessed_pages_without_body_elements() -> None:
    markdown = render.to_markdown(_document(unprocessed_pages=[3]))

    assert markdown == '> **Pages not processed:** 3. Their content is not in this rendering.' + NL


def test_markdown_renders_recognised_latex_equation() -> None:
    equation = Element(
        'equation_display', 1, 0,
        attributes={'latex': 'x^2 = 4', 'recognised': True, 'equation_number': '2'},
    )
    expected = '$$' + NL + 'x^2 = 4 ' + BS + 'tag{2}' + NL + '$$' + NL
    expected_mmd = BS + '[' + NL + 'x^2 = 4 ' + BS + 'tag{2}' + NL + BS + ']' + NL

    assert render.to_markdown(_document(equation)) == expected
    assert render.to_markdown(_document(equation), mmd=True) == expected_mmd


def test_markdown_does_not_duplicate_existing_latex_tag() -> None:
    equation = Element(
        'equation_display', 1, 0,
        attributes={'latex': 'x^2 = 4 ' + BS + BS + 'tag{2}', 'recognised': True, 'equation_number': '2'},
    )

    markdown = render.to_markdown(_document(equation))

    assert markdown.count(BS + 'tag{') == 1


def test_markdown_renders_title_code_footnote_mmd_and_chemical() -> None:
    elements = [
        Element('title', 1, 0, text='Paper'),
        Element('code', 1, 1, text="print('x')"),
        Element('footnote', 1, 2, text='Note'),
        Element('chemical', 1, 3, text='CCO', attributes={'smiles': 'CCO'}),
    ]

    markdown = render.to_markdown(_document(*elements))
    assert markdown.startswith('# Paper' + NL + NL)
    assert '```' + NL + "print('x')" + NL + '```' in markdown
    assert '> Note' in markdown
    assert '`CCO`' in markdown

    mmd = render.to_markdown(_document(*elements), mmd=True)
    assert '<small>Note</small>' in mmd
    assert '<smiles>CCO</smiles>' in mmd


def test_markdown_ocr_method_fallback_renders_text_in_both_modes() -> None:
    element = Element('paragraph', 1, 0, text='Scanned words', method='ocr')

    assert render.to_markdown(_document(element)) == 'Scanned words' + NL
    assert render.to_markdown(_document(element), mmd=True) == 'Scanned words' + NL


def test_to_latex_renders_preamble_title_and_heading_levels() -> None:
    document = _document(
        Element('title', 1, 0, text='Paper'),
        Element('heading', 1, 1, text='One', level=1),
        Element('heading', 1, 2, text='Two', level=2),
        Element('heading', 1, 3, text='Deep', level=9),
    )
    tex = render.to_latex(document)

    assert tex.startswith(BS + 'documentclass{article}' + NL)
    assert BS + 'begin{document}' in tex
    assert BS + 'section*{Paper}' in tex
    assert BS + 'section*{One}' in tex
    assert BS + 'subsection*{Two}' in tex
    assert BS + 'subsubsection*{Deep}' in tex
    assert tex.endswith(BS + 'end{document}' + NL)


def test_to_latex_distinguishes_recognised_and_unrecognised_equations() -> None:
    recognised = Element(
        'equation_display', 1, 0,
        attributes={'latex': 'x^2 = 4', 'recognised': True},
    )
    unrecognised = Element('equation_display', 1, 1, text='x = 2')

    tex = render.to_latex(_document(recognised, unrecognised))

    assert BS + 'begin{equation*}' + NL + 'x^2 = 4' + NL + BS + 'end{equation*}' in tex
    assert '% equation not recognised; text as printed' in tex
    assert BS + 'texttt{x = 2}' in tex


def test_to_latex_renders_table_rows_and_pads_short_rows() -> None:
    table = Element('table', 1, 0, block_id='t', attributes={'rows': [['A', 'B'], ['C']]})

    tex = render.to_latex(_document(table))

    assert BS + 'begin{tabular}{ll}' in tex
    assert 'A & B ' + BS + BS in tex
    assert 'C &  ' + BS + BS in tex
    assert BS + 'end{tabular}' in tex


def test_to_latex_escapes_table_cells() -> None:
    table = Element('table', 1, 0, attributes={'rows': [['a_b', 'c{d}']]})

    tex = render.to_latex(_document(table))

    assert 'a' + BS + '_b' in tex
    assert 'c' + BS + '{d' + BS + '}' in tex


def test_to_latex_renders_figure_list_and_plain_text_but_skips_empty_text() -> None:
    document = _document(
        Element('figure', 2, 0, block_id='fig-a'),
        Element('list_item', 2, 1, text='Item'),
        Element('paragraph', 2, 2, text='Visible'),
        Element('paragraph', 2, 3, text='   '),
    )
    tex = render.to_latex(document)

    assert '% figure fig-a (page 2) — not interpreted' in tex
    assert BS + 'begin{itemize}' + BS + 'item Item' + BS + 'end{itemize}' in tex
    assert 'Visible' + NL in tex


def test_to_latex_reports_omitted_furniture_and_ignores_links() -> None:
    document = _document(
        Element('header', 1, 0, text='Running head'),
        Element('footer', 1, 1, text='Footer'),
        Element('page_number', 1, 2, text='1'),
        Element('page_break', 1, 3),
        Element('link', 1, 4, text='linked text'),
        Element('paragraph', 1, 5, text='Body'),
    )
    tex = render.to_latex(document)

    assert '% 4 running header/footer/page-number element(s) omitted' in tex
    assert 'Running head' not in tex
    assert 'linked text' not in tex
    assert 'Body' + NL in tex


def test_to_latex_empty_document_has_only_preamble_and_end() -> None:
    tex = render.to_latex(_document())

    assert tex.startswith(BS + 'documentclass{article}' + NL)
    assert BS + 'begin{document}' in tex
    assert tex.endswith(BS + 'end{document}' + NL)
