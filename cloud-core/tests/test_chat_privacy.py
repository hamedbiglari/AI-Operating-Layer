"""SEC-chat-memory-org-read: a chat question and its answer run through the single AI execution path, so they are
stored as an AI job (key chat-<message id>) and AI working-memory rows. Only the person who asked may read them;
nobody else in the organization, at any role; and they go when the conversation or its user is deleted."""
from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import select

from app.models.ai_center import AIJob, AIWorkingMemory
from app.services import chat_service as svc
from tests.test_chat import Echo, _adapters, _convo, _enable, _policy, _topic, _user, cred_key  # noqa: F401

QUESTION = "What did the confidential trial measure?"


@pytest.fixture()
def stream_uses_test_session(db_session, monkeypatch):
    """Share the test transaction with the SSE poll session."""
    import app.api.v1.ai_center as api

    class _Shared:
        def execute(self, *a, **k):
            db_session.expire_all()
            return db_session.execute(*a, **k)

        def __getattr__(self, name):
            return getattr(db_session, name)

        def close(self):
            pass

    monkeypatch.setattr(api, "stream_session_factory", lambda: _Shared())


def _asked(client, funded_register_org, db):
    org = funded_register_org()
    pol, acct = _policy(client, org["headers"])
    topic = _topic(client, org["headers"], db, n=2)
    _enable(client, org["headers"], routing_policy_id=pol["id"])
    convo = _convo(db, client, org["headers"], knowledge_object_id=topic["id"])
    msg = svc.ask(db, convo=convo, user=_user(db, org), question=QUESTION, adapters=_adapters(db, acct, Echo()))
    key = msg.grounding["ai_job_key"]
    assert key.startswith("chat-")
    return {"org": org, "convo": convo, "key": key, "acct": acct, "topic": topic}


# --- the question is not copied into the job ----------------------------------------------------------------
def test_the_job_goal_and_its_state_row_do_not_repeat_the_question(client, funded_register_org, db_session):
    a = _asked(client, funded_register_org, db_session)
    goal = db_session.execute(select(AIJob.goal).where(AIJob.job_key == a["key"])).scalar_one()
    assert "confidential" not in goal and QUESTION not in goal
    states = db_session.execute(select(AIWorkingMemory.content).where(
        AIWorkingMemory.job_key == a["key"], AIWorkingMemory.kind == "job_state")).scalars().all()
    assert states and all("confidential" not in str(s.get("goal", "")) for s in states)
    r = client.get(f"/api/v1/ai-center/jobs/{a['key']}", headers=a["org"]["headers"])
    assert r.status_code == 200 and "confidential" not in r.text                     # the owner's own view


def _member(client, org, role):
    email = f"{role}-{uuid.uuid4().hex[:10]}@example.dev"
    created = client.post("/api/v1/users", headers=org["headers"], json={
        "email": email, "name": role.title(), "password": "member-pass-12345", "role": role,
    })
    assert created.status_code == 201, created.text
    token = client.post("/api/v1/auth/login", data={
        "username": email, "password": "member-pass-12345",
    })
    assert token.status_code == 200, token.text
    return {"Authorization": f"Bearer {token.json()['access_token']}"}


def _chat_memory(db, org, key):
    from app.services import ai_memory_service

    owner_id = uuid.UUID(org["user"]["id"])
    first = ai_memory_service.write(
        db, organization_id=uuid.UUID(org["organization"]["id"]), job_key=key,
        kind="open_question", content={"private": "CHAT-PRIVATE-MARKER-v1"},
        created_by=f"user:{owner_id}", stage="chat",
    )
    second = ai_memory_service.write(
        db, organization_id=uuid.UUID(org["organization"]["id"]), job_key=key,
        kind="open_question", content={"private": "CHAT-PRIVATE-MARKER-v2"},
        created_by=f"user:{owner_id}", stage="chat",
    )
    handoff = ai_memory_service.write(
        db, organization_id=uuid.UUID(org["organization"]["id"]), job_key=key,
        kind="ai_handoff", content={"private": "CHAT-HANDOFF-PRIVATE-MARKER"},
        created_by=f"user:{owner_id}", stage="chat",
    )
    db.flush()
    return first, second, handoff



def _chat_research_artifacts(db, asked):
    from app.models.conversation import ConversationResearchRequest
    from app.models.enums import GapPriority, GapRecommendedAction, GapType, ResearchMode
    from app.services import knowledge_gap_service, research_project_service, research_task_service

    org_id = uuid.UUID(asked["org"]["organization"]["id"])
    owner_id = uuid.UUID(asked["org"]["user"]["id"])
    gap = knowledge_gap_service.create_knowledge_gap(
        db, organization_id=org_id, knowledge_object_id=uuid.UUID(asked["topic"]["id"]),
        gap_type=GapType.RETRIEVAL_GAP, priority=GapPriority.MEDIUM,
        description="CHAT-PRIVATE-GAP-MARKER: private question",
        recommended_action=GapRecommendedAction.SEARCH_MORE, actor_user_id=owner_id,
        owner_user_id=owner_id,
    )
    req = ConversationResearchRequest(
        organization_id=org_id, user_id=owner_id, conversation_id=asked["convo"].id,
        question="CHAT-PRIVATE-RESEARCH-QUESTION", proposed_scope={"terms": ["private-term"]},
        knowledge_gap_id=gap.id, state="pending_approval",
    )
    db.add(req)
    db.flush()
    project = research_project_service.create_research_project(
        db, organization_id=org_id, name="Chat question: private research",
        objective="CHAT-PRIVATE-RESEARCH-OBJECTIVE", mode=ResearchMode.GAP_DRIVEN,
        knowledge_gap_id=gap.id, actor_user_id=owner_id, owner_user_id=owner_id,
    )
    req.research_project_id = project.id
    db.commit()
    task = research_task_service.create_research_task(
        db, organization_id=org_id, research_project_id=project.id,
        task_type="web_search", query="CHAT-PRIVATE-RESEARCH-QUERY", actor_user_id=owner_id,
    )
    return gap, project, task


