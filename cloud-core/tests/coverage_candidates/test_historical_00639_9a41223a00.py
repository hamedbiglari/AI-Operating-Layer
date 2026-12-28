import pytest

from app.services.query_cluster_service import _jaccard


@pytest.mark.parametrize(
    ("left", "right", "expected"),
    [
        (set(), set(), 0.0),
        (set(), {"price"}, 0.0),
        ({"price"}, set(), 0.0),
        ({"price"}, {"price"}, 1.0),
        ({"price", "buy"}, {"price", "sell"}, 1 / 3),
        ({"price", "buy"}, {"cost", "sell"}, 0.0),
    ],
)
def test_jaccard_similarity(left: set[str], right: set[str], expected: float) -> None:
    assert _jaccard(left, right) == pytest.approx(expected)


def test_jaccard_is_symmetric() -> None:
    left = {"price", "buy", "price buy"}
    right = {"price", "sell", "price sell"}

    assert _jaccard(left, right) == pytest.approx(_jaccard(right, left))
