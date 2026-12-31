import uuid
from types import SimpleNamespace

from app.api.v1.ai import (
    AdapterScope,
    ClaimEvidenceStrength,
    ClaimStatus,
    SignalState,
    get_knowledge,
)


class _ScalarResult:
    def __init__(self, value):
        self._value = value

    def scalar_one_or_none(self):
        return self._value


class _Scalars:
    def __init__(self, values):
        self._values = list(values)

    def all(self):
        return list(self._values)


class _ExecuteResult:
    def __init__(self, values):
        self._values = list(values)

    def scalars(self):
        return _Scalars(self._values)


class _FakeSession:
    def __init__(self, knowledge_object, claims):
        self._results = [
            _ScalarResult(knowledge_object),
            _ExecuteResult(claims),
        ]

    def execute(self, statement):
        assert self._results, 'unexpected extra execute()'
        return self._results.pop(0)


class _Identity:
    def __init__(self, organization_id):
        self.organization_id = organization_id
        self.scopes = {AdapterScope.KNOWLEDGE_READ}
        self.permissions = self.scopes
        self.allowed_scopes = self.scopes
        self.adapter_scopes = self.scopes
        self.machine_scopes = self.scopes

    def has_scope(self, scope):
        return scope in self.scopes

    def __contains__(self, scope):
        return scope in self.scopes


def _neutral_evidence_strength():
    excluded = {
        ClaimEvidenceStrength.CONFLICTING,
        ClaimEvidenceStrength.UNVERIFIED,
    }
    for member in ClaimEvidenceStrength:
        if member not in excluded:
            return member
    raise AssertionError('ClaimEvidenceStrength has no neutral member')


def _knowledge_object(organization_id):
    return SimpleNamespace(
        id=uuid.uuid4(),
        organization_id=organization_id,
        canonical_name='Acme',
        object_type='organization',
    )


def _claim(*, status, evidence_strength, evidence_links=None):
    return SimpleNamespace(
        id=uuid.uuid4(),
        predicate='has_status',
        object_value='verified',
        object_entity_id=None,
        status=status,
        evidence_strength=evidence_strength,
        evidence_links=evidence_links or [],
    )


def _call_get_knowledge(knowledge_object, claims):
    return get_knowledge(
        knowledge_object_id=knowledge_object.id,
        identity=_Identity(knowledge_object.organization_id),
        db=_FakeSession(knowledge_object, claims),
    )


def test_conflicting_evidence_sets_conflicting_state_and_caveat():
    organization_id = uuid.uuid4()
    knowledge_object = _knowledge_object(organization_id)
    claim = _claim(
        status=ClaimStatus.APPROVED,
        evidence_strength=ClaimEvidenceStrength.CONFLICTING,
    )

    response = _call_get_knowledge(knowledge_object, [claim])

    assert response.coverage.claim_count == 1
    assert response.coverage.approved_claim_count == 1
    assert response.coverage.disputed_claim_count == 1
    assert response.coverage.unverified_claim_count == 0
    assert response.coverage.evidence_state == SignalState.CONFLICTING
    assert response.claims[0].is_disputed is True
    assert response.claims[0].verified_evidence_count == 0
    assert any(
        'disputed or supported by conflicting evidence' in caveat
        for caveat in response.coverage.caveats
    )


def test_approved_claim_with_verified_evidence_is_established():
    organization_id = uuid.uuid4()
    knowledge_object = _knowledge_object(organization_id)
    verified_link = SimpleNamespace(
        evidence=SimpleNamespace(status=SimpleNamespace(value='verified'))
    )
    claim = _claim(
        status=ClaimStatus.APPROVED,
        evidence_strength=_neutral_evidence_strength(),
        evidence_links=[verified_link],
    )

    response = _call_get_knowledge(knowledge_object, [claim])

    assert response.coverage.approved_claim_count == 1
    assert response.coverage.disputed_claim_count == 0
    assert response.coverage.unverified_claim_count == 0
    assert response.coverage.evidence_state == SignalState.ESTABLISHED
    assert response.claims[0].verified_evidence_count == 1
    assert response.coverage.caveats == []


def test_disputed_status_without_conflicting_evidence_is_counted_and_caveated():
    organization_id = uuid.uuid4()
    knowledge_object = _knowledge_object(organization_id)
    claim = _claim(
        status=ClaimStatus.DISPUTED,
        evidence_strength=_neutral_evidence_strength(),
    )

    response = _call_get_knowledge(knowledge_object, [claim])

    assert response.claims[0].is_disputed is False
    assert response.coverage.disputed_claim_count == 1
    assert response.coverage.evidence_state == SignalState.CONFLICTING
    assert any(
        'disputed or supported by conflicting evidence' in caveat
        for caveat in response.coverage.caveats
    )