def test_chat_derived_reads_are_private_but_shared_memory_is_not(
    client, funded_register_org, db_session, stream_uses_test_session,
):
    from app.models.ai_center import AIJob, AIJobItem, AIRoutingPolicy
    from app.services import ai_job_service, ai_memory_service

    a = _asked(client, funded_register_org, db_session)
    first, second, handoff = _chat_memory(db_session, a["org"], a["key"])
    org_id = uuid.UUID(a["org"]["organization"]["id"])
    owner_id = uuid.UUID(a["org"]["user"]["id"])
    job = db_session.execute(select(AIJob).where(
        AIJob.organization_id == org_id, AIJob.job_key == a["key"],
    )).scalar_one()
    item = db_session.execute(select(AIJobItem).where(AIJobItem.job_id == job.id)).scalar_one()
    assert item.last_execution_id is not None
    execution_id = item.last_execution_id

    gap, project, research_task = _chat_research_artifacts(db_session, a)
    editor = _member(client, a["org"], "editor")
    viewer = _member(client, a["org"], "viewer")
    admin = _member(client, a["org"], "admin")
    other_org = funded_register_org()

    # A chat- prefix alone is not treated as proof of privacy. This regular,
    # non-chat job and its memory stay available to organization members.
    policy = db_session.get(AIRoutingPolicy, job.policy_id)
    shared_key = f"chat-shared-{uuid.uuid4().hex}"
    shared_job, created = ai_job_service.create_job(
        db_session, organization_id=org_id, job_key=shared_key, goal="shared research",
        policy_id=policy.id, stage="research", user_id=owner_id,
        items=[{"key": "summary", "prompt": "Summarize shared research."}],
    )
    assert created and shared_job.stage == "research"
    ai_memory_service.write(
        db_session, organization_id=org_id, job_key=shared_key, kind="intermediate_finding",
        content={"finding": "ORG-SHARED-MARKER"}, created_by=f"user:{owner_id}", stage="research",
    )

    base = "/api/v1/ai-center"
    assert client.get(f"{base}/jobs/{a['key']}", headers=a["org"]["headers"]).status_code == 200
    assert client.get(f"{base}/jobs/{a['key']}/handoff", headers=a["org"]["headers"]).json()["package"]["private"] == "CHAT-HANDOFF-PRIVATE-MARKER"
    assert client.get(f"{base}/memory?job_key={a['key']}", headers=a["org"]["headers"]).json()["total"] >= 4
    assert client.get(f"/api/v1/memory/search?job_key={a['key']}", headers=a["org"]["headers"]).json()["total"] >= 4
    versions = client.get(f"/api/v1/memory/items/{a['key']}/open_question/versions", headers=a["org"]["headers"])
    assert versions.status_code == 200 and len(versions.json()) == 2
    compared = client.get(f"/api/v1/memory/items/{a['key']}/open_question/compare?left=1&right=2", headers=a["org"]["headers"])
    assert compared.status_code == 200 and "CHAT-PRIVATE-MARKER" in compared.text
    assert client.get(f"/api/v1/ai-center/routing-decisions?job_key={a['key']}", headers=a["org"]["headers"]).status_code == 200
    research_projects = client.get("/api/v1/research/projects", headers=a["org"]["headers"]).json()
    assert any(row["id"] == str(project.id) for row in research_projects["items"])
    assert client.get(f"/api/v1/research/projects/{project.id}", headers=a["org"]["headers"]).status_code == 200
    research_tasks = client.get(f"/api/v1/research/tasks?research_project_id={project.id}",
                                headers=a["org"]["headers"]).json()
    assert any(row["id"] == str(research_task.id) for row in research_tasks["items"])
    assert client.get(f"/api/v1/research/tasks/{research_task.id}", headers=a["org"]["headers"]).status_code == 200
    assert client.get(f"/api/v1/research/tasks/{research_task.id}/references",
                      headers=a["org"]["headers"]).status_code == 200
    assert client.get(f"/api/v1/knowledge-gaps/{gap.id}", headers=a["org"]["headers"]).status_code == 200
    events = client.get(f"{base}/jobs/{a['key']}/events", headers=a["org"]["headers"])
    assert events.status_code == 200 and "event: progress" in events.text
    execution = client.get(f"/api/v1/ai-executions/{execution_id}", headers=a["org"]["headers"])
    assert execution.status_code == 200
    assert any(row["id"] == str(execution_id) for row in client.get(
        "/api/v1/ai-executions", headers=a["org"]["headers"]).json()["items"])
    assert client.get(f"/api/v1/ai-executions/{execution_id}/chain", headers=a["org"]["headers"]).status_code == 200

    # Same-organization members, including viewer and organization admin, receive
    # a concealed 404 for identifier-based routes and no results from search.
    original_job_status = job.status
    original_memory_status = handoff.status
    for headers in (editor, viewer, admin):
        assert client.get(f"{base}/jobs/{a['key']}", headers=headers).status_code == 404
        control = client.post(f"{base}/jobs/{a['key']}/control", headers=headers,
                              json={"action": "cancel"})
        assert control.status_code == (403 if headers == viewer else 404)
        db_session.refresh(job)
        assert job.status == original_job_status
        assert client.get(f"{base}/jobs/{a['key']}/handoff", headers=headers).status_code == 404
        assert client.get(f"{base}/jobs/{a['key']}/events", headers=headers).status_code == 404
        assert client.get(f"{base}/memory?job_key={a['key']}", headers=headers).status_code == 404
        transition = client.post(f"{base}/memory/{handoff.id}/status", headers=headers,
                                 json={"status": "archived", "reason": "authorization test"})
        assert transition.status_code == (403 if headers == viewer else 404)
        db_session.refresh(handoff)
        assert handoff.status == original_memory_status
        assert client.get(f"{base}/routing-decisions?job_key={a['key']}", headers=headers).status_code == 404
        assert all(row["id"] != str(project.id) for row in client.get(
            "/api/v1/research/projects", headers=headers).json()["items"])
        assert client.get(f"/api/v1/research/projects/{project.id}", headers=headers).status_code == 404
        assert client.get(f"/api/v1/research/tasks?research_project_id={project.id}",
                          headers=headers).json()["total"] == 0
        assert client.get(f"/api/v1/research/tasks/{research_task.id}", headers=headers).status_code == 404
        assert client.get(f"/api/v1/research/tasks/{research_task.id}/references",
                          headers=headers).status_code == 404
        assert client.get(f"/api/v1/knowledge-gaps/{gap.id}", headers=headers).status_code == 404
        assert all(row["id"] != str(gap.id) for row in client.get(
            f"/api/v1/knowledge-gaps?knowledge_object_id={a['topic']['id']}",
            headers=headers).json()["items"])
        assert client.get(f"/api/v1/memory/items/{a['key']}/open_question/versions", headers=headers).status_code == 404
        assert client.get(f"/api/v1/memory/items/{a['key']}/open_question/compare?left=1&right=2", headers=headers).status_code == 404
        assert client.get(f"/api/v1/memory/search?job_key={a['key']}", headers=headers).json()["total"] == 0
        assert client.get(f"/api/v1/memory/search?q=CHAT-PRIVATE-MARKER", headers=headers).json()["total"] == 0
        assert client.get(f"/api/v1/memory/search?latest_only=true&job_key={a['key']}", headers=headers).json()["total"] == 0
        assert client.get(f"/api/v1/ai-executions/{execution_id}", headers=headers).status_code == 404
        assert client.get(f"/api/v1/ai-executions/{execution_id}/chain", headers=headers).status_code == 404
        exec_page = client.get("/api/v1/ai-executions", headers=headers).json()
        assert all(row["id"] != str(execution_id) for row in exec_page["items"])

    # Unknown/substituted keys and a different tenant do not reveal the record.
    for headers in (a["org"]["headers"], other_org["headers"]):
        assert client.get(f"{base}/jobs/not-the-chat-key", headers=headers).status_code == 404
    assert client.get(f"{base}/jobs/{a['key']}", headers=other_org["headers"]).status_code == 404
    assert client.get(f"/api/v1/research/projects/{project.id}", headers=other_org["headers"]).status_code == 404
    assert client.get(f"/api/v1/research/tasks/{research_task.id}", headers=other_org["headers"]).status_code == 404
    assert client.get(f"/api/v1/knowledge-gaps/{gap.id}", headers=other_org["headers"]).status_code == 404
    assert client.get(f"/api/v1/memory/search?job_key={a['key']}", headers=other_org["headers"]).json()["total"] == 0
    other_org_memory = client.get(f"{base}/memory?job_key={a['key']}", headers=other_org["headers"])
    assert other_org_memory.status_code == 200
    assert other_org_memory.json()["total"] == 0 and other_org_memory.json()["items"] == []
    assert "CHAT-PRIVATE-MARKER" not in other_org_memory.text
    assert "CHAT-HANDOFF-PRIVATE-MARKER" not in other_org_memory.text
    assert client.post(f"{base}/memory/{handoff.id}/status", headers=other_org["headers"],
                       json={"status": "archived", "reason": "authorization test"}).status_code == 404

    # Organization-shared AI jobs/memory continue to follow the existing policy.
    assert client.get(f"{base}/jobs/{shared_key}", headers=viewer).status_code == 200
    shared_rows = client.get(f"{base}/memory?job_key={shared_key}", headers=viewer).json()
    assert shared_rows["total"] == 2
    assert any("ORG-SHARED-MARKER" in str(row["content"]) for row in shared_rows["items"])
    assert client.get(f"/api/v1/memory/search?job_key={shared_key}", headers=viewer).json()["total"] == 2
    assert first.id != second.id and handoff.id is not None


