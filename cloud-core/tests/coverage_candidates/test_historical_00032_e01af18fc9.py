"""Database regressions for the active phase of chat research."""

from datetime import datetime, timezone
from uuid import UUID

import pytest
from sqlalchemy import select

from app.integrations.research.base import (
    ResearchOutcome,
    ResearchOutcomeStatus,
    ResearchReference,
)
from app.models.audit_log import AuditLog
from app.models.conversation import (
    Conversation,
    ConversationCitation,
    ConversationMessage,
    ConversationResearchRequest,
    SavedChatKnowledge,
)
from app.models.enums import ResearchTaskStatus
from app.models.research_task import ResearchTask
from app.models.source import Source
from app.models.user import User
from app.services import chat_research_service as service


class LocalProvider:
    def __init__(self, status, *, source_id=None, summary=None):
        self.status = status
        self.source_id = source_id
        self.summary = summary
        self.calls = []

    def run(self, *, task_type, query):
        self.calls.append((task_type, query))
        references = []
        if self.source_id is not None:
            references.append(ResearchReference(
                reference_type="source", reference_id=str(self.source_id), role="output",
            ))
        return ResearchOutcome(status=self.status, summary=self.summary, references=references)


@pytest.fixture
def approved_request(db_session, register_org):
    org = register_org()
    org_id = UUID(org["organization"]["id"])
    user_id = UUID(org["user"]["id"])
    conversation = Conversation(
        organization_id=org_id, user_id=user_id, title="Crop trials", state="active",
    )
    db_session.add(conversation)
    db_session.flush()
    turn = ConversationMessage(
        organization_id=org_id, conversation_id=conversation.id, position=1,
        role="assistant", text="More evidence is needed.", answer_state="NEEDS_WEB_RESEARCH",
    )
    db_session.add(turn)
    db_session.flush()
    request = ConversationResearchRequest(
        organization_id=org_id, user_id=user_id, conversation_id=conversation.id,
        message_id=turn.id, question="What did the crop trials measure?",
        state="approved", authorization_basis="user_approved", decided_at=turn.created_at,
    )
    db_session.add(request)
    db_session.commit()
    return request


@pytest.fixture
def research_source(db_session, approved_request):
    source = Source(
        organization_id=approved_request.organization_id,
        title="Field trial report", source_type="scientific_paper",
    )
    db_session.add(source)
    db_session.commit()
    return source


def run_active(db, request, provider):
    result = service._run_active(db, request, request.user_id, provider, lambda: None)
    assert result.id == request.id
    db.refresh(result)
    return result


def audit_snapshot(db, request, action):
    audit = db.execute(select(AuditLog).where(
        AuditLog.organization_id == request.organization_id,
        AuditLog.resource_id == request.id,
        AuditLog.action == action,
    )).scalar_one()
    assert audit.user_id == request.user_id
    return audit.new_value


def forbid_answer(**kwargs):
    pytest.fail("Chat must not re-answer without new evidence and an owner")


def test_refresh_observes_request_no_longer_approved(db_session, approved_request):
    request_id = approved_request.id
    approved_request.state = "pending_approval"
    db_session.commit()
    # Simulate a stale in-memory approval. The real refresh must discard it.
    approved_request.state = "approved"
    provider = LocalProvider(ResearchOutcomeStatus.RESULT_FOUND)

    result = service._run_active(
        db_session, approved_request, approved_request.user_id, provider, lambda: None,
    )

    assert result.id == request_id
    assert result.state == "pending_approval"
    assert result.research_project_id is None
    assert provider.calls == []
    assert not db_session.in_transaction() or not db_session.dirty


@pytest.mark.parametrize(
    ("summary", "expected_error"),
    [("The index returned no matches.", "The index returned no matches."),
     (None, "The research task ended failed.")],
)
def test_failed_task_reports_reason(db_session, approved_request, monkeypatch, summary, expected_error):
    monkeypatch.setattr(service.chat_service, "ask", forbid_answer)
    provider = LocalProvider(ResearchOutcomeStatus.NO_RESULT_FOUND, summary=summary)

    result = run_active(db_session, approved_request, provider)

    task = db_session.execute(select(ResearchTask).where(
        ResearchTask.research_project_id == result.research_project_id,
    )).scalar_one()
    assert task.status == ResearchTaskStatus.FAILED
    assert result.state == "failed"
    assert result.error == expected_error
    assert result.reanswer_message_id is None
    assert provider.calls == [(service.TASK_TYPE, result.question)]
    assert audit_snapshot(db_session, result, "chat.research_failed") == {
        "state": "failed", "error": "[private]",
    }


def test_completed_task_without_source_references_finishes_without_answer(
    db_session, approved_request, monkeypatch,
):
    monkeypatch.setattr(service.chat_service, "ask", forbid_answer)
    provider = LocalProvider(ResearchOutcomeStatus.RESULT_FOUND, summary="No source references")

    result = run_active(db_session, approved_request, provider)

    assert result.state == "completed"
    assert result.error is None
    assert result.sources_added == 0
    assert result.reanswer_message_id is None
    assert audit_snapshot(db_session, result, "chat.research_completed") == {
        "state": "completed", "sources_added": 0, "reanswered": False,
    }


