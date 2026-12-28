import pytest

from app.services.memory_center_service import _markdown


def make_doc(content):
    return {
        "counts": {"working_memory": 1, "memory_profiles": 0, "agent_handoffs": 0},
        "organization_id": "org-1",
        "exported_at": "2026-01-02T03:04:05Z",
        "format": "md",
        "canonical_store": "PostgreSQL",
        "working_memory": [
            {
                "kind": "note",
                "job_key": "job-1",
                "version": 1,
                "id": "record-1",
                "created_at": "2026-01-01T00:00:00Z",
                "content": content,
            }
        ],
        "memory_profiles": [],
        "agent_handoffs": [],
    }


@pytest.mark.parametrize(
    ("content", "rendered_lines"),
    [
        (
            {"title": "hello|world", "body": "line one\nline two"},
            ["- **title**: hello\\|world", "- **body**: line one line two"],
        ),
        (
            {"empty": None, "blank": "", "empty_list": [], "empty_dict": {}},
            [
                "- **empty**: _empty_",
                "- **blank**: _empty_",
                "- **empty_list**: _empty_",
                "- **empty_dict**: _empty_",
            ],
        ),
        (
            {"nested": {"child": ["value"]}},
            ["- **nested**", "  - **child**", "    - value"],
        ),
        (
            [{"item": "value"}, ["nested"]],
            ["-", "  - **item**: value", "-", "  - nested"],
        ),
        (
            "x" * 301,
            ["```text", "x" * 301, "```"],
        ),
        ("short", ["- short"]),
    ],
)
def test_markdown_renders_content_recursively(content, rendered_lines):
    markdown = _markdown(make_doc(content))
    assert "\n".join(rendered_lines) in markdown


def test_markdown_renders_nested_content_at_record_depth_and_escapes_values():
    markdown = _markdown(make_doc({"outer": {"inner": "a|b\nc"}}))

    assert "- **outer**\n  - **inner**: a\\|b c" in markdown


def test_markdown_long_multiline_string_is_fenced_and_preserves_newlines():
    content = "first line\n" + "x" * 301
    markdown = _markdown(make_doc(content))

    assert "```text\nfirst line\n" + "x" * 301 + "\n```" in markdown
