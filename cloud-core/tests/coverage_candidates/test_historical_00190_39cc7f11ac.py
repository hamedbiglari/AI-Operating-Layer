from dataclasses import replace
from uuid import UUID

import pytest

from app.ai.invocation import (
    BudgetGateNotCleared,
    InvocationContext,
    ModelTarget,
    _validate,
)
from app.models.enums import AIParentType


@pytest.mark.parametrize(
    ('value', 'provider', 'model'),
    [
        ('anthropic/claude-test', 'anthropic', 'claude-test'),
        ('\t openrouter/vendor/model-v1 \r\n', 'openrouter', 'vendor/model-v1'),
    ],
    ids=['simple-target', 'outer-whitespace-and-namespaced-model'],
)
def test_parse_returns_provider_and_model(value, provider, model):
    target = ModelTarget.parse(value)

    assert isinstance(target, ModelTarget)
    assert (target.provider, target.model) == (provider, model)


@pytest.mark.parametrize(
    'value',
    ['', ' \t\n', 'anthropic', '/claude-test', 'anthropic/  ', '/'],
    ids=['empty', 'blank', 'no-separator', 'no-provider', 'no-model', 'separator-only'],
)
def test_parse_rejects_targets_with_a_missing_component(value):
    with pytest.raises(ValueError) as error:
        ModelTarget.parse(value)

    assert str(error.value) == f"target must be 'provider/model', got {value!r}"


@pytest.fixture
def context():
    return InvocationContext(
        organization_id=UUID(int=1),
        parent_type=AIParentType.VISIBILITY_RUN,
        parent_id=UUID(int=2),
    )


def test_validate_requires_budget_clearance(context):
    with pytest.raises(BudgetGateNotCleared) as error:
        _validate(context)

    assert str(error.value) == 'budget gate not cleared before AI invocation'
    assert _validate(replace(context, budget_cleared=True)) is None


@pytest.mark.parametrize('missing_field', ['organization_id', 'parent_id'])
@pytest.mark.parametrize('budget_cleared', [False, True], ids=['uncleared', 'cleared'])
def test_validate_rejects_missing_identity_before_checking_budget(
    context, missing_field, budget_cleared
):
    incomplete = replace(context, budget_cleared=budget_cleared, **{missing_field: None})

    with pytest.raises(ValueError) as error:
        _validate(incomplete)

    assert str(error.value) == 'invocation context requires organization and business parent'