def test_nested_gap_route_filters_chat_rows_and_entity_route_works(client, funded_register_org, db_session):
    from app.models.enums import GapPriority, GapRecommendedAction, GapType
    from app.services import knowledge_gap_service

    asked = _asked(client, funded_register_org, db_session)
    gap, _, _ = _chat_research_artifacts(db_session, asked)
    owner_headers = asked["org"]["headers"]
    peer_headers = _member(client, asked["org"], "viewer")
    topic_id = asked["topic"]["id"]
    from app.models.user import User
    peer = db_session.execute(select(User).where(
        User.organization_id == uuid.UUID(asked["org"]["organization"]["id"]),
        User.role == "viewer",
    )).scalar_one()
    shared = client.post(f"/api/v1/knowledge/{topic_id}/shares", headers=owner_headers,
                         json={"recipient_email": peer.email})
    assert shared.status_code == 201, shared.text

    # Chat-linked gaps are hidden through the nested knowledge-object route,
    # while ordinary organization knowledge gaps remain shared.
    shared_gap = knowledge_gap_service.create_knowledge_gap(
        db_session,
        organization_id=uuid.UUID(asked["org"]["organization"]["id"]),
        knowledge_object_id=uuid.UUID(topic_id),
        gap_type=GapType.RETRIEVAL_GAP,
        priority=GapPriority.LOW,
        description="Organization-shared gap",
        recommended_action=GapRecommendedAction.SEARCH_MORE,
        actor_user_id=uuid.UUID(asked["org"]["user"]["id"]),
    )
    owner_response = client.get(f"/api/v1/knowledge/{topic_id}/gaps", headers=owner_headers)
    assert owner_response.status_code == 200
    assert {row["id"] for row in owner_response.json()["items"]} >= {str(gap.id), str(shared_gap.id)}

    peer_response = client.get(f"/api/v1/knowledge/{topic_id}/gaps", headers=peer_headers)
    assert peer_response.status_code == 200
    peer_gap_ids = {row["id"] for row in peer_response.json()["items"]}
    assert str(gap.id) not in peer_gap_ids
    assert str(shared_gap.id) in peer_gap_ids

    # Entities are organization knowledge attached to a knowledge object;
    # chat does not create them. Keep the existing route/service contract.
    entity = client.post("/api/v1/entities", headers=owner_headers, json={
        "knowledge_object_id": topic_id,
        "entity_type": "concept",
        "canonical_name": "Shared entity listing regression",
    })
    assert entity.status_code == 201, entity.text
    entity_response = client.get(f"/api/v1/knowledge/{topic_id}/entities", headers=owner_headers)
    assert entity_response.status_code == 200, entity_response.text
    assert any(row["id"] == entity.json()["id"] for row in entity_response.json()["items"])


