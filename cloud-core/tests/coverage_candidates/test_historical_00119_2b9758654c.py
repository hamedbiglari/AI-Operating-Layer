import pytest

from app.ingestion.providers.markitdown_provider import parse_markdown


@pytest.mark.parametrize(
    ("markdown", "expected_text", "expected_fence"),
    [
        ("```python\nprint('hello')\n```", "print('hello')", "python"),
        ("```\nraw code\n```", "raw code", None),
    ],
)
def test_fenced_code_preserves_body_and_fence_info(markdown, expected_text, expected_fence):
    elements = parse_markdown(markdown, method="test")

    assert len(elements) == 1
    code = elements[0]
    assert code.element_type == "code"
    assert code.text == expected_text
    assert code.attributes["fence"] == expected_fence
    assert code.page is None
    assert code.method == "test"


def test_unclosed_fence_keeps_remaining_lines_as_code():
    elements = parse_markdown("```sql\nSELECT 1;\nstill code", method="fixture")

    assert len(elements) == 1
    assert elements[0].element_type == "code"
    assert elements[0].text == "SELECT 1;\nstill code"
    assert elements[0].attributes["fence"] == "sql"


def test_fence_flushes_paragraph_and_assigns_source_order_ids():
    elements = parse_markdown("before\n```text\ninside\n```\nafter", method="fixture")

    assert [element.element_type for element in elements] == ["paragraph", "code", "paragraph"]
    assert [element.text for element in elements] == ["before", "inside", "after"]
    assert [element.reading_order for element in elements] == [0, 1, 2]
    assert [element.block_id for element in elements] == ["b0", "b1", "b2"]


def test_table_requires_separator_and_keeps_escaped_pipe_inside_cell():
    elements = parse_markdown("| left\\|right | value |\n| --- | --- |\n| a | b |", method="fixture")

    assert len(elements) == 1
    table = elements[0]
    assert table.element_type == "table"
    assert table.attributes["rows"] == [["left|right", "value"], ["a", "b"]]
    assert table.attributes["n_rows"] == 2
    assert table.attributes["n_cols"] == 2
    assert [cell["text"] for cell in table.attributes["cells"]] == ["left|right", "value", "a", "b"]


def test_table_shaped_row_without_separator_is_retained_as_paragraph():
    elements = parse_markdown("| left | right |\nplain continuation", method="fixture")

    assert len(elements) == 1
    assert elements[0].element_type == "paragraph"
    assert elements[0].text == "| left | right |\nplain continuation"


def test_unrecognized_text_after_table_is_not_consumed():
    elements = parse_markdown("| h |\n| --- |\n| v |\nleftover", method="fixture")

    assert [element.element_type for element in elements] == ["table", "paragraph"]
    assert elements[0].attributes["rows"] == [["h"], ["v"]]
    assert elements[1].text == "leftover"
