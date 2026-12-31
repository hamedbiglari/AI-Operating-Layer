import pytest

from app.api.v1.documents import _result_field


@pytest.mark.parametrize(
    ("payload", "key", "expected"),
    [
        ({"result": {"name": "report", "count": 3}}, "name", "report"),
        ({"result": {"name": "report", "count": 3}}, "count", 3),
        ({"result": {"name": None}}, "name", None),
        ({"result": {}}, "missing", None),
        ({}, "name", None),
        ({"result": None}, "name", None),
        ({"result": "not a mapping"}, "name", None),
        ({"result": ["name", "report"]}, "name", None),
    ],
)
def test_result_field_reads_only_mapping_result_values(payload, key, expected):
    assert _result_field(payload, key) == expected


def test_result_field_preserves_zero_as_a_known_value():
    assert _result_field({"result": {"count": 0}}, "count") == 0