def test_knowledge_gap_aggregates_are_owner_scoped_and_keep_shared_gaps(
    client, funded_register_org, db_session,
):
    from app.models.conversation import ConversationResearchRequest
    from app.models.enums import GapPriority, GapRecommendedAction, GapType
    from app.services import knowledge_gap_service

    org = funded_register_org()
    other_org = funded_register_org()
    org_id = uuid.UUID(org["organization"]["id"])
    owner_id = uuid.UUID(org["user"]["id"])

    def add_member(role):
        email = f"gap-aggregate-{role}-{uuid.uuid4().hex}@example.dev"
        created = client.post("/api/v1/users", headers=org["headers"], json={
            "email": email, "name": role.title(), "password": "member-pass-12345", "role": role,
        })
        assert created.status_code == 201, created.text
        login = client.post("/api/v1/auth/login", data={
            "username": email, "password": "member-pass-12345",
        })
        assert login.status_code == 200, login.text
        return uuid.UUID(created.json()["id"]), {
            "Authorization": f"Bearer {login.json()['access_token']}"
        }

    viewer_id, viewer_headers = add_member("viewer")
    admin_id, admin_headers = add_member("admin")
    _enable(client, org["headers"])

    category = client.post("/api/v1/categories", headers=org["headers"], json={
        "name": f"Gap privacy {uuid.uuid4().hex}", "starter": "generic",
    })
    assert category.status_code == 201, category.text
    category_id = category.json()["id"]

    def make_topic(name, headers, *, published=False):
        response = client.post("/api/v1/knowledge", headers=headers, json={
            "canonical_name": name, "object_type": "plant",
        })
        assert response.status_code == 201, response.text
        topic = response.json()
        response = client.patch(f"/api/v1/knowledge/{topic['id']}", headers=headers,
                                json={"category_id": category_id})
        assert response.status_code == 200, response.text
        response = client.post(
            f"/api/v1/knowledge/{topic['id']}/sections/apply-schema", headers=headers,
        )
        assert response.status_code == 201, response.text
        if published:
            response = client.post(f"/api/v1/knowledge/{topic['id']}/publish", headers=headers, json={})
            assert response.status_code == 200, response.text
        return topic

    main_topic = make_topic("Aggregate shared topic", org["headers"], published=True)
    owner_topic = make_topic("Owner private gap topic", org["headers"], published=True)
    viewer_topic = make_topic("Viewer private gap topic", org["headers"], published=True)

    def add_gap(topic, *, actor_id, headers, private):
        if private:
            conversation = _convo(db_session, client, headers,
                                  knowledge_object_id=topic["id"])
        gap = knowledge_gap_service.create_knowledge_gap(
            db_session,
            organization_id=org_id,
            knowledge_object_id=uuid.UUID(topic["id"]),
            gap_type=GapType.RETRIEVAL_GAP if private else GapType.EVIDENCE_GAP,
            priority=GapPriority.MEDIUM,
            description=f"{'private' if private else 'shared'} gap {uuid.uuid4().hex}",
            recommended_action=GapRecommendedAction.SEARCH_MORE,
            actor_user_id=actor_id,
            owner_user_id=actor_id if private else None,
            commit=not private,
        )
        assert gap.privacy_state == ("private" if private else "shared")
        assert gap.owner_user_id == (actor_id if private else None)
        if private:
            db_session.add(ConversationResearchRequest(
                organization_id=org_id,
                user_id=actor_id,
                conversation_id=conversation.id,
                question="private aggregate test question",
                proposed_scope={},
                knowledge_gap_id=gap.id,
                state="pending_approval",
            ))
            db_session.flush()
        return gap

    owner_main = add_gap(main_topic, actor_id=owner_id, headers=org["headers"], private=True)

    # AIOL_EXPLICIT_CHAT_SHARE_SETUP
    # A published topic is not implicitly available to every user.
    denied = client.post(
        "/api/v1/chat/conversations",
        headers=viewer_headers,
        json={"knowledge_object_id": viewer_topic["id"]},
    )
    assert denied.status_code == 403, denied.text

    from app.models.user import User
    recipient = db_session.get(User, viewer_id)
    assert recipient is not None

    granted = client.post(
        f"/api/v1/knowledge/{viewer_topic['id']}/shares",
        headers=org["headers"],
        json={"recipient_email": recipient.email},
    )
    assert granted.status_code == 201, granted.text

    viewer_only = add_gap(viewer_topic, actor_id=viewer_id, headers=viewer_headers, private=True)
    owner_only = add_gap(owner_topic, actor_id=owner_id, headers=org["headers"], private=True)
    shared_main = add_gap(main_topic, actor_id=owner_id, headers=org["headers"], private=False)

    other_org_topic_response = client.post("/api/v1/knowledge", headers=other_org["headers"], json={
        "canonical_name": "Other organization gap topic", "object_type": "plant",
    })
    assert other_org_topic_response.status_code == 201, other_org_topic_response.text
    other_org_topic = other_org_topic_response.json()
    other_org_gap = client.post("/api/v1/knowledge-gaps", headers=other_org["headers"], json={
        "knowledge_object_id": other_org_topic["id"], "gap_type": "evidence_gap",
        "description": "other organization gap",
    })
    assert other_org_gap.status_code == 201, other_org_gap.text

    # Dashboard count is scoped before COUNT: owner sees two private gaps plus
    # shared, viewer sees one private plus shared, and admin sees shared only.
    summary = lambda headers: client.get("/api/v1/dashboard/summary", headers=headers).json()
    assert summary(org["headers"])["review"]["gaps_open"] == 3
    assert summary(viewer_headers)["review"]["gaps_open"] == 2
    assert summary(admin_headers)["review"]["gaps_open"] == 1

    def overview(headers):
        response = client.get("/api/v1/knowledge/overview?include_finished=true", headers=headers)
        assert response.status_code == 200, response.text
        return {row["id"]: row for row in response.json()["items"]}

    owner_view = overview(org["headers"])
    viewer_view = overview(viewer_headers)
    admin_view = overview(admin_headers)
    assert owner_view[main_topic["id"]]["counts"]["gaps_open"] == 2
    assert viewer_view[main_topic["id"]]["counts"]["gaps_open"] == 1
    assert admin_view[main_topic["id"]]["counts"]["gaps_open"] == 1
    assert owner_view[owner_topic["id"]]["counts"]["gaps_open"] == 1
    assert viewer_view[owner_topic["id"]]["counts"]["gaps_open"] == 0
    assert admin_view[owner_topic["id"]]["counts"]["gaps_open"] == 0
    assert viewer_view[viewer_topic["id"]]["counts"]["gaps_open"] == 1
    assert owner_view[viewer_topic["id"]]["counts"]["gaps_open"] == 0
    assert admin_view[viewer_topic["id"]]["counts"]["gaps_open"] == 0
    assert owner_view[owner_topic["id"]]["finished"] is False
    assert viewer_view[owner_topic["id"]]["finished"] is True
    assert admin_view[owner_topic["id"]]["finished"] is True
    assert viewer_view[viewer_topic["id"]]["finished"] is False
    assert owner_view[viewer_topic["id"]]["finished"] is True
    assert admin_view[viewer_topic["id"]]["finished"] is True
    assert list(owner_view).index(owner_topic["id"]) < list(owner_view).index(viewer_topic["id"])
    assert list(viewer_view).index(viewer_topic["id"]) < list(viewer_view).index(owner_topic["id"])

    # Recalculation stores only the shared cache; section and matrix responses
    # calculate visible gap counts for each caller, including Admin.
    recalculated = client.post(
        f"/api/v1/knowledge/{main_topic['id']}/sections/recalculate", headers=org["headers"],
    )
    assert recalculated.status_code == 200, recalculated.text

    def section_gap_count(headers, topic_id):
        response = client.get(f"/api/v1/knowledge/{topic_id}/sections", headers=headers)
        assert response.status_code == 200, response.text
        return response.json()[0]["gaps"]

    assert section_gap_count(org["headers"], main_topic["id"]) == 2
    assert section_gap_count(viewer_headers, main_topic["id"]) == 1
    assert section_gap_count(admin_headers, main_topic["id"]) == 1
    assert section_gap_count(org["headers"], owner_topic["id"]) == 1
    assert section_gap_count(viewer_headers, owner_topic["id"]) == 0
    assert section_gap_count(admin_headers, viewer_topic["id"]) == 0

    matrix_response = client.get(f"/api/v1/categories/{category_id}/matrix", headers=viewer_headers)
    assert matrix_response.status_code == 200, matrix_response.text
    matrix = matrix_response.json()
    row = next(r for r in matrix["rows"] if r["section_key"] == "identity")
    matrix_counts = {cell["knowledge_object_id"]: cell["gaps"] for cell in row["cells"]}
    assert matrix_counts[main_topic["id"]] == 1
    assert matrix_counts[owner_topic["id"]] == 0
    assert matrix_counts[viewer_topic["id"]] == 1

    assert owner_main.id != owner_only.id and viewer_only.id != shared_main.id


