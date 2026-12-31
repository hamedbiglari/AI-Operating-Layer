from types import SimpleNamespace
from uuid import uuid4

from app.api.v1 import ai


def _payload(**overrides):
    values = {
        "purchase_intent": "ready",
        "knowledge_object_id": None,
        "category": None,
        "limit": 5,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _identity():
    return SimpleNamespace(
        organization_id=uuid4(),
        installation_id=uuid4(),
    )


def test_ask_reports_rejected_candidates_in_coverage_caveats(monkeypatch):
    identity = _identity()
    explanation = "No eligible products matched the request."
    rejected = [SimpleNamespace(product_id=uuid4(), reason={"caveats": ["ineligible"]})]

    def fake_recommend(db, **kwargs):
        assert db is None
        assert kwargs["organization_id"] == identity.organization_id
        assert kwargs["actor_user_id"] == identity.installation_id
        assert kwargs["persist"] is False
        return [], explanation, [], rejected

    monkeypatch.setattr(ai, "_require", lambda identity, scope: None)
    monkeypatch.setattr(ai.recommendation_service, "recommend", fake_recommend)

    response = ai.ask(_payload(), identity=identity, db=None)

    expected_exclusion = "1 candidate product(s) were excluded as ineligible."
    assert response.answerable is False
    assert response.reason == explanation
    assert response.products == []
    assert response.coverage.claim_count == 1
    assert response.coverage.approved_claim_count == 0
    assert response.coverage.unverified_claim_count == 1
    assert response.coverage.evidence_state == ai.SignalState.UNKNOWN
    assert response.coverage.caveats == [explanation, expected_exclusion]
    assert response.coverage.has_knowledge_object is False


def test_ask_omits_rejected_candidate_caveat_when_none_were_rejected(monkeypatch):
    identity = _identity()
    explanation = "No eligible products matched the request."

    def fake_recommend(db, **kwargs):
        return [], explanation, [], []

    monkeypatch.setattr(ai, "_require", lambda identity, scope: None)
    monkeypatch.setattr(ai.recommendation_service, "recommend", fake_recommend)

    response = ai.ask(_payload(purchase_intent="researching"), identity=identity, db=None)

    assert response.answerable is False
    assert response.coverage.claim_count == 0
    assert response.coverage.approved_claim_count == 0
    assert response.coverage.unverified_claim_count == 0
    assert response.coverage.caveats == [explanation]