@pytest.mark.parametrize("missing_model", [Conversation, User], ids=["conversation", "owner"])
def test_missing_answer_context_records_failure(
    db_session, approved_request, research_source, monkeypatch, missing_model,
):
    original_get = db_session.get
    missing_id = (approved_request.conversation_id if missing_model is Conversation
                  else approved_request.user_id)

    def get(model, ident, **kwargs):
        # Cascading foreign keys prevent persisting an orphan request. Inject the
        # missing lookup only once the actual research references have been counted.
        if (approved_request.sources_added == 1 and model is missing_model
                and ident == missing_id):
            return None
        return original_get(model, ident, **kwargs)

    monkeypatch.setattr(db_session, "get", get)
    monkeypatch.setattr(service.chat_service, "ask", forbid_answer)
    provider = LocalProvider(ResearchOutcomeStatus.RESULT_FOUND, source_id=research_source.id)

    result = run_active(db_session, approved_request, provider)

    assert result.state == "failed"
    assert result.error == "The conversation this request belongs to no longer exists."
    assert result.sources_added == 1
    assert result.reanswer_message_id is None
    assert audit_snapshot(db_session, result, "chat.research_failed")["state"] == "failed"


def add_answer(db, conversation, answer_state):
    message = ConversationMessage(
        organization_id=conversation.organization_id, conversation_id=conversation.id,
        position=2, role="assistant", text="The field report measured crop yield.",
        answer_state=answer_state,
    )
    db.add(message)
    db.flush()
    return message


def test_reanswer_failure_rolls_back_partial_message_but_keeps_research(
    db_session, approved_request, research_source, monkeypatch,
):
    calls = []

    def ask(db, *, convo, user, question, allow_online_research):
        calls.append((convo.id, user.id, question, allow_online_research))
        add_answer(db, convo, "ANSWERED_FROM_KNOWLEDGE")
        raise RuntimeError("answer generation failed")

    monkeypatch.setattr(service.chat_service, "ask", ask)
    provider = LocalProvider(ResearchOutcomeStatus.RESULT_FOUND, source_id=research_source.id)

    result = run_active(db_session, approved_request, provider)

    assert calls == [(result.conversation_id, result.user_id, result.question, False)]
    assert result.state == "failed"
    assert result.sources_added == 1
    assert result.reanswer_message_id is None
    assert result.error == (
        "Research added 1 source(s), but the question could not be answered again: "
        "answer generation failed"
    )
    positions = db_session.scalars(select(ConversationMessage.position).where(
        ConversationMessage.conversation_id == result.conversation_id,
    )).all()
    assert positions == [1]
    task = db_session.execute(select(ResearchTask).where(
        ResearchTask.research_project_id == result.research_project_id,
    )).scalar_one()
    assert task.status == ResearchTaskStatus.COMPLETED
    assert audit_snapshot(db_session, result, "chat.research_failed")["state"] == "failed"


@pytest.mark.parametrize(
    ("answer_state", "citation", "should_save"),
    [
        ("NEEDS_WEB_RESEARCH", "live", False),
        ("ANSWERED_FROM_KNOWLEDGE", "none", False),
        ("ANSWERED_FROM_KNOWLEDGE", "archived", False),
        ("ANSWERED_FROM_KNOWLEDGE", "live", True),
    ],
)
def test_completed_reanswer_saves_only_eligible_answers_with_live_citations(
    db_session, approved_request, research_source, monkeypatch, answer_state, citation, should_save,
):
    calls = []

    def ask(db, *, convo, user, question, allow_online_research):
        calls.append((convo.id, user.id, question, allow_online_research))
        answer = add_answer(db, convo, answer_state)
        if citation != "none":
            db.add(ConversationCitation(
                organization_id=convo.organization_id, message_id=answer.id,
                ordinal=1, source_id=research_source.id,
            ))
        if citation == "archived":
            research_source.archived_at = datetime.now(timezone.utc)
        return answer

    monkeypatch.setattr(service.chat_service, "ask", ask)
    provider = LocalProvider(ResearchOutcomeStatus.RESULT_FOUND, source_id=research_source.id)

    result = run_active(db_session, approved_request, provider)

    assert calls == [(result.conversation_id, result.user_id, result.question, False)]
    assert result.state == "completed"
    assert result.sources_added == 1
    answer = db_session.get(ConversationMessage, result.reanswer_message_id)
    assert answer is not None
    assert answer.conversation_id == result.conversation_id
    assert answer.position == 2
    assert answer.answer_state == answer_state
    saved = db_session.scalars(select(SavedChatKnowledge).where(
        SavedChatKnowledge.origin_message_id == answer.id,
    )).all()
    if should_save:
        snapshot, = saved
        assert snapshot.organization_id == result.organization_id
        assert snapshot.user_id == result.user_id
        assert snapshot.answer_text == answer.text
        assert [item["source_id"] for item in snapshot.citations] == [str(research_source.id)]
    else:
        assert saved == []
    assert audit_snapshot(db_session, result, "chat.research_completed") == {
        "state": "completed", "sources_added": 1, "reanswered": True,
        "answer_state": answer_state, "saved_as_knowledge": should_save,
    }