def test_memory_exports_preserve_owner_privacy_and_include_shared_memory(client, funded_register_org, db_session):
    import io
    import zipfile

    from app.models.ai_center import AIJob
    from app.services import ai_job_service, ai_memory_service

    a = _asked(client, funded_register_org, db_session)
    _chat_memory(db_session, a["org"], a["key"])
    org_id = uuid.UUID(a["org"]["organization"]["id"])
    owner_id = uuid.UUID(a["org"]["user"]["id"])
    job = db_session.execute(select(AIJob).where(AIJob.job_key == a["key"])).scalar_one()
    ai_job_service.create_job(
        db_session, organization_id=org_id, job_key="shared-export-test", goal="shared",
        policy_id=job.policy_id, stage="research", user_id=owner_id,
        items=[{"key": "summary", "prompt": "shared"}],
    )
    ai_memory_service.write(db_session, organization_id=org_id, job_key="shared-export-test",
                            kind="intermediate_finding", content={"finding": "ORG-SHARED-MARKER"},
                            created_by=f"user:{owner_id}", stage="research")
    admin = _member(client, a["org"], "admin")

    owner_export = client.get("/api/v1/memory/export.json", headers=a["org"]["headers"])
    admin_export = client.get("/api/v1/memory/export.json", headers=admin)
    assert owner_export.status_code == admin_export.status_code == 200
    assert "CHAT-PRIVATE-MARKER" in owner_export.text
    assert "ORG-SHARED-MARKER" in admin_export.text
    assert "CHAT-PRIVATE-MARKER" not in admin_export.text

    for fmt in ("json", "jsonl", "csv", "md", "zip"):
        response = client.get(f"/api/v1/memory/export.{fmt}", headers=admin)
        assert response.status_code == 200
        payload = response.content
        if fmt == "zip":
            archive = zipfile.ZipFile(io.BytesIO(payload))
            payload = b"\\n".join(archive.read(name) for name in archive.namelist())
        assert b"ORG-SHARED-MARKER" in payload
        assert b"CHAT-PRIVATE-MARKER" not in payload

    center_admin = client.get("/api/v1/ai-center/memory/export", headers=admin)
    center_owner = client.get("/api/v1/ai-center/memory/export", headers=a["org"]["headers"])
    assert center_admin.status_code == center_owner.status_code == 200
    assert "CHAT-PRIVATE-MARKER" not in center_admin.text
    assert "CHAT-PRIVATE-MARKER" in center_owner.text


