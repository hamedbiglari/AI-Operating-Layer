from types import SimpleNamespace

import pytest

from app.ingestion.cdr import Element, Page
from app.ingestion.providers.local_pdf import LocalPdfProvider, _Stats


def test_link_captions_marks_caption_unassociated_when_page_has_no_eligible_target():
    caption = Element(
        'caption', 1, 0, text='Figure 1. Sample layout',
        bbox=[20, 100, 160, 112], block_id='p1-b0',
        attributes={'caption_kind': 'figure', 'associated': True},
    )
    figure_without_geometry = Element('figure', 1, 1, block_id='p1-b1')
    paragraph = Element(
        'paragraph', 1, 2, bbox=[20, 112, 160, 124], block_id='p1-b2',
    )
    figure_on_next_page = Element(
        'figure', 2, 0, bbox=[20, 40, 160, 100], block_id='p2-b0',
    )

    LocalPdfProvider._link_captions([
        (Page(number=1), [caption, figure_without_geometry, paragraph]),
        (Page(number=2), [figure_on_next_page]),
    ])

    assert caption.attributes == {'caption_kind': 'figure', 'associated': False}
    assert caption.parent_block_id is None
    assert figure_without_geometry.attributes == {}
    assert paragraph.attributes == {}
    assert figure_on_next_page.attributes == {}


def test_link_captions_continues_to_later_pages_and_prefers_matching_kind():
    orphan = Element('caption', 1, 0, bbox=[20, 100, 160, 112], block_id='p1-b0')
    caption = Element(
        'caption', 2, 2, text='Table 1. Sample counts',
        bbox=[20, 100, 160, 112], block_id='p2-b2',
        attributes={'caption_kind': 'table'},
    )
    table = Element('table', 2, 0, bbox=[20, 40, 160, 92.75], block_id='p2-b0')
    figure = Element('figure', 2, 1, bbox=[20, 94, 160, 100], block_id='p2-b1')

    LocalPdfProvider._link_captions([
        (Page(number=1), [orphan]),
        (Page(number=2), [table, figure, caption]),
    ])

    assert orphan.attributes['associated'] is False
    assert caption.parent_block_id == table.block_id
    assert caption.attributes['associated'] is True
    assert caption.attributes['association_distance_pt'] == 7.2
    assert table.attributes == {'caption_block_id': caption.block_id, 'caption': caption.text}
    assert figure.attributes == {}


@pytest.mark.parametrize(
    ('include_uri', 'expected_anchor'), [(False, None), (True, 'Read more')],
)
def test_read_page_filters_annotations_and_keeps_link_anchor(include_uri, expected_anchor):
    words = [
        {
            'text': text, 'x0': x0, 'x1': x1, 'top': top, 'bottom': top + 10,
            'size': 10, 'fontname': 'Helvetica', 'upright': True,
        }
        for text, x0, x1, top in [
            ('Sample', 50, 82, 150), ('text', 86, 104, 150),
            ('Read', 50, 72, 210), ('more', 76, 100, 210),
        ]
    ]
    href = 'https://example.invalid/details'
    hyperlinks = [{'x0': 48, 'top': 148, 'x1': 106, 'bottom': 162}]
    if include_uri:
        hyperlinks.append({'uri': href, 'x0': 48, 'top': 208, 'x1': 102, 'bottom': 222})
    pdf_page = SimpleNamespace(
        extract_words=lambda **kwargs: words,
        find_tables=lambda *args: [],
        images=[],
        hyperlinks=hyperlinks,
    )

    elements = LocalPdfProvider()._read_page(
        pdf_page, Page(number=1, width=600, height=800), _Stats(), 'eng',
    )

    expected_sequence = [('paragraph', 'Sample text'), ('paragraph', 'Read more')]
    if include_uri:
        expected_sequence.insert(1, ('link', expected_anchor))
    assert [(element.element_type, element.text) for element in elements] == expected_sequence

    if include_uri:
        link = elements[1]
        assert link.attributes['href'] == href
        assert link.bbox == [48, 208, 102, 222]
