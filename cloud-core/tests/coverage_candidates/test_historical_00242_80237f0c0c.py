import pytest

from app.ingestion.benchmark import error_rate, kendall_tau


@pytest.mark.parametrize(
    ('truth', 'got', 'expected'),
    [
        ('', '', None),
        ('', 'unexpected', None),
        ([], [], None),
        ([], ['unexpected'], None),
        ('cat', 'cat', 0.0),
        ('cat', 'cut', 0.3333),
        ('cat', '', 1.0),
        ('a', 'abc', 2.0),
        (['red', 'green', 'blue'], ['red', 'gray', 'blue'], 0.3333),
        (['red', 'green', 'blue'], ['red', 'blue'], 0.3333),
        (['red'], ['red', 'blue', 'green'], 2.0),
        (['red'], [], 1.0),
    ],
)
def test_error_rate(truth, got, expected):
    result = error_rate(truth, got)
    if expected is None:
        assert result is None
    else:
        assert result == expected


@pytest.mark.parametrize('order', [[], [7]])
def test_kendall_tau_requires_at_least_two_items(order):
    assert kendall_tau(order) is None


@pytest.mark.parametrize(
    ('order', 'expected'),
    [
        ([-5, 20], 1.0),
        ([20, -5], -1.0),
        ([5, 5], 0.0),
        ([30, 20, 10], -1.0),
        ([10, 30, 20], 0.3333),
        ([30, 10, 20], -0.3333),
        ([10, 10, 20], 0.6667),
    ],
)
def test_kendall_tau_scores_pair_order(order, expected):
    assert kendall_tau(order) == expected
