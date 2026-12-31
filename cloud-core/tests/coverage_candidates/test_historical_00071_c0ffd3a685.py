import pytest

from app.ingestion.cdr import Element, Page
from app.ingestion.providers.local_pdf import LocalPdfProvider


def _table(block_id, top, bottom, n_cols=3):
    return Element(
        element_type="table",
        page=None,
        reading_order=0,
        bbox=[0, top, 100, bottom],
        block_id=block_id,
        attributes={"n_cols": n_cols},
    )


def _page(number, height=800):
    return Page(number=number, height=height)


def test_links_bottom_table_to_top_table_when_columns_and_page_edges_match():
    upper = _table("p1-upper", 100, 300)
    bottom = _table("p1-bottom", 500, 700)
    top = _table("p2-top", 100, 250)
    lower = _table("p2-lower", 400, 600)

    LocalPdfProvider._link_continued_tables(
        [(_page(1), [upper, bottom]), (_page(2), [lower, top])]
    )

    assert bottom.attributes["continued_on"] == "p2-top"
    assert top.attributes["continues_from"] == "p1-bottom"
    assert top.attributes["continuation_inferred"] is True
    assert "continued_on" not in upper.attributes
    assert "continues_from" not in lower.attributes
    assert bottom.block_id == "p1-bottom" and top.block_id == "p2-top"


@pytest.mark.parametrize(
    "first_elements, second_elements",
    [
        ([], [_table("p2-t", 100, 250)]),
        ([_table("p1-t", 500, 700)], []),
    ],
)
def test_does_not_link_when_either_page_has_no_table(first_elements, second_elements):
    LocalPdfProvider._link_continued_tables(
        [(_page(1), first_elements), (_page(2), second_elements)]
    )

    for element in first_elements + second_elements:
        assert "continued_on" not in element.attributes
        assert "continues_from" not in element.attributes
        assert "continuation_inferred" not in element.attributes


def test_does_not_link_when_column_counts_differ():
    first = _table("p1-t", 500, 700, n_cols=3)
    second = _table("p2-t", 100, 250, n_cols=4)

    LocalPdfProvider._link_continued_tables([(_page(1), [first]), (_page(2), [second])])

    assert "continued_on" not in first.attributes
    assert "continues_from" not in second.attributes
    assert "continuation_inferred" not in second.attributes


@pytest.mark.parametrize(
    "first_bbox, second_bbox",
    [
        ([0, 100, 100, 479], [0, 100, 100, 250]),  # first table ends above 60% of page
        ([0, 500, 100, 700], [0, 321, 100, 400]),  # second table starts below 40% of page
    ],
)
def test_does_not_link_tables_outside_page_edge_thresholds(first_bbox, second_bbox):
    first = _table("p1-t", first_bbox[1], first_bbox[3])
    second = _table("p2-t", second_bbox[1], second_bbox[3])

    LocalPdfProvider._link_continued_tables([(_page(1), [first]), (_page(2), [second])])

    assert "continued_on" not in first.attributes
    assert "continues_from" not in second.attributes
    assert "continuation_inferred" not in second.attributes


def test_accepts_tables_exactly_on_page_edge_thresholds():
    first = _table("p1-t", 200, 480)
    second = _table("p2-t", 320, 500)

    LocalPdfProvider._link_continued_tables([(_page(1), [first]), (_page(2), [second])])

    assert first.attributes["continued_on"] == "p2-t"
    assert second.attributes["continues_from"] == "p1-t"
    assert second.attributes["continuation_inferred"] is True


def test_missing_page_heights_use_zero_thresholds():
    first = _table("p1-t", 0, 0)
    second = _table("p2-t", 0, 100)

    LocalPdfProvider._link_continued_tables(
        [(Page(number=1, height=None), [first]), (Page(number=2, height=None), [second])]
    )

    assert first.attributes["continued_on"] == "p2-t"
    assert second.attributes["continues_from"] == "p1-t"
    assert second.attributes["continuation_inferred"] is True
