"""Durable ownership roots must exist in both Alembic and create_all databases."""

from uuid import UUID

import pytest
from sqlalchemy import func, inspect, select

from app.models.research_federation import ResearchQuestion
from app.models.research_project import ResearchProject
from app.services import federated_research_service, research_task_service


def test_research_privacy_roots_have_database_constraints_and_owner_indexes(db_engine):
    metadata = inspect(db_engine)
    for table in ("knowledge_gaps", "research_projects", "research_questions",
                  "evidence_completion_tasks"):
        columns = {column["name"] for column in metadata.get_columns(table)}
        checks = {check["name"] for check in metadata.get_check_constraints(table)}
        indexes = {index["name"]: index["column_names"] for index in metadata.get_indexes(table)}
        assert {"privacy_state", "owner_user_id"} <= columns
        assert any(name.endswith(f"{table}_privacy_owner") for name in checks)
        assert indexes[f"ix_{table}_privacy_owner"] == [
            "organization_id", "privacy_state", "owner_user_id",
        ]


def test_private_question_creation_rolls_back_roots_if_task_linking_fails(
    client, register_org, db_session, monkeypatch,
):
    org = register_org()
    owner_id = UUID(org["user"]["id"])
    organization_id = UUID(org["organization"]["id"])

    def interrupt(*args, **kwargs):
        raise RuntimeError("injected failure after private roots were flushed")

    monkeypatch.setattr(research_task_service, "create_research_task", interrupt)
    with pytest.raises(RuntimeError, match="injected failure"):
        federated_research_service.create_question(
            db_session, organization_id=organization_id, actor=owner_id,
            knowledge_object_id=None, subject="Rollback probe", question_text="PRIVATE-ROLLBACK-PROBE",
            owner_user_id=owner_id, providers=[],
        )
    assert db_session.execute(select(func.count()).select_from(ResearchQuestion).where(
        ResearchQuestion.organization_id == organization_id,
        ResearchQuestion.question_text == "PRIVATE-ROLLBACK-PROBE",
    )).scalar_one() == 0
    assert db_session.execute(select(func.count()).select_from(ResearchProject).where(
        ResearchProject.organization_id == organization_id,
        ResearchProject.name.like("%PRIVATE-ROLLBACK-PROBE%"),
    )).scalar_one() == 0
