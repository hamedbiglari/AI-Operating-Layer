"""Regression coverage for canonical Markdown representation."""

from types import SimpleNamespace
from uuid import uuid4

from app.services import knowledge_representation as representation


def test_to_markdown_returns_none_when_knowledge_object_is_missing(monkeypatch):
    calls = []

    def fake_load(db, *, knowledge_object_id, organization_id):
        calls.append((db, knowledge_object_id, organization_id))
        return None, [], []

    monkeypatch.setattr(representation, '_load', fake_load)

    db = object()
    knowledge_object_id = uuid4()
    organization_id = uuid4()

    result = representation.to_markdown(
        db,
        knowledge_object_id=knowledge_object_id,
        organization_id=organization_id,
    )

    assert result is None
    assert calls == [(db, knowledge_object_id, organization_id)]


def test_markdown_omits_unverified_warning_when_every_claim_has_verified_evidence(monkeypatch):
    knowledge_object_id = uuid4()
    organization_id = uuid4()
    ko = SimpleNamespace(
        id=knowledge_object_id,
        canonical_name='Taranjabin',
        object_type='plant',
        status=SimpleNamespace(value='approved'),
        version=3,
        updated_at=None,
        description='A sweet exudate.',
    )
    claim = SimpleNamespace(
        predicate='contains',
        object_value='mannitol',
        object_entity_id=None,
        status=SimpleNamespace(value='approved'),
        evidence_strength=SimpleNamespace(value='verified'),
        evidence_links=[],
    )

    monkeypatch.setattr(
        representation,
        '_load',
        lambda db, **kwargs: (ko, [claim], []),
    )

    body = representation.to_markdown(
        object(),
        knowledge_object_id=knowledge_object_id,
        organization_id=organization_id,
    )

    assert body is not None
    assert '# Taranjabin' in body
    assert '| contains mannitol | approved | verified | 0 |' in body
    assert 'claims have no verified evidence' not in body
    assert 'must not be cited as established' not in body
    assert f'`{knowledge_object_id}`' in body


def test_markdown_endpoint_returns_404_for_unknown_knowledge_object(client, register_org):
    org = register_org()
    response = client.get(
        f'/api/v1/knowledge/{uuid4()}/markdown',
        headers=org['headers'],
    )

    assert response.status_code == 404
