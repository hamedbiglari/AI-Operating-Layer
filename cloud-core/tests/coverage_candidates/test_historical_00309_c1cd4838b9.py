from __future__ import annotations

import uuid

import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr

from app.core.config import settings
from app.models.ai_center import AIProviderAccount
from app.services import ai_center_service

B = '/api/v1/ai-center'


@pytest.fixture(autouse=True)
def cred_key(monkeypatch):
    monkeypatch.setattr(settings, 'AI_CREDENTIAL_KEY', SecretStr(Fernet.generate_key().decode()))


@pytest.fixture()
def org(funded_register_org):
    return funded_register_org()


def _mk_provider(client, headers):
    response = client.post(
        f'{B}/providers',
        headers=headers,
        json={'name': 'Anthropic', 'adapter_key': 'anthropic', 'official_url': 'https://example.com'},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _mk_account(client, headers, provider_id, label='A'):
    response = client.post(
        f'{B}/accounts',
        headers=headers,
        json={'provider_id': provider_id, 'label': label},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _account(db_session, payload):
    return db_session.get(AIProviderAccount, uuid.UUID(payload['id']))


class _FakeAdapter:
    def __init__(self, result, http_status, message):
        self.result = result
        self.http_status = http_status
        self.message = message
        self.calls = 0

    def test_connection(self):
        self.calls += 1
        return self.result, self.http_status, self.message


def _patch_adapter_for(monkeypatch, adapter, reason=None):
    def fake_adapter_for(db, account):
        return adapter, reason

    monkeypatch.setattr(ai_center_service, 'adapter_for', fake_adapter_for)


def test_connection_returns_blocked_when_no_adapter(client, db_session, org, monkeypatch):
    headers = org['headers']
    provider = _mk_provider(client, headers)
    payload = _mk_account(client, headers, provider['id'])
    account = _account(db_session, payload)
    assert account.credential_last_tested_at is None

    _patch_adapter_for(monkeypatch, None, reason='no adapter implemented')

    result = ai_center_service.test_connection(db_session, account)

    assert result == {
        'result': 'BLOCKED_EXTERNAL_DEPENDENCY',
        'message': 'no adapter implemented',
        'http_status': None,
    }
    db_session.expire_all()
    reloaded = db_session.get(AIProviderAccount, account.id)
    assert reloaded.credential_last_tested_at is None


@pytest.mark.parametrize(
    ('probe_result', 'http_status', 'message', 'expected_health'),
    [
        ('PASS', 200, 'ok', 'healthy'),
        ('PARTIAL', 200, 'degraded response', 'degraded'),
        ('FAIL', 401, 'unauthorized', 'auth_failed'),
        ('FAIL', 403, 'forbidden', 'auth_failed'),
        ('FAIL', 429, 'too many requests', 'rate_limited'),
        ('FAIL', 500, 'provider internal error', 'unavailable'),
        ('ERROR', None, 'connection failed', 'unavailable'),
    ],
)
def test_connection_records_health_from_probe_result(
    client,
    db_session,
    org,
    monkeypatch,
    probe_result,
    http_status,
    message,
    expected_health,
):
    headers = org['headers']
    provider = _mk_provider(client, headers)
    payload = _mk_account(client, headers, provider['id'])
    account = _account(db_session, payload)
    assert account.credential_last_tested_at is None

    adapter = _FakeAdapter(probe_result, http_status, message)
    _patch_adapter_for(monkeypatch, adapter)

    result = ai_center_service.test_connection(db_session, account)

    assert adapter.calls == 1
    assert result == {
        'result': probe_result,
        'message': message,
        'http_status': http_status,
    }
    db_session.expire_all()
    reloaded = db_session.get(AIProviderAccount, account.id)
    assert reloaded.health_status == expected_health
    assert reloaded.credential_last_tested_at is not None
