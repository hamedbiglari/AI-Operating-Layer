"""Exercise late writes, missing parents and locked rechecks with PostgreSQL constraints active."""
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.integrations.research.base import ResearchOutcome, ResearchOutcomeStatus
from app.models.audit_log import AuditLog
from app.models.conversation import ChatSettings, Conversation, ConversationCitation
from app.models.document_artifact import DocumentConversion
from app.models.enums import GapPriority, GapType, MappedObjectType, ProductRelationType, QuerySource
from app.models.knowledge_gap import KnowledgeGap
from app.models.knowledge_object import KnowledgeObject
from app.models.product import Product
from app.models.query import Query
from app.models.research_project import ResearchProject
from app.models.research_task import ResearchTask
from app.models.user import User
from app.models.wordpress_mapping import WordPressMapping
from app.services import (
    chat_deletion_service,
    chat_service,
    commerce_service,
    federated_research_service,
    knowledge_service,
    research_task_service,
    search_intelligence_service,
    wordpress_mapping_service,
)
from tests.test_chat import C, _convo, _enable, _user
from tests.test_email_campaign_api import _grant
from tests.test_keyword_traceability import _keyword, _ko, _search_sources
from tests.test_recommendations import _product
from tests.test_research_execution import _create_project_and_task, _queue_directly
from tests.test_v4_document_intelligence import D, _source
from tests.test_v4_workspace import _second_user


def _insert_after_lookup(monkeypatch, db, model, competing_write):
    """Buffer the actual lookup result, then complete a racing write before the caller inserts.

    Both logical writers are inside the test transaction. The first commit releases
    a savepoint so a failed insert can roll back without losing the winner.
    """
    execute = db.execute

    def interleave(statement, *args, **kwargs):
        result = execute(statement, *args, **kwargs)
        if getattr(statement, "is_select", False) and statement.column_descriptions[0].get("expr") is model:
            monkeypatch.setattr(db, "execute", execute)
            snapshot = result.freeze()
            competing_write()
            db.commit()
            return snapshot()
        return result

    monkeypatch.setattr(db, "execute", interleave)


def test_duplicate_query_insert_recovers_the_winning_record(db_session, register_org, monkeypatch):
    org = register_org()
    scope = dict(organization_id=UUID(org["organization"]["id"]), text="same query", source=QuerySource.CSV)
    winners = []

    def competing_import():
        winners.append(search_intelligence_service.resolve_query(db_session, **scope).id)

    _insert_after_lookup(monkeypatch, db_session, Query, competing_import)
    query = search_intelligence_service.resolve_query(db_session, **scope)
    assert winners == [query.id]
    assert db_session.scalars(select(Query.id).where(Query.organization_id == scope["organization_id"])).all() == winners


def test_admin_slug_race_returns_conflict_and_no_partial_record(client, db_session, register_org, monkeypatch):
    owner, operator = register_org(), register_org()
    _grant(db_session, operator)
    db_session.commit()
    org_id = UUID(owner["organization"]["id"])
    user_id = UUID(owner["user"]["id"])

    def competing_create():
        knowledge_service.create_knowledge_object(
            db_session, organization_id=org_id, canonical_name="Tea", slug="tea", object_type="topic",
            description="Original winner", language="en", confidence=None, actor_user_id=user_id,
        )

    _insert_after_lookup(monkeypatch, db_session, KnowledgeObject, competing_create)
    result = client.post(f"/api/v1/admin/support/users/{user_id}/knowledge", headers=operator["headers"],
                         json={"canonical_name": "Tea", "object_type": "topic", "description": "Losing write"})
    assert result.status_code == 409
    assert "slug already exists" in result.json()["error"]["message"]
    assert db_session.scalars(select(KnowledgeObject.description).where(
        KnowledgeObject.organization_id == org_id,
    )).all() == ["Original winner"]


