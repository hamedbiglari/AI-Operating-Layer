from uuid import UUID

import pytest
from pydantic import ValidationError

from app.schemas.entity_resolution import (
    ApplyEntityResolutionsIn,
    EntityResolutionDecisionCreate,
    EntityResolutionNewEntityCreate,
)


CANDIDATE_ID = UUID('aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee')
TEXT_FIELDS = [
    (EntityResolutionDecisionCreate, 'local_id', 120),
    (EntityResolutionDecisionCreate, 'notes', 2000),
    (EntityResolutionNewEntityCreate, 'local_id', 120),
    (EntityResolutionNewEntityCreate, 'entity_type', 100),
    (EntityResolutionNewEntityCreate, 'notes', 2000),
]


def text_payload(model):
    payload = {'local_id': 'claim-1', 'role': 'subject', 'notes': 'Reviewed'}
    if model is EntityResolutionDecisionCreate:
        payload.update(candidate_entity_id=CANDIDATE_ID, decision='confirmed_match')
    return payload


@pytest.mark.parametrize('model, field, max_length', TEXT_FIELDS)
def test_required_text_rejects_nonempty_whitespace(model, field, max_length):
    payload = text_payload(model)
    payload[field] = ' \t\n\u2003'

    with pytest.raises(ValidationError) as exc:
        model.model_validate(payload)

    error, = exc.value.errors()
    assert error['loc'] == (field,)
    assert error['type'] == 'value_error'
    assert str(error['ctx']['error']) == 'A non-blank value is required'


@pytest.mark.parametrize('model, field, max_length', TEXT_FIELDS)
def test_required_text_strips_only_surrounding_whitespace(model, field, max_length):
    payload = text_payload(model)
    payload[field] = ' \talpha  beta\n\u2003'

    result = model.model_validate(payload)

    assert getattr(result, field) == 'alpha  beta'


@pytest.mark.parametrize('model, field, max_length', TEXT_FIELDS)
def test_required_text_limits_apply_before_trimming(model, field, max_length):
    payload = text_payload(model)
    payload[field] = 'x'
    assert getattr(model.model_validate(payload), field) == 'x'

    payload[field] = 'x' * max_length
    assert getattr(model.model_validate(payload), field) == 'x' * max_length

    for invalid, error_type in [('', 'string_too_short'), (' ' + 'x' * max_length, 'string_too_long')]:
        payload[field] = invalid
        with pytest.raises(ValidationError) as exc:
            model.model_validate(payload)
        error, = exc.value.errors()
        assert error['loc'] == (field,)
        assert error['type'] == error_type


def test_new_entity_defaults_entity_type_when_omitted():
    result = EntityResolutionNewEntityCreate.model_validate(
        text_payload(EntityResolutionNewEntityCreate)
    )

    assert result.entity_type == 'unclassified'


def test_duplicate_decision_ids_are_rejected_after_uuid_parsing():
    other_id = UUID(int=1)

    with pytest.raises(ValidationError) as exc:
        ApplyEntityResolutionsIn(decision_ids=[CANDIDATE_ID, other_id, str(CANDIDATE_ID).upper()])

    error, = exc.value.errors()
    assert error['loc'] == ('decision_ids',)
    assert error['type'] == 'value_error'
    assert str(error['ctx']['error']) == 'Duplicate decision IDs are not allowed'


@pytest.mark.parametrize('count', [1, 100])
def test_unique_decision_ids_are_parsed_and_preserve_order(count):
    expected = [UUID(int=index) for index in range(count, 0, -1)]

    result = ApplyEntityResolutionsIn(decision_ids=[str(value) for value in expected])

    assert result.decision_ids == expected


@pytest.mark.parametrize('count, error_type', [(0, 'too_short'), (101, 'too_long')])
def test_decision_id_list_rejects_counts_outside_allowed_range(count, error_type):
    decision_ids = [UUID(int=index) for index in range(1, count + 1)]

    with pytest.raises(ValidationError) as exc:
        ApplyEntityResolutionsIn(decision_ids=decision_ids)

    error, = exc.value.errors()
    assert error['loc'] == ('decision_ids',)
    assert error['type'] == error_type
