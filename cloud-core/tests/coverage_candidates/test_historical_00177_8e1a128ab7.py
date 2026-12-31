"""Regression tests for creating synthesis runs (ADR-124)."""

from uuid import UUID

import pytest
from sqlalchemy import select

from app.models.ai_center import AIJob
from app.models.synthesis import SynthesisRun, SynthesisUnit
from app.workers.tasks import advance_synthesis_run


def _post_created(client, headers, path, payload):
    response = client.post(path, headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture
def synthesis_scope(client, funded_register_org):
    org = funded_register_org()
    headers = org["headers"]
    provider = _post_created(
        client, headers, "/api/v1/ai-center/providers",
        {"name": "Anthropic", "adapter_key": "anthropic", "official_url": "https://example.invalid"},
    )
    account = _post_created(
        client, headers, "/api/v1/ai-center/accounts",
        {"provider_id": provider["id"], "label": "Synthesis regression"},
    )
    policy = _post_created(
        client, headers, "/api/v1/ai-center/routing-policies",
        {
            "name": "Synthesis regression",
            "mode": "manual_single",
            "steps": [{"account_id": account["id"], "model": "test-model"}],
        },
    )
    topic = _post_created(
        client, headers, "/api/v1/knowledge",
        {"canonical_name": "Taranjabin", "object_type": "plant"},
    )
    return org, policy, topic


@pytest.fixture
def dispatched_runs(monkeypatch):
    run_ids = []
    monkeypatch.setattr(advance_synthesis_run, "delay", run_ids.append)
    return run_ids


def test_create_queues_map_job_and_dispatches_run(client, db_session, synthesis_scope, dispatched_runs):
    org, policy, topic = synthesis_scope
    headers = org["headers"]
    entity = _post_created(
        client, headers, "/api/v1/entities",
        {"knowledge_object_id": topic["id"], "entity_type": "plant", "canonical_name": "Taranjabin"},
    )
    claim = _post_created(
        client, headers, "/api/v1/claims",
        {
            "knowledge_object_id": topic["id"],
            "subject_entity_id": entity["id"],
            "predicate": "contains",
            "object_value": "mannitol",
            "section_key": "composition",
        },
    )

    source = _post_created(client, headers, "/api/v1/sources",
                           {"source_type": "scientific_paper", "title": "Composition study"})
    evidence = _post_created(client, headers, "/api/v1/evidence",
                             {"source_id": source["id"], "evidence_strength": "low",
                              "summary": "The study reports mannitol."})
    _post_created(client, headers, "/api/v1/claim-evidence",
                  {"claim_id": claim["id"], "evidence_id": evidence["id"], "relation": "supports"})

    response = client.post(
        "/api/v1/synthesis/runs", headers=headers,
        json={
            "knowledge_object_id": topic["id"],
            "policy_id": policy["id"],
            "task": "Summarise composition",
            "section_key": "composition",
        },
    )

    assert response.status_code == 202, response.text
    result = response.json()
    assert result["knowledge_object_id"] == topic["id"]
    assert result["status"] == "queued"
    assert result["current_stage"] == "map"
    assert result["coverage"]["input"] == result["coverage"]["pending"] == 1
    assert dispatched_runs == [result["id"]]
    job_key = f"synthesis-{result['id']}-map"
    assert result["ai_job_keys"] == [job_key]

    db_session.expire_all()
    run = db_session.get(SynthesisRun, UUID(result["id"]))
    assert run is not None
    assert run.organization_id == UUID(org["organization"]["id"])
    assert run.policy_id == UUID(policy["id"])
    assert run.status == "queued"
    unit = db_session.execute(select(SynthesisUnit).where(SynthesisUnit.run_id == run.id)).scalar_one()
    assert unit.claim_id == UUID(claim["id"])
    assert unit.status == "pending"
    job = db_session.execute(
        select(AIJob).where(AIJob.organization_id == run.organization_id, AIJob.job_key == job_key)
    ).scalar_one()
    assert job.knowledge_object_id == run.knowledge_object_id
    assert job.status == "queued"


def test_create_persists_blocked_empty_scope_without_dispatching(
    client, db_session, synthesis_scope, dispatched_runs,
):
    org, policy, topic = synthesis_scope
    response = client.post(
        "/api/v1/synthesis/runs", headers=org["headers"],
        json={
            "knowledge_object_id": topic["id"],
            "policy_id": policy["id"],
            "task": "Summarise composition",
        },
    )

    assert response.status_code == 202, response.text
    result = response.json()
    assert result["knowledge_object_id"] == topic["id"]
    assert result["status"] == "blocked"
    assert "No knowledge units in scope" in result["failure_reason"]
    assert result["plan"]["packs"] == 0
    assert result["coverage"]["input"] == result["coverage"]["pending"] == 0
    assert result["ai_job_keys"] == []
    assert dispatched_runs == []

    db_session.expire_all()
    run = db_session.get(SynthesisRun, UUID(result["id"]))
    assert run is not None
    assert run.status == "blocked"
    assert run.failure_reason == result["failure_reason"]
    assert db_session.execute(
        select(AIJob.id).where(
            AIJob.organization_id == run.organization_id,
            AIJob.job_key.like(f"synthesis-{run.id}-%"),
        )
    ).first() is None
