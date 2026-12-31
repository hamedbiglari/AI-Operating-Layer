from types import SimpleNamespace
from uuid import UUID

import pytest
from pydantic import SecretStr

from app.integrations.memory import walrus as walrus_adapter


ORG_ID = UUID('00000000-0000-0000-0000-000000000001')
OTHER_ORG_ID = UUID('abcdef01-2345-6789-abcd-ef0123456789')
API_URL = 'https://walrus.example.invalid'


@pytest.fixture
def walrus(monkeypatch):
    config = SimpleNamespace(WALRUS_API_URL=None, WALRUS_DELEGATE_KEY=None)
    monkeypatch.setattr(walrus_adapter, 'settings', config)
    return walrus_adapter


@pytest.mark.parametrize(
    ('url', 'key'),
    [(None, None), (None, SecretStr('test-key')), ('', SecretStr('test-key')), (API_URL, None)],
    ids=['unconfigured', 'missing-url', 'empty-url', 'missing-key'],
)
def test_health_reports_disconnected_for_incomplete_configuration(walrus, url, key):
    walrus.settings.WALRUS_API_URL = url
    walrus.settings.WALRUS_DELEGATE_KEY = key

    result = walrus.health()

    assert isinstance(result, walrus.WalrusHealth)
    assert result.status == 'DISCONNECTED'
    assert result.detail == 'Walrus is not configured; native memory only.'


def test_health_reflects_configuration_changes(walrus):
    assert walrus.health().status == 'DISCONNECTED'

    walrus.settings.WALRUS_API_URL = API_URL
    walrus.settings.WALRUS_DELEGATE_KEY = SecretStr('test-key')
    configured = walrus.health()

    assert isinstance(configured, walrus.WalrusHealth)
    assert configured.status == 'BLOCKED_EXTERNAL_DEPENDENCY'
    assert configured.detail == (
        'Walrus is configured but its API contract has not been verified; '
        'no client is implemented.'
    )

    walrus.settings.WALRUS_DELEGATE_KEY = None
    assert walrus.health().status == 'DISCONNECTED'


def test_namespace_for_uses_canonical_uuid_and_distinguishes_organizations(walrus):
    first = walrus.namespace_for(ORG_ID)
    second = walrus.namespace_for(OTHER_ORG_ID)

    assert first == 'org-00000000-0000-0000-0000-000000000001'
    assert second == 'org-abcdef01-2345-6789-abcd-ef0123456789'
    assert walrus.namespace_for(UUID('ABCDEF01-2345-6789-ABCD-EF0123456789')) == second


@pytest.mark.parametrize('configured', [False, True], ids=['disconnected', 'configured'])
def test_recall_returns_empty_results_with_default_and_zero_limit(walrus, configured):
    if configured:
        walrus.settings.WALRUS_API_URL = API_URL
        walrus.settings.WALRUS_DELEGATE_KEY = SecretStr('test-key')

    assert walrus.recall(ORG_ID, 'project decisions') == []
    assert walrus.recall(OTHER_ORG_ID, '', limit=0) == []


def test_mutating_one_recall_result_does_not_affect_later_calls(walrus):
    results = walrus.recall(ORG_ID, 'project decisions')
    assert results == []

    results.append({'text': 'caller-local result'})

    assert walrus.recall(ORG_ID, 'project decisions') == []
    assert walrus.recall(OTHER_ORG_ID, 'project decisions') == []