def test_mapping_duplicate_conflict_and_delete_audit(client, db_session, register_org, monkeypatch):
    org = register_org()
    headers = org["headers"]
    site = client.post("/api/v1/sites", headers=headers, json={
        "name": "Publisher", "domain": "publisher.example.org", "platform": "wordpress",
    })
    assert site.status_code == 201
    first, second = _ko(client, org), _ko(client, org)
    scope = dict(organization_id=UUID(org["organization"]["id"]), site_id=UUID(site.json()["id"]),
                 installation_id=None, object_type=MappedObjectType.KNOWLEDGE_OBJECT, wordpress_post_id=471,
                 wordpress_post_type="post", wordpress_url=None, remote_updated_at=None,
                 actor_user_id=UUID(org["user"]["id"]))
    winners = []

    def racing_delivery():
        mapping, created = wordpress_mapping_service.upsert_mapping(db_session, object_id=UUID(first["id"]), **scope)
        assert created
        winners.append(mapping.id)

    _insert_after_lookup(monkeypatch, db_session, WordPressMapping, racing_delivery)
    mapping, created = wordpress_mapping_service.upsert_mapping(db_session, object_id=UUID(first["id"]), **scope)
    assert not created and winners == [mapping.id]
    with pytest.raises(HTTPException, match="different object") as conflict:
        wordpress_mapping_service.upsert_mapping(db_session, object_id=UUID(second["id"]), **scope)
    assert conflict.value.status_code == 409
    wordpress_mapping_service.delete_mapping(db_session, mapping=mapping, actor_user_id=scope["actor_user_id"])
    assert db_session.get(WordPressMapping, winners[0]) is None
    assert db_session.scalar(select(AuditLog.user_id).where(
        AuditLog.resource_id == winners[0], AuditLog.action == "wordpress_mapping.deleted",
    )) == scope["actor_user_id"]


def test_deleted_research_task_does_not_convert_a_trace_into_an_editable_keyword(client, register_org, db_session):
    org = register_org()
    topic = _ko(client, org)
    keyword = _keyword(client, org, topic["id"])
    task = _search_sources(client, org, topic["id"], keyword["id"])
    row = db_session.get(ResearchTask, UUID(task["research_task_id"]))
    db_session.delete(row)
    db_session.commit()
    denied = client.post("/api/v1/keyword-traces", headers=org["headers"],
                         json={"keyword_id": keyword["id"], "notes": "unrelated replacement"})
    assert denied.status_code == 404 and denied.json()["error"]["message"] == "Trace not found."


def test_new_upload_conversion_has_no_renderable_elements_before_worker(client, register_org, db_session):
    headers = register_org()["headers"]
    reply = client.post(f"{D}/upload", headers=headers, data={"source_id": _source(client, headers)},
                        files={"file": ("pending.txt", b"Waiting for processing", "text/plain")})
    assert reply.status_code == 202
    document_id = reply.json()["document_id"]
    conversion_id = db_session.scalar(select(DocumentConversion.id).where(
        DocumentConversion.document_id == UUID(document_id),
    ))
    assert conversion_id
    response = client.get(f"{D}/{document_id}/render/markdown", headers=headers,
                          params={"conversion_id": str(conversion_id)})
    assert response.status_code == 404 and "no canonical representation" in response.json()["error"]["message"]


def test_chat_setting_omission_and_retry_of_a_user_question(client, register_org, db_session):
    org = register_org()
    headers = org["headers"]
    _enable(client, headers, retention_days=7)
    user = _user(db_session, org)
    row = chat_service.save_settings(db_session, actor=user, organization_id=user.organization_id,
                                     fields={"enabled": None})
    assert row.enabled and row.retention_days == 7
    convo = _convo(db_session, client, headers)
    question = chat_service._add_message(db_session, convo, role="user", text="What is in this document?")
    db_session.commit()
    invalid = client.post(f"{C}/messages/{question.id}/retry", headers=headers)
    assert invalid.status_code == 400
    assert "Only an assistant answer" in invalid.json()["error"]["message"]
    brief = chat_service.message_out(db_session, question, with_citations=False)
    assert brief["role"] == "user" and "citations" not in brief


def test_saved_answer_does_not_export_deleted_source_metadata(client, register_org, db_session):
    headers = register_org()["headers"]
    _enable(client, headers)
    convo = _convo(db_session, client, headers)
    answer = chat_service._add_message(db_session, convo, role="assistant", text="Finding [1]",
                                       answer_state="ANSWERED_FROM_KNOWLEDGE")
    db_session.add(ConversationCitation(organization_id=convo.organization_id, message_id=answer.id, ordinal=1))
    db_session.commit()
    saved = client.post(f"{C}/messages/{answer.id}/save-knowledge", headers=headers)
    assert saved.status_code == 200
    citation = saved.json()["citations"][0]
    assert citation["bibliographic"] == {}
    assert citation["source_id"] is None


