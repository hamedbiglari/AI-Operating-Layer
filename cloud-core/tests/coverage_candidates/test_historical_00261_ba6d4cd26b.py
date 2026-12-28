"""Database regression tests for saving an organization's web search credential."""

from uuid import UUID

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException
from pydantic import SecretStr
from sqlalchemy import select

from app.models.audit_log import AuditLog
from app.models.knowledge_web_search import KnowledgeWebSearchCredential
from app.security import credential_crypto
from app.services.knowledge_web_search_service import save_credential


@pytest.fixture
def credential_tenant(register_org):
    account = register_org()
    return UUID(account['organization']['id']), UUID(account['user']['id'])


def _credential_query(organization_id):
    return select(KnowledgeWebSearchCredential).where(
        KnowledgeWebSearchCredential.organization_id == organization_id,
    )


def _audit_query(organization_id):
    return select(AuditLog).where(
        AuditLog.organization_id == organization_id,
        AuditLog.action == 'knowledge_web_search.credential_updated',
    )


def test_save_credential_rejects_missing_key_without_writing(
    db_session, credential_tenant, monkeypatch,
):
    organization_id, actor_id = credential_tenant
    monkeypatch.setattr(credential_crypto.settings, 'AI_CREDENTIAL_KEY', None)

    with pytest.raises(HTTPException) as error:
        save_credential(
            db_session, organization_id=organization_id,
            actor_user_id=actor_id, secret='synthetic-search-token',
        )

    assert error.value.status_code == 503
    assert error.value.detail == (
        'Credential encryption is not configured on this server; the search key was not stored.'
    )
    assert db_session.scalars(_credential_query(organization_id)).all() == []
    assert db_session.scalars(_audit_query(organization_id)).all() == []


@pytest.mark.parametrize(
    ('initial_secret', 'initial_last4', 'rotated_secret', 'rotated_last4'),
    [('abc', None, 'four', 'four'), ('four', 'four', 'abc', None)],
    ids=['abc-four', 'four-abc'],
)
def test_save_credential_creates_and_rotates_one_row(
    db_session, credential_tenant, monkeypatch,
    initial_secret, initial_last4, rotated_secret, rotated_last4,
):
    organization_id, actor_id = credential_tenant
    key = Fernet.generate_key()
    monkeypatch.setattr(
        credential_crypto.settings, 'AI_CREDENTIAL_KEY', SecretStr(key.decode('ascii')),
    )
    credential_query = _credential_query(organization_id)
    audit_query = _audit_query(organization_id)
    credential_id = None
    creation_audit_id = None
    initial_ciphertext = None

    for secret, expected_last4 in (
        (initial_secret, initial_last4), (rotated_secret, rotated_last4),
    ):
        status = save_credential(
            db_session, organization_id=organization_id,
            actor_user_id=actor_id, secret=secret,
        )

        db_session.expire_all()
        row = db_session.scalars(credential_query).one()
        assert row.provider == 'brave'
        assert row.configured_by_user_id == actor_id
        assert row.credential_last4 == expected_last4
        assert row.credential_ciphertext != secret
        assert Fernet(key).decrypt(row.credential_ciphertext.encode()).decode() == secret
        assert row.updated_at is not None
        assert status == {
            'provider': 'brave',
            'configured': True,
            'credential_last4': expected_last4,
            'updated_at': row.updated_at,
            'can_configure': True,
        }

        if credential_id is None:
            credential_id = row.id
            initial_ciphertext = row.credential_ciphertext
            audit = db_session.scalars(audit_query).one()
            creation_audit_id = audit.id
            # The insert is flushed by the audit helper after it receives row.id.
            assert audit.resource_id is None
        else:
            assert row.id == credential_id
            assert row.credential_ciphertext != initial_ciphertext
            audits = db_session.scalars(audit_query).all()
            assert len(audits) == 2
            assert creation_audit_id in {entry.id for entry in audits}
            audit = db_session.scalars(audit_query.where(AuditLog.id != creation_audit_id)).one()
            assert audit.resource_id == credential_id

        assert audit.user_id == actor_id
        assert audit.resource_type == 'knowledge_web_search_credential'
        assert audit.new_value == {'provider': 'brave', 'credential_last4': expected_last4}
