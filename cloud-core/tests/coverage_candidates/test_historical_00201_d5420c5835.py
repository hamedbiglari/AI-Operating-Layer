import pytest

from app.ingestion.cdr import Element, Page
from app.ingestion.providers.local_pdf import LocalPdfProvider


@pytest.mark.parametrize(
    ('figure_top', 'figure_bottom', 'expected_distance'),
    [
        pytest.param(60.0, 94.0, 6.0, id='figure-above-caption'),
        pytest.param(123.25, 143.25, 3.2, id='figure-below-caption'),
        pytest.param(110.0, 130.0, 0.0, id='vertical-overlap'),
    ],
)
def test_link_captions_uses_nearest_vertical_gap(
    figure_top, figure_bottom, expected_distance
):
    page = Page(number=1, width=200.0, height=300.0)
    farther_figure = Element(
        'figure', page=1, reading_order=0,
        bbox=[20.0, 20.0, 180.0, 40.0], block_id='farther-figure',
    )
    nearest_figure = Element(
        'figure', page=1, reading_order=1,
        bbox=[20.0, figure_top, 180.0, figure_bottom], block_id='nearest-figure',
    )
    caption = Element(
        'caption', page=1, reading_order=2,
        text='Figure 1. Sample measurements', bbox=[20.0, 100.0, 180.0, 120.0],
        block_id='figure-caption', attributes={'caption_kind': 'figure'},
    )

    LocalPdfProvider._link_captions([(page, [farther_figure, nearest_figure, caption])])

    assert caption.parent_block_id == nearest_figure.block_id
    assert caption.attributes['associated'] is True
    assert caption.attributes['association_distance_pt'] == expected_distance
    assert nearest_figure.attributes['caption_block_id'] == caption.block_id
    assert nearest_figure.attributes['caption'] == caption.text
    assert 'caption_block_id' not in farther_figure.attributes
