"""Regression coverage for canonical graph history and private chat gaps."""
from copy import deepcopy
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.models.knowledge_gap import KnowledgeGap
from app.models.knowledge_graph_version import KnowledgeGraphVersion
from app.models.knowledge_object import KnowledgeObject
from app.models.enums import GapPriority, GapRecommendedAction, GapType
from app.services import knowledge_gap_service as gaps
from app.services import knowledge_graph_version_service as history


def _topic(client, register_org, db):
    account = register_org()
    response = client.post('/api/v1/knowledge', headers=account['headers'], json={
        'canonical_name': 'Graph privacy regression', 'object_type': 'topic',
        'description': 'Metadata must survive a refused restore.',
    })
    assert response.status_code == 201, response.text
    topic_id = UUID(response.json()['id'])
    org_id = UUID(account['organization']['id'])
    owner_id = UUID(account['user']['id'])
    gap = gaps.create_knowledge_gap(
        db, organization_id=org_id, knowledge_object_id=topic_id,
        gap_type=GapType.RETRIEVAL_GAP, priority=GapPriority.LOW,
        description='PRIVATE-HISTORY-PAYLOAD',
        recommended_action=GapRecommendedAction.SEARCH_MORE, actor_user_id=owner_id,
    )
    return account, topic_id, org_id, owner_id, gap


def _rows(db, topic_id):
    return db.scalars(select(KnowledgeGraphVersion).where(
        KnowledgeGraphVersion.knowledge_object_id == topic_id,
    ).order_by(KnowledgeGraphVersion.version)).all()


def _stored(db, topic_id):
    return [(str(r.id), r.version, r.change_summary, str(r.created_by), deepcopy(r.changes))
            for r in _rows(db, topic_id)]


def _assert_hidden_and_restore_blocked(client, db, account, topic_id, gap_id):
    base = f'/api/v1/knowledge/{topic_id}'
    rows = _rows(db, topic_id)
    head = rows[-1].version
    before = _stored(db, topic_id)
    gap = db.get(KnowledgeGap, gap_id)
    gap_before = history.snapshot_gap(gap)
    obj = db.get(KnowledgeObject, topic_id)
    metadata_before = (obj.version, obj.description)
    headers = account['headers']
    # A one-row page must still account for later unsafe revisions.
    for offset in range(len(rows)):
        response = client.get(base + '/graph-versions', headers=headers,
                              params={'limit': 1, 'offset': offset})
        assert response.status_code == 200, response.text
        assert 'PRIVATE-HISTORY-PAYLOAD' not in response.text
        assert str(gap_id) not in response.text
    for upper in {rows[0].version, head}:
        response = client.get(base + '/graph-versions/compare', headers=headers,
                              params={'from_version': 0, 'to_version': upper})
        assert response.status_code == 200, response.text
        assert str(gap_id) not in response.text
        assert 'PRIVATE-HISTORY-PAYLOAD' not in response.text
    response = client.get(base + '/history-points', headers=headers)
    assert response.status_code == 200, response.text
    assert 'PRIVATE-HISTORY-PAYLOAD' not in response.text
    denied = client.post(base + '/restore', headers=headers, json={
        'target_knowledge_version': obj.version, 'target_graph_version': head,
        'expected_knowledge_version': obj.version, 'expected_graph_version': head,
    })
    assert denied.status_code == 409, denied.text
    assert 'non-canonical gaps' in denied.text or 'Invalid graph history entry' in denied.text
    db.expire_all()
    assert _stored(db, topic_id) == before
    assert history.snapshot_gap(db.get(KnowledgeGap, gap_id)) == gap_before
    obj = db.get(KnowledgeObject, topic_id)
    assert (obj.version, obj.description) == metadata_before


