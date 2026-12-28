from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.ai.context_assembly import estimate_tokens
from app.ai.pricing import ConfiguredPricing
from app.models.ai_center import AIJob, AIProviderAccount
from app.models.conversation import ConversationMessage, ConversationResearchRequest
from app.models.graph_saved_view import GraphSavedView
from app.models.knowledge_object_share import KnowledgeObjectShare
from app.models.user import User
from app.services import ai_job_service, chat_service as svc
from tests.test_chat import (
    Echo,
    _adapters,
    _convo,
    _enable,
    _online_search,
    _policy,
    _topic,
    _user,
    cred_key,  # noqa: F401
)

QUESTION = 'mannitol content?'
PRICED_MODEL = '{"anthropic/m":{"input_per_mtok":"1","output_per_mtok":"1"}}'


@pytest.fixture
def chat(client, funded_register_org, db_session):
    org = funded_register_org()
    headers = org['headers']
    _enable(client, headers)
    user = _user(db_session, org)
    convo = _convo(db_session, client, headers)
    return headers, user, convo


@pytest.fixture
def routed_chat(client, db_session, chat):
    headers, user, convo = chat
    _topic(client, headers, db_session, n=1)
    policy, account = _policy(client, headers)
    _enable(client, headers, routing_policy_id=policy['id'])
    return user, convo, UUID(policy['id']), account


def _messages(db, convo):
    return db.scalars(
        select(ConversationMessage)
        .where(ConversationMessage.conversation_id == convo.id)
        .order_by(ConversationMessage.position)
    ).all()


def _job(db, convo, question_id):
    return db.scalar(select(AIJob).where(
        AIJob.organization_id == convo.organization_id,
        AIJob.job_key == f'chat-{question_id}',
    ))


def test_ask_records_unavailable_answer_when_evidence_budget_is_below_minimum(
    db_session, routed_chat, monkeypatch,
):
    user, convo, _, account = routed_chat
    settings = svc.get_settings(db_session, convo.organization_id)
    settings.context_token_budget = 2000
    db_session.commit()
    # Keep the persisted budget valid and simulate instruction overhead that leaves 199 tokens.
    monkeypatch.setattr(svc, 'INSTRUCTION_TOKENS', 1801)
    echo = Echo()
    events = []

    answer = svc.ask(
        db_session, convo=convo, user=user, question=QUESTION,
        adapters=_adapters(db_session, account, echo),
        on_event=lambda name, payload: events.append((name, payload)),
    )

    db_session.expire_all()
    question, reply = _messages(db_session, convo)
    assert (question.position, question.role, question.text) == (1, 'user', QUESTION)
    assert (reply.position, reply.role, reply.id) == (2, 'assistant', answer.id)
    assert reply.answers_message_id == question.id
    assert reply.answer_state == 'PROVIDER_UNAVAILABLE'
    assert reply.text == ''
    assert reply.retrieval['units_matched'] == 1
    assert 'context budget is too small' in reply.limitation
    assert convo.message_count == 2
    assert events == [
        ('accepted', {'user_message_id': str(question.id), 'position': 1}),
        ('retrieved', {'units': 1, 'topics': 1}),
    ]
    assert echo.prompts == []
    assert _job(db_session, convo, question.id) is None


@pytest.mark.parametrize('request_id', ['same-turn', None], ids=['keyed', 'unkeyed'])
def test_ask_rolls_back_a_failed_message_insert(db_session, chat, request_id):
    _, user, convo = chat
    event_names = []
    first_answer = svc.ask(db_session, convo=convo, user=user, question=QUESTION,
                           client_request_id=request_id)
    original = [(m.id, m.position, m.text) for m in _messages(db_session, convo)]
    assert first_answer.answer_state == 'NEEDS_USER_SOURCE'
    assert len(original) == 2

    if request_id is None:
        # A stale persisted counter makes the next position collide with the prior answer.
        convo.message_count = 1
        db_session.commit()
        error_type = IntegrityError
    else:
        error_type = HTTPException

    with pytest.raises(error_type) as caught:
        svc.ask(db_session, convo=convo, user=user, question='Duplicate insertion',
                client_request_id=request_id, on_event=lambda name, _: event_names.append(name))

    if request_id is None:
        assert caught.value.orig.diag.constraint_name == 'uq_conversation_message_position'
    else:
        assert caught.value.status_code == 409
        assert caught.value.detail['code'] == 'request_in_progress'
        replay = svc.find_replay(db_session, convo=convo, client_request_id=request_id)
        assert replay.id == first_answer.id
    assert event_names == []
    assert [(m.id, m.position, m.text) for m in _messages(db_session, convo)] == original
    db_session.refresh(convo)
    assert convo.message_count == (1 if request_id is None else 2)


