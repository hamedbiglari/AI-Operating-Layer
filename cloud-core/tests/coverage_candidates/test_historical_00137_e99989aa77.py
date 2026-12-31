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














































def test_to_latex_skips_empty_table_and_continues_rendering() -> None:
    document = _document(
        Element('table', 1, 0, block_id='empty-table', attributes={'rows': []}),
        Element('paragraph', 1, 1, text='After table'),
    )

    tex = render.to_latex(document)

    assert BS + 'begin{tabular}' not in tex
    assert BS + 'end{tabular}' not in tex
    assert 'After table' + NL in tex
