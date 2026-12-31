from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models.audit_log import AuditLog
from app.models.document_artifact import DocumentConversion
from app.models.document_element import DocumentElement
from app.models.enums import EvidenceRelation, EvidenceStatus, EvidenceStrength, GraphNodeType
from app.models.evidence import Evidence
from app.models.knowledge_graph_version import KnowledgeGraphVersion
from app.models.relationship import Relationship
from app.models.relationship_evidence import RelationshipEvidence
from app.models.source import Source
from app.services.evidence_service import (
    _element_location,
    _record_evidence_graph_change,
    list_evidence,
    review_evidence,
    update_evidence,
)
from app.services.knowledge_graph_version_service import snapshot_evidence


@pytest.fixture
def records(client, register_org, db_session):
    headers = register_org()['headers']

    def post(path, **body):
        response = client.post(f'/api/v1/{path}', headers=headers, json=body)
        assert response.status_code == 201, response.text
        return response.json()

    source_data = post('sources', source_type='scientific_paper', title='Trial report')
    source = db_session.get(Source, UUID(source_data['id']))
    document = post(f'documents?source_id={source.id}', title='Trial', content='Trial results.')
    return post, source, UUID(document['id'])


def make_evidence(db, post, source, **fields):
    body = post('evidence', source_id=str(source.id), summary='Original finding', **fields)
    return db.get(Evidence, UUID(body['id']))


@pytest.fixture
def elements(db_session, records):
    _, source, document_id = records
    conversion = DocumentConversion(
        organization_id=source.organization_id,
        document_id=document_id,
        original_filename='trial.pdf',
        source_hash='a' * 64,
        source_size_bytes=100,
        converter_name='test',
        converter_version='1',
        layout_provider='fixture-layout',
        layout_provider_version='2',
    )
    db_session.add(conversion)
    db_session.flush()

    def add(order, block_id, **fields):
        element = DocumentElement(
            organization_id=source.organization_id,
            document_id=document_id,
            conversion_id=conversion.id,
            reading_order=order,
            block_id=block_id,
            page=2,
            method='test',
            **fields,
        )
        db_session.add(element)
        db_session.flush()
        return element

    return add


def locate(db, source, document_id, element_id):
    return _element_location(
        db, organization_id=source.organization_id, user_id=source.owner_user_id,
        document_id=document_id, document_element_id=element_id,
    )








def audit_entries(db, evidence, action):
    return list(db.scalars(select(AuditLog).where(
        AuditLog.resource_id == evidence.id, AuditLog.action == action,
    )))




def test_list_evidence_filters_before_count_and_pagination(db_session, records, register_org, client):
    post, source, _ = records
    matching = [make_evidence(db_session, post, source, study_type='cohort') for _ in range(2)]
    wrong_study = make_evidence(db_session, post, source, study_type='case report')
    wrong_status = make_evidence(db_session, post, source, study_type='cohort')
    for row in [*matching, wrong_study]:
        review_evidence(db_session, evidence=row, status=EvidenceStatus.VERIFIED,
                        evidence_strength=None, note=None, actor_user_id=source.owner_user_id)
    other = register_org()
    response = client.post('/api/v1/sources', headers=other['headers'],
                           json={'source_type': 'scientific_paper', 'title': 'Other tenant'})
    assert response.status_code == 201, response.text
    other_source = db_session.get(Source, UUID(response.json()['id']))
    response = client.post('/api/v1/evidence', headers=other['headers'], json={
        'source_id': str(other_source.id), 'summary': 'Other tenant finding', 'study_type': 'cohort',
    })
    assert response.status_code == 201, response.text

    args = dict(organization_id=source.organization_id, user_id=source.owner_user_id,
                source_id=None, document_id=None, study_type='cohort', status_filter=EvidenceStatus.VERIFIED)
    rows, total = list_evidence(db_session, **args, limit=10, offset=0)
    assert total == 2
    assert {row.id for row in rows} == {row.id for row in matching}
    page, total = list_evidence(db_session, **args, limit=1, offset=1)
    assert total == 2
    assert [row.id for row in page] == [rows[1].id]
    assert list_evidence(db_session, **args, limit=1, offset=2) == ([], 2)
    args.update(source_id=source.id, status_filter=None)
    rows, total = list_evidence(db_session, **args, limit=10, offset=0)
    assert total == 3
    assert {row.id for row in rows} == {row.id for row in [*matching, wrong_status]}
    args.update(user_id=other_source.owner_user_id)
    assert list_evidence(db_session, **args, limit=10, offset=0) == ([], 0)


@pytest.fixture
def linked_evidence(db_session, records):
    post, source, _ = records
    topic = post('knowledge', canonical_name='Trial plant', object_type='plant')
    subject = post('entities', knowledge_object_id=topic['id'], entity_type='plant', canonical_name='Trial plant')
    claim = post('claims', knowledge_object_id=topic['id'], subject_entity_id=subject['id'],
                 predicate='has_taste', object_value='sweet')
    evidence = make_evidence(db_session, post, source, evidence_strength='very_low')
    post('claim-evidence', claim_id=claim['id'], evidence_id=str(evidence.id), relation='supports')
    return source, evidence, UUID(topic['id']), claim['id']