def test_ask_with_disabled_provider_records_routing_failure(db_session, routed_chat):
    user, convo, _, account = routed_chat
    db_session.get(AIProviderAccount, UUID(account['id'])).enabled = False
    db_session.commit()
    echo = Echo()
    events = []

    answer = svc.ask(db_session, convo=convo, user=user, question=QUESTION,
                     adapters=_adapters(db_session, account, echo),
                     on_event=lambda name, _: events.append(name))

    assert answer.answer_state == 'PROVIDER_UNAVAILABLE'
    assert answer.grounding['units_consulted'] == 1
    assert answer.stop_reason
    assert answer.stop_reason in answer.limitation
    assert 'No configured AI capacity' in answer.limitation
    assert answer.text == ''
    assert events == ['accepted', 'retrieved']
    assert echo.prompts == []
    assert _job(db_session, convo, answer.answers_message_id) is None


@pytest.mark.parametrize(('raw_price', 'cap', 'expected_limitation'), [
    ('{}', '0.5000', 'unknown cost'),
    (PRICED_MODEL, '0.0001', 'per-message cost limit'),
    (PRICED_MODEL, '0.5000', None),
], ids=['unpriced', 'over-cap', 'within-cap'])
def test_ask_applies_cost_cap_before_model_call(
    db_session, routed_chat, raw_price, cap, expected_limitation,
):
    user, convo, _, account = routed_chat
    row = svc.get_settings(db_session, convo.organization_id)
    row.max_cost_per_message = Decimal(cap)
    db_session.commit()
    echo = Echo()
    events = []

    answer = svc.ask(db_session, convo=convo, user=user, question=QUESTION,
                     adapters=_adapters(db_session, account, echo), pricing=ConfiguredPricing(raw_price),
                     on_event=lambda name, _: events.append(name))

    job = _job(db_session, convo, answer.answers_message_id)
    if expected_limitation is None:
        assert answer.answer_state == 'ANSWERED_FROM_KNOWLEDGE', answer.limitation
        assert 'Finding 1 holds.' in answer.text
        assert len(echo.prompts) == 1
        assert 'generating' in events
        assert job.chat_conversation_id == convo.id
        assert job.created_by_user_id == user.id
    else:
        assert answer.answer_state == 'PROVIDER_UNAVAILABLE'
        assert answer.stop_reason == 'SPEND_LIMIT'
        assert expected_limitation in answer.limitation
        assert answer.grounding['blocked_by'] == 'per_message_cost_limit'
        assert answer.text == ''
        assert events == ['accepted', 'retrieved']
        assert echo.prompts == []
        assert job is None


def test_ask_rejects_existing_job_bound_to_another_conversation(db_session, routed_chat):
    user, convo, policy_id, account = routed_chat
    other = svc.create_conversation(db_session, organization_id=convo.organization_id,
                                    user=user, title='Other conversation',
                                    knowledge_object_id=None, language='en')
    echo = Echo()

    def reserve_job_key(name, payload):
        if name == 'accepted':
            job, created = ai_job_service.create_job(
                db_session, organization_id=convo.organization_id,
                job_key='chat-' + payload['user_message_id'], goal='Existing chat answer',
                policy_id=policy_id, items=[{'key': 'answer', 'prompt': 'Other prompt'}],
                stage='chat', user_id=user.id, chat_conversation_id=other.id,
            )
            assert created and job.chat_conversation_id == other.id

    with pytest.raises(HTTPException) as caught:
        svc.ask(db_session, convo=convo, user=user, question=QUESTION,
                adapters=_adapters(db_session, account, echo), on_event=reserve_job_key)

    assert (caught.value.status_code, caught.value.detail) == (409, 'Chat job key already in use.')
    question, = _messages(db_session, convo)
    assert (question.role, question.text) == ('user', QUESTION)
    job = _job(db_session, convo, question.id)
    assert job.chat_conversation_id == other.id
    assert job.status == 'queued'
    assert echo.prompts == []


