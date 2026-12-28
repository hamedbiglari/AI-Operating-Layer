from decimal import Decimal

import pytest

from app.models.visibility_budget import VisibilityBudget


def make_budget(*, period_limit, period_spent):
    return VisibilityBudget(period_limit=period_limit, period_spent=period_spent)


def test_remaining_returns_limit_minus_spent_as_float():
    budget = make_budget(period_limit=Decimal("12.5000"), period_spent=Decimal("3.2500"))

    assert budget.remaining == pytest.approx(9.25)
    assert isinstance(budget.remaining, float)


def test_remaining_can_be_negative_when_spending_exceeds_limit():
    budget = make_budget(period_limit=5, period_spent=6.75)

    assert budget.remaining == pytest.approx(-1.75)


def test_would_exceed_is_false_when_cost_lands_exactly_on_limit():
    budget = make_budget(period_limit=10, period_spent=7)

    assert budget.would_exceed(3) is False


def test_would_exceed_is_true_when_cost_pushes_spending_over_limit():
    budget = make_budget(period_limit=10, period_spent=7)

    assert budget.would_exceed(3.0001) is True


def test_zero_limit_allows_zero_cost_but_rejects_positive_cost():
    budget = make_budget(period_limit=0, period_spent=0)

    assert budget.would_exceed(0) is False
    assert budget.would_exceed(0.01) is True
