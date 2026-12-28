import uuid

from app.services import knowledge_representation as kr


def _json_data(**overrides):
    data = {
        'id': 'ko-123',
        'canonical_name': 'Taranjabin',
        'object_type': 'plant',
        'knowledge_version': 3,
        'description': 'A sweet exudate.',
        'updated_at': '2026-12-24T12:00:00+00:00',
        'claims': [
            {'predicate': 'contains', 'object_value': 'mannitol', 'is_established': True},
            {'predicate': 'color', 'object_value': None, 'is_established': True},
            {'predicate': 'draft', 'object_value': 'not public', 'is_established': False},
        ],
    }
    data.update(overrides)
    return data


def test_to_json_ld_returns_none_when_canonical_object_is_unavailable(monkeypatch):
    calls = {}

    def fake_to_json(db, *, knowledge_object_id, organization_id):
        calls['db'] = db
        calls['knowledge_object_id'] = knowledge_object_id
        calls['organization_id'] = organization_id
        return None

    monkeypatch.setattr(kr, 'to_json', fake_to_json)
    db = object()
    ko_id = uuid.uuid4()
    org_id = uuid.uuid4()

    assert kr.to_json_ld(db, knowledge_object_id=ko_id, organization_id=org_id) is None
    assert calls == {
        'db': db,
        'knowledge_object_id': ko_id,
        'organization_id': org_id,
    }


def test_to_json_ld_maps_only_established_claims_and_optional_metadata(monkeypatch):
    data = _json_data()
    monkeypatch.setattr(kr, 'to_json', lambda db, **kwargs: data)

    result = kr.to_json_ld(
        object(), knowledge_object_id=uuid.uuid4(), organization_id=uuid.uuid4()
    )

    assert result == {
        '@context': 'https://schema.org',
        '@type': 'DefinedTerm',
        '@id': 'urn:aiol:knowledge:ko-123',
        'name': 'Taranjabin',
        'termCode': 'plant',
        'version': 3,
        'description': 'A sweet exudate.',
        'dateModified': '2026-12-24T12:00:00+00:00',
        'additionalProperty': [
            {
                '@type': 'PropertyValue',
                'name': 'contains',
                'value': 'mannitol',
            },
            {
                '@type': 'PropertyValue',
                'name': 'color',
                'value': '',
            },
        ],
    }


def test_to_json_ld_omits_optional_fields_when_absent(monkeypatch):
    data = _json_data(
        description='',
        updated_at=None,
        claims=[
            {'predicate': 'draft', 'object_value': 'not public', 'is_established': False}
        ],
    )
    monkeypatch.setattr(kr, 'to_json', lambda db, **kwargs: data)

    result = kr.to_json_ld(
        object(), knowledge_object_id=uuid.uuid4(), organization_id=uuid.uuid4()
    )

    assert result == {
        '@context': 'https://schema.org',
        '@type': 'DefinedTerm',
        '@id': 'urn:aiol:knowledge:ko-123',
        'name': 'Taranjabin',
        'termCode': 'plant',
        'version': 3,
    }
    assert 'description' not in result
    assert 'dateModified' not in result
    assert 'additionalProperty' not in result


def _create_knowledge_object(client, headers, name='Taranjabin', description='A sweet exudate.'):
    payload = {'canonical_name': name, 'object_type': 'plant'}
    if description is not None:
        payload['description'] = description
    response = client.post('/api/v1/knowledge', json=payload, headers=headers)
    assert response.status_code in (200, 201)
    return response.json()


def _create_knowledge_object_with_draft_claim(client, headers):
    ko = _create_knowledge_object(client, headers)
    entity_response = client.post(
        '/api/v1/entities',
        json={
            'knowledge_object_id': ko['id'],
            'entity_type': 'plant',
            'canonical_name': 'Taranjabin',
        },
        headers=headers,
    )
    assert entity_response.status_code in (200, 201)
    entity = entity_response.json()

    claim_response = client.post(
        '/api/v1/claims',
        json={
            'knowledge_object_id': ko['id'],
            'subject_entity_id': entity['id'],
            'predicate': 'contains',
            'object_value': 'mannitol',
        },
        headers=headers,
    )
    assert claim_response.status_code in (200, 201)
    return ko, claim_response.json()


def test_jsonld_endpoint_is_scoped_to_the_owning_tenant(client, register_org):
    owner = register_org()
    other = register_org()
    ko = _create_knowledge_object(client, owner['headers'], name='Empty', description=None)

    own_response = client.get(
        f'/api/v1/knowledge/{ko["id"]}/jsonld', headers=owner['headers']
    )
    assert own_response.status_code == 200
    document = own_response.json()
    assert document['@context'] == 'https://schema.org'
    assert document['@type'] == 'DefinedTerm'
    assert document['@id'] == f'urn:aiol:knowledge:{ko["id"]}'
    assert document['name'] == 'Empty'
    assert document['termCode'] == 'plant'
    assert 'version' in document
    assert 'description' not in document
    assert 'additionalProperty' not in document

    cross_tenant_response = client.get(
        f'/api/v1/knowledge/{ko["id"]}/jsonld', headers=other['headers']
    )
    assert cross_tenant_response.status_code == 404


def test_jsonld_endpoint_does_not_publish_draft_claims(client, register_org):
    org = register_org()
    ko, _ = _create_knowledge_object_with_draft_claim(client, org['headers'])

    response = client.get(
        f'/api/v1/knowledge/{ko["id"]}/jsonld', headers=org['headers']
    )
    assert response.status_code == 200
    document = response.json()
    assert document['@type'] == 'DefinedTerm'
    assert 'additionalProperty' not in document
    assert 'mannitol' not in str(document)

    representation = client.get(
        f'/api/v1/knowledge/{ko["id"]}/representation', headers=org['headers']
    )
    assert representation.status_code == 200
    data = representation.json()
    assert data['claims'][0]['is_established'] is False
    assert 'mannitol' in str(data['claims'])
