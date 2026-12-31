import pytest

from app.api.v1.keyword_trace import _stage


@pytest.mark.parametrize(
    ("stage", "expected"),
    [
        ("keyword", "keyword"),
        ("custom", "keyword"),
        (None, "keyword"),
    ],
)
def test_stage_returns_keyword_stage(stage, expected):
    assert _stage(stage) == expected
