"""Cross-tenant, consent and persistence contracts on the migrated database."""
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.integrations.research.scholarly import ScholarlyRecord
from app.models.source import Source
from app.models.user import User
from app.models.workspace import WorkspaceCommand
from app.services import (
    ai_routing_service,
    coverage_audit_service,
    federated_research_service,
    knowledge_schema_service,
    research_task_service,
    workspace_service,
)
from tests.test_ai_center import _pol, _setup_three, cred_key, mk_policy
from tests.test_email_campaign_api import _grant
from tests.test_federated_research import _ko, _question, providers
from tests.test_keyword_traceability import _keyword
from tests.test_knowledge_schema import _category, _topic
from tests.test_product_evidence_and_trust import _evidence, _product
from tests.test_query_groups import _create_entity, _import_one
from tests.test_research_execution import _create_project_and_task
from tests.test_v4_workspace import W, _policy, _second_user, _topic_with_claims


def test_hybrid_routing_limits_and_manual_stage_boundaries(client, db_session, funded_register_org):
    org = funded_register_org()
    headers = org["headers"]
    _, (first, second, _) = _setup_three(client, headers)
    steps = [{"account_id": first["id"], "stage": "research", "model": "m"},
             {"account_id": second["id"], "model": "m"}]
    policy = _pol(db_session, mk_policy(client, headers, "hybrid", steps, max_cost_per_job=0.1))
    scope = dict(organization_id=policy.organization_id, policy=policy, stage="translation")
    decision = ai_routing_service.decide(db_session, **scope, job_cost_so_far=Decimal("0.1000"))
    assert decision.stop_reason == "SPEND_LIMIT" and decision.chosen is None
    assert [item["verdict"] for item in decision.explanation] == ["skipped", "skipped"]
    below = ai_routing_service.decide(db_session, **scope, job_cost_so_far=Decimal("0.0999"))
    assert str(below.chosen.account.id) == second["id"]
    assert below.explanation[0]["verdict"] == "not_considered"
    invalid = client.post("/api/v1/ai-center/routing-policies", headers=headers, json={
        "name": "invalid single", "mode": "manual_single", "steps": steps,
    })
    assert invalid.status_code == 422
    assert "exactly one step" in invalid.json()["error"]["message"]


def test_keyword_trace_start_and_foreign_keyword_rejection(client, register_org):
    org, foreign = register_org(), register_org()
    topic = _topic(client, org, "Tea")
    kw = _keyword(client, org, topic["id"])
    other = _keyword(client, foreign, _topic(client, foreign, "Spices")["id"])
    reply = client.post("/api/v1/keyword-traces", headers=org["headers"], json={"keyword_id": kw["id"]})
    assert reply.status_code == 201
    assert reply.json()["stage"] == "keyword" and reply.json()["research_task_id"] is None
    search = client.post(f"/api/v1/knowledge/{topic['id']}/keywords/search-sources",
                         headers=org["headers"], json={"keyword_ids": [kw["id"], other["id"]]})
    assert search.status_code == 404 and search.json()["error"]["message"] == "Keyword not found"
    traces = client.get(f"/api/v1/keyword-traces/keyword/{kw['id']}", headers=org["headers"])
    assert [row["stage"] for row in traces.json()["traces"]] == ["keyword"]


def test_knowledge_sharing_exposes_only_active_grants_to_the_recipient(client, register_org, db_session):
    org, outsider = register_org(), register_org()
    recipient = _second_user(client, org)
    topic = _topic(client, org, "Shared tea")
    email = db_session.scalar(select(User.email).where(
        User.organization_id == UUID(org["organization"]["id"]), User.id != UUID(org["user"]["id"]),
    ))
    url = f"/api/v1/knowledge/{topic['id']}/shares"
    granted = client.post(url, headers=org["headers"], json={"recipient_email": email})
    assert granted.status_code == 201
    shared = "/api/v1/knowledge/shared-with-me"
    assert client.get(shared, headers=outsider["headers"]).json() == []
    rows = client.get(shared, headers=recipient).json()
    assert [item["knowledge_object_id"] for item in rows] == [topic["id"]]
    assert "email" not in rows[0]
    assert client.delete(f"{url}/{rows[0]['share_id']}", headers=org["headers"]).status_code == 204
    assert client.get(shared, headers=recipient).json() == []


