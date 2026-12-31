"""Database regressions for AI job leases, linked updates, and chat deletion."""

from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import select

from app.integrations.llm.openai import OpenAIAdapter
from app.models.ai_center import AIJobItem, AIWorkingMemory
from app.models.ai_execution import AIExecution
from app.models.knowledge_web_search import KnowledgeWebSearchRun
from app.services import ai_center_service, ai_job_service, chat_deletion_service
from tests.test_ai_center import Scripted, cred_key, mk_account, mk_policy, mk_provider, ok_body
from tests.test_chat import _convo, _enable


class WorkerInterrupted(RuntimeError):
    pass


@pytest.fixture(autouse=True)
def require_injected_adapters(monkeypatch):
    def unexpected_adapter(*args, **kwargs):
        pytest.fail('A regression test must inject every provider adapter it uses')

    monkeypatch.setattr(ai_center_service, 'adapter_for', unexpected_adapter)


@pytest.fixture
def job_setup(client, db_session, funded_register_org, cred_key):
    org = funded_register_org()
    headers = org['headers']
    provider = mk_provider(client, headers)
    account = mk_account(client, headers, provider['id'], 'A')
    account_id = UUID(account['id'])
    policy = mk_policy(client, headers, 'manual_single', [
        {'account_id': account['id'], 'model': 'm'},
    ])

    def create(*, policy_override=None, conversation=None, linked_update=False):
        org_id = UUID(org['organization']['id'])
        user_id = UUID(org['user']['id'])
        topic_id = None
        if linked_update:
            response = client.post('/api/v1/knowledge', headers=headers, json={
                'canonical_name': 'Lease regression topic', 'object_type': 'plant',
            })
            assert response.status_code == 201, response.text
            topic_id = UUID(response.json()['id'])
        job, created = ai_job_service.create_job(
            db_session, organization_id=org_id, user_id=user_id,
            job_key=f'run-job-{uuid4().hex}', goal='Extract a finding',
            policy_id=UUID((policy_override or policy)['id']),
            items=[{'key': 'answer', 'prompt': 'Source text for extraction'}],
            knowledge_object_id=topic_id,
            output_contract='ktp_v1' if linked_update else None,
            stage='chat' if conversation is not None else None,
            chat_conversation_id=conversation.id if conversation is not None else None,
        )
        assert created
        return job

    return headers, provider, account_id, create


def _item(db, job):
    return db.scalars(select(AIJobItem).where(AIJobItem.job_id == job.id)).one()


def _memory(db, job, kind=None):
    query = select(AIWorkingMemory).where(
        AIWorkingMemory.organization_id == job.organization_id,
        AIWorkingMemory.job_key == job.job_key,
    )
    if kind is not None:
        query = query.where(AIWorkingMemory.kind == kind)
    return db.scalars(query.order_by(AIWorkingMemory.version)).all()


def _assert_lease_released(db, job):
    db.refresh(job)
    assert (job.lease_owner, job.lease_expires_at) == (None, None)


def _assert_worker_error(db, job):
    _assert_lease_released(db, job)
    assert (job.status, job.stop_reason, job.resume_after) == ('blocked', 'WORKER_ERROR', None)
    state = _memory(db, job, 'job_state')[-1].content
    assert (state['status'], state['stop_reason'], state['error']) == (
        'blocked', 'WORKER_ERROR', 'WorkerInterrupted',
    )


@pytest.mark.parametrize('fallback', ['account_fallback', 'provider_fallback'])
def test_reprocessing_preserves_execution_lineage(client, db_session, job_setup, monkeypatch, fallback):
    headers, primary_provider, primary_id, create = job_setup
    secondary_provider = primary_provider
    secondary_model = 'm'
    secondary_calls = []
    if fallback == 'provider_fallback':
        # AI Center routing needs a registered adapter even with run_job's injected transport.
        monkeypatch.setitem(ai_center_service.IMPLEMENTED_ADAPTERS, 'openai', OpenAIAdapter)
        secondary_provider = mk_provider(client, headers, name='OpenAI', adapter_key='openai')
        secondary_model = 'gpt-x'

        def reply(request):
            secondary_calls.append(request)
            return httpx.Response(200, json={
                'id': 'response-test', 'model': 'gpt-x',
                'choices': [{'message': {'content': 'Recovered finding'}, 'finish_reason': 'stop'}],
                'usage': {'prompt_tokens': 10, 'completion_tokens': 5},
            })

        secondary_adapter = OpenAIAdapter(
            transport=httpx.MockTransport(reply), api_key='test-only-openai-key',
        )
    else:
        def reply(call_number):
            secondary_calls.append(call_number)
            return 200, ok_body('Recovered finding')

        secondary_adapter = Scripted(reply).adapter()

    secondary = mk_account(client, headers, secondary_provider['id'], 'B')
    secondary_id = UUID(secondary['id'])
    policy = mk_policy(client, headers, 'manual_chain', [
        {'account_id': str(primary_id), 'model': 'm'},
        {'account_id': str(secondary_id), 'model': secondary_model},
    ])
    job = create(policy_override=policy)
    primary = Scripted(lambda _: (429, {}))
    adapters = {primary_id: primary.adapter(), secondary_id: secondary_adapter}

    blocked = ai_job_service.run_job(db_session, job, adapters=adapters, restrict_to_accounts={primary_id})
    assert (blocked['status'], blocked['pending']) == ('blocked', 1)
    assert primary.calls == 1 and secondary_calls == []
    _assert_lease_released(db_session, job)
    failed_id = _item(db_session, job).last_execution_id
    assert db_session.get(AIExecution, failed_id).stop_reason == 'RATE_LIMIT'

    result = ai_job_service.run_job(db_session, job, adapters=adapters, restrict_to_accounts={secondary_id})
    assert (result['status'], result['completed'], result['pending']) == ('completed', 1, 0), result
    _assert_lease_released(db_session, job)
    assert primary.calls == len(secondary_calls) == 1
    item = _item(db_session, job)
    assert item.completed_by_account_id == secondary_id
    executions = db_session.scalars(select(AIExecution).where(AIExecution.ai_job_id == job.id)).all()
    assert {execution.id for execution in executions} == {failed_id, item.last_execution_id}
    succeeded = db_session.get(AIExecution, item.last_execution_id)
    assert (succeeded.status, succeeded.previous_execution_id, succeeded.attempt_reason) == (
        'succeeded', failed_id, fallback,
    )
    finding, = _memory(db_session, job, 'intermediate_finding')
    assert finding.content['result'] == 'Recovered finding'
    assert finding.provenance['execution_id'] == str(succeeded.id)


