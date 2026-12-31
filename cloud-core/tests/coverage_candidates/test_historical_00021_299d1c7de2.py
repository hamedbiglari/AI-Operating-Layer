"""Database regressions for leased AI job execution and persisted outcomes."""

import json
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm.attributes import set_committed_value

from app.core.config import settings
from app.models.ai_center import AIJobItem, AIRoutingDecision, AIWorkingMemory
from app.models.ai_execution import AIExecution
from app.models.background_policy import BackgroundTaskPolicy
from app.models.knowledge_transfer import KnowledgeTransferRecord
from app.services import ai_job_service as jobs
from app.services import ai_memory_service as memory
from tests.test_ai_center import Scripted, acct, cred_key, mk_account, mk_policy, mk_provider, ok_body  # noqa: F401


CHAT = '/api/v1/chat'


@pytest.fixture
def tenant(funded_register_org, cred_key):
    return funded_register_org()


@pytest.fixture
def resources(client, db_session, tenant):
    headers = tenant['headers']
    provider = mk_provider(client, headers)
    accounts = [mk_account(client, headers, provider['id'], label) for label in ('Primary', 'Backup')]
    return tuple(acct(db_session, account) for account in accounts)


def make_policy(client, tenant, *steps):
    mode = 'manual_single' if len(steps) == 1 else 'manual_chain'
    return UUID(mk_policy(client, tenant['headers'], mode, [
        {'account_id': str(account.id), 'model': model} for account, model in steps
    ])['id'])


def create_job(db, tenant, policy_id, **kwargs):
    job, created = jobs.create_job(
        db, organization_id=UUID(tenant['organization']['id']), user_id=UUID(tenant['user']['id']),
        job_key=f'leased-regression-{uuid4().hex}', goal='Process a single item', policy_id=policy_id,
        items=[{'key': 'answer', 'prompt': 'Summarize the supplied material.'}], **kwargs,
    )
    assert created
    return job


def job_item(db, job):
    return db.scalars(select(AIJobItem).where(AIJobItem.job_id == job.id)).one()


def execution_rows(db, job):
    return db.scalars(select(AIExecution).where(AIExecution.ai_job_id == job.id)).all()


def memory_rows(db, job):
    return db.scalars(select(AIWorkingMemory).where(
        AIWorkingMemory.organization_id == job.organization_id,
        AIWorkingMemory.job_key == job.job_key,
    )).all()


def routing_rows(db, job):
    return db.scalars(select(AIRoutingDecision).where(
        AIRoutingDecision.organization_id == job.organization_id,
        AIRoutingDecision.job_key == job.job_key,
    )).all()


@pytest.mark.parametrize('case', ['succeeded', 'retry', 'account_fallback', 'model_fallback', 'provider_fallback'])
def test_reprocessing_preserves_execution_lineage(client, db_session, tenant, resources, monkeypatch, case):
    db = db_session
    primary, backup = resources
    initial_policy = make_policy(client, tenant, (primary, 'm'))
    job = create_job(db, tenant, initial_policy)
    first = Scripted(lambda _: (200, ok_body('First answer')) if case == 'succeeded' else (400, {}))
    first_result = jobs.run_job(db, job, adapters={primary.id: first.adapter()})
    assert first.calls == 1
    assert first_result['status'] == ('completed' if case == 'succeeded' else 'completed_with_failures')
    item = job_item(db, job)
    previous_id = item.last_execution_id
    previous = db.get(AIExecution, previous_id)
    assert previous.status == ('succeeded' if case == 'succeeded' else 'failed')

    account, model, provider_key = primary, 'm', 'anthropic'
    replacement = Scripted(lambda _: (200, ok_body('Reprocessed answer')))
    adapter = replacement.adapter()
    if case == 'account_fallback':
        account = backup
    elif case == 'model_fallback':
        model = 'model-m'
    elif case == 'provider_fallback':
        monkeypatch.setenv('TEST_PROVIDER_ENABLED', '1')
        provider_key, model = 'test_provider', 'test-model'
        provider = mk_provider(client, tenant['headers'], name='Local test provider', adapter_key=provider_key)
        account = acct(db, mk_account(client, tenant['headers'], provider['id'], 'Other provider'))
        # The registered provider and priced model drive routing and lineage.
        # The injected transport keeps the actual call local.

    job.policy_id = make_policy(client, tenant, (account, model))
    item.status = 'pending'
    db.commit()
    result = jobs.run_job(db, job, adapters={account.id: adapter})

    assert result['status'] == 'completed'
    assert result['completed'] == 1
    assert replacement.calls == 1
    assert item.completed_by_account_id == account.id
    assert item.failure_reason is None
    assert {row.id for row in execution_rows(db, job)} == {previous_id, item.last_execution_id}
    current = db.get(AIExecution, item.last_execution_id)
    assert (current.provider, current.model, current.provider_account_id) == (provider_key, model, account.id)
    assert current.status == 'succeeded'
    assert current.previous_execution_id == (None if case == 'succeeded' else previous_id)
    assert current.attempt_reason == (None if case == 'succeeded' else case)
    assert any(row.kind == 'intermediate_finding' and row.content['result'] == 'Reprocessed answer'
               and row.provenance['execution_id'] == str(current.id) for row in memory_rows(db, job))


