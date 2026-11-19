"""Run explicitly on a fresh disposable database at 0059; never downgrades data."""
import os
from datetime import datetime, timezone
from uuid import uuid4

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import MetaData, Table, create_engine, select, text
from sqlalchemy.engine import make_url
from app.core.config import settings


def test_chat_privacy_and_job_provenance_backfills(monkeypatch):
    f1_url = os.environ.get("F1GATE_DATABASE_URL") or os.environ.get("DATABASE_URL")
    assert f1_url, "F1GATE_DATABASE_URL or DATABASE_URL must be set"
    parsed = make_url(f1_url)
    assert parsed.database and parsed.database.startswith("f1gate_"), (
        f"Refusing to run migration test against {parsed.database!r}. "
        "Create a database starting with f1gate_ and set F1GATE_DATABASE_URL."
    )
    # Port and host are intentionally not checked: the CI service may
    # expose postgres at postgres:5432 while local dev uses 127.0.0.1:55432.
    # The database name is the guard that prevents running against aiol.
    monkeypatch.setattr(settings, "DATABASE_URL", f1_url)
    engine = create_engine(f1_url)
    command.upgrade(Config("alembic.ini"), "0059")
    with engine.connect() as c:
        assert c.scalar(text("select version_num from alembic_version")) == "0059", "Requires fresh 0059 test DB"
    metadata = MetaData()
    tables = {n: Table(n, metadata, autoload_with=engine) for n in (
        "organizations", "users", "knowledge_objects", "conversations",
        "knowledge_gaps", "research_projects", "research_questions", "conversation_research_requests",
        "conversation_messages", "ai_routing_policies", "ai_jobs", "ai_executions")}
    now = datetime.now(timezone.utc)
    with engine.begin() as c:
        def add(table_name, **values):
            values = dict(id=uuid4(), created_at=now, updated_at=now, **values)
            c.execute(tables[table_name].insert().values(**values))
            return values["id"]
        org = add("organizations", name="migration synthetic", slug=uuid4().hex)
        other_org = add("organizations", name="other synthetic", slug=uuid4().hex)
        users = [add("users", organization_id=org, email=f"{uuid4().hex}@example.dev", name="synthetic", role="owner") for _ in range(2)]
        conv = [add("conversations", organization_id=org, user_id=u) for u in users]
        policy = add("ai_routing_policies", organization_id=org, name="migration synthetic", mode="manual_single")
        jobs = []
        for i, conversation_id in enumerate(conv):
            question = add("conversation_messages", organization_id=org, conversation_id=conversation_id,
                           position=1, role="user", text="Synthetic question")
            key = f"chat-{question}"
            job = add("ai_jobs", organization_id=org, policy_id=policy, job_key=key, goal="chat answer",
                      stage="chat", status="completed", max_output_tokens=400, created_by_user_id=users[0])
            execution = add("ai_executions", organization_id=org, ai_job_id=job, parent_type="ai_job",
                            operation_type="chat", provider="synthetic", model="synthetic",
                            started_at=now, completed_at=now, status="succeeded")
            add("conversation_messages", organization_id=org, conversation_id=conversation_id,
                position=2, role="assistant", text="Synthetic answer", answers_message_id=question,
                answer_state="ANSWERED_FROM_KNOWLEDGE", ai_execution_id=execution, grounding={"ai_job_key": key})
            jobs.append((job, conversation_id if i == 0 else None))
        ko = add("knowledge_objects", organization_id=org, canonical_name="synthetic", slug=uuid4().hex, object_type="ingredient")
        cases = []
        for mode in ("consistent", "conflict", "multiple", "missing", "cross_tenant", "orphan_question"):
            g = add("knowledge_gaps", organization_id=org, knowledge_object_id=ko, gap_type="retrieval_gap", description="PRIVATE")
            p = add("research_projects", organization_id=other_org if mode == "cross_tenant" else org,
                    knowledge_gap_id=g, name="PRIVATE", objective="PRIVATE", mode="gap_driven")
            q = add("research_questions", organization_id=org,
                    research_project_id=None if mode == "orphan_question" else p, subject="PRIVATE", question_text="PRIVATE")
            if mode not in ("missing", "orphan_question"):
                add("conversation_research_requests", organization_id=org, user_id=users[0], conversation_id=conv[0], question="PRIVATE", knowledge_gap_id=g)
                i = 1 if mode == "conflict" else 0
                add("conversation_research_requests", organization_id=org, user_id=users[i], conversation_id=conv[i], question="PRIVATE", research_project_id=p)
                if mode == "multiple":
                    add("conversation_research_requests", organization_id=org, user_id=users[1], conversation_id=conv[1], question="PRIVATE", knowledge_gap_id=g)
            cases.append((mode, g, p, q))
    config = Config("alembic.ini")
    head = ScriptDirectory.from_config(config).get_current_head()
    assert head is not None
    command.upgrade(config, "head")
    with engine.connect() as c:
        assert c.scalar(text("select version_num from alembic_version")) == head
        for job, conversation_id in jobs:
            assert c.execute(text(
                "select chat_conversation_id, chat_deleted_at from ai_jobs where id=:id"
            ), {"id": job}).one() == (conversation_id, None)
        for mode, *ids in cases:
            for name, ident in zip(("knowledge_gaps", "research_projects", "research_questions"), ids):
                row = c.execute(text(f"select privacy_state, owner_user_id from {name} where id=:id"), {"id": ident}).one()
                assert row == (("private", users[0]) if mode == "consistent" else ("quarantined", None))
        from app.models.research_project import ResearchProject
        from app.security.chat_ownership import readable_research_project_clause
        for actor in users:
            visible = set(c.scalars(select(ResearchProject.id).where(
                ResearchProject.organization_id == org, readable_research_project_clause(actor))))
            assert visible == ({cases[0][2]} if actor == users[0] else set())
    engine.dispose()