@pytest.mark.parametrize(('consent', 'mode', 'english', 'persian'), [
    (False, 'preauthorized', 'Answers use only your personal sources and knowledge shared with you.',
     'منابع شخصی شما'),
    (True, 'disabled', 'online research is disabled for this workspace.', 'پژوهش آنلاین در این فضای کاری خاموش است'),
    (True, 'ask_every_time', 'chat will ask you before online research.', 'از شما اجازه خواسته می‌شود'),
    (True, 'preauthorized', 'online research may run automatically under workspace policy.', 'می‌تواند خودکار اجرا شود'),
])
def test_response_scope_notice_applies_consent_policy_and_language(
    client, db_session, chat, consent, mode, english, persian,
):
    headers, user, _ = chat
    for lang in ('en', 'fa'):
        response = client.put('/api/v1/users/me/preferences', headers=headers,
                              json={'language': lang, 'online_search_enabled': consent})
        assert response.status_code == 200, response.text
        primary, translation = svc._response_scope_notice(db_session, user.id, research_mode=mode)
        assert persian in translation
        if lang == 'en':
            assert english in primary
        else:
            assert primary == translation


def test_retry_preserves_failed_answer_and_links_new_answer_to_new_question(db_session, routed_chat):
    user, convo, _, account = routed_chat
    failed_echo = Echo(fail_status=529)
    failed = svc.ask(db_session, convo=convo, user=user, question=QUESTION,
                     adapters=_adapters(db_session, account, failed_echo))
    assert failed_echo.prompts
    assert failed.answer_state == 'PROVIDER_UNAVAILABLE'
    assert failed.text == ''
    assert 'did not produce an answer' in failed.limitation
    saved_failure = (failed.id, failed.answers_message_id, failed.limitation, failed.error)

    echo = Echo()
    return_answer = svc.retry(db_session, convo=convo, user=user, message=failed,
                              adapters=_adapters(db_session, account, echo))

    first, prior, repeated, latest = _messages(db_session, convo)
    assert [m.position for m in (first, prior, repeated, latest)] == [1, 2, 3, 4]
    assert first.text == repeated.text == QUESTION
    assert first.role == repeated.role == 'user'
    assert (prior.id, prior.answers_message_id, prior.limitation, prior.error) == saved_failure
    assert latest.id == return_answer.id
    assert latest.answers_message_id == repeated.id
    assert latest.role == 'assistant'


@pytest.mark.parametrize(('kind', 'status', 'detail'), [
    ('user', 400, 'Only an assistant answer can be retried.'),
    ('unlinked', 400, 'Only an assistant answer can be retried.'),
    ('foreign_question', 404, 'The question this answer replies to is gone.'),
])
def test_retry_rejects_invalid_answer_links(db_session, chat, kind, status, detail):
    _, user, convo = chat
    other = svc.create_conversation(db_session, organization_id=convo.organization_id,
                                    user=user, title='Other conversation',
                                    knowledge_object_id=None, language='en')
    question = svc._add_message(db_session, other, role='user', text='Question from another thread')
    if kind == 'user':
        message = svc._add_message(db_session, convo, role='user', text=QUESTION)
    else:
        message = svc._add_message(db_session, convo, role='assistant', text='', answer_state='UNKNOWN',
                                   answers_message_id=question.id if kind == 'foreign_question' else None)
    db_session.commit()

    with pytest.raises(HTTPException) as caught:
        svc.retry(db_session, convo=convo, user=user, message=message)

    assert (caught.value.status_code, caught.value.detail) == (status, detail)
    assert [m.id for m in _messages(db_session, convo)] == [message.id]
    assert [m.id for m in _messages(db_session, other)] == [question.id]


