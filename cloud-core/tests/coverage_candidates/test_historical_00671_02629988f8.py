import pytest

from app.ai.context_assembly import Budgets, Unit, plan, sentences_with_units


@pytest.fixture(autouse=True)
def _reset_signin_throttles():
    """Override the Redis-backed login fixture for these pure unit tests."""


@pytest.mark.parametrize(
    ("max_cost", "expected_blockers"),
    [
        pytest.param(0.39, ["financial_budget"], id="over-limit"),
        pytest.param(0.40, [], id="exact-limit"),
        pytest.param(0.41, [], id="under-limit"),
    ],
)
def test_plan_enforces_the_spending_limit(max_cost, expected_blockers):
    unit = Unit(key=1, claim_id="claim-1", text="One claim")
    result = plan(
        [unit],
        Budgets(context_tokens=200, max_output_tokens=50, max_cost=max_cost),
        price_per_1k_input=2.0,
        price_per_1k_output=4.0,
        instruction_tokens=95,
    )

    assert [pack.units for pack in result.packs] == [[unit]]
    assert result.levels == [1]
    assert result.calls == 1
    assert result.input_tokens == 100
    assert result.output_tokens == 50
    assert result.estimated_cost == 0.40
    assert result.blocked_by == expected_blockers
    assert result.feasible is (not expected_blockers)
    if expected_blockers:
        assert len(result.notes) == 1
        assert "0.39" in result.notes[0]
    else:
        assert result.notes == []


@pytest.mark.parametrize("stop", [".", "!", "?", "\u061f"])
@pytest.mark.parametrize("separator", [" ", "\t", "\n", "\n\n"])
def test_sentences_keep_first_marker_order_and_scope(stop, separator):
    body = f"First [[U5]][[U2]][[U5]]{stop}{separator}Second [[U8]]{stop}"

    assert sentences_with_units(body) == [
        (f"First{stop}", [5, 2]),
        (f"Second{stop}", [8]),
    ]


def test_markers_after_a_sentence_stop_belong_to_that_sentence():
    assert sentences_with_units("First. [[U5]][[U2]][[U5]] Second.") == [
        ("First.", [5, 2]),
        ("Second.", []),
    ]
