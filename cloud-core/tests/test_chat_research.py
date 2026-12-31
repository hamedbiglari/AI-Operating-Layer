"""Carrying out an approved chat research request — §13.6 steps 5-9 (ADR-130).

The point of these tests is the honesty of the outcome, not the happy path. A deployment with no
research provider is the normal case in this repository, and what it must produce is a request that
says plainly that nothing was researched — never a `completed` request with nothing behind it.
"""
import uuid

import pytest
from sqlalchemy import select

from app.integrations.research.base import (
    ResearchOutcome, ResearchOutcomeStatus, ResearchReference,
)
from app.models.conversation import (
    ChatSettings, Conversation, ConversationCitation, ConversationMessage, ConversationResearchRequest,
)
from app.models.enums import ResearchMode, ResearchTaskStatus
from app.models.research_project import ResearchProject
from app.models.research_federation import ResearchHit, ResearchProviderRun, ResearchQuery
from app.models.research_task import ResearchTask
from app.models.research_task_reference import ResearchTaskReference
from app.models.source import Source
from app.models.user import User
from app.models.user_preferences import UserPreferences
from app.services import chat_research_service


# --- doubles -------------------------------------------------------------------------------

class Provider:
    """A ResearchProvider under the test's control. It reports; it never writes knowledge."""

    def __init__(self, status, sources=(), summary="done"):
        self.status = status
        self.sources = list(sources)
        self.summary = summary
        self.calls = []

    def run(self, *, task_type, query):
        self.calls.append((task_type, query))
        return ResearchOutcome(
            status=self.status,
            summary=self.summary,
            references=[ResearchReference(reference_type="source", reference_id=str(s), role="output")
                        for s in self.sources],
        )


@pytest.fixture()
def org(register_org):
    return register_org()


def _user(db_session, org) -> User:
    return db_session.get(User, uuid.UUID(org["user"]["id"]))


def _enable(db_session, org) -> ChatSettings:
    row = ChatSettings(organization_id=uuid.UUID(org["organization"]["id"]), enabled=True)
    db_session.add(row)
    db_session.add(UserPreferences(
        organization_id=uuid.UUID(org["organization"]["id"]),
        user_id=uuid.UUID(org["user"]["id"]), online_search_enabled=True,
    ))
    db_session.flush()
    return row


def _request(db_session, org, *, state="approved", question="what does the evidence say about x?"):
    """A conversation, a turn, and a research request in the state under test."""
    org_id = uuid.UUID(org["organization"]["id"])
    user = _user(db_session, org)
    convo = Conversation(organization_id=org_id, user_id=user.id, title="t", state="active")
    db_session.add(convo)
    db_session.flush()
    msg = ConversationMessage(organization_id=org_id, conversation_id=convo.id, position=1,
                              role="assistant", text="not enough evidence",
                              answer_state="NEEDS_WEB_RESEARCH")
    db_session.add(msg)
    db_session.flush()
    req = ConversationResearchRequest(
        organization_id=org_id, user_id=user.id, conversation_id=convo.id, message_id=msg.id,
        question=question, proposed_scope={"terms": ["evidence", "about"]}, state=state,
        authorization_basis="user_approved" if state == "approved" else None,
        # The schema requires a decision timestamp on any state that implies one was made.
        decided_at=msg.created_at if state in ("approved", "running", "completed") else None)
    db_session.add(req)
    db_session.flush()
    return req


def _source(db_session, org) -> Source:
    src = Source(organization_id=uuid.UUID(org["organization"]["id"]),
                 title="A paper", source_type="scientific_paper")
    db_session.add(src)
    db_session.flush()
    return src


# --- the normal case in this repository: no provider -----------------------------------------