def test_committed_chat_job_events_use_independent_sessions(client):
    from app.db.session import SessionLocal
    from app.models.ai_center import AIRoutingPolicy, AIJobItem
    from app.models.enums import OrganizationStatus, UserRole, UserStatus
    from app.models.organization import Organization
    from app.models.user import User
    from app.services import ai_job_service
    from tests.conftest import bearer_header

    suffix = uuid.uuid4().hex
    job_key = f"chat-{suffix}"

    with SessionLocal() as seed:
        organization = Organization(
            name=f"F-1 SSE {suffix}",
            slug=f"f1-sse-{suffix}",
            status=OrganizationStatus.ACTIVE,
        )
        seed.add(organization)
        seed.flush()

        owner = User(
            organization_id=organization.id,
            email=f"owner-{suffix}@example.dev",
            name="F-1 SSE owner",
            role=UserRole.OWNER,
            status=UserStatus.ACTIVE,
        )
        viewer = User(
            organization_id=organization.id,
            email=f"viewer-{suffix}@example.dev",
            name="F-1 SSE viewer",
            role=UserRole.VIEWER,
            status=UserStatus.ACTIVE,
        )
        policy = AIRoutingPolicy(
            organization_id=organization.id,
            name=f"f1-sse-{suffix}",
            mode="manual_single",
        )
        seed.add_all([owner, viewer, policy])
        seed.flush()

        organization_id, owner_id, viewer_id = organization.id, owner.id, viewer.id
        job, created = ai_job_service.create_job(
            seed,
            organization_id=organization_id,
            job_key=job_key,
            goal="chat answer",
            policy_id=policy.id,
            stage="chat",
            user_id=owner_id,
            items=[{"key": f"answer-{suffix}", "prompt": "test fixture"}],
        )
        assert created
        job_id = job.id
        item = seed.execute(
            select(AIJobItem).where(AIJobItem.job_id == job_id)
        ).scalar_one()
        job.status = "completed"
        item.status = "completed"
        seed.commit()

        with SessionLocal() as independent:
            visible = independent.execute(
                select(AIJob).where(
                    AIJob.organization_id == organization_id,
                    AIJob.job_key == job_key,
                )
            ).scalar_one()
            assert visible.id == job_id
            assert visible.created_by_user_id == owner_id

    owner_headers = bearer_header(
        user_id=str(owner_id), organization_id=str(organization_id), role="owner",
    )
    viewer_headers = bearer_header(
        user_id=str(viewer_id), organization_id=str(organization_id), role="viewer",
    )
    events_url = f"/api/v1/ai-center/jobs/{job_key}/events"

    owner_events = client.get(events_url, headers=owner_headers)
    assert owner_events.status_code == 200
    assert owner_events.headers["content-type"].startswith("text/event-stream")
    event_payloads = {}
    current_event = None
    for line in owner_events.text.splitlines():
        if line.startswith("event: "):
            current_event = line[7:]
        elif line.startswith("data: ") and current_event:
            event_payloads[current_event] = json.loads(line[6:])
    assert event_payloads["progress"]["status"] == "completed"
    assert event_payloads["end"]["status"] == "completed"

    viewer_events = client.get(events_url, headers=viewer_headers)
    assert viewer_events.status_code == 404
    assert "event: " not in viewer_events.text
    assert job_key not in viewer_events.text


def test_existing_chat_job_creation_does_not_return_private_metadata(client, funded_register_org, db_session):
    from app.models.ai_center import AIJob

    a = _asked(client, funded_register_org, db_session)
    job = db_session.execute(select(AIJob).where(AIJob.job_key == a["key"])).scalar_one()
    admin = _member(client, a["org"], "admin")
    body = {"job_key": a["key"], "goal": "replay", "policy_id": str(job.policy_id),
            "stage": "chat", "items": [{"key": "answer", "prompt": "replay"}]}
    owner = client.post("/api/v1/ai-center/jobs", headers=a["org"]["headers"], json=body)
    denied = client.post("/api/v1/ai-center/jobs", headers=admin, json=body)
    missing = client.post("/api/v1/ai-center/jobs", headers=admin, json={**body, "job_key": f"chat-{uuid.uuid4()}"})
    assert owner.status_code == denied.status_code == missing.status_code == 422
    assert owner.json()["error"] == denied.json()["error"] == missing.json()["error"]
    assert a["key"] not in denied.text


