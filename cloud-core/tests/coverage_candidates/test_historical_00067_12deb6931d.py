from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.ai import context_assembly as ca, prompt_safety
from app.core.config import settings
from app.models.ai_center import (
    AIJob,
    AIJobItem,
    AIProvider,
    AIProviderAccount,
    AIRoutingPolicy,
    AIRoutingStep,
    AIWorkingMemory,
)
from app.models.enums import EvidenceStatus
from app.models.evidence import Evidence
from app.models.evidence_conflict import EvidenceConflict
from app.models.source import Source
from app.models.synthesis import SynthesisRun, SynthesisUnit
from app.services import synthesis_service as svc


@pytest.fixture
def org(register_org):
    return register_org()


def _org_id(org):
    return UUID(org['organization']['id'])


def _persist(db, row):
    db.add(row)
    db.flush()
    return row


def _post(client, org, resource, **payload):
    response = client.post(f'/api/v1/{resource}', json=payload, headers=org['headers'])
    assert response.status_code == 201, response.text
    return UUID(response.json()['id'])


@pytest.fixture
def claims(client, org):
    topic_id = _post(client, org, 'knowledge', canonical_name='Sage', object_type='plant')
    entity_id = _post(client, org, 'entities', knowledge_object_id=str(topic_id),
                      entity_type='plant', canonical_name='Sage')
    ids = {}
    for name, section in [('accepted', 'composition'), ('draft', 'composition'),
                          ('outside', 'methods'), ('indirect', 'composition')]:
        ids[name] = _post(client, org, 'claims', knowledge_object_id=str(topic_id),
                          subject_entity_id=str(entity_id), predicate='contains',
                          object_value=name, section_key=section)
    return topic_id, ids


def _attach(client, org, db, claim_id, summary, *, verified=True, directness='direct',
            relation='supports', owner_visible=True):
    source_id = _post(client, org, 'sources', title=summary, source_type='scientific_paper')
    evidence_id = _post(client, org, 'evidence', source_id=str(source_id), summary=summary,
                        directness=directness)
    _post(client, org, 'claim-evidence', claim_id=str(claim_id), evidence_id=str(evidence_id),
          relation=relation)
    evidence = db.get(Evidence, evidence_id)
    evidence.status = EvidenceStatus.VERIFIED if verified else EvidenceStatus.DRAFT
    if not owner_visible:
        db.get(Source, source_id).owner_user_id = None
    db.flush()
    return evidence_id, source_id


def test_collect_units_applies_scope_and_filters_in_order(client, db_session, org, claims):
    topic, ids = claims
    accepted, source_id = _attach(client, org, db_session, ids['accepted'], 'Aromatic adult cohort')
    counter, counter_source = _attach(client, org, db_session, ids['accepted'], 'Aromatic replication',
                                      directness='indirect', relation='contradicts')
    _attach(client, org, db_session, ids['draft'], 'Aromatic draft', verified=False)
    _attach(client, org, db_session, ids['draft'], 'Aromatic source without owner', owner_visible=False)
    _attach(client, org, db_session, ids['indirect'], 'Aromatic indirect study', directness='indirect')
    query = dict(organization_id=_org_id(org), knowledge_object_id=topic,
                 source_owner_user_id=UUID(org['user']['id']))

    units, scope = svc.collect_units(db_session, **query, section_key='composition',
                                     terms=['AROMATIC', '  '], directness='direct',
                                     include_unverified=False, claim_ids=list(ids.values()))
    assert [(unit.key, unit.claim_id) for unit in units] == [(1, str(ids['accepted']))]
    unit = units[0]
    assert unit.text == 'Sage — contains — accepted'
    assert unit.contradicted is True
    assert set(unit.source_ids) == {str(source_id), str(counter_source)}
    evidence = {entry['evidence_id']: entry for entry in unit.evidence}
    assert {key: entry['relation'] for key, entry in evidence.items()} == {
        str(accepted): 'supports', str(counter): 'contradicts',
    }
    assert evidence[str(accepted)]['status'] == 'verified'
    assert evidence[str(accepted)]['summary'] == 'Aromatic adult cohort'
    assert scope['claims_in_topic_scope'] == 3
    assert scope['terms'] == ['aromatic']
    assert scope['units'] == 1
    assert scope['claims_excluded_by_filters'] == {
        'by_terms': 0, 'by_directness': 1, 'by_publication_integrity': 0, 'without_visible_owner_evidence': 1,
    }

    units, scope = svc.collect_units(db_session, **query, claim_ids=[ids['draft']],
                                     terms=['missing from the claim and visible evidence'])
    assert units == []
    assert scope['claims_in_topic_scope'] == 1
    assert scope['claim_ids'] == [str(ids['draft'])]
    assert scope['claims_excluded_by_filters'] == {
        'by_terms': 1, 'by_directness': 0, 'by_publication_integrity': 0, 'without_visible_owner_evidence': 0,
    }
    units, _ = svc.collect_units(db_session, **query, claim_ids=[ids['draft']])
    assert len(units) == 1
    assert [(entry['summary'], entry['status']) for entry in units[0].evidence] == [
        ('Aromatic draft', 'draft'),
    ]