def test_failure_after_private_project_flush_rolls_back_unlinked_project(
    client, org, db_session, monkeypatch,
):
    from app.services import research_project_service

    _enable(db_session, org)
    req = _request(db_session, org, question="private rollback sentinel")
    original = research_project_service.create_research_project

    def fail_after_flush(*args, **kwargs):
        project = original(*args, **kwargs)
        assert kwargs["commit"] is False
        assert project.id is not None
        raise RuntimeError("injected interruption before ownership link commit")

    monkeypatch.setattr(research_project_service, "create_research_project", fail_after_flush)
    result = chat_research_service.run(db_session, req=req)
    assert result.state == "failed"
    assert result.research_project_id is None
    assert not db_session.execute(select(ResearchProject).where(
        ResearchProject.organization_id == result.organization_id,
        ResearchProject.objective.contains("private rollback sentinel"),
    )).scalars().all()

def test_with_no_provider_configured_the_request_fails_and_says_so(client, org, db_session):
    _enable(db_session, org)
    req = _request(db_session, org)

    out = chat_research_service.run(db_session, req=req,
                                    provider=Provider(ResearchOutcomeStatus.NOT_CONFIGURED,
                                                      summary="No research provider is configured."))

    assert out.state == "failed", "a request that researched nothing must not report completion"
    assert "provider" in (out.error or "").lower()
    assert out.sources_added == 0
    assert out.reanswer_message_id is None


def test_a_provider_failure_is_reported_not_swallowed(client, org, db_session):
    _enable(db_session, org)
    req = _request(db_session, org)
    out = chat_research_service.run(db_session, req=req,
                                    provider=Provider(ResearchOutcomeStatus.PROVIDER_FAILED,
                                                      summary="upstream returned 500"))
    assert out.state == "failed" and out.error


def test_revoking_online_consent_during_research_cancels_before_answering(client, org, db_session):
    _enable(db_session, org)
    req = _request(db_session, org)
    source = _source(db_session, org)

    class RevokeDuringResearch(Provider):
        def run(self, *, task_type, query):
            outcome = super().run(task_type=task_type, query=query)
            response = client.put("/api/v1/users/me/preferences", headers=org["headers"],
                                  json={"online_search_enabled": False})
            assert response.status_code == 200, response.text
            return outcome

    out = chat_research_service.run(
        db_session, req=req,
        provider=RevokeDuringResearch(ResearchOutcomeStatus.RESULT_FOUND, sources=[source.id]),
    )

    assert out.state == "cancelled"
    assert out.sources_added == 0
    assert out.reanswer_message_id is None


def test_a_failed_request_always_carries_a_reason(client, org, db_session):
    """The schema refuses `failed` with a null error; this is the service honouring it."""
    _enable(db_session, org)
    req = _request(db_session, org)
    out = chat_research_service.run(db_session, req=req,
                                    provider=Provider(ResearchOutcomeStatus.RESULT_INACCESSIBLE,
                                                      summary="paywalled"))
    assert out.state == "failed"
    assert out.error is not None and out.error.strip() != ""


# --- research ran, but found nothing ------------------------------------------------------------

def test_nothing_found_completes_without_spending_a_model_call(client, org, db_session):
    _enable(db_session, org)
    req = _request(db_session, org)

    out = chat_research_service.run(db_session, req=req,
                                    provider=Provider(ResearchOutcomeStatus.NO_RESULT_FOUND))

    # NO_RESULT_FOUND is not a task failure, but it adds no sources, so there is nothing to
    # re-answer with and no reason to pay for a second answer.
    assert out.sources_added == 0
    assert out.reanswer_message_id is None, "re-answering an unchanged knowledge base is not progress"
    assert out.state in ("completed", "failed")
    assert client.get("/api/v1/chat/saved-knowledge", headers=org["headers"]).json()["total"] == 0


# --- research ran and registered sources ----------------------------------------------------------

