import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

from app.api.v1 import ai as ai_api


class _Scalars:
    def __init__(self, records):
        self._records = records

    def all(self):
        return list(self._records)


class _Result:
    def __init__(self, records):
        self._records = records

    def scalars(self):
        return _Scalars(self._records)


class _FakeSession:
    def __init__(self, records):
        self.records = records
        self.statements = []

    def execute(self, statement):
        self.statements.append(statement)
        return _Result(self.records)


def _summary(*, verified, rejected, pending_review=0, unverified=0, verified_trust_types=None):
    return SimpleNamespace(
        has_any_record=(verified + rejected + pending_review + unverified) > 0,
        verified=verified,
        rejected=rejected,
        pending_review=pending_review,
        unverified=unverified,
        verified_trust_types=set(verified_trust_types or ()),
    )


def _record(trust_type, claim):
    return SimpleNamespace(
        trust_type=trust_type,
        claim=claim,
        verified_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )


def _invoke(monkeypatch, product_id, summary, records):
    identity = SimpleNamespace(organization_id=uuid.uuid4())
    product = SimpleNamespace(
        id=product_id,
        name="Widget",
        knowledge_object_id=None,
    )

    monkeypatch.setattr(ai_api, "_require", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        ai_api.commerce_contract,
        "get_product",
        lambda db, product_id, organization_id: product,
    )
    monkeypatch.setattr(
        ai_api.commerce_contract,
        "get_trust_summaries",
        lambda db, subject_ids, organization_id: {product_id: summary},
    )

    db = _FakeSession(records)
    response = ai_api.get_product_trust(
        product_id=product_id,
        identity=identity,
        db=db,
    )

    assert len(db.statements) == 1
    return response


def test_rejected_only_trust_is_reported_as_negative(monkeypatch):
    product_id = uuid.uuid4()
    summary = _summary(verified=0, rejected=2)

    response = _invoke(monkeypatch, product_id, summary, records=[])

    assert response.coverage.evidence_state == ai_api.SignalState.NEGATIVE
    assert response.coverage.caveats == [
        "2 trust assertion(s) were reviewed and rejected."
    ]
    assert response.coverage.claim_count == 2
    assert response.coverage.approved_claim_count == 0
    assert response.coverage.disputed_claim_count == 2
    assert response.coverage.unverified_claim_count == 0
    assert response.verified_trust == []


def test_mixed_verified_and_rejected_trust_is_conflicting(monkeypatch):
    product_id = uuid.uuid4()
    summary = _summary(
        verified=2,
        rejected=1,
        pending_review=1,
        verified_trust_types={"certification"},
    )
    records = [
        _record("certification", "verified claim"),
        _record("other_type", "not effectively verified"),
    ]

    response = _invoke(monkeypatch, product_id, summary, records=records)

    assert response.coverage.evidence_state == ai_api.SignalState.CONFLICTING
    assert response.coverage.caveats == [
        "2 verified and 1 rejected trust record(s)."
    ]
    assert response.coverage.claim_count == 4
    assert response.coverage.approved_claim_count == 2
    assert response.coverage.disputed_claim_count == 1
    assert response.coverage.unverified_claim_count == 1
    assert len(response.verified_trust) == 1
    assert response.verified_trust[0].trust_type == "certification"
    assert response.verified_trust[0].claim == "verified claim"
