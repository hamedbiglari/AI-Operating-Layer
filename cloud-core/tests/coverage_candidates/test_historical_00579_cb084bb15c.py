from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.dialects import postgresql

from app.models.claim import Claim
from app.models.evidence import Evidence
from app.models.evidence_conflict import EvidenceConflict
from app.models.knowledge_object import KnowledgeObject
from app.models.source import Source
from app.services.conflict_service import _scope_conflict_query


def _sql(statement):
    return str(
        statement.compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    ).lower()


def test_scope_conflict_query_without_user_returns_original_statement():
    statement = select(EvidenceConflict)

    result = _scope_conflict_query(
        statement, organization_id=uuid4(), user_id=None
    )

    assert result is statement


@pytest.mark.parametrize("user_id", [uuid4(), uuid4()])
def test_scope_conflict_query_for_user_scopes_claim_topic_and_both_evidence_sides(user_id):
    organization_id = uuid4()
    statement = select(EvidenceConflict)

    result = _scope_conflict_query(
        statement, organization_id=organization_id, user_id=user_id
    )
    sql = _sql(result)

    assert "join claims" in sql
    assert "join knowledge_objects" in sql
    assert "claims.organization_id" in sql
    assert "claims.knowledge_object_id = evidence_conflicts.knowledge_object_id" in sql
    assert "knowledge_objects.organization_id" in sql
    assert "knowledge_objects.owner_user_id" in sql

    # The correlated EXISTS subqueries enforce organization and source owner
    # for each evidence side. SQLAlchemy may alias the inner table names, so
    # assert the stable Evidence table predicates and parameters by side.
    assert sql.count("exists (") == 2
    assert "evidence_conflicts.supporting_evidence_id" in sql
    assert "evidence_conflicts.contradicting_evidence_id" in sql
    assert sql.count("evidence.organization_id") == 2
    assert str(organization_id) in sql
    assert str(user_id) in sql
    assert "sources" in sql

    assert Claim.__tablename__ == "claims"
    assert Evidence.__tablename__ == "evidence"
    assert Source.__tablename__ == "sources"
    assert KnowledgeObject.__tablename__ == "knowledge_objects"
