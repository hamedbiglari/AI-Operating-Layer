import sys
from pathlib import Path
from types import ModuleType
from unittest.mock import patch

import pytest

from app.ingestion.converter import ConversionResult, ConversionStatus, MarkItDownConverter
from app.ingestion.providers.base import ProviderFailed
from app.ingestion.providers.markitdown_provider import (
    MarkItDownProvider,
    _paragraph,
    _split_row,
    parse_markdown,
)


@pytest.mark.parametrize(
    ('text', 'kind', 'expected_text', 'confidence', 'attributes'),
    [
        ('$$ x^2 $$', 'equation_display', 'x^2', 0.8, {'latex': 'x^2', 'recognised': True}),
        ('2H2 + O2 -> 2H2O', 'chemical', '2H2 + O2 -> 2H2O', 0.5,
         {'chemical_formulas': ['H2', 'O2', 'H2O']}),
        ('Water contains H2O.', 'paragraph', 'Water contains H2O.', 0.9,
         {'chemical_formulas': ['H2O']}),
        ('Figure 2. Water sample', 'caption', 'Figure 2. Water sample', 0.8,
         {'caption_kind': 'figure', 'label': '2'}),
        ('Ordinary text.', 'paragraph', 'Ordinary text.', 0.9, {}),
    ],
)
def test_paragraph_classifies_and_preserves_content(text, kind, expected_text, confidence, attributes):
    element = _paragraph(text, method='fixture')

    assert element.element_type == kind
    assert element.text == expected_text
    assert element.confidence == confidence
    assert element.attributes == attributes
    assert element.page is None
    assert element.reading_order == 0
    assert element.method == 'fixture'


@pytest.mark.parametrize(
    ('row', 'expected'),
    [
        ('  | left | right |  ', ['left', 'right']),
        ('left | right', ['left', 'right']),
        ('| left | right', ['left', 'right']),
        ('left | right |', ['left', 'right']),
        (r'| a\|b || c |', ['a|b', '', 'c']),
        (' | ', ['']),
    ],
)
def test_split_row_handles_optional_borders_and_empty_cells(row, expected):
    assert _split_row(row) == expected


def test_parse_markdown_flushes_paragraphs_at_structure_and_end():
    markdown = '\n\n# Title\n\nPara one.\nSecond line.\n| a | b |\n| --- | --- |\n| 1 | 2 |\n\n- item\n\n$$x^2$$\n\n???'

    elements = parse_markdown(markdown, method='fixture')

    assert [element.element_type for element in elements] == [
        'heading', 'paragraph', 'table', 'list_item', 'equation_display', 'paragraph',
    ]
    assert elements[1].text == 'Para one.\nSecond line.'
    assert elements[2].attributes['rows'] == [['a', 'b'], ['1', '2']]
    assert elements[4].attributes['latex'] == 'x^2'
    assert elements[-1].text == '???'
    assert [(element.reading_order, element.block_id) for element in elements] == [
        (index, f'b{index}') for index in range(6)
    ]


def test_parse_markdown_ignores_whitespace_only_input():
    assert parse_markdown('\n \n\t\n', method='fixture') == []


@pytest.mark.parametrize('installed', [True, False])
def test_availability_reports_optional_dependency(monkeypatch, installed):
    module = ModuleType('markitdown') if installed else None
    monkeypatch.setitem(sys.modules, 'markitdown', module)

    availability = MarkItDownProvider().availability()

    assert availability.available is installed
    assert availability.reason == (None if installed else 'markitdown is not installed')


@pytest.fixture
def conversion():
    provider = MarkItDownProvider()
    path = Path('sample.docx')
    with patch.object(MarkItDownConverter, 'convert', autospec=True) as convert:
        def extract(status, *, markdown=None, error=None):
            convert.return_value = ConversionResult(
                status=status,
                markdown=markdown,
                converter_name='markitdown',
                converter_version='fixture',
                source_hash='fixture',
                source_size_bytes=12,
                source_mime_type=None,
                output_size_bytes=len((markdown or '').encode('utf-8')),
                duration_seconds=0.0,
                error=error,
            )
            try:
                return provider.extract(path)
            finally:
                convert.assert_called_once()
                assert convert.call_args.args[1:] == (path,)

        yield provider, extract


@pytest.mark.parametrize('status', [ConversionStatus.FAILED, ConversionStatus.UNSUPPORTED])
@pytest.mark.parametrize('error', ['cannot read document', None])
def test_extract_reports_terminal_conversion_failures(conversion, status, error):
    _, extract = conversion

    with pytest.raises(ProviderFailed) as exc:
        extract(status, error=error)

    assert str(exc.value) == (error or 'conversion failed')
    assert exc.value.retryable is False


@pytest.mark.parametrize('error', ['converter returned blank output', None])
def test_extract_marks_empty_conversion_for_review(conversion, error):
    provider, extract = conversion

    document = extract(ConversionStatus.EMPTY, error=error)

    assert document.provider == 'markitdown'
    assert document.provider_version == provider.version
    assert document.document_class == 'not_paginated'
    assert document.config == {'enable_plugins': False}
    assert document.elements == []
    assert document.page_count is None
    assert document.warnings == [error or 'no usable text']
    assert document.review_reasons == ['no_text_extracted']
    assert document.confidence.text is None
    assert document.confidence.layout is None


def test_extract_preserves_persian_text_and_structure(conversion):
    _, extract = conversion
    markdown = 'ترنجبین\n\n| a | b |\n| --- | --- |\n| 1 | 2 |\n\n$$x^2$$'

    document = extract(ConversionStatus.SUCCEEDED, markdown=markdown)

    assert document.document_class == 'not_paginated'
    assert document.page_count is None
    assert document.warnings == []
    assert document.review_reasons == []
    assert [element.element_type for element in document.elements] == [
        'paragraph', 'table', 'equation_display',
    ]
    assert all(element.page is None and element.bbox is None for element in document.elements)
    persian, table, equation = document.elements
    assert persian.text == 'ترنجبین'
    assert persian.direction == 'rtl'
    assert persian.language == 'fa'
    assert table.attributes['rows'] == [['a', 'b'], ['1', '2']]
    assert equation.attributes['latex'] == 'x^2'
    assert document.confidence.text == 0.9
    assert document.confidence.layout is None
    assert document.confidence.table == 0.85
    assert document.confidence.equation == 0.8
