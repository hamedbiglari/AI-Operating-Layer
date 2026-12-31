"""Regression tests for budget-limited synthesis pack selection."""

import pytest

from app.ai import context_assembly as ca
from app.services.synthesis_service import _packs_within


@pytest.fixture
def synthesis_plan() -> ca.Plan:
    return ca.Plan(
        packs=[
            ca.Pack(index=0, tokens=400),
            ca.Pack(index=1, tokens=1400),
            ca.Pack(index=2, tokens=400),
        ],
        levels=[3, 1],
        calls=4,
        input_tokens=6100,
        output_tokens=2000,
        estimated_cost=16.2,
        feasible=True,
        blocked_by=[],
        notes=[],
    )


@pytest.mark.parametrize(
    ("max_cost", "expected"),
    [
        pytest.param(2.0, [], id="first-pack-exceeds-budget"),
        pytest.param(7.0, [0], id="stop-at-unaffordable-pack-even-if-tail-fits"),
        pytest.param(8.0, [0, 1], id="accept-exact-cumulative-limit"),
        pytest.param(11.0, [0, 1, 2], id="all-packs-fit-exactly"),
    ],
)
def test_packs_within_spending_limit(synthesis_plan, max_cost, expected):
    budgets = ca.Budgets(max_cost=max_cost, max_output_tokens=500)
    # With 600 instruction tokens per pack, map costs are 3, 5, and 3.
    assert _packs_within(synthesis_plan, budgets, (2.0, 2.0)) == expected


@pytest.mark.parametrize(
    ("max_calls", "expected"),
    [
        pytest.param(0, [], id="no-map-call-fits"),
        pytest.param(1, [0], id="single-pack-needs-no-reduce"),
        pytest.param(2, [0], id="two-packs-need-a-third-call"),
        pytest.param(3, [0, 1], id="two-maps-and-one-reduce"),
        pytest.param(4, [0, 1, 2], id="three-maps-and-one-reduce"),
    ],
)
def test_packs_within_call_limit(synthesis_plan, max_calls, expected):
    budgets = ca.Budgets(max_calls=max_calls, max_output_tokens=500)
    assert _packs_within(synthesis_plan, budgets, None) == expected


def test_packs_within_empty_plan():
    budgets = ca.Budgets(max_calls=0, max_cost=0.0)
    empty_plan = ca.plan([], budgets, price_per_1k_input=2.0, price_per_1k_output=2.0)
    assert _packs_within(empty_plan, budgets, (2.0, 2.0)) == []
