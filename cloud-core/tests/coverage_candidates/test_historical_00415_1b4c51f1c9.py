from datetime import datetime, timedelta, timezone
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID

import pytest

from app.services import source_refresh as refresh


ORG_ID = UUID(int=1)
DOCUMENT_ID = UUID(int=2)
CONVERSION_ID = UUID(int=3)
NOW = datetime(2026, 12, 15, tzinfo=timezone.utc)
LAST_MODIFIED = 'Mon, 14 Dec 2026 10:00:00 GMT'


def _hash(text):
    return sha256(text.encode('utf-8')).hexdigest()


def test_artifact_fingerprints_canonicalize_rows_and_preserve_order():
    bbox = {'right': 3, 'left': 1}
    elements = [
        ('paragraph', 1, 0, 'café', 'café', {'z': 2, 'a': 1}, bbox, 'native'),
        ('paragraph', 1, 1, 'fin', 'fin', {}, None, 'native'),
    ]
    tables = [(1, 0, ['Size'], [['2 kg']], '| 2 kg |', 'native')]
    assets = [(1, 'asset-hash', 'ready', 'done', 'café', None, None)]
    db = Mock(spec=['execute'])
    db.execute.side_effect = [
        SimpleNamespace(all=lambda: elements),
        SimpleNamespace(all=lambda: tables),
        SimpleNamespace(all=lambda: assets),
    ]

    actual = refresh.artifact_fingerprints(
        db, organization_id=ORG_ID, document_id=DOCUMENT_ID,
        conversion_id=CONVERSION_ID,
    )

    assert actual == {
        'element': [
            _hash('["paragraph",1,0,"café","café",{"a":1,"z":2},{"left":1,"right":3},"native"]'),
            _hash('["paragraph",1,1,"fin","fin",{},null,"native"]'),
        ],
        'table': [_hash('[1,0,["Size"],[["2 kg"]],"| 2 kg |","native"]')],
        'asset': [_hash('[1,"asset-hash","ready","done","café",null,null]')],
    }
    assert db.execute.call_count == 3


def test_artifact_fingerprints_without_conversion_return_empty_groups():
    db = Mock(spec=['execute'])

    assert refresh.artifact_fingerprints(
        db, organization_id=ORG_ID, document_id=DOCUMENT_ID, conversion_id=None,
    ) == {'element': [], 'table': [], 'asset': []}
    db.execute.assert_not_called()


def test_component_diff_reports_duplicate_relocation_replacement_and_additions():
    first = {'hash': 'repeat', 'position': 0, 'text': 'Repeated'}
    second = {**first, 'position': 2}
    old = {'hash': 'old', 'position': 1, 'text': 'Old'}
    new = {'hash': 'new', 'position': 1, 'text': 'New'}
    moved_first = {**first, 'position': 2}
    moved_second = {**second, 'position': 3}
    extra = {'hash': 'extra', 'position': 0, 'text': 'Extra'}

    actual = refresh._component_diff(
        [first, old, second], [extra, new, moved_first, moved_second],
    )

    assert actual == {
        'added': [extra],
        'removed': [],
        'modified': [{'from': 1, 'to': 1, 'before': old, 'after': new}],
        'relocated': [{'hash': 'repeat', 'from': [0, 2], 'to': [2, 3]}],
        'added_count': 1,
        'removed_count': 0,
    }


def test_component_diff_removes_only_the_surplus_duplicate():
    first = {'hash': 'repeat', 'position': 0, 'text': 'Repeated'}
    second = {**first, 'position': 1}

    actual = refresh._component_diff([first, second], [first])

    assert actual['removed_count'] == 1
    assert [item['hash'] for item in actual['removed']] == ['repeat']
    assert actual['relocated'] == [{'hash': 'repeat', 'from': [0, 1], 'to': [0]}]
    assert actual['added_count'] == 0
    assert actual['added'] == actual['modified'] == []


@pytest.fixture
def recent_validators(monkeypatch):
    monkeypatch.setenv('AIOL_REFRESH_FULL_FETCH_EVERY', '3')
    monkeypatch.setenv('AIOL_REFRESH_VALIDATOR_MAX_AGE_HOURS', '168')
    return {
        'etag': '"strong"', 'last_modified': LAST_MODIFIED,
        'retrieved_at': '2026-12-15T00:00:00Z', 'validation_count': 0,
    }