def test_private_gap_find_more_keeps_derived_research_private(client, funded_register_org, db_session, monkeypatch):
    from app.integrations.research.scholarly import ScholarlyRecord
    from app.models.research_federation import ResearchQuery, ResearchQuestion
    from app.models.research_project import ResearchProject
    from app.models.research_planning import EvidenceCompletionTask
    from app.models.source import Source
    from app.services import federated_research_service
    class PrivateProvider:
        name = "fixture"

        def search(self, query, limit=20):
            return [ScholarlyRecord(provider=self.name, external_id="private-id",
                                    title="PRIVATE-RESULT-TITLE", abstract="PRIVATE-RESULT-ABSTRACT",
                                    doi="10.9999/private", landing_url="https://example.test/private")]

    monkeypatch.setattr(federated_research_service, "default_providers", lambda: [PrivateProvider()])
    a = _asked(client, funded_register_org, db_session)
    gap, _, _ = _chat_research_artifacts(db_session, a)
    admin = _member(client, a["org"], "admin")
    member = _member(client, a["org"], "researcher")
    other = funded_register_org()
    route = f"/api/v1/research/knowledge-gaps/{gap.id}/find-more"
    response = client.post(route, headers=a["org"]["headers"])
    assert response.status_code == 201, response.text
    question_id = uuid.UUID(response.json()["research_question_id"])
    project_id = uuid.UUID(response.json()["research_project_id"])
    owner_id = uuid.UUID(a["org"]["user"]["id"])
    question = db_session.get(ResearchQuestion, question_id)
    project = db_session.get(ResearchProject, project_id)
    assert question.privacy_state == project.privacy_state == "private"
    assert question.owner_user_id == project.owner_user_id == owner_id
    result = next(iter(response.json()["routes"].values()))
    assert result["private_results"][0]["title"] == "PRIVATE-RESULT-TITLE"
    assert result["private_results"][0]["dedup_key"] == "doi:10.9999/private"
    assert result["private_results"][0]["landing_url"] == "https://example.test/private"
    assert result["source_ids"] == []
    assert db_session.execute(select(Source.id).where(Source.title == "PRIVATE-RESULT-TITLE")).first() is None
    query_url = f"/api/v1/research/queries/{result['research_query_id']}"
    assert client.get(query_url, headers=a["org"]["headers"]).status_code == 200
    again_url = f"/api/v1/research/questions/{question_id}/find-more"
    retry = client.post(again_url, headers=a["org"]["headers"], json={
        "route": "direct_subject", "extra_terms": [],
    })
    assert retry.status_code == 201, retry.text
    assert retry.json()["private_results"] and retry.json()["source_ids"] == []
    assert client.post(again_url, headers=admin, json={
        "route": "direct_subject", "extra_terms": [],
    }).status_code == 404
    keyword_response = client.post(
        f"/api/v1/knowledge/{a['topic']['id']}/keywords", headers=a["org"]["headers"],
        json=[{"keyword": "private trace probe", "type": "primary"}],
    )
    assert keyword_response.status_code in (200, 201), keyword_response.text
    keywords = client.get(f"/api/v1/knowledge/{a['topic']['id']}/keywords", headers=a["org"]["headers"])
    keyword_id = next(row["id"] for row in keywords.json()["items"] if row["keyword"] == "private trace probe")
    private_query = db_session.get(ResearchQuery, uuid.UUID(result["research_query_id"]))
    private_query.keyword_ids = [keyword_id]
    db_session.commit()
    chain_url = f"/api/v1/research/keywords/{keyword_id}/chain"
    assert any(item.get("query") == result["query"] for item in client.get(
        chain_url, headers=a["org"]["headers"]).json()["chain"])
    assert client.get(chain_url, headers=admin).json()["chain"] == []
    completion_ids = []
    for relation in ({"research_question_id": str(question_id)}, {"knowledge_gap_id": str(gap.id)}):
        created = client.post("/api/v1/evidence-completion-tasks", headers=a["org"]["headers"], json={
            "knowledge_object_id": a["topic"]["id"], "what_is_missing": "PRIVATE-PLANNING-MARKER",
            **relation,
        })
        assert created.status_code == 201, created.text
        completion_ids.append(created.json()["id"])
        stored = db_session.get(EvidenceCompletionTask, uuid.UUID(created.json()["id"]))
        assert stored.privacy_state == "private" and stored.owner_user_id == owner_id
        assert client.patch(f"/api/v1/evidence-completion-tasks/{stored.id}", headers=admin,
                            json={"status": "searching"}).status_code == 404
    planning = client.get("/api/v1/evidence-completion-tasks", headers=admin)
    assert planning.status_code == 200 and "PRIVATE-PLANNING-MARKER" not in planning.text
    assert all(item_id in client.get("/api/v1/evidence-completion-tasks", headers=a["org"]["headers"]).text
               for item_id in completion_ids)
    mismatched = db_session.get(EvidenceCompletionTask, uuid.UUID(completion_ids[0]))
    mismatched.owner_user_id = uuid.uuid4()
    db_session.commit()
    assert completion_ids[0] not in client.get("/api/v1/evidence-completion-tasks", headers=a["org"]["headers"]).text
    mismatched.owner_user_id = owner_id
    db_session.commit()
    for item_id in completion_ids:
        task = db_session.get(EvidenceCompletionTask, uuid.UUID(item_id))
        task.knowledge_gap_id = None
        task.research_question_id = None
    db_session.commit()
    assert all(item_id not in client.get("/api/v1/evidence-completion-tasks", headers=admin).text
               for item_id in completion_ids)
    assert all(item_id in client.get("/api/v1/evidence-completion-tasks", headers=a["org"]["headers"]).text
               for item_id in completion_ids)
    for headers in (admin, member, other["headers"]):
        denied = client.post(route, headers=headers)
        assert denied.status_code == 404
        assert "CHAT-PRIVATE-GAP-MARKER" not in denied.text
        assert client.get(query_url, headers=headers).status_code == 404
        for url in ("/api/v1/research/questions", "/api/v1/research/projects"):
            listed = client.get(url, headers=headers)
            assert listed.status_code == 200
            assert str(question_id) not in listed.text and str(project_id) not in listed.text
        for url in (f"/api/v1/research/questions/{question_id}/evidence-map",
                    f"/api/v1/research/questions/{question_id}/dependency-graph",
                    f"/api/v1/research/questions/{question_id}/saturation"):
            assert client.get(url, headers=headers).status_code == 404
    own_list = client.get("/api/v1/research/questions", headers=a["org"]["headers"])
    assert own_list.status_code == 200 and str(question_id) in own_list.text
    question.owner_user_id = uuid.uuid4()
    db_session.commit()
    assert str(question_id) not in client.get("/api/v1/research/questions", headers=a["org"]["headers"]).text
    question.owner_user_id = owner_id
    db_session.commit()
    question.research_project_id = None
    db_session.commit()
    assert client.get("/api/v1/research/questions", headers=admin).json()["total"] == 0
    assert str(question_id) in client.get("/api/v1/research/questions", headers=a["org"]["headers"]).text
    question.privacy_state = "quarantined"
    question.owner_user_id = None
    db_session.commit()
    assert str(question_id) not in client.get("/api/v1/research/questions", headers=a["org"]["headers"]).text


def test_account_delete_refusal_does_not_count_private_chat_jobs(client, funded_register_org, db_session):
    a = _asked(client, funded_register_org, db_session)
    admin = _member(client, a["org"], "admin")
    spare = client.post("/api/v1/ai-center/accounts", headers=a["org"]["headers"], json={
        "provider_id": a["acct"]["provider_id"], "label": "Private deletion probe",
    })
    assert spare.status_code == 201, spare.text
    job = db_session.execute(select(AIJob).where(AIJob.job_key == a["key"])).scalar_one()
    job.forced_account_id = uuid.UUID(spare.json()["id"])
    job.status = "running"
    db_session.commit()
    response = client.delete(f"/api/v1/ai-center/accounts/{spare.json()['id']}", headers=admin)
    assert response.status_code == 409
    assert "jobs are active" in response.text
    assert "1 active jobs" not in response.text and a["key"] not in response.text


def test_private_gap_and_project_stay_private_after_chat_link_is_removed(client, funded_register_org, db_session):
    from app.models.conversation import ConversationResearchRequest
    a = _asked(client, funded_register_org, db_session)
    gap, project, _ = _chat_research_artifacts(db_session, a)
    admin = _member(client, a["org"], "admin")
    request = db_session.execute(select(ConversationResearchRequest).where(
        ConversationResearchRequest.knowledge_gap_id == gap.id,
    )).scalar_one()
    request.knowledge_gap_id = None
    request.research_project_id = None
    db_session.commit()
    for url in (f"/api/v1/knowledge-gaps/{gap.id}", f"/api/v1/research/projects/{project.id}"):
        assert client.get(url, headers=a["org"]["headers"]).status_code == 200
        assert client.get(url, headers=admin).status_code == 404