def test_collect_units_drops_evidence_whose_source_is_outside_the_tenant(
    client, db_session, org, register_org, claims,
):
    topic, ids = claims
    evidence_id, _ = _attach(client, org, db_session, ids['accepted'], 'Local evidence')
    other = register_org()
    foreign_source = _post(client, other, 'sources', title='Foreign source',
                           source_type='scientific_paper')
    # Seed an inconsistent legacy association through the schema's source-ID FK.
    db_session.get(Evidence, evidence_id).source_id = foreign_source
    db_session.flush()

    units, scope = svc.collect_units(db_session, organization_id=_org_id(org),
                                     knowledge_object_id=topic, claim_ids=[ids['accepted']])
    assert scope['claims_in_topic_scope'] == 1
    assert [(unit.claim_id, unit.evidence, unit.source_ids) for unit in units] == [
        (str(ids['accepted']), [], []),
    ]


def test_collect_units_attaches_active_conflicts_until_resolved(client, db_session, org, claims):
    topic_id, ids = claims
    claim_id = ids['accepted']
    supporting_id, _ = _attach(client, org, db_session, claim_id, 'Supporting study')
    contradicting_id, _ = _attach(
        client, org, db_session, claim_id, 'Contradicting study',
        relation='contradicts', owner_visible=False,
    )
    org_id = _org_id(org)
    # Linking verified evidence may already have registered this pair.
    conflict = db_session.execute(select(EvidenceConflict).where(
        EvidenceConflict.organization_id == org_id,
        EvidenceConflict.claim_id == claim_id,
        EvidenceConflict.supporting_evidence_id == supporting_id,
        EvidenceConflict.contradicting_evidence_id == contradicting_id,
    )).scalar_one_or_none()
    if conflict is None:
        conflict = _persist(db_session, EvidenceConflict(
            organization_id=org_id, knowledge_object_id=topic_id, claim_id=claim_id,
            supporting_evidence_id=supporting_id, contradicting_evidence_id=contradicting_id,
            status='unreviewed',
        ))
    query = dict(organization_id=org_id, knowledge_object_id=topic_id, claim_ids=[claim_id],
                 source_owner_user_id=UUID(org['user']['id']))

    [unit], scope = svc.collect_units(db_session, **query)
    assert scope['units'] == 1
    assert unit.claim_id == str(claim_id)
    assert [(entry['evidence_id'], entry['relation']) for entry in unit.evidence] == [
        (str(supporting_id), 'supports'),
    ]
    assert unit.conflict_ids == [str(conflict.id)]
    assert unit.contradicted is True

    conflict.status = 'resolved'
    conflict.resolution_note = 'The studies measured different outcomes.'
    db_session.flush()

    [resolved_unit], _ = svc.collect_units(db_session, **query)
    assert resolved_unit.claim_id == unit.claim_id
    assert resolved_unit.evidence == unit.evidence
    assert resolved_unit.conflict_ids == []
    assert resolved_unit.contradicted is False