def test_retention_rechecks_policy_before_deletion(db_session, register_org, monkeypatch):
    org = register_org()
    now = datetime.now(timezone.utc)
    old = now - timedelta(days=8)
    org_id = UUID(org["organization"]["id"])
    policy = ChatSettings(organization_id=org_id, retention_days=7)
    convo = Conversation(organization_id=org_id, user_id=UUID(org["user"]["id"]), created_at=old, updated_at=old)
    db_session.add_all([convo, policy])
    db_session.commit()
    convo_id = convo.id
    scan = db_session.scalars

    def change_after_scan(statement):
        candidates = list(scan(statement))
        monkeypatch.setattr(db_session, "scalars", scan)
        assert convo_id in candidates
        policy.retention_days = None
        db_session.commit()
        return candidates

    monkeypatch.setattr(db_session, "scalars", change_after_scan)
    assert chat_deletion_service.purge_expired_conversations(db_session, now=now) == {"deleted": 0, "failed": 0}
    assert db_session.get(Conversation, convo_id) is not None


def test_cancellation_during_research_discards_late_result(client, db_session, funded_register_org):
    org = funded_register_org()
    task = _create_project_and_task(client, org["headers"])
    args = dict(organization_id=UUID(org["organization"]["id"]), actor_user_id=UUID(org["user"]["id"]),
                task_id=UUID(task["id"]))
    _queue_directly(db_session, **args)

    class LateProvider:
        def run(self, *, task_type, query):
            response = client.post(f"/api/v1/research/tasks/{task['id']}/cancel", headers=org["headers"])
            assert response.status_code == 200
            return ResearchOutcome(status=ResearchOutcomeStatus.RESULT_FOUND, summary="Late response",
                                   references=[], raw={})

    result = research_task_service.execute_research_task(db_session, **args, provider=LateProvider())
    assert result.status.value == "cancelled" and result.result is None


def test_private_research_rejects_another_editor_in_the_same_organization(client, db_session, register_org):
    org = register_org()
    owner = _user(db_session, org)
    _second_user(client, org)
    editor = db_session.scalar(select(User).where(User.organization_id == owner.organization_id, User.id != owner.id))
    topic = _ko(client, org)
    project = ResearchProject(organization_id=owner.organization_id, owner_user_id=owner.id, privacy_state="private",
                              name="Private question", objective="Review", mode="exploratory")
    gap = KnowledgeGap(organization_id=owner.organization_id, knowledge_object_id=UUID(topic["id"]),
                       privacy_state="private", owner_user_id=owner.id, priority=GapPriority.HIGH,
                       gap_type=GapType.EVIDENCE_GAP, description="Private request")
    db_session.add_all([project, gap])
    db_session.flush()
    with pytest.raises(HTTPException, match="Knowledge gap not found") as denied:
        federated_research_service.find_more_for_gap(
            db_session, organization_id=editor.organization_id, actor=editor.id, gap_id=gap.id, providers=[],
        )
    assert denied.value.status_code == 404
    with pytest.raises(HTTPException, match="Research project not found") as blocked:
        research_task_service.create_research_task(
            db_session, organization_id=editor.organization_id, research_project_id=project.id,
            actor_user_id=editor.id, task_type="web_search", query="private",
        )
    assert blocked.value.status_code == 404
    assert db_session.scalar(select(ResearchTask.id).where(ResearchTask.research_project_id == project.id)) is None


def test_product_relation_filter_applies_before_pagination(client, register_org, db_session):
    org = register_org()
    products = [_product(client, org["headers"], slug, publish=False) for slug in ("tea", "chamomile", "teapot")]
    main, similar, complement = (db_session.get(Product, UUID(product["id"])) for product in products)
    for related, kind in ((similar, ProductRelationType.SIMILAR), (complement, ProductRelationType.COMPLEMENTARY)):
        commerce_service.create_product_relation(
            db_session, product=main, related_product_id=related.id, relation_type=kind, confidence=None,
            actor_user_id=UUID(org["user"]["id"]),
        )
    rows, total = commerce_service.list_product_relations(
        db_session, organization_id=main.organization_id, product_id=main.id,
        relation_type=ProductRelationType.SIMILAR, limit=1, offset=0,
    )
    assert total == 1 and rows[0].related_product_id == similar.id