def revisions(db, topic_id, summary):
    return list(db.scalars(select(KnowledgeGraphVersion).where(
        KnowledgeGraphVersion.knowledge_object_id == topic_id,
        KnowledgeGraphVersion.change_summary == summary,
    )))




def test_graph_change_ignores_relationship_missing_after_discovery(
    db_session, records, linked_evidence, monkeypatch,
):
    post, source, _ = records
    _, evidence, claim_topic_id, _ = linked_evidence
    topic = post('knowledge', canonical_name='Comparison plant', object_type='plant')
    relationship_topic_id = UUID(topic['id'])
    relationship = Relationship(
        organization_id=source.organization_id,
        owner_user_id=source.owner_user_id,
        subject_type=GraphNodeType.KNOWLEDGE_OBJECT,
        subject_id=claim_topic_id,
        predicate='related_to',
        object_type=GraphNodeType.KNOWLEDGE_OBJECT,
        object_id=relationship_topic_id,
    )
    db_session.add(relationship)
    db_session.flush()
    relationship_id = relationship.id
    db_session.add(RelationshipEvidence(
        organization_id=source.organization_id,
        relationship_id=relationship_id,
        evidence_id=evidence.id,
        relation=EvidenceRelation.SUPPORTS,
    ))
    before = snapshot_evidence(evidence)
    evidence.summary = 'Finding while a relationship is unavailable'
    db_session.flush()
    after = snapshot_evidence(evidence)
    real_get = db_session.get
    missed_relationship_ids = []

    def get_with_missing_relationship(model, ident, *args, **kwargs):
        if model is Relationship and ident == relationship_id:
            missed_relationship_ids.append(ident)
            return None
        return real_get(model, ident, *args, **kwargs)

    missing_summary = 'Evidence edit with missing relationship'
    with monkeypatch.context() as scoped_patch:
        # Simulate disappearance between ID discovery and ORM lookup.
        scoped_patch.setattr(db_session, 'get', get_with_missing_relationship)
        _record_evidence_graph_change(
            db_session, evidence=evidence, before=before,
            actor_user_id=source.owner_user_id, summary=missing_summary,
        )
    assert missed_relationship_ids == [relationship_id]
    assert revisions(db_session, relationship_topic_id, missing_summary) == []
    claim_revision, = revisions(db_session, claim_topic_id, missing_summary)
    change, = claim_revision.changes
    assert change['record_id'] == str(evidence.id)
    assert change['before'] == before
    assert change['after'] == after

    available_summary = 'Evidence edit with available relationship'
    _record_evidence_graph_change(
        db_session, evidence=evidence, before=before,
        actor_user_id=source.owner_user_id, summary=available_summary,
    )
    relationship_revision, = revisions(db_session, relationship_topic_id, available_summary)
    claim_revision_with_relationship, = revisions(db_session, claim_topic_id, available_summary)
    assert relationship_revision.changes == claim_revision_with_relationship.changes == [change]


def test_review_evidence_repeat_and_queue_transitions(db_session, linked_evidence):
    source, evidence, topic_id, _ = linked_evidence
    summary = 'Linked evidence review state changed'
    args = {'evidence': evidence, 'actor_user_id': source.owner_user_id}
    result = review_evidence(db_session, **args, status=EvidenceStatus.VERIFIED,
                             evidence_strength=EvidenceStrength.HIGH, note='Checked the report')
    assert (result.status, result.human_reviewed, result.evidence_strength) == (
        EvidenceStatus.VERIFIED, True, EvidenceStrength.HIGH,
    )
    audit, = audit_entries(db_session, evidence, 'evidence.reviewed')
    assert audit.old_value == {'status': 'draft', 'human_reviewed': False}
    assert audit.new_value == {'status': 'verified', 'human_reviewed': True, 'note': 'Checked the report'}
    assert len(revisions(db_session, topic_id, summary)) == 1

    review_evidence(db_session, **args, status=EvidenceStatus.VERIFIED, evidence_strength=None, note='Still verified')
    assert evidence.evidence_strength == EvidenceStrength.HIGH
    assert len(revisions(db_session, topic_id, summary)) == 1
    assert len(audit_entries(db_session, evidence, 'evidence.reviewed')) == 2

    for status, reviewed, revision_count in [
        (EvidenceStatus.PENDING_REVIEW, False, 2),
        (EvidenceStatus.DRAFT, False, 3),
        (EvidenceStatus.REJECTED, True, 4),
    ]:
        review_evidence(db_session, **args, status=status, evidence_strength=None, note=None)
        db_session.refresh(evidence)
        assert (evidence.status, evidence.human_reviewed, evidence.evidence_strength) == (
            status, reviewed, EvidenceStrength.HIGH,
        )
        assert len(revisions(db_session, topic_id, summary)) == revision_count