def test_category_view_and_schema_enforce_tenant_scope(client, db_session, register_org):
    org, other = register_org(), register_org()
    cat = _category(client, org)
    topic = _topic(client, org, "Audit", cat["id"])
    reply = client.get(f"/api/v1/categories/{cat['id']}/coverage", headers=org["headers"])
    assert reply.status_code == 200 and reply.json()["state"] == "never_run"
    assert reply.json()["audit"] is None
    with pytest.raises(HTTPException, match="Knowledge object not found") as error:
        knowledge_schema_service.apply_schema(db_session, organization_id=UUID(other["organization"]["id"]),
                                              knowledge_object_id=UUID(topic["id"]))
    assert error.value.status_code == 404


def test_source_languages_count_only_scoped_rows(client, db_session, register_org):
    org, other = register_org(), register_org()
    source_ids = []
    for account, language in ((org, "en"), (org, "en"), (other, "fa")):
        created = client.post("/api/v1/sources", headers=account["headers"],
                              json={"source_type": "scientific_paper", "title": f"Report {uuid4()}"})
        source_id = UUID(created.json()["id"])
        db_session.get(Source, source_id).metadata_ = {"language": language}
        source_ids.append(source_id)
    db_session.flush()
    org_id = UUID(org["organization"]["id"])
    summary = coverage_audit_service._source_dimension(db_session, org_id, source_ids)
    assert summary["total"] == 2 and summary["languages"] == {"en": 2}
    with pytest.raises(HTTPException, match="relation must be one of") as error:
        federated_research_service.add_dependency(
            db_session, organization_id=org_id, source_id=source_ids[0], depends_on_source_id=source_ids[1],
            relation="unsupported", note=None,
        )
    assert error.value.status_code == 422
    short = ScholarlyRecord(provider="fixture", external_id=None, title="Short")
    assert federated_research_service.find_duplicate(
        db_session, org_id, UUID(org["user"]["id"]), short,
    ) == (None, None)


def test_manual_secondary_intent_preserves_primary_and_rejects_foreign_entity(client, register_org):
    org, other = register_org(), register_org()
    query = _import_one(client, org["headers"], "price of tea")
    url = f"/api/v1/queries/{query['query_id']}/intents"
    primary = client.post(url, headers=org["headers"], json={"intent_type": "price", "is_primary": True})
    assert primary.status_code == 201
    secondary = {"intent_type": "information", "is_primary": False}
    foreign = _create_entity(client, other["headers"])
    denied = client.post(url, headers=org["headers"], json={**secondary, "entity_id": foreign["id"]})
    assert denied.status_code == 404
    assert client.post(url, headers=org["headers"], json=secondary).status_code == 201
    items = client.get(url, headers=org["headers"]).json()["items"]
    assert {item["intent_type"]: item["is_primary"] for item in items} == {"price": True, "information": False}


def test_missing_backup_target_rejected_before_archive_processing(client, db_session, register_org):
    operator = register_org()
    _grant(db_session, operator)
    response = client.post(f"/api/v1/admin/support/users/{uuid4()}/backup/restore", headers=operator["headers"],
                           files={"file": ("sample.zip", b"invalid archive", "application/zip")})
    assert response.status_code == 404 and response.json()["error"]["message"] == "User not found."
    packages = client.get("/api/v1/knowledge-transfer/packages", headers=operator["headers"])
    assert packages.status_code == 200 and packages.json()["total"] == 0


def test_context_patch_clears_only_the_explicit_field(client, register_org):
    org, other = register_org(), register_org()
    payload = {"source": "web", "topic": "books", "product_interest": "paper", "consent_status": "granted"}
    created = client.post("/api/v1/context", headers=org["headers"], json=payload)
    assert created.status_code == 201
    url = f"/api/v1/context/{created.json()['id']}"
    assert client.patch(url, headers=other["headers"], json={"topic": None}).status_code == 404
    reply = client.patch(url, headers=org["headers"], json={"product_interest": None})
    assert reply.status_code == 200
    updated = reply.json()
    assert updated["product_interest"] is None and updated["topic"] == "books"
    assert updated["consent_status"] == "granted"


def test_rejected_trust_claim_does_not_acquire_verification(client, register_org):
    headers = register_org()["headers"]
    product = _product(client, headers)
    evidence = _evidence(client, headers, "Origin report")
    created = client.post("/api/v1/trust-records", headers=headers, json={
        "subject_type": "product", "subject_id": product["id"], "trust_type": "origin",
        "claim": "Origin = Iran", "evidence_id": evidence["id"],
    })
    assert created.status_code == 201
    reply = client.post(f"/api/v1/trust-records/{created.json()['id']}/verify", headers=headers,
                        json={"verification_status": "rejected", "note": "Inconclusive origin record"})
    assert reply.status_code == 200 and reply.json()["verification_status"] == "rejected"
    assert reply.json()["verified_at"] is None