@pytest.mark.parametrize("edited_objective", [False, True])
def test_sources_are_counted_from_the_research_layer(client, org, db_session, monkeypatch, edited_objective):
    _enable(db_session, org)
    req = _request(db_session, org)
    sources = [_source(db_session, org).id, _source(db_session, org).id]

    # The re-answer is the chat pipeline's job and is exercised in test_chat.py; here it is replaced
    # so this test is about registration and reconciliation only.
    answered = {}

    def fake_ask(db, *, convo, user, question, **kw):
        answered["question"] = question
        answered["allow_online_research"] = kw.get("allow_online_research")
        msg = ConversationMessage(organization_id=convo.organization_id, conversation_id=convo.id,
                                  position=99, role="assistant", text="now answerable",
                                  answer_state="ANSWERED_FROM_KNOWLEDGE")
        db.add(msg)
        db.flush()
        db.add(ConversationCitation(
            organization_id=convo.organization_id, message_id=msg.id, ordinal=1, source_id=sources[0],
        ))
        return msg

    monkeypatch.setattr(chat_research_service.chat_service, "ask", fake_ask)

    out = chat_research_service.run(
        db_session, req=req,
        provider=Provider(ResearchOutcomeStatus.RESULT_FOUND, sources=sources))

    assert out.sources_added == 2
    assert out.state == "completed"
    assert out.reanswer_message_id is not None, "new sources must lead to a new answer"
    assert answered["question"] == req.question, "the re-answer must ask the original question"
    assert answered["allow_online_research"] is False, "a completed run must not recursively trigger web research"
    task = db_session.scalar(select(ResearchTask).where(ResearchTask.origin_chat_request_id == req.id))
    task_id = task.id
    organization_id = task.organization_id
    project = db_session.get(ResearchProject, task.research_project_id)
    if edited_objective:
        project.objective = "Independent project notes."
    query = ResearchQuery(organization_id=organization_id, research_task_id=task_id,
                          query_text=req.question, mode="single", route="general")
    db_session.add(query)
    db_session.flush()
    run = ResearchProviderRun(organization_id=organization_id, research_query_id=query.id,
                              provider="synthetic", status="ok", result_count=1)
    db_session.add(run)
    db_session.flush()
    db_session.add(ResearchHit(organization_id=organization_id, provider_run_id=run.id,
                               source_id=sources[0], rank=1, title="Raw result"))
    db_session.commit()

    assert client.delete(f"/api/v1/chat/conversations/{req.conversation_id}", headers=org["headers"]).status_code == 204
    db_session.refresh(task)
    db_session.refresh(query)
    db_session.refresh(project)
    assert project.name == "Deleted conversation research"
    assert project.objective == (
        "Independent project notes." if edited_objective else "Conversation research content removed."
    )
    assert task.status == ResearchTaskStatus.COMPLETED
    assert task.chat_deleted_at is not None
    assert task.query == query.query_text == ""
    assert task.result is None
    assert db_session.scalar(select(ResearchTaskReference.id).where(
        ResearchTaskReference.research_task_id == task_id,
    )) is None
    assert db_session.scalar(select(ResearchHit.id).where(ResearchHit.provider_run_id == run.id)) is None
    assert db_session.get(Source, sources[0]) is not None
    assert db_session.get(ResearchProviderRun, run.id) is not None
    retained = client.get("/api/v1/chat/saved-knowledge", headers=org["headers"]).json()
    assert retained["total"] == 1
    assert retained["items"][0]["text"] == "now answerable"
    assert retained["items"][0]["citations"][0]["source_id"] == str(sources[0])


def test_the_research_runs_through_the_existing_research_layer(client, org, db_session, monkeypatch):
    """No second research engine: a real project and a real task are created and executed."""
    _enable(db_session, org)
    req = _request(db_session, org)
    provider = Provider(ResearchOutcomeStatus.NO_RESULT_FOUND)

    chat_research_service.run(db_session, req=req, provider=provider)

    assert provider.calls, "the provider was never asked to do anything"
    assert provider.calls[0][1] == req.question

    project = db_session.get(ResearchProject, req.research_project_id)
    assert project is not None, "the request must point at the project that did the work"
    assert project.organization_id == req.organization_id
    tasks = db_session.execute(select(ResearchTask).where(
        ResearchTask.research_project_id == project.id)).scalars().all()
    assert len(tasks) == 1 and tasks[0].query == req.question
    assert tasks[0].status in (ResearchTaskStatus.COMPLETED, ResearchTaskStatus.FAILED)


