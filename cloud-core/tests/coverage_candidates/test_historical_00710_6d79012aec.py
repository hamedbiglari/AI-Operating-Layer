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










def test_parse_markdown_flushes_once_across_whitespace_separators():
    markdown = '  First paragraph.  \n\u2003\n\t \n  Second paragraph.  \n \n'

    elements = parse_markdown(markdown, method='fixture')

    assert [(el.element_type, el.text, el.reading_order, el.block_id) for el in elements] == [
        ('paragraph', 'First paragraph.', 0, 'b0'),
        ('paragraph', 'Second paragraph.', 1, 'b1'),
    ]


def test_parse_markdown_never_emits_empty_paragraphs_between_blocks():
    markdown = 'First\n\n \n\t\n# Heading\n\n\nSecond\n\n'

    elements = parse_markdown(markdown, method='fixture')

    assert [(el.element_type, el.text) for el in elements] == [
        ('paragraph', 'First'),
        ('heading', 'Heading'),
        ('paragraph', 'Second'),
    ]
    assert all(el.text.strip() for el in elements)


class _WhitespaceOnlyLine(str):
    def strip(self, *args, **kwargs):
        return 'not blank'


class _WhitespaceOnlyMarkdown(str):
    def splitlines(self):
        return [_WhitespaceOnlyLine('   ')]


def test_parse_markdown_flushes_nonempty_whitespace_paragraph_without_emitting():
    elements = parse_markdown(_WhitespaceOnlyMarkdown('ignored'), method='fixture')

    assert elements == []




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