@pytest.mark.parametrize('retrieved_at', ['not-a-timestamp', '2026-12-15T00:00:00', None])
def test_validation_request_unknown_age_clears_validators(recent_validators, retrieved_at):
    previous = {**recent_validators, 'retrieved_at': retrieved_at, 'validation_count': 1}

    assert refresh.validation_request(previous, strict_exhaustive=False, now=NOW) == {
        'force_unconditional': True, 'etag': None, 'last_modified': None,
        'reason': 'stale_validators', 'validation_count': 2,
    }


@pytest.mark.parametrize('overage, force, reason', [
    (timedelta(0), False, 'conditional_validation'),
    (timedelta(microseconds=1), True, 'stale_validators'),
])
def test_validation_request_max_age_boundary(recent_validators, overage, force, reason):
    actual = refresh.validation_request(
        recent_validators, strict_exhaustive=False,
        now=NOW + timedelta(hours=168) + overage,
    )

    assert actual == {
        'force_unconditional': force,
        'etag': None if force else recent_validators['etag'],
        'last_modified': None if force else LAST_MODIFIED,
        'reason': reason, 'validation_count': 1,
    }


@pytest.mark.parametrize('updates, strict, reason, count', [
    ({'etag': None, 'last_modified': None}, False, 'missing_or_weak_validators', 1),
    ({'etag': ' W/"weak" ', 'last_modified': None}, False, 'missing_or_weak_validators', 1),
    ({'validation_count': 2}, False, 'periodic_full_verification', 3),
    ({'validation_count': 2}, True, 'strict_exhaustive', 3),
])
def test_validation_request_full_fetch_policy(recent_validators, updates, strict, reason, count):
    assert refresh.validation_request(
        {**recent_validators, **updates}, strict_exhaustive=strict, now=NOW,
    ) == {
        'force_unconditional': True, 'etag': None, 'last_modified': None,
        'reason': reason, 'validation_count': count,
    }


def test_validation_request_rejects_non_numeric_validation_count(recent_validators):
    with pytest.raises(ValueError, match='not-a-count'):
        refresh.validation_request(
            {**recent_validators, 'validation_count': 'not-a-count'},
            strict_exhaustive=False, now=NOW,
        )


@pytest.mark.parametrize('text', [None, '', ' \r\n\t'])
def test_compare_reports_unreadable_text(text):
    assert refresh.compare({'text': _hash('a'), 'raw': 'old'}, text, 'new') == {
        'state': 'unreadable',
    }


@pytest.mark.parametrize('previous, raw, expected, review', [
    ({}, 'old', 'unverified', False),
    ({'text': _hash('a'), 'raw': 'old'}, 'old', 'unchanged', False),
    ({'text': _hash('a'), 'raw': 'old'}, 'new', 'raw_changed', True),
    ({'text': _hash('a'), 'raw': 'old'}, None, 'text_equal_only', True),
    ({'text': _hash('a')}, 'old', 'text_equal_only', True),
])
def test_compare_baseline_states(previous, raw, expected, review):
    assert refresh.compare(previous, 'a', raw) == {
        'state': expected, 'text': _hash('a'), 'normalized_text': _hash('a'),
        'normalization_version': 'nfc-lf-trim-v1', 'raw': raw,
        'text_components': {}, 'artifact_components': {},
        'semantic_review_required': review,
    }


def test_compare_recognizes_formatting_only_change():
    before = 'Café\nNext line'
    after = 'Cafe\u0301  \r\nNext line\r\n'

    actual = refresh.compare(
        {'text': _hash(before), 'normalized_text_hash': _hash(before), 'raw': 'old'},
        after, 'new', previous_text=before,
    )

    assert actual['state'] == 'formatting_changed'
    assert actual['text'] == _hash(after)
    assert actual['normalized_text'] == _hash(before)
    assert actual['semantic_review_required'] is True
    assert set(actual['text_components']) == {'paragraph', 'heading', 'sentence', 'table_row'}
    for diff in actual['text_components'].values():
        assert diff == {
            'added': [], 'removed': [], 'modified': [], 'relocated': [],
            'added_count': 0, 'removed_count': 0,
        }