def test_the_project_mode_matches_whether_a_gap_was_recorded(client, org, db_session):
    _enable(db_session, org)
    req = _request(db_session, org)
    assert req.knowledge_gap_id is None
    chat_research_service.run(db_session, req=req,
                              provider=Provider(ResearchOutcomeStatus.NO_RESULT_FOUND))
    project = db_session.get(ResearchProject, req.research_project_id)
    # gap_driven would be a lie here, and the schema would refuse it.
    assert project.mode == ResearchMode.USER_DRIVEN


# --- only an approved request runs ------------------------------------------------------------------

@pytest.mark.parametrize("state", ["pending_approval", "rejected", "cancelled", "completed", "running"])
def test_a_request_that_is_not_approved_is_left_alone(client, org, db_session, state):
    _enable(db_session, org)
    req = _request(db_session, org, state=state)
    provider = Provider(ResearchOutcomeStatus.RESULT_FOUND)

    out = chat_research_service.run(db_session, req=req, provider=provider)

    assert out.state == state, "running an unapproved request would bypass the authorisation"
    assert not provider.calls
    assert out.research_project_id is None


def test_provider_result_is_not_saved_after_conversation_deletion(client, org, db_session):
    _enable(db_session, org)
    req = _request(db_session, org)
    conversation_id = req.conversation_id
    organization_id = req.organization_id
    source = _source(db_session, org)

    class DeleteDuringResearch(Provider):
        def run(self, *, task_type, query):
            outcome = super().run(task_type=task_type, query=query)
            response = client.delete(f"/api/v1/chat/conversations/{conversation_id}", headers=org["headers"])
            assert response.status_code == 204
            return outcome

    provider = DeleteDuringResearch(ResearchOutcomeStatus.RESULT_FOUND, sources=[source.id])
    assert chat_research_service.run(db_session, req=req, provider=provider) is None
    assert len(provider.calls) == 1
    task = db_session.execute(
        select(ResearchTask).where(ResearchTask.organization_id == organization_id)
    ).scalar_one()
    assert task.status == ResearchTaskStatus.CANCELLED
    assert task.query == ""
    assert task.result is None
    assert task.completed_at is None


def test_conversation_deletion_preserves_task_linked_to_another_conversation(client, org, db_session):
    _enable(db_session, org)
    req = _request(db_session, org)
    other = _request(db_session, org)
    conversation_id = req.conversation_id
    organization_id = req.organization_id

    class DeleteDuringResearch(Provider):
        def run(self, *, task_type, query):
            other.research_project_id = req.research_project_id
            db_session.flush()
            response = client.delete(f"/api/v1/chat/conversations/{conversation_id}", headers=org["headers"])
            assert response.status_code == 204
            return super().run(task_type=task_type, query=query)

    provider = DeleteDuringResearch(ResearchOutcomeStatus.NO_RESULT_FOUND)
    assert chat_research_service.run(db_session, req=req, provider=provider) is None
    task = db_session.execute(
        select(ResearchTask).where(ResearchTask.organization_id == organization_id)
    ).scalar_one()
    assert task.status == ResearchTaskStatus.RUNNING
    project = db_session.get(ResearchProject, task.research_project_id)
    assert project.name.startswith("Chat question:")


def test_running_the_same_request_twice_does_not_research_twice(client, org, db_session):
    _enable(db_session, org)
    req = _request(db_session, org)
    first = Provider(ResearchOutcomeStatus.NO_RESULT_FOUND)
    chat_research_service.run(db_session, req=req, provider=first)
    assert len(first.calls) == 1

    second = Provider(ResearchOutcomeStatus.RESULT_FOUND)
    chat_research_service.run(db_session, req=req, provider=second)
    assert not second.calls, "a finished request must not be run again"


# --- tenant scoping -----------------------------------------------------------------------------------

def test_run_by_id_uses_the_provider_it_is_given(client, org, db_session):
    """The worker entry point must pass its provider through; dropping it would silently fall back
    to the registered one and make every test of this path meaningless."""
    _enable(db_session, org)
    req = _request(db_session, org)
    provider = Provider(ResearchOutcomeStatus.NO_RESULT_FOUND)

    chat_research_service.run_by_id(db_session, request_id=req.id,
                                    organization_id=req.organization_id, provider=provider)

    assert provider.calls, "run_by_id ignored the provider it was handed"


