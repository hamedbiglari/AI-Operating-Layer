from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.services import claim_evidence_service as service


class _ScalarResult:
    def __init__(self, value):
        self._value = value

    def scalar_one_or_none(self):
        return self._value


class _RecordingSession:
    def __init__(self, source_owner):
        self.source_owner = source_owner
        self.statements = []

    def execute(self, statement):
        self.statements.append(statement)
        return _ScalarResult(self.source_owner)


def test_link_claim_evidence_rejects_evidence_owned_by_another_source_owner(monkeypatch):
    organization_id = uuid4()
    claim_id = uuid4()
    evidence_id = uuid4()
    actor_user_id = uuid4()
    source_owner_id = uuid4()

    claim = SimpleNamespace(id=claim_id, knowledge_object_id=uuid4())
    evidence = SimpleNamespace(id=evidence_id, source_id=uuid4())
    db = _RecordingSession(source_owner=source_owner_id)

    claim_lookups = []
    evidence_lookups = []

    def fake_get_claim_or_404(db_arg, *, claim_id, organization_id, user_id):
        claim_lookups.append((db_arg, claim_id, organization_id, user_id))
        return claim

    def fake_get_evidence_or_404(db_arg, *, evidence_id, organization_id, user_id):
        evidence_lookups.append((db_arg, evidence_id, organization_id, user_id))
        return evidence

    monkeypatch.setattr(service, 'get_claim_or_404', fake_get_claim_or_404)
    monkeypatch.setattr(service, 'get_evidence_or_404', fake_get_evidence_or_404)

    with pytest.raises(HTTPException) as exc_info:
        service.link_claim_evidence(
            db,
            organization_id=organization_id,
            claim_id=claim_id,
            evidence_id=evidence_id,
            relation=SimpleNamespace(value='supports'),
            weight=1.0,
            notes='source ownership regression',
            actor_user_id=actor_user_id,
        )

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == 'Evidence not found'
    assert claim_lookups == [(db, claim_id, organization_id, actor_user_id)]
    assert evidence_lookups == [(db, evidence_id, organization_id, actor_user_id)]
    assert len(db.statements) == 1