@pytest.mark.parametrize('worker_crash', [False, True], ids=['routing_block', 'worker_error'])
def test_ktp_persists_blocked_status_on_linked_search_only(db_session, job_setup, monkeypatch, worker_crash):
    _, _, _, create = job_setup
    job = create(linked_update=True)
    scope = dict(
        organization_id=job.organization_id, owner_user_id=job.created_by_user_id,
        knowledge_object_id=job.knowledge_object_id, mode='manual_update', status='completed',
        knowledge_update_status='queued',
    )
    linked = KnowledgeWebSearchRun(knowledge_update_job_id=job.id, **scope)
    unrelated = KnowledgeWebSearchRun(**scope)
    db_session.add_all([linked, unrelated])
    db_session.commit()
    original_prompt = _item(db_session, job).prompt
    observed = []
    decide = ai_job_service.decide

    def route(db, **kwargs):
        db.refresh(linked)
        observed.append(linked.knowledge_update_status)
        if worker_crash:
            _item(db, job).prompt = 'Uncommitted partial work'
            db.flush()
            raise WorkerInterrupted('routing interrupted')
        return decide(db, **kwargs)

    monkeypatch.setattr(ai_job_service, 'decide', route)
    if worker_crash:
        with pytest.raises(WorkerInterrupted, match='routing interrupted'):
            ai_job_service.run_job(db_session, job, adapters={})
        _assert_worker_error(db_session, job)
    else:
        result = ai_job_service.run_job(db_session, job, adapters={}, restrict_to_accounts=set())
        assert (result['status'], result['pending'], result['completed']) == ('blocked', 1, 0)
        _assert_lease_released(db_session, job)
        assert (job.status, job.stop_reason) == ('blocked', result['stop_reason'])
    assert observed == ['processing']
    db_session.refresh(linked)
    db_session.refresh(unrelated)
    assert linked.knowledge_update_status == 'blocked'
    assert unrelated.knowledge_update_status == 'queued'
    assert _item(db_session, job).prompt == original_prompt
    assert not _memory(db_session, job, 'intermediate_finding')


@pytest.mark.parametrize('timing', ['tombstone_before_work', 'late_response', 'interrupted'])
def test_deleted_chat_cannot_store_a_finding(client, db_session, job_setup, monkeypatch, timing):
    headers, _, account_id, create = job_setup
    _enable(client, headers)
    conversation = _convo(db_session, client, headers)
    conversation_id = conversation.id
    job = create(conversation=conversation)

    def delete_chat():
        db_session.refresh(conversation, with_for_update=True)
        chat_deletion_service.delete_locked_conversation(
            db_session, conversation, actor_id=conversation.user_id,
        )
        db_session.commit()

    def reply(_):
        if timing == 'late_response':
            delete_chat()
        return 200, ok_body('Private response delivered after deletion')

    if timing == 'tombstone_before_work':
        delete_chat()
    elif timing == 'interrupted':
        def interrupt(db, **kwargs):
            delete_chat()
            raise WorkerInterrupted('chat was removed during work')

        monkeypatch.setattr(ai_job_service, 'decide', interrupt)

    provider = Scripted(reply)
    result = ai_job_service.run_job(db_session, job, adapters={account_id: provider.adapter()})
    assert result == {
        'status': 'cancelled', 'stop_reason': 'CONVERSATION_DELETED',
        'pending': 1, 'completed': 0, 'failed': 0, 'total': 1,
    }
    _assert_lease_released(db_session, job)
    assert job.chat_deleted_at is not None and job.status == 'cancelled'
    assert db_session.get(type(conversation), conversation_id) is None
    assert _item(db_session, job).prompt == ''
    assert not _memory(db_session, job)
    assert provider.calls == (1 if timing == 'late_response' else 0)


def test_interrupted_live_chat_is_blocked_and_reraises(client, db_session, job_setup, monkeypatch):
    headers, _, _, create = job_setup
    _enable(client, headers)
    conversation = _convo(db_session, client, headers)
    job = create(conversation=conversation)

    def interrupt(db, **kwargs):
        raise WorkerInterrupted('live chat worker interrupted')

    monkeypatch.setattr(ai_job_service, 'decide', interrupt)
    with pytest.raises(WorkerInterrupted, match='live chat worker interrupted'):
        ai_job_service.run_job(db_session, job, adapters={})
    _assert_worker_error(db_session, job)
    assert job.chat_deleted_at is None
    assert _item(db_session, job).status == 'pending'
    assert not _memory(db_session, job, 'intermediate_finding')