def _policy(db, org_id, name='Synthesis policy'):
    return _persist(db, AIRoutingPolicy(organization_id=org_id, name=name, mode='manual_single'))


def test_resolve_policy_requires_an_explicit_choice_when_ambiguous(db_session, org, register_org):
    org_id = _org_id(org)
    foreign = _policy(db_session, _org_id(register_org()))
    for invalid_id in (uuid4(), foreign.id):
        with pytest.raises(HTTPException) as error:
            svc.resolve_policy(db_session, org_id, invalid_id)
        assert (error.value.status_code, error.value.detail) == (404, 'Routing policy not found.')
    with pytest.raises(HTTPException) as error:
        svc.resolve_policy(db_session, org_id, None)
    assert (error.value.status_code, error.value.detail) == (
        422, 'Choose a routing policy: none exists yet — create one in AI Center.',
    )

    first = _policy(db_session, org_id)
    assert svc.resolve_policy(db_session, org_id, None) == first.id
    second = _policy(db_session, org_id, 'Second policy')
    with pytest.raises(HTTPException) as error:
        svc.resolve_policy(db_session, org_id, None)
    assert (error.value.status_code, error.value.detail) == (422, 'Choose a routing policy: 2 exist.')
    assert svc.resolve_policy(db_session, org_id, second.id) == second.id


def test_price_uses_first_routing_step_and_preserves_unknown_price(db_session, org, register_org, monkeypatch):
    org_id = _org_id(org)
    policy = _policy(db_session, org_id)
    assert svc._price_for_policy(db_session, org_id, None) == (None, None)
    assert svc._price_for_policy(db_session, org_id, policy.id) == (None, None)
    provider = _persist(db_session, AIProvider(organization_id=org_id, name='Test provider',
                                               canonical_name='test-provider', adapter_key='anthropic'))
    account = _persist(db_session, AIProviderAccount(organization_id=org_id, provider_id=provider.id,
                                                    label='Pricing account'))
    for position, model in [(2, 'later-model'), (1, 'first-model')]:
        _persist(db_session, AIRoutingStep(organization_id=org_id, policy_id=policy.id,
                                           account_id=account.id, position=position, model=model))
    monkeypatch.setattr(settings, 'AI_MODEL_PRICING_JSON', json.dumps({
        'anthropic/later-model': {'input_per_mtok': 10, 'output_per_mtok': 20},
        'test-provider/first-model': {'input_per_mtok': 2.5, 'output_per_mtok': 12},
    }))
    assert svc._price_for_policy(db_session, org_id, policy.id) == (None, 'first-model')
    provider.adapter_key = None
    db_session.flush()
    prices, model = svc._price_for_policy(db_session, org_id, policy.id)
    assert model == 'first-model'
    assert prices == pytest.approx((0.0025, 0.012))
    assert svc._price_for_policy(db_session, _org_id(register_org()), policy.id) == (None, None)


def _run(db, org, **fields):
    return _persist(db, SynthesisRun(organization_id=_org_id(org), task='Summarise the findings',
                                     prompt_version=ca.PROMPT_VERSION, budgets=vars(ca.Budgets()), **fields))


def _ledger(db, run, packs):
    return [_persist(db, SynthesisUnit(organization_id=run.organization_id, run_id=run.id,
                                       unit_key=key, pack_index=pack, text=f'Finding {key}'))
            for key, pack in enumerate(packs, start=1)]


def _job(db, run, stage='map', **fields):
    key = f'synthesis-{run.id}-{stage}'
    job = _persist(db, AIJob(organization_id=run.organization_id, policy_id=run.policy_id,
                            job_key=key, stage='synthesis', goal=run.task, **fields))
    run.ai_job_keys = [*run.ai_job_keys, key]
    return job


def _item(db, job, key, position, status, failure_reason=None):
    return _persist(db, AIJobItem(organization_id=job.organization_id, job_id=job.id,
                                 item_key=key, position=position, prompt='Summarise',
                                 status=status, failure_reason=failure_reason))


