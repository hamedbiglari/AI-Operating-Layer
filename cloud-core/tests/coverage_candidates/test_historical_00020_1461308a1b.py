import pytest

from app.models.document_element import DocumentElement
from app.services.knowledge_reconciliation_service import _table_cell_location


def _element(attributes):
    return DocumentElement(
        organization_id=None,
        document_id=None,
        conversion_id=None,
        element_type="table",
        reading_order=0,
        block_id="table",
        method="test",
        attributes=attributes,
    )


@pytest.mark.parametrize(
    "cells, quote, expected",
    [
        (
            [
                None,
                "not a cell",
                {"text": 7, "row": 0, "col": 0},
                {"text": "unrelated", "row": 0, "col": 0},
                {"text": "  Café\ncontains sugar  ", "row": 3, "col": 2, "rowspan": 2, "colspan": 1},
            ],
            "CAFÉ contains   SUGAR",
            {"row": 3, "column": 2, "rowspan": 2, "colspan": 1, "index_base": 0},
        ),
        ([{"text": "first match", "row": 1, "col": 0}, {"text": "second match", "row": 2, "col": 1}], "match", {"row": 1, "column": 0, "rowspan": None, "colspan": None, "index_base": 0}),
        ([{"text": "Some quote", "row": 0, "col": 0}], "", {"row": 0, "column": 0, "rowspan": None, "colspan": None, "index_base": 0}),
    ],
)
def test_structured_cells_return_first_normalized_substring_match(cells, quote, expected):
    assert _table_cell_location(_element({"cells": cells}), quote) == expected


def test_rows_fallback_ignores_invalid_rows_and_values_and_returns_first_match():
    element = _element(
        {
            "cells": [None, {"text": "different", "row": 0, "col": 0}],
            "rows": [
                None,
                "not a row",
                [None, 42, "other"],
                ["prefix CAFE\u0301\ttext suffix", "later match"],
                ["later match"],
            ],
        }
    )

    assert _table_cell_location(element, "café text") == {
        "row": 3,
        "column": 0,
        "index_base": 0,
    }


@pytest.mark.parametrize(
    "attributes",
    [
        None,
        [],
        {"cells": "not a list", "rows": "not a list"},
        {"cells": [None, {"text": 4}], "rows": [None, [None, 3]]},
        {"cells": [{"text": "no match"}], "rows": [["also no match"]]},
    ],
)
def test_malformed_or_nonmatching_table_metadata_returns_none(attributes):
    assert _table_cell_location(_element(attributes), "needle") is None


def test_non_dict_attributes_are_treated_as_empty():
    element = _element({})
    element.attributes = "invalid attributes"

    assert _table_cell_location(element, "anything") is None


def test_empty_quote_matches_first_string_cell_by_substring_semantics():
    element = _element({"cells": [{"text": "", "row": 0, "col": 0}, {"text": "text", "row": 1, "col": 0}]})

    assert _table_cell_location(element, "") == {
        "row": 0,
        "column": 0,
        "rowspan": None,
        "colspan": None,
        "index_base": 0,
    }