def test_retrieve_rechecks_topic_ownership_and_share_revocation(client, db_session, chat, register_org):
    headers, owner, convo = chat
    topic_id = UUID(_topic(client, headers, db_session, n=1)['id'])
    created = client.post('/api/v1/users', headers=headers, json={
        'email': 'reader@example.dev', 'name': 'Reader', 'password': 'test-reader-password', 'role': 'viewer',
    })
    assert created.status_code == 201, created.text
    reader = db_session.scalar(select(User).where(
        User.organization_id == convo.organization_id, User.email == 'reader@example.dev',
    ))
    foreign = register_org()
    foreign_id = UUID(_topic(client, foreign['headers'], db_session, n=1, name='Foreign topic')['id'])

    def retrieve_as(user_id):
        return svc.retrieve(db_session, organization_id=convo.organization_id, user_id=user_id,
                            topic_ids=[uuid4(), foreign_id, topic_id], question=QUESTION)

    units, scope = retrieve_as(owner.id)
    assert [unit.key for unit in units] == [1]
    assert scope['unit_owner'] == {1: str(topic_id)}
    assert [entry['knowledge_object_id'] for entry in scope['topics']] == [str(topic_id)]
    assert units[0].evidence
    assert retrieve_as(reader.id)[0] == []

    share = KnowledgeObjectShare(organization_id=convo.organization_id, knowledge_object_id=topic_id,
                                 owner_user_id=owner.id, recipient_user_id=reader.id)
    db_session.add(share)
    db_session.commit()
    shared_units, shared_scope = retrieve_as(reader.id)
    assert [unit.claim_id for unit in shared_units] == [units[0].claim_id]
    assert shared_scope['unit_owner'] == {1: str(topic_id)}

    share.revoked_at = datetime.now(timezone.utc)
    db_session.commit()
    units, scope = retrieve_as(reader.id)
    assert units == []
    assert scope['topics'] == []
    assert scope['unit_owner'] == {}
    assert scope['units_matched'] == 0


def test_retrieve_in_graph_scope_only_returns_projected_verified_claims(client, db_session, chat):
    headers, user, convo = chat
    primary = _topic(client, headers, db_session, n=1)
    outside = _topic(client, headers, db_session, n=1, name='Other herb')
    original = db_session.execute(text(
        'SELECT c.subject_entity_id, ce.evidence_id FROM claims c '
        'JOIN claim_evidence ce ON ce.claim_id = c.id WHERE c.knowledge_object_id = :topic'
    ), {'topic': primary['id']}).one()
    entity = client.post('/api/v1/entities', headers=headers, json={
        'knowledge_object_id': primary['id'], 'entity_type': 'compound', 'canonical_name': 'Graph mannitol',
    })
    assert entity.status_code == 201, entity.text
    claim = client.post('/api/v1/claims', headers=headers, json={
        'knowledge_object_id': primary['id'], 'subject_entity_id': str(original.subject_entity_id),
        'predicate': 'contains', 'object_entity_id': entity.json()['id'],
    })
    assert claim.status_code == 201, claim.text
    link = client.post('/api/v1/claim-evidence', headers=headers, json={
        'claim_id': claim.json()['id'], 'evidence_id': str(original.evidence_id), 'relation': 'supports',
    })
    assert link.status_code == 201, link.text
    view = GraphSavedView(organization_id=convo.organization_id, created_by=user.id,
                          name='Compound projection', query='Graph mannitol', node_type='entity')
    db_session.add(view)
    db_session.flush()
    ids = [UUID(primary['id']), UUID(outside['id'])]

    units, scope = svc.retrieve(db_session, organization_id=convo.organization_id, user_id=user.id,
                                topic_ids=ids, question='chlorophyll', graph_view=view)

    assert [unit.claim_id for unit in units] == [claim.json()['id']]
    assert [entry['evidence_id'] for entry in units[0].evidence] == [str(original.evidence_id)]
    assert scope['graph_view_id'] == str(view.id)
    assert scope['graph_nodes_matched'] == 1
    assert scope['graph_scope_limited'] is False
    assert scope['unit_owner'] == {1: primary['id']}
    assert [topic['knowledge_object_id'] for topic in scope['topics']] == [primary['id']]


