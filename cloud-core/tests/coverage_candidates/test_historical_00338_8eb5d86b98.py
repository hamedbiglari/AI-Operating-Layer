"""Regression tests for knowledge-update execution token accounting."""

import pytest

from app.models.ai_execution import AIExecution
from app.services.knowledge_update_service import _execution_tokens


@pytest.fixture(autouse=True)
def _reset_signin_throttles():
    """Override the Redis-backed conftest fixture for these pure unit tests."""
    return None


@pytest.mark.parametrize(
    ("total_tokens", "input_tokens", "output_tokens", "expected"),
    [
        pytest.param(20, 7, 5, 20, id="recorded-total-overrides-component-sum"),
        pytest.param(0, 7, 5, 0, id="recorded-zero-overrides-component-sum"),
        pytest.param(20, None, None, 20, id="recorded-total-without-components"),
        pytest.param(None, 7, 5, 12, id="sum-known-components"),
        pytest.param(None, 0, 0, 0, id="sum-known-zero-components"),
        pytest.param(None, None, 5, None, id="missing-input"),
        pytest.param(None, 7, None, None, id="missing-output"),
        pytest.param(None, None, None, None, id="all-counts-missing"),
    ],
)
def test_execution_tokens(total_tokens, input_tokens, output_tokens, expected):
    execution = AIExecution(
        total_tokens=total_tokens,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
    )

    actual = _execution_tokens(execution)

    if expected is None:
        assert actual is None
    else:
        assert actual == expected