def test_another_tenants_request_is_not_run(client, register_org, db_session):
    a, b = register_org(), register_org()
    _enable(db_session, a)
    req = _request(db_session, a)

    out = chat_research_service.run_by_id(
        db_session, request_id=req.id, organization_id=uuid.UUID(b["organization"]["id"]))

    assert out is None
    db_session.refresh(req)
    assert out is None and req.state == "approved"

# --- the approval endpoint actually starts it ----------------------------------------------------------

def test_approving_through_the_api_queues_the_work(client, org, db_session, monkeypatch):
    """Celery runs eagerly in this suite, so `.delay` executes the real task body in-process. What is
    asserted is that approval reaches it at all — before ADR-130 nothing did."""
    _enable(db_session, org)
    req = _request(db_session, org, state="pending_approval")
    db_session.commit()

    started = []
    import app.workers.tasks as tasks
    monkeypatch.setattr(tasks.run_chat_research_request, "delay",
                        lambda rid, oid: started.append((rid, oid)))

    response = client.post(f"/api/v1/chat/research-requests/{req.id}/approve", headers=org["headers"])

    assert response.status_code == 200, response.text
    assert response.json()["state"] == "approved"
    assert started == [(str(req.id), str(req.organization_id))], "approval did not start the research"


def test_a_broker_that_is_down_does_not_undo_the_approval(client, org, db_session, monkeypatch):
    """The user's decision is already committed. A queueing failure must not roll it back."""
    _enable(db_session, org)
    req = _request(db_session, org, state="pending_approval")
    db_session.commit()

    import app.workers.tasks as tasks

    def boom(rid, oid):
        raise RuntimeError("broker unreachable")

    monkeypatch.setattr(tasks.run_chat_research_request, "delay", boom)

    response = client.post(f"/api/v1/chat/research-requests/{req.id}/approve", headers=org["headers"])

    assert response.status_code == 200, response.text
    db_session.refresh(req)
    assert req.state == "approved", "the decision must survive a broker outage"


def test_rejecting_starts_nothing(client, org, db_session, monkeypatch):
    _enable(db_session, org)
    req = _request(db_session, org, state="pending_approval")
    db_session.commit()

    started = []
    import app.workers.tasks as tasks
    monkeypatch.setattr(tasks.run_chat_research_request, "delay",
                        lambda rid, oid: started.append(rid))

    response = client.post(f"/api/v1/chat/research-requests/{req.id}/reject", headers=org["headers"])
    assert response.status_code == 200 and response.json()["state"] == "rejected"
    assert not started



def test_recovery_only_requeues_stale_approved_work(db_session, org):
    from datetime import timedelta

    approved = _request(db_session, org)
    running = _request(db_session, org, state="running")
    running.authorization_basis = "user_approved"
    pending = _request(db_session, org, state="pending_approval")
    fresh = _request(db_session, org)
    for row in (approved, running, pending):
        row.updated_at = chat_research_service._now() - timedelta(hours=3)
    db_session.commit()
    recovered = chat_research_service.recover_requests(db_session)
    assert (approved.id, approved.organization_id) in recovered
    assert not {fresh.id, pending.id, running.id}.intersection(key for key, tenant in recovered)
    assert running.state == "failed" and running.error
    assert pending.state == "pending_approval"
    assert (approved.id, approved.organization_id) not in chat_research_service.recover_requests(db_session)


def test_old_preauthorization_cannot_run_after_switch_to_ask(db_session, org):
    settings = _enable(db_session, org)
    settings.online_research = "ask_every_time"
    req = _request(db_session, org)
    req.authorization_basis = "preauthorized"
    db_session.commit()
    provider = Provider(ResearchOutcomeStatus.RESULT_FOUND)
    result = chat_research_service.run_by_id(
        db_session, request_id=req.id, organization_id=req.organization_id, provider=provider)
    assert result.state == "cancelled"
    assert provider.calls == []