def test_history_skips_unavailable_turns_and_stops_at_budget_boundary(db_session, chat):
    _, _, convo = chat
    for role, body, state in [
        ('user', 'Older short turn', None),
        ('user', 'long turn ' * 25, None),
        ('user', 'Newer   question', None),
        ('assistant', 'A useful answer', 'ANSWERED_FROM_KNOWLEDGE'),
        ('assistant', 'Processing placeholder', 'PROCESSING'),
        ('assistant', 'Provider failure placeholder', 'PROVIDER_UNAVAILABLE'),
        ('user', 'Current question', None),
    ]:
        fields = {'answer_state': state} if state else {}
        current = svc._add_message(db_session, convo, role=role, text=body, **fields)
    db_session.commit()
    lines = ['User: Newer question', 'Assistant: A useful answer']
    cost = sum(estimate_tokens(line) for line in lines)

    assert svc._history_block(db_session, convo, budget_tokens=cost,
                              before_position=current.position) == ('\n'.join(lines), 2)
    assert svc._history_block(db_session, convo, budget_tokens=cost - 1,
                              before_position=current.position) == (lines[1], 1)
    assert svc._history_block(db_session, convo, budget_tokens=0,
                              before_position=current.position) == ('', 0)


@pytest.mark.parametrize(('mode', 'allow_online', 'observe', 'expected_state'), [
    ('preauthorized', False, False, None),
    ('preauthorized', False, True, None),
    ('ask_every_time', True, False, 'pending_approval'),
    ('preauthorized', True, True, 'approved'),
], ids=['disabled-no-callback', 'disabled-event', 'pending-no-callback', 'approved-event'])
def test_insufficient_evidence_research_state_and_dispatch(
    client, db_session, chat, monkeypatch, mode, allow_online, observe, expected_state,
):
    from app.workers.tasks import run_chat_research_request

    headers, user, convo = chat
    _enable(client, headers, online_research=mode)
    _online_search(client, headers)
    convo.language = 'fa'
    question = svc._add_message(db_session, convo, role='user', text=QUESTION)
    db_session.commit()
    tasks = []
    events = []
    monkeypatch.setattr(run_chat_research_request, 'delay', lambda *args: tasks.append(args))
    callback = (lambda name, data: events.append((name, data))) if observe else None
    row = svc.get_settings(db_session, convo.organization_id)

    answer = svc._insufficient_evidence_reply(
        db_session, convo=convo, user=user, user_msg=question, settings=row,
        scope={'topics': [], 'terms': [], 'units_matched': 0}, topic_ids=[], question=QUESTION,
        grounding={'units_consulted': 0}, marker_state='no_matching_evidence',
        allow_online_research=allow_online, on_event=callback,
    )

    assert answer.answers_message_id == question.id
    assert answer.text == ''
    assert answer.grounding == {
        'units_consulted': 0, 'evidence_sufficiency': 'insufficient',
        'coverage_marker': 'no_matching_evidence', 'units_not_consulted': 0,
    }
    reqs = db_session.scalars(select(ConversationResearchRequest).where(
        ConversationResearchRequest.conversation_id == convo.id,
    )).all()
    if expected_state is None:
        assert answer.answer_state == 'UNKNOWN'
        assert 'پژوهش آنلاین دیگری خودکار آغاز نشد' in answer.limitation
        assert reqs == []
        assert tasks == []
        assert events == ([('insufficient', {'online_research': 'disabled'})] if observe else [])
    else:
        req, = reqs
        assert answer.answer_state == 'NEEDS_WEB_RESEARCH'
        assert req.message_id == answer.id
        assert req.user_id == user.id
        assert req.question == QUESTION
        assert req.proposed_scope['terms'] == ['content', 'mannitol']
        assert answer.retrieval['response_language'] == 'fa'
        assert req.state == expected_state
        assert answer.retrieval['chat_research_request'] == {'id': str(req.id), 'state': expected_state}
        assert events == ([('research_requested', {'state': expected_state})] if observe else [])
        if expected_state == 'approved':
            assert req.authorization_basis == 'preauthorized'
            assert req.decided_by_user_id == user.id
            assert req.decided_at is not None
            assert tasks == [(str(req.id), str(convo.organization_id))]
        else:
            assert req.authorization_basis is None
            assert req.decided_at is None
            assert tasks == []
