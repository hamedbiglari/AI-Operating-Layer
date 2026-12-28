import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

import pytest
from pydantic import ValidationError


@pytest.fixture
def campaigns(monkeypatch, tmp_path):
    with monkeypatch.context() as config:
        config.chdir(tmp_path)
        from app.api.v1 import email_campaigns

    return email_campaigns


@pytest.fixture
def dispatch_delay(monkeypatch):
    delay = Mock(name='dispatch_email_outbox.delay')
    tasks = ModuleType('app.workers.tasks')
    tasks.dispatch_email_outbox = SimpleNamespace(delay=delay)
    monkeypatch.setitem(sys.modules, tasks.__name__, tasks)
    return delay


def test_kick_email_outbox_requests_one_dispatch(campaigns, dispatch_delay):
    assert campaigns._kick_email_outbox() is None
    dispatch_delay.assert_called_once_with()


def test_kick_email_outbox_swallows_dispatch_failure_and_allows_later_kick(
    campaigns, dispatch_delay,
):
    dispatch_delay.side_effect = [ConnectionError('broker unavailable'), None]

    assert campaigns._kick_email_outbox() is None
    dispatch_delay.assert_called_once_with()

    dispatch_delay.reset_mock()
    assert campaigns._kick_email_outbox() is None
    dispatch_delay.assert_called_once_with()


def test_kick_email_outbox_tolerates_unavailable_worker_module(campaigns, monkeypatch):
    monkeypatch.setitem(sys.modules, 'app.workers.tasks', None)

    assert campaigns._kick_email_outbox() is None


def test_campaign_update_requires_at_least_one_field(campaigns):
    with pytest.raises(ValidationError) as exc:
        campaigns.CampaignUpdate()

    errors = exc.value.errors()
    assert len(errors) == 1
    assert errors[0]['loc'] == ()
    assert errors[0]['type'] == 'value_error'
    assert str(errors[0]['ctx']['error']) == 'At least one field is required.'


@pytest.mark.parametrize('field', ['subject_en', 'subject_fa'])
@pytest.mark.parametrize('separator', ['\n', '\r', '\r\n'], ids=['lf', 'cr', 'crlf'])
def test_campaign_update_rejects_multiline_subjects(campaigns, field, separator):
    with pytest.raises(ValidationError) as exc:
        campaigns.CampaignUpdate(**{field: f'First{separator}Second'})

    errors = exc.value.errors()
    assert len(errors) == 1
    assert errors[0]['loc'] == ()
    assert errors[0]['type'] == 'value_error'
    assert str(errors[0]['ctx']['error']) == 'Email subject lines must be a single line.'


@pytest.mark.parametrize(
    'payload',
    [
        {'subject_en': 'Hello', 'subject_fa': 'سلام'},
        {'subject_en': 'a', 'subject_fa': 'س' * 300},
        {'subject_en': None},
        {'enabled': False},
        {'delay_minutes': 0},
    ],
    ids=['bilingual', 'length-limits', 'explicit-null', 'false', 'zero'],
)
def test_campaign_update_preserves_explicit_fields(campaigns, payload):
    update = campaigns.CampaignUpdate(**payload)

    assert update.model_fields_set == set(payload)
    assert update.model_dump(exclude_unset=True) == payload


@pytest.mark.parametrize('field', ['subject_en', 'subject_fa'])
@pytest.mark.parametrize(
    ('subject', 'error_type'),
    [('', 'string_too_short'), ('a' * 301, 'string_too_long')],
    ids=['empty', 'over-limit'],
)
def test_campaign_update_rejects_subjects_outside_field_length_limits(
    campaigns, field, subject, error_type,
):
    with pytest.raises(ValidationError) as exc:
        campaigns.CampaignUpdate(**{field: subject})

    errors = exc.value.errors()
    assert len(errors) == 1
    assert errors[0]['loc'] == (field,)
    assert errors[0]['type'] == error_type