@pytest.mark.parametrize('raw, expected', [
    ('old', 'extraction_changed'), ('new', 'non_text_changed'),
])
def test_compare_classifies_artifact_changes_with_same_or_different_raw_bytes(raw, expected):
    text = 'Same visible text'
    result = refresh.compare(
        {'text': _hash(text), 'raw': 'old'}, text, raw, previous_text=text,
        before_artifacts={'asset': ['old-image'], 'table': ['old-table']},
        after_artifacts={'asset': ['new-image'], 'table': ['new-table']},
    )

    assert result['state'] == expected
    assert result['semantic_review_required'] is True
    assert result['raw'] == raw
    for kind, old_hash, new_hash in [
        ('asset', 'old-image', 'new-image'), ('table', 'old-table', 'new-table'),
    ]:
        assert result['artifact_components'][kind] == {
            'added': [], 'removed': [], 'relocated': [],
            'added_count': 0, 'removed_count': 0,
            'modified': [{
                'from': 0, 'to': 0,
                'before': {'position': 0, 'hash': old_hash, 'text': ''},
                'after': {'position': 0, 'hash': new_hash, 'text': ''},
            }],
        }


@pytest.mark.parametrize('middle', ['کشت آزمایشی', 'عدد ۴۲', '', 'یک بند\nیک بند'])
def test_middle_edits_are_not_hidden_by_matching_edges(middle):
    before = 'آغاز\nمقدار ۴۱\nپایان'
    after = 'آغاز\n' + middle + '\nپایان'

    result = refresh.compare({'text': _hash(before)}, after, None)

    assert result['state'] == 'text_changed'
    assert result['text'] == _hash(after)
    assert result['semantic_review_required'] is True


def test_compare_detects_edits_in_late_pages():
    original = 'first\ncommon\nlast'
    baseline = {'text': _hash(original), 'raw': _hash(original)}
    changed = []
    for page_number in range(1, 2021):
        page = original.replace('common', str(page_number)) if page_number in (1979, 2020) else original
        state = refresh.compare(baseline, page, _hash(page))['state']
        if state != 'unchanged':
            changed.append((page_number, state))

    assert changed == [(1979, 'text_changed'), (2020, 'text_changed')]


def test_compare_reports_middle_paragraph_and_sentence_replacement():
    before = 'First paragraph.\n\nCommon paragraph.\n\nLast paragraph.'
    replacement = 'Common paragraph with unique sentence 42 kg.'
    after = before.replace('Common paragraph.', replacement)

    result = refresh.compare({'text': _hash(before)}, after, None, previous_text=before)

    assert result['state'] == 'text_changed'
    assert result['semantic_review_required'] is True
    for kind in ('paragraph', 'sentence'):
        diff = result['text_components'][kind]
        change, = diff['modified']
        assert change['from'] == change['to'] == 1
        assert change['before']['text'] == 'Common paragraph.'
        assert change['after']['text'] == replacement
        assert diff['added_count'] == diff['removed_count'] == 0


@pytest.mark.parametrize('before, after, required', [
    ('Use 20 mg daily.', 'Use 25 mg daily.', {'20 mg', '25 mg'}),
    ('Use 20 mg daily.', 'Use 20 mcg daily.', {'20 mg', '20 mcg'}),
    ('The result may occur.', 'The result must occur.', {'may', 'must'}),
    ('The result is safe.', 'The result is not safe.', {'not'}),
    ('Valid on 2026-12-15.', 'Valid on 2027-12-15.', {'2026-12-15', '2027-12-15'}),
])
def test_compare_keeps_changed_claim_tokens_available_for_review(before, after, required):
    result = refresh.compare({'text': _hash(before)}, after, 'new', previous_text=before)

    change, = result['text_components']['sentence']['modified']
    assert change['before']['text'] == before
    assert change['after']['text'] == after
    assert required <= set(change['before']['critical_tokens'] + change['after']['critical_tokens'])
    assert result['state'] == 'text_changed'
    assert result['semantic_review_required'] is True