@pytest.mark.parametrize('still_unavailable', [True, False])
def test_resume_only_retains_unusable_checkpoint_accounts(client, db_session, tenant, resources, still_unavailable):
    db = db_session
    primary, backup = resources
    policy = make_policy(client, tenant, (primary, 'm'), (backup, 'm'))
    job = create_job(db, tenant, policy)
    offset = timedelta(minutes=10 if still_unavailable else -10)
    primary.unavailable_until = datetime.now(timezone.utc) + offset
    memory.write(db, organization_id=job.organization_id, job_key=job.job_key,
                 kind='processing_checkpoint', created_by='system',
                 content={'excluded_accounts': [str(primary.id)]})
    first = Scripted(lambda _: (200, ok_body('Primary answer')))
    second = Scripted(lambda _: (200, ok_body('Backup answer')))

    result = jobs.run_job(db, job, adapters={primary.id: first.adapter(), backup.id: second.adapter()})

    expected = backup if still_unavailable else primary
    assert result['status'] == 'completed'
    assert (first.calls, second.calls) == ((0, 1) if still_unavailable else (1, 0))
    assert job_item(db, job).completed_by_account_id == expected.id
    decision, = routing_rows(db, job)
    assert (decision.trigger, decision.chosen_account_id) == ('resume', expected.id)
    if still_unavailable:
        skipped = next(entry for entry in decision.explanation if entry['account_id'] == str(primary.id))
        assert (skipped['verdict'], skipped['reason']) == ('skipped', 'stopped earlier in this job')


def test_adapter_resolution_failure_reroutes_without_recording_a_call(client, db_session, tenant, resources, monkeypatch):
    db = db_session
    primary, backup = resources
    job = create_job(db, tenant, make_policy(client, tenant, (primary, 'm'), (backup, 'm')))
    replacement = Scripted(lambda _: (200, ok_body('Backup answer')))
    # Account eligibility still sees ciphertext. Only credential resolution fails.
    monkeypatch.setattr(settings, 'AI_CREDENTIAL_KEY', None)

    result = jobs.run_job(db, job, adapters={backup.id: replacement.adapter()})

    assert result['status'] == 'completed'
    assert replacement.calls == 1
    execution, = execution_rows(db, job)
    assert execution.provider_account_id == backup.id
    assert execution.previous_execution_id is None
    decisions = {row.trigger: row.chosen_account_id for row in routing_rows(db, job)}
    assert decisions == {'initial': primary.id, 'switch:AI_CREDENTIAL_KEY is not configured': backup.id}


def test_background_policy_ignores_routing_policy_owned_by_another_tenant(
    client, db_session, tenant, resources, funded_register_org,
):
    db = db_session
    primary, _ = resources
    own_policy = make_policy(client, tenant, (primary, 'm'))
    other = funded_register_org()
    other_provider = mk_provider(client, other['headers'])
    other_account = acct(db, mk_account(client, other['headers'], other_provider['id'], 'Other tenant'))
    other_policy = make_policy(client, other, (other_account, 'm'))
    job = create_job(db, tenant, own_policy, task_type='document_processing')
    db.add(BackgroundTaskPolicy(
        organization_id=job.organization_id, task_type=job.task_type, enabled=True,
        allowed_account_ids=[str(primary.id)], routing_policy_id=other_policy,
    ))
    db.commit()
    provider = Scripted(lambda _: (200, ok_body()))

    result = jobs.run_job(db, job, adapters={primary.id: provider.adapter()})

    assert result['status'] == 'completed'
    assert provider.calls == 1
    decision, = routing_rows(db, job)
    assert (decision.policy_id, decision.chosen_account_id) == (own_policy, primary.id)
    execution, = execution_rows(db, job)
    assert execution.organization_id == job.organization_id
    assert execution.provider_account_id == primary.id


class WorkerInterrupted(BaseException):
    """Simulate a worker interruption that escapes provider exception handling."""


