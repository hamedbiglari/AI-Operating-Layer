import json
from copy import deepcopy
from types import SimpleNamespace
from uuid import UUID

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.schemas.knowledge_transfer import KnowledgeTransferPackage
from app.services.entity_resolution_service import (
    _find_suggestion,
    _parse_package,
    _slot_suggestions,
)


CANDIDATE_ID = UUID('00000000-0000-0000-0000-000000000001')
OTHER_ID = UUID('00000000-0000-0000-0000-000000000002')


def test_find_suggestion_searches_matching_claim_and_role_for_usable_candidate():
    unrelated = {'entity_id': str(CANDIDATE_ID), 'score': 0.99}
    selected = {'entity_id': str(CANDIDATE_ID), 'score': 0.91}
    package = SimpleNamespace(validation={'claims': [
        {'local_id': 'other', 'entity_resolution_suggestions': [
            {'role': 'subject', 'unknown_name': 'Wrong claim', 'candidates': [unrelated]},
        ]},
        {'local_id': 'wanted', 'entity_resolution_suggestions': [
            {'role': 'object_entity', 'unknown_name': 'Wrong role', 'candidates': [unrelated]},
            {'role': 'subject', 'unknown_name': ' \t', 'candidates': [unrelated]},
            {'role': 'subject', 'unknown_name': '  Reviewed name  ', 'candidates': [
                {'entity_id': str(OTHER_ID), 'score': 0.95}, selected,
            ]},
        ]},
    ]})
    original_validation = deepcopy(package.validation)

    result = _find_suggestion(package, local_id='wanted', role='subject', candidate_entity_id=CANDIDATE_ID)

    assert result == ('  Reviewed name  ', selected)
    assert package.validation == original_validation


@pytest.mark.parametrize(
    'validation',
    [
        pytest.param(None, id='no-validation'),
        pytest.param({'claims': [{'local_id': 'wanted'}]}, id='no-suggestions'),
        pytest.param({'claims': [{'local_id': 'wanted', 'entity_resolution_suggestions': [
            {'role': 'subject', 'unknown_name': 'Reviewed name', 'candidates': [{'entity_id': str(OTHER_ID)}]},
        ]}]}, id='candidate-not-offered'),
        pytest.param({'claims': [{'local_id': 'wanted', 'entity_resolution_suggestions': [
            {'role': 'subject', 'unknown_name': 123, 'candidates': [{'entity_id': str(CANDIDATE_ID)}]},
        ]}]}, id='non-string-name'),
    ],
)
def test_find_suggestion_rejects_candidate_without_usable_offer(validation):
    with pytest.raises(HTTPException) as error:
        _find_suggestion(
            SimpleNamespace(validation=validation),
            local_id='wanted',
            role='subject',
            candidate_entity_id=CANDIDATE_ID,
        )

    assert error.value.status_code == 422
    assert error.value.detail == 'The selected Entity was not suggested for this KTP claim'


@pytest.mark.parametrize('wrapped', [False, True], ids=['plain-json', 'fenced-json'])
def test_parse_package_returns_validated_package_without_changing_raw(wrapped):
    source_id = UUID('00000000-0000-0000-0000-000000000003')
    raw = json.dumps({'claims': [{
        'local_id': 'wanted',
        'subject': 'Reviewed name',
        'predicate': 'appears in',
        'object_value': 'source text',
        'evidence': [{'source_id': str(source_id), 'quote': 'Quoted source text.'}],
    }]})
    if wrapped:
        raw = f'  ```JSON\n{raw}\n```  '
    package = SimpleNamespace(raw=raw)

    parsed = _parse_package(package)

    assert isinstance(parsed, KnowledgeTransferPackage)
    assert parsed.ktp_version == 1
    claim, = parsed.claims
    assert (claim.local_id, claim.subject, claim.predicate, claim.object_value) == (
        'wanted', 'Reviewed name', 'appears in', 'source text',
    )
    evidence, = claim.evidence
    assert (evidence.source_id, evidence.quote) == (source_id, 'Quoted source text.')
    assert package.raw == raw


@pytest.mark.parametrize(
    ('raw', 'cause_type'),
    [
        pytest.param('{"claims": [}', json.JSONDecodeError, id='malformed-json'),
        pytest.param('{"ktp_version": 2}', ValidationError, id='unsupported-version'),
    ],
)
def test_parse_package_translates_invalid_saved_data_to_conflict(raw, cause_type):
    with pytest.raises(HTTPException) as error:
        _parse_package(SimpleNamespace(raw=raw))

    assert error.value.status_code == 409
    assert error.value.detail == 'The saved KTP package can no longer be parsed for entity review'
    assert isinstance(error.value.__cause__, cause_type)


def test_slot_suggestions_returns_nonempty_requested_slots_in_saved_order():
    first = {'role': 'subject', 'unknown_name': 'First', 'candidates': [{'entity_id': str(CANDIDATE_ID)}]}
    second = {'role': 'subject', 'unknown_name': 'Second', 'candidates': [{'entity_id': str(OTHER_ID)}]}
    other_role = {**first, 'role': 'object_entity'}
    package = SimpleNamespace(validation={'claims': [
        {'local_id': 'other', 'entity_resolution_suggestions': [first]},
        {'local_id': 'wanted', 'entity_resolution_suggestions': [
            first, other_role, {'role': 'subject', 'candidates': []}, {'role': 'subject'}, second,
        ]},
    ]})
    original_validation = deepcopy(package.validation)

    assert _slot_suggestions(package, local_id='wanted', role='subject') == [first, second]
    assert _slot_suggestions(package, local_id='wanted', role='object_entity') == [other_role]
    assert package.validation == original_validation


def test_slot_suggestions_returns_empty_list_for_unique_claim_without_suggestions():
    package = SimpleNamespace(validation={'claims': [{'local_id': 'wanted'}]})

    assert _slot_suggestions(package, local_id='wanted', role='subject') == []


@pytest.mark.parametrize(
    'validation',
    [
        pytest.param(None, id='no-validation'),
        pytest.param({'claims': [{'local_id': 'other'}]}, id='missing-local-id'),
        pytest.param({'claims': [
            {'local_id': 'wanted', 'entity_resolution_suggestions': [
                {'role': 'subject', 'candidates': [{'entity_id': str(CANDIDATE_ID)}]},
            ]},
            {'local_id': 'wanted'},
        ]}, id='duplicate-local-id-even-with-one-populated-row'),
    ],
)
def test_slot_suggestions_requires_exactly_one_matching_claim(validation):
    with pytest.raises(HTTPException) as error:
        _slot_suggestions(SimpleNamespace(validation=validation), local_id='wanted', role='subject')

    assert error.value.status_code == 409
    assert error.value.detail == 'The KTP local_id is missing or ambiguous'