def test_assessment_with_an_unsupported_claim_remains_gap_worthy(client, register_org):
    headers = register_org()["headers"]
    entity = _create_entity(client, headers)
    claim = client.post("/api/v1/claims", headers=headers, json={
        "knowledge_object_id": entity["knowledge_object_id"], "subject_entity_id": entity["id"],
        "predicate": "has_taste", "object_value": "sweet",
    })
    assert claim.status_code == 201
    group = client.post("/api/v1/query-groups", headers=headers, json={
        "name": "Taste", "primary_intent": "information", "target_entity_id": entity["id"],
    }).json()
    reply = client.get(f"/api/v1/query-groups/{group['id']}/knowledge-need-assessment", headers=headers)
    assert reply.status_code == 200
    body = reply.json()
    assert body["claim_count"] == 1 and body["adequately_evidenced_claim_count"] == 0
    assert body["is_gap_worthy"] is True


def test_federated_extraction_is_idempotent_and_private_results_require_review(
    client, db_session, register_org, providers,
):
    org = register_org()
    topic, _ = _ko(client, org)
    question = _question(client, org, topic)
    url = f"/api/v1/research/questions/{question['research_question_id']}/extract-candidates"
    initial = client.post(url, headers=org["headers"])
    repeat = client.post(url, headers=org["headers"])
    assert initial.status_code == repeat.status_code == 200
    assert initial.json()["status"] == repeat.json()["status"] == "pending_review"
    assert initial.json()["created_candidates"] > 0 and repeat.json()["created_candidates"] == 0
    gap = client.post("/api/v1/knowledge-gaps", headers=org["headers"], json={
        "knowledge_object_id": topic["id"], "gap_type": "evidence_gap", "priority": "high",
        "description": "human clinical evidence for laxative effect",
    }).json()
    found = client.post(f"/api/v1/research/knowledge-gaps/{gap['id']}/find-more", headers=org["headers"])
    assert found.status_code == 201
    private_id = found.json()["research_question_id"]
    private = client.post(f"/api/v1/research/questions/{private_id}/extract-candidates", headers=org["headers"])
    assert private.status_code == 409 and "publication review" in private.json()["error"]["message"]
    with pytest.raises(HTTPException, match="Knowledge gap not found") as missing:
        federated_research_service.find_more_for_gap(
            db_session, organization_id=UUID(org["organization"]["id"]), actor=UUID(org["user"]["id"]),
            gap_id=uuid4(), providers=[],
        )
    assert missing.value.status_code == 404


def test_cancel_is_terminal_and_system_listing_keeps_organization_scope(client, register_org, db_session):
    org = register_org()
    task = _create_project_and_task(client, org["headers"])
    _create_project_and_task(client, register_org()["headers"])
    url = f"/api/v1/research/tasks/{task['id']}/cancel"
    assert client.post(url, headers=org["headers"]).status_code == 200
    assert client.post(url, headers=org["headers"]).status_code == 422
    rows, total = research_task_service.list_research_tasks(
        db_session, organization_id=UUID(org["organization"]["id"]), research_project_id=None,
        status=None, limit=10, offset=0,
    )
    assert total == 1 and str(rows[0].id) == task["id"]
    assert rows[0].status.value == "cancelled"


def test_queued_command_requires_cancellation_before_permanent_deletion(client, db_session, funded_register_org):
    headers = funded_register_org()["headers"]
    policy, _ = _policy(client, headers)
    topic, _ = _topic_with_claims(client, headers, db_session, n=2, contested=0)
    text = "Summarise the composition"
    command = client.post(f"{W}/commands", headers=headers, json={
        "text": text, "knowledge_object_id": topic["id"],
    }).json()
    url = f"{W}/commands/{command['id']}"
    client.put(f"{url}/draft", headers=headers, json={"text": text, "model_config": {"policy_id": policy["id"]}})
    queued = client.post(f"{url}/run", headers=headers)
    assert queued.json()["state"] == "queued"
    denied = client.delete(url, params={"permanent": True}, headers=headers)
    assert denied.status_code == 409
    row = db_session.get(WorkspaceCommand, UUID(command["id"]))
    brief = workspace_service.command_out(db_session, row, with_version=False)
    assert brief["state"] == "queued" and "current" not in brief
    assert client.post(f"{url}/cancel", headers=headers).json()["state"] == "cancelled"