def _memory(db, org_id, key, item_key, content, *, kind='intermediate_finding', version=1):
    return _persist(db, AIWorkingMemory(organization_id=org_id, job_key=key, item_key=item_key,
                                       kind=kind, version=version, content=content,
                                       content_hash=uuid4().hex, created_by='system'))


def test_audit_distinguishes_failed_unselected_and_omitted_units(db_session, org):
    run = _run(db_session, org, input_units=6, plan={'selected_packs': [0, 1, 2, 4]}, audit={
        'failed_items_synthesis-test-map': ['pack-1', 'pack-2'],
        'failed_items_synthesis-test-reduce1': ['group-4'],
        'checkpoint': ['ignored by the pack parser'],
    })
    rows = _ledger(db_session, run, [0, 1, 2, 3, 4, 0])
    final = 'Finding one. [[U1]]\n---LEDGER---\nU6 merged_into U1: same finding\n'

    assert svc.audit(db_session, run, final) is run
    db_session.refresh(run)
    for row in rows:
        db_session.refresh(row)
    assert run.status == 'completed_with_gaps'
    assert run.current_stage == 'audited' and run.finished_at is not None
    assert run.result_text == final
    assert [row.status for row in rows] == ['represented', 'pending', 'pending', 'pending', 'omitted', 'merged']
    assert [row.status_reason for row in rows[1:3]] == ['its pack failed at the provider; still pending'] * 2
    assert 'budget' in rows[3].status_reason
    assert all(row.omission_reason is None for row in rows[1:4])
    assert 'silently dropped' in rows[4].omission_reason
    assert rows[5].merged_into_key == 1
    assert (run.represented_units, run.pending_units, run.omitted_units, run.merged_units) == (1, 3, 1, 1)
    assert run.information_loss_rate == pytest.approx(0.3333)
    assert run.audit['failed_items_synthesis-test-reduce1'] == ['group-4']
    assert run.audit['counts']['input'] == 6


@pytest.mark.parametrize('status', ['completed', 'completed_with_gaps', 'failed', 'cancelled', 'blocked'])
def test_advance_leaves_terminal_run_at_its_checkpoint(db_session, org, status):
    run = _run(db_session, org, status=status, failure_reason='Saved stop reason',
               result_text='Saved output', ai_job_keys=[])
    assert svc.advance(db_session, run) is run
    db_session.refresh(run)
    assert run.status == status
    assert run.result_text == 'Saved output'
    assert run.failure_reason == 'Saved stop reason'
    assert run.ai_job_keys == []


def test_advance_waits_for_a_live_lease_then_reads_the_completed_checkpoint(db_session, org):
    policy = _policy(db_session, _org_id(org))
    run = _run(db_session, org, policy_id=policy.id, status='queued', current_stage='map',
               input_units=2, plan={'selected_packs': [0, 1]})
    rows = _ledger(db_session, run, [0, 1])
    job = _job(db_session, run, status='running', lease_owner='another worker',
               lease_expires_at=datetime.now(timezone.utc) + timedelta(hours=1))
    accepted = _item(db_session, job, 'pack-0', 0, 'pending')
    rejected = _item(db_session, job, 'pack-1', 1, 'pending')
    db_session.commit()

    assert svc.advance(db_session, run) is run
    db_session.refresh(run)
    db_session.refresh(job)
    assert (run.status, run.current_stage, run.finished_at) == ('running', 'map', None)
    assert run.failure_reason is None
    assert job.lease_owner == 'another worker'

    # Persist the checkpoint that the lease holder would leave behind.
    job.status = 'completed_with_failures'
    job.lease_owner = job.lease_expires_at = None
    accepted.status = 'completed'
    rejected.status = 'failed'
    rejected.failure_reason = 'Provider rejected the input'
    _memory(db_session, run.organization_id, job.job_key, accepted.item_key, {'result': 'Old draft'})
    _memory(db_session, run.organization_id, job.job_key, accepted.item_key,
            {'result': 'Finding one. [[U1]]'}, version=2)
    db_session.commit()

    assert svc.advance(db_session, run) is run
    db_session.refresh(run)
    for row in rows:
        db_session.refresh(row)
    assert run.status == 'completed_with_gaps'
    assert run.ai_job_keys == [job.job_key]
    assert run.result_text == 'Finding one. [[U1]]'
    assert run.audit[f'failed_items_{job.job_key}'] == ['pack-1']
    assert (rows[0].status, rows[1].status) == ('represented', 'pending')
    assert rows[1].status_reason == 'its pack failed at the provider; still pending'
    assert (run.represented_units, run.pending_units, run.omitted_units) == (1, 1, 0)


