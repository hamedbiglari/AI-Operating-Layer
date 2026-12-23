"""Gate regressions: shared traces and worker authorization before mutations."""
import uuid
import pytest
from fastapi import HTTPException
from sqlalchemy import select
from app.models.keyword_trace import KeywordTrace
from app.models.ai_center import KnowledgeKeyword
from app.models.enums import ResearchTaskStatus
from app.services import research_task_service
from tests.test_chat_privacy import _asked, _chat_research_artifacts, _member
from tests.test_chat import cred_key  # noqa: F401


@pytest.mark.parametrize("provenance", ["private", "quarantined", "conflict"])
def test_shared_trace_surfaces_hide_private_task_even_from_owner(client, funded_register_org, db_session, provenance):
    a = _asked(client, funded_register_org, db_session)
    gap, project, task = _chat_research_artifacts(db_session, a)
    if provenance == "quarantined":
        project.privacy_state, project.owner_user_id = "quarantined", None
    elif provenance == "conflict":
        gap.owner_user_id = uuid.uuid4()
    db_session.commit()
    org = a["org"]
    topic = a["topic"]["id"]
    client.post(f"/api/v1/knowledge/{topic}/keywords", headers=org["headers"], json=[{"keyword": "gate"}])
    keyword = db_session.scalars(select(KnowledgeKeyword).where(KnowledgeKeyword.knowledge_object_id == uuid.UUID(topic))).first()
    admin = _member(client, org, "admin")
    viewer = _member(client, org, "viewer")
    other = funded_register_org()["headers"]
    body = {"keyword_id": str(keyword.id), "research_task_id": str(task.id)}
    for headers in (org["headers"], admin, other):
        assert client.post("/api/v1/keyword-traces", headers=headers, json=body).status_code == 404
    db_session.add(KeywordTrace(organization_id=task.organization_id, keyword_id=keyword.id,
                               research_task_id=task.id, stage="published", published_target="PRIVATE"))
    db_session.add(KeywordTrace(organization_id=task.organization_id, keyword_id=keyword.id,
                               research_task_id=None, stage="published", published_target="ORPHAN-PRIVATE"))
    keyword.research_task_ids = [str(task.id)]
    db_session.commit()
    for headers in (org["headers"], admin, viewer):
        response = client.get(f"/api/v1/keyword-traces/keyword/{keyword.id}", headers=headers)
        assert response.json()["traces"] == [] and response.json()["is_complete"] is False
        response = client.get(f"/api/v1/knowledge/{topic}/keywords", headers=headers)
        assert str(task.id) not in response.text
    response = client.post(f"/api/v1/knowledge/{topic}/keywords/search-sources", headers=org["headers"],
                           json={"keyword_ids": [str(keyword.id)], "research_project_id": str(project.id)})
    assert response.status_code == (201 if provenance == "private" else 404)
    assert client.get(f"/api/v1/keyword-traces/keyword/{keyword.id}", headers=viewer).json()["traces"] == []


@pytest.mark.parametrize("invalid", ["quarantined", "owner_conflict", "tenant_conflict", "wrong_actor", "wrong_tenant"])
def test_worker_rejects_invalid_provenance_before_transition(client, funded_register_org, db_session, invalid):
    a = _asked(client, funded_register_org, db_session)
    gap, project, task = _chat_research_artifacts(db_session, a)
    actor = None
    org = task.organization_id
    if invalid == "quarantined":
        project.privacy_state, project.owner_user_id = "quarantined", None
    elif invalid == "owner_conflict":
        gap.owner_user_id = uuid.uuid4()
    elif invalid == "tenant_conflict":
        gap.organization_id = uuid.UUID(funded_register_org()["organization"]["id"])
    elif invalid == "wrong_actor":
        actor = uuid.uuid4()
    else:
        org = uuid.uuid4()
    task.status = ResearchTaskStatus.QUEUED
    db_session.commit()
    class Never:
        def run(self, **kwargs):
            pytest.fail("provider called before authorization")
    with pytest.raises(HTTPException) as error:
        research_task_service.execute_research_task(db_session, task_id=task.id,
            organization_id=org, actor_user_id=actor, provider=Never())
    assert error.value.status_code == 404
    db_session.refresh(task)
    assert task.status == ResearchTaskStatus.QUEUED and task.started_at is None and task.result is None


def test_worker_independent_sessions_preserve_private_execution(db_engine):
    from sqlalchemy.orm import Session
    from app.models.organization import Organization
    from app.models.user import User
    from app.models.research_project import ResearchProject
    from app.models.research_task import ResearchTask
    from app.integrations.research.federated import FederatedResearchProvider
    from app.security.chat_ownership import readable_research_project_clause
    suffix = uuid.uuid4().hex
    with Session(db_engine) as seed:
        org = Organization(name="gate worker", slug=suffix, status="active")
        seed.add(org)
        seed.flush()
        user = User(organization_id=org.id, name="owner", email=f"{suffix}@example.dev", role="owner", status="active")
        seed.add(user)
        seed.flush()
        project = ResearchProject(organization_id=org.id, name="private", objective="private", mode="exploratory",
                                  privacy_state="private", owner_user_id=user.id)
        seed.add(project)
        seed.flush()
        task = ResearchTask(organization_id=org.id, research_project_id=project.id,
                            task_type="federated_search", query="private", status=ResearchTaskStatus.QUEUED)
        seed.add(task)
        seed.commit()
        org_id, task_id, project_id, owner_id = org.id, task.id, project.id, user.id
    with Session(db_engine) as worker:
        project = worker.get(ResearchProject, project_id)
        project.privacy_state, project.owner_user_id = "quarantined", None
        worker.commit()
        with pytest.raises(HTTPException):
            research_task_service.execute_research_task(worker, task_id=task_id, organization_id=org_id, actor_user_id=None)
    with Session(db_engine) as observer:
        task = observer.get(ResearchTask, task_id)
        assert task.status == ResearchTaskStatus.QUEUED and task.started_at is None
        project = observer.get(ResearchProject, project_id)
        project.privacy_state, project.owner_user_id = "private", owner_id
        observer.commit()
    with Session(db_engine) as worker:
        task = worker.get(ResearchTask, task_id)
        provider = FederatedResearchProvider(worker, organization_id=org_id, task=task, providers=[])
        research_task_service.execute_research_task(worker, task_id=task_id, organization_id=org_id,
                                                    actor_user_id=None, provider=provider)
    with Session(db_engine) as observer:
        assert observer.get(ResearchTask, task_id).started_at is not None
        assert observer.scalar(select(ResearchProject.id).where(ResearchProject.id == project_id,
            readable_research_project_clause(uuid.uuid4()))) is None
        assert observer.scalar(select(ResearchProject.id).where(ResearchProject.id == project_id,
            readable_research_project_clause(owner_id))) == project_id


def test_conflicting_gap_project_chain_is_non_disclosing_to_both_users(client, funded_register_org, db_session):
    a = _asked(client, funded_register_org, db_session)
    gap, project, _ = _chat_research_artifacts(db_session, a)
    admin = _member(client, a["org"], "admin")
    gap.owner_user_id = uuid.uuid4()
    db_session.commit()
    for headers in (a["org"]["headers"], admin):
        response = client.get(f"/api/v1/research/projects/{project.id}", headers=headers)
        assert response.status_code == 404
        assert "PRIVATE" not in response.text and str(project.id) not in response.text