def test_coverage_audit_never_returns_private_gap_count(client, funded_register_org, db_session):
    from app.models.coverage_audit import CoverageAudit
    a = _asked(client, funded_register_org, db_session)
    gap, _, _ = _chat_research_artifacts(db_session, a)
    admin = _member(client, a["org"], "admin")
    topic = a["topic"]["id"]
    run = client.post(f"/api/v1/knowledge/{topic}/coverage/run", headers=a["org"]["headers"])
    assert run.status_code == 201, run.text
    snapshot = db_session.get(CoverageAudit, uuid.UUID(run.json()["id"]))
    assert snapshot is not None
    # A legacy snapshot may already contain an unsafe organization count.
    dimensions = dict(snapshot.dimensions or {})
    dimensions["evidence"] = {**dimensions.get("evidence", {}), "gaps": 777777}
    snapshot.dimensions = dimensions
    db_session.commit()
    for url in (f"/api/v1/knowledge/{topic}/coverage", "/api/v1/coverage-audits"):
        response = client.get(url, headers=admin)
        assert response.status_code == 200, response.text
        assert "CHAT-PRIVATE-GAP-MARKER" not in response.text
        assert '"gaps"' not in response.text
        assert "777777" not in response.text
    assert gap.id is not None


def test_private_gap_and_link_are_invisible_to_independent_session_before_commit(
    client, funded_register_org, db_session,
):
    from app.db.session import SessionLocal
    from app.models.conversation import ConversationResearchRequest
    from app.models.enums import GapPriority, GapRecommendedAction, GapType
    from app.models.knowledge_gap import KnowledgeGap
    from app.services import knowledge_gap_service

    a = _asked(client, funded_register_org, db_session)
    org_id = uuid.UUID(a["org"]["organization"]["id"])
    owner_id = uuid.UUID(a["org"]["user"]["id"])
    gap = knowledge_gap_service.create_knowledge_gap(
        db_session, organization_id=org_id, knowledge_object_id=uuid.UUID(a["topic"]["id"]),
        gap_type=GapType.RETRIEVAL_GAP, priority=GapPriority.MEDIUM,
        description="uncommitted private gap", recommended_action=GapRecommendedAction.SEARCH_MORE,
        actor_user_id=owner_id, commit=False,
    )
    with SessionLocal() as independent:
        assert independent.get(KnowledgeGap, gap.id) is None
    db_session.add(ConversationResearchRequest(
        organization_id=org_id, user_id=owner_id, conversation_id=a["convo"].id,
        question="private", proposed_scope={}, knowledge_gap_id=gap.id,
        state="pending_approval",
    ))
    db_session.flush()
    with SessionLocal() as independent:
        assert independent.get(KnowledgeGap, gap.id) is None


def test_provider_telemetry_and_policy_error_hide_private_chat_activity(client, funded_register_org, db_session):
    from datetime import datetime, timezone
    from app.models.ai_center import AIHealthEvent, AIJob, AIJobItem

    a = _asked(client, funded_register_org, db_session)
    job = db_session.execute(select(AIJob).where(AIJob.job_key == a["key"])).scalar_one()
    item = db_session.execute(select(AIJobItem).where(AIJobItem.job_id == job.id)).scalar_one()
    assert item.last_execution_id is not None
    account_id = uuid.UUID(a["acct"]["id"])
    org_id = uuid.UUID(a["org"]["organization"]["id"])
    now = datetime.now(timezone.utc)
    db_session.add_all([
        AIHealthEvent(organization_id=org_id, account_id=account_id, status="unavailable",
                      source="execution", message="private health marker",
                      execution_id=item.last_execution_id, observed_at=now),
        AIHealthEvent(organization_id=org_id, account_id=account_id, status="healthy",
                      source="connection_test", message="shared health marker", observed_at=now),
    ])
    db_session.commit()
    admin = _member(client, a["org"], "admin")
    events_url = f"/api/v1/ai-center/accounts/{account_id}/health-events"
    owner = client.get(events_url, headers=a["org"]["headers"])
    other = client.get(events_url, headers=admin)
    assert owner.status_code == other.status_code == 200
    assert "private health marker" in owner.text
    assert "private health marker" not in other.text
    assert "shared health marker" in other.text
    # The chat execution itself records a health event; this test adds a
    # second private event and one shared connection-test event.
    assert owner.json()["total"] > other.json()["total"]
    assert other.json()["total"] == 1
    usage = client.get(f"/api/v1/ai-center/accounts/{account_id}/usage", headers=admin)
    assert usage.status_code == 200 and usage.json()["requests"] == 0
    deletion = client.delete(f"/api/v1/ai-center/routing-policies/{job.policy_id}", headers=admin)
    assert deletion.status_code == 409 and str(job.id) not in deletion.text
    assert "job(s)" not in deletion.text


def test_keyword_search_cannot_write_into_another_users_chat_project(client, funded_register_org, db_session):
    from app.models.research_task import ResearchTask

    a = _asked(client, funded_register_org, db_session)
    _, project, _ = _chat_research_artifacts(db_session, a)
    admin = _member(client, a["org"], "admin")
    topic_id = a["topic"]["id"]
    created = client.post(f"/api/v1/knowledge/{topic_id}/keywords", headers=a["org"]["headers"],
                          json=[{"keyword": f"private-project-{uuid.uuid4().hex}"}])
    assert created.status_code == 201, created.text
    keyword_page = client.get(f"/api/v1/knowledge/{topic_id}/keywords", headers=admin)
    keyword_id = keyword_page.json()["items"][-1]["id"]
    url = f"/api/v1/knowledge/{topic_id}/keywords/search-sources"
    body = {"keyword_ids": [keyword_id], "research_project_id": str(project.id)}
    before = db_session.execute(select(ResearchTask.id).where(
        ResearchTask.research_project_id == project.id)).scalars().all()
    denied = client.post(url, headers=admin, json=body)
    assert denied.status_code == 404
    after = db_session.execute(select(ResearchTask.id).where(
        ResearchTask.research_project_id == project.id)).scalars().all()
    assert after == before
    owner = client.post(url, headers=a["org"]["headers"], json=body)
    assert owner.status_code == 201, owner.text