def test_advance_records_a_routing_stop_without_auditing(db_session, org, monkeypatch):
    monkeypatch.setattr(settings, 'WALRUS_API_URL', None)
    policy = _policy(db_session, _org_id(org))
    run = _run(db_session, org, policy_id=policy.id, status='queued', current_stage='map')
    job = _job(db_session, run)
    item = _item(db_session, job, 'pack-0', 0, 'pending')
    db_session.commit()

    assert svc.advance(db_session, run) is run
    db_session.refresh(run)
    db_session.refresh(job)
    db_session.refresh(item)
    assert run.status == job.status == 'blocked'
    assert job.stop_reason
    assert run.failure_reason == (
        f'AI job {job.job_key} stopped: {job.stop_reason}. Resume continues from its checkpoint.'
    )
    assert item.status == 'pending'
    assert (run.current_stage, run.finished_at, run.result_text) == ('map', None, None)


def test_safety_report_combines_stored_annotations_and_rejected_items(db_session, org, register_org):
    org_id = _org_id(org)
    policy = _policy(db_session, org_id)
    run = _run(db_session, org, policy_id=policy.id)
    job = _job(db_session, run, status='completed_with_failures')
    missing_key = f'synthesis-{run.id}-reduce1'
    run.ai_job_keys = [job.job_key, missing_key]
    detail = 'OUTPUT_REJECTED: prompt-safety check failed'
    annotations = {'notices': ['Marker cleaned'], 'findings': [], 'needs_review': False}
    _memory(db_session, org_id, job.job_key, 'cleaned', {'safety': annotations})
    _memory(db_session, org_id, job.job_key, 'ordinary', {'result': 'Ordinary response'}, version=2)
    _memory(db_session, org_id, job.job_key, 'other-kind', {'safety': {'needs_review': True}}, kind='job_state')
    _memory(db_session, _org_id(register_org()), job.job_key, 'foreign', {'safety': {'needs_review': True}})
    _item(db_session, job, 'provider-error', 0, 'failed', 'PROVIDER_ERROR')
    db_session.commit()
    expected = {'stage': 'map', 'item': 'cleaned', **annotations}
    assert svc._safety_report(db_session, run) == {
        'policy': prompt_safety.POLICY_VERSION, 'source_text': {},
        'model_outputs': [expected], 'review_required': False,
    }

    _item(db_session, job, 'rejected', 1, 'failed', detail)
    db_session.flush()
    assert svc._safety_report(db_session, run) == {
        'policy': prompt_safety.POLICY_VERSION, 'source_text': {}, 'review_required': True,
        'model_outputs': [expected, {
            'stage': 'map', 'item': 'rejected', 'rejected': True,
            'findings': [{'category': 'output_rejected', 'detail': detail}],
            'notices': [], 'needs_review': True,
        }],
    }


def test_safety_report_requires_review_when_only_source_text_is_flagged(db_session, org):
    source = {'flagged': [{'field': 'evidence.summary', 'withheld': True}], 'withheld': 1}
    run = _run(db_session, org, scope={'prompt_safety': source})
    assert svc._safety_report(db_session, run) == {
        'policy': prompt_safety.POLICY_VERSION, 'source_text': source,
        'model_outputs': [], 'review_required': True,
    }
