import uuid
from datetime import datetime, timezone

from fastapi.testclient import TestClient
from sqlalchemy import update

from app.models.document_artifact import DocumentConversion
from app.models.document_element import DocumentElement
from app.models.enums import DocumentConversionStatus
from app.models.evidence import Evidence


def _post(client: TestClient, headers: dict, path: str, body: dict) -> dict:
    response = client.post(path, json=body, headers=headers)
    assert response.status_code in (200, 201), response.text
    return response.json()


def _ko(client: TestClient, headers: dict) -> tuple[dict, dict]:
    ko = _post(client, headers, '/api/v1/knowledge', {'canonical_name': 'Taranjabin', 'object_type': 'plant'})
    subject = _post(
        client,
        headers,
        '/api/v1/entities',
        {'knowledge_object_id': ko['id'], 'entity_type': 'plant', 'canonical_name': 'Taranjabin'},
    )
    return ko, subject


def _claim(client: TestClient, headers: dict, ko: dict, subject: dict, value: str) -> dict:
    return _post(
        client,
        headers,
        '/api/v1/claims',
        {
            'knowledge_object_id': ko['id'],
            'subject_entity_id': subject['id'],
            'predicate': 'contains',
            'object_value': value,
        },
    )


def _evidence(client: TestClient, headers: dict, source: dict, document: dict) -> dict:
    return _post(
        client,
        headers,
        '/api/v1/evidence',
        {'source_id': source['id'], 'summary': 'A finding.', 'document_id': document['id']},
    )


def _link(client: TestClient, headers: dict, claim: dict, evidence: dict, relation: str = 'supports') -> dict:
    return _post(
        client,
        headers,
        '/api/v1/claim-evidence',
        {'claim_id': claim['id'], 'evidence_id': evidence['id'], 'relation': relation},
    )


def _get(client: TestClient, headers: dict, ko: dict):
    return client.get('/api/v1/knowledge/' + ko['id'] + '/provenance', headers=headers)


def _required_column_value(column):
    type_name = type(column.type).__name__.lower()
    enum_values = getattr(column.type, 'enums', None)
    if enum_values:
        return enum_values[0]
    if column.name == 'element_type':
        return 'paragraph'
    if 'uuid' in type_name:
        return uuid.uuid4()
    if 'bool' in type_name:
        return False
    if 'date' in type_name or 'time' in type_name:
        return datetime.now(timezone.utc)
    if 'int' in type_name:
        return 1
    if 'float' in type_name or 'numeric' in type_name or 'decimal' in type_name:
        return 0.0
    if 'json' in type_name:
        return {}
    if 'binary' in type_name:
        return b'x'
    return 'x'


def _add_document_element(
    db_session,
    *,
    organization_id,
    document_id,
    conversion_id,
    reading_order,
):
    element = DocumentElement(
        organization_id=organization_id,
        document_id=document_id,
        conversion_id=conversion_id,
    )
    known_names = {'organization_id', 'document_id', 'conversion_id'}
    for column in DocumentElement.__table__.columns:
        if column.name in known_names:
            continue
        if column.name in {'reading_order', 'element_index'}:
            setattr(element, column.name, reading_order)
            continue
        if getattr(element, column.name, None) is not None:
            continue
        if column.default is not None or column.server_default is not None:
            continue
        if column.nullable:
            continue
        setattr(element, column.name, _required_column_value(column))
    db_session.add(element)
    db_session.flush()
    return element


def test_document_element_conversion_provenance_is_matched_to_evidence_document(
    client: TestClient, register_org, db_session
) -> None:
    headers = register_org()['headers']
    ko, subject = _ko(client, headers)
    claim = _claim(client, headers, ko, subject, 'mannitol')
    source = _post(
        client,
        headers,
        '/api/v1/sources',
        {'source_type': 'scientific_paper', 'title': 'Review 2025'},
    )
    document = _post(
        client,
        headers,
        '/api/v1/documents?source_id=' + source['id'],
        {'title': 'Paper', 'content': 't'},
    )
    other_document = _post(
        client,
        headers,
        '/api/v1/documents?source_id=' + source['id'],
        {'title': 'Other paper', 'content': 't'},
    )
    organization_id = uuid.UUID(document['organization_id'])
    document_id = uuid.UUID(document['id'])
    other_document_id = uuid.UUID(other_document['id'])

    conversion = DocumentConversion(
        organization_id=organization_id,
        document_id=document_id,
        original_filename='p.pdf',
        source_hash='0' * 64,
        source_size_bytes=1,
        source_mime_type='application/pdf',
        converter_name='markitdown',
        converter_version='0.1.7',
        conversion_status=DocumentConversionStatus.SUCCEEDED,
        warnings={
            'url_provenance': {
                'requested_url': 'https://example.com/paper?utm=1',
                'normalized_url': 'https://example.com/paper',
                'final_url': 'https://example.com/paper?download=1',
            }
        },
    )
    db_session.add(conversion)
    db_session.flush()

    matching_element = _add_document_element(
        db_session,
        organization_id=organization_id,
        document_id=document_id,
        conversion_id=conversion.id,
        reading_order=1,
    )
    mismatched_element = _add_document_element(
        db_session,
        organization_id=organization_id,
        document_id=other_document_id,
        conversion_id=conversion.id,
        reading_order=2,
    )

    matching_evidence = _evidence(client, headers, source, document)
    mismatched_evidence = _evidence(client, headers, source, document)
    _link(client, headers, claim, matching_evidence)
    _link(client, headers, claim, mismatched_evidence)

    db_session.execute(
        update(Evidence)
        .where(Evidence.id == uuid.UUID(matching_evidence['id']))
        .values(document_element_id=matching_element.id)
    )
    db_session.execute(
        update(Evidence)
        .where(Evidence.id == uuid.UUID(mismatched_evidence['id']))
        .values(document_element_id=mismatched_element.id)
    )
    db_session.flush()

    response = _get(client, headers, ko)
    assert response.status_code == 200, response.text
    body = response.json()

    matching_payload = body['evidence'][matching_evidence['id']]
    mismatched_payload = body['evidence'][mismatched_evidence['id']]
    assert matching_payload['document_element_id'] == str(matching_element.id)
    assert matching_payload['url_provenance'] == {
        'requested_url': 'https://example.com/paper?utm=1',
        'normalized_url': 'https://example.com/paper',
        'final_url': 'https://example.com/paper?download=1',
        'redirect_chain': None, 'status_code': None,
        'content_type': None, 'retrieved_bytes': None,
    }
    assert mismatched_payload['document_element_id'] == str(mismatched_element.id)
    assert mismatched_payload['url_provenance'] is None