@pytest.mark.parametrize('timing', ['tombstone_before_work', 'after_routing', 'late_response', 'interrupted'])
def test_deleted_chat_cannot_store_a_finding(client, db_session, tenant, resources, monkeypatch, timing):
    db = db_session
    primary, _ = resources
    policy = make_policy(client, tenant, (primary, 'm'))
    headers = tenant['headers']
    enabled = client.put(f'{CHAT}/settings', headers=headers, json={'enabled': True})
    assert enabled.status_code == 200, enabled.text
    created = client.post(f'{CHAT}/conversations', headers=headers, json={})
    assert created.status_code == 201, created.text
    conversation_id = UUID(created.json()['id'])
    job = create_job(db, tenant, policy, stage='chat', chat_conversation_id=conversation_id)
    item_id = job_item(db, job).id

    def delete_chat():
        deleted = client.delete(f'{CHAT}/conversations/{conversation_id}', headers=headers)
        assert deleted.status_code == 204, deleted.text

    def reply(_):
        if timing in ('late_response', 'interrupted'):
            delete_chat()
        if timing == 'interrupted':
            raise WorkerInterrupted
        return 200, ok_body('Private response that must be discarded')

    provider = Scripted(reply)
    adapters = {primary.id: provider.adapter()}
    if timing == 'tombstone_before_work':
        # Public run_job refuses a lease on a tombstoned row. Reproduce a lease
        # acquired before the conversation was deleted and then enter the worker.
        owner = 'test-worker'
        assert jobs._claim_lease(db, job, owner)
        delete_chat()
        result = jobs._run_leased(db, job, owner, adapters=adapters, pricing=None, restrict_to_accounts=None)
    else:
        if timing == 'after_routing':
            decide = jobs.decide

            def route_and_delete(*args, **kwargs):
                decision = decide(*args, **kwargs)
                delete_chat()
                return decision

            monkeypatch.setattr(jobs, 'decide', route_and_delete)
        result = jobs.run_job(db, job, adapters=adapters)

    assert result['status'] == 'cancelled'
    assert result['stop_reason'] == 'CONVERSATION_DELETED'
    assert result['completed'] == 0
    assert provider.calls == int(timing in ('late_response', 'interrupted'))
    db.refresh(job)
    item = db.get(AIJobItem, item_id)
    db.refresh(item)
    assert job.chat_deleted_at is not None
    assert job.lease_owner is None
    assert item.prompt == ''
    assert item.last_execution_id is None
    assert memory_rows(db, job) == []


def test_checkpoint_derives_token_total_from_legacy_execution_usage(client, db_session, tenant, resources, monkeypatch):
    db = db_session
    primary, _ = resources
    job = create_job(db, tenant, make_policy(client, tenant, (primary, 'm')))
    provider = Scripted(lambda _: (200, ok_body()))
    invoke_once = jobs.invoke_once

    def with_legacy_usage(*args, **kwargs):
        outcome = invoke_once(*args, **kwargs)
        execution = outcome.execution
        assert (execution.input_tokens, execution.output_tokens, execution.total_tokens) == (10, 5, 15)
        # Present a nullable legacy aggregate at the invocation boundary without
        # rewriting the finalized execution or bypassing actual invocation.
        set_committed_value(execution, 'total_tokens', None)
        return outcome

    monkeypatch.setattr(jobs, 'invoke_once', with_legacy_usage)
    result = jobs.run_job(db, job, adapters={primary.id: provider.adapter()})

    assert result['status'] == 'completed'
    assert provider.calls == 1
    checkpoint, = [row for row in memory_rows(db, job)
                   if row.kind == 'processing_checkpoint' and row.content.get('event_kind') == 'ai_execution']
    assert checkpoint.content['input_tokens'] == 10
    assert checkpoint.content['output_tokens'] == 5
    assert checkpoint.content['total_tokens'] == 15
    assert checkpoint.provenance['execution_id'] == str(job_item(db, job).last_execution_id)


@pytest.mark.parametrize('package_status', ['nothing_accepted', 'invalid'])
def test_ktp_finding_stays_unvalidated_without_reconciled_claims(
    client, db_session, tenant, resources, package_status,
):
    db = db_session
    primary, _ = resources
    topic = client.post('/api/v1/knowledge', headers=tenant['headers'], json={
        'canonical_name': 'Leased job knowledge', 'object_type': 'plant',
    })
    assert topic.status_code == 201, topic.text
    job = create_job(db, tenant, make_policy(client, tenant, (primary, 'm')),
                     output_contract='ktp_v1', knowledge_object_id=UUID(topic.json()['id']))
    answer = json.dumps({'ktp_version': 1, 'claims': [], 'processing_status': 'complete'})
    if package_status == 'invalid':
        answer = 'unparseable transfer package'
    provider = Scripted(lambda _: (200, ok_body(answer)))

    result = jobs.run_job(db, job, adapters={primary.id: provider.adapter()})

    package = db.scalars(select(KnowledgeTransferRecord).where(
        KnowledgeTransferRecord.organization_id == job.organization_id,
        KnowledgeTransferRecord.job_key == job.job_key,
    )).one()
    assert package.status == package_status
    finding, = [row for row in memory_rows(db, job) if row.kind == 'intermediate_finding']
    assert finding.status == 'created'
    assert finding.content['result'] == answer
    item = job_item(db, job)
    assert package.execution_id == item.last_execution_id
    if package_status == 'invalid':
        assert (result['status'], result['failed']) == ('completed_with_failures', 1)
        assert item.failure_reason.startswith('OUTPUT_INVALID: MALFORMED:')
    else:
        assert (result['status'], result['completed']) == ('completed', 1)
        assert item.failure_reason is None