@pytest.mark.parametrize('mode', [
    'current-private', 'current-quarantined', 'private-snapshot',
    'legacy-snapshot', 'identity-mismatch', 'deleted-private',
])
def test_history_hides_unsafe_gaps_and_restore_preserves_rows(
    client, db_session, register_org, mode,
):
    account, topic_id, org_id, owner_id, gap = _topic(client, register_org, db_session)
    gap_id = gap.id
    first = _rows(db_session, topic_id)[-1]
    first.change_summary = 'PRIVATE-HISTORY-PAYLOAD in summary'
    if mode.startswith('current-'):
        gap.privacy_state = 'private' if mode == 'current-private' else 'quarantined'
        gap.owner_user_id = owner_id if mode == 'current-private' else None
    else:
        snapshot = history.snapshot_gap(gap)
        if mode in {'private-snapshot', 'deleted-private'}:
            snapshot['privacy_state'] = 'private'
            snapshot['owner_user_id'] = str(owner_id)
        elif mode == 'legacy-snapshot':
            snapshot.pop('privacy_state')
        elif mode == 'identity-mismatch':
            snapshot['id'] = str(uuid4())
        # Simulate unsafe historical rows without passing the protected writer.
        db_session.add(KnowledgeGraphVersion(
            organization_id=org_id, knowledge_object_id=topic_id,
            version=first.version + 1, change_summary='PRIVATE-HISTORY-PAYLOAD in summary',
            changes=[{'kind': 'knowledge_gap', 'record_id': str(gap_id),
                      'before': None, 'after': snapshot}], created_by=owner_id,
        ))
        if mode == 'deleted-private':
            db_session.delete(gap)
    db_session.commit()
    _assert_hidden_and_restore_blocked(client, db_session, account, topic_id, gap_id)


def test_shared_gap_remains_visible_and_can_be_restored(client, db_session, register_org):
    account, topic_id, org_id, owner_id, gap = _topic(client, register_org, db_session)
    first = _rows(db_session, topic_id)[-1].version
    original = gap.description
    gaps.update_knowledge_gap(
        db_session, gap=gap, description='Changed shared description', priority=None,
        status=None, recommended_action=None, actor_user_id=owner_id,
    )
    old_history = _stored(db_session, topic_id)
    head = _rows(db_session, topic_id)[-1].version
    base = f'/api/v1/knowledge/{topic_id}'
    response = client.get(base + '/graph-versions', headers=account['headers'])
    assert response.status_code == 200 and str(gap.id) in response.text
    obj = db_session.get(KnowledgeObject, topic_id)
    response = client.post(base + '/restore', headers=account['headers'], json={
        'target_knowledge_version': 1, 'target_graph_version': first,
        'expected_knowledge_version': obj.version, 'expected_graph_version': head,
    })
    assert response.status_code == 200, response.text
    db_session.expire_all()
    assert db_session.get(KnowledgeGap, gap.id).description == original
    assert _stored(db_session, topic_id)[:len(old_history)] == old_history


def test_mixed_write_does_not_persist_private_summary(client, db_session, register_org):
    account, topic_id, org_id, owner_id, gap = _topic(client, register_org, db_session)
    snapshot = history.snapshot_gap(gap)
    snapshot.update(privacy_state='private', owner_user_id=str(owner_id))
    public_event = {'kind': 'entity_alias_event', 'record_id': str(uuid4()),
                    'before': None, 'after': {'alias': 'PUBLIC-ALIAS'}}
    rows = history.record_graph_revision(
        db_session, organization_id=org_id, knowledge_object_ids={topic_id},
        actor_user_id=owner_id, change_summary='PRIVATE-HISTORY-PAYLOAD',
        changes=[{'kind': 'knowledge_gap', 'record_id': str(gap.id),
                  'before': None, 'after': snapshot}, public_event],
    )
    assert len(rows) == 1
    assert rows[0].changes == [public_event]
    assert rows[0].change_summary == 'Graph history updated'
    assert rows[0].created_by is None
    view = history.graph_revision_read_view(rows[0])
    view['changes'][0]['after']['alias'] = 'changed copy'
    assert rows[0].changes[0]['after']['alias'] == 'PUBLIC-ALIAS'


def test_live_chat_link_hides_an_old_shared_snapshot(client, db_session, register_org):
    from app.models.conversation import ConversationResearchRequest
    from tests.test_chat import _convo, _policy, _enable

    account, topic_id, org_id, owner_id, gap = _topic(client, register_org, db_session)
    policy, _ = _policy(client, account["headers"])
    _enable(client, account["headers"], routing_policy_id=policy["id"])
    convo = _convo(db_session, client, account["headers"], knowledge_object_id=str(topic_id))

    # Simulate a legacy shared-looking gap linked to a chat.
    db_session.add(ConversationResearchRequest(
        organization_id=org_id, user_id=owner_id, conversation_id=convo.id,
        question="PRIVATE-HISTORY-PAYLOAD", proposed_scope={},
        knowledge_gap_id=gap.id, state="pending_approval",
    ))
    db_session.commit()
    _assert_hidden_and_restore_blocked(client, db_session, account, topic_id, gap.id)
