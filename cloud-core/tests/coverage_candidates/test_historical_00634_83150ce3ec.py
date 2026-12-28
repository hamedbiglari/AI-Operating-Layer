"""Regression tests for visible_gap_counts_by_topic empty-input behavior."""

from uuid import uuid4

from app.services.knowledge_schema_service import visible_gap_counts_by_topic


class _NoQuerySession:
    def execute(self, *args, **kwargs):
        raise AssertionError("empty knowledge_object_ids must not query the database")


def test_visible_gap_counts_by_topic_returns_empty_mapping_for_empty_ids(db_session):
    result = visible_gap_counts_by_topic(
        db_session,
        organization_id=uuid4(),
        knowledge_object_ids=[],
        user_id=uuid4(),
    )

    assert result == {}
    assert isinstance(result, dict)


def test_visible_gap_counts_by_topic_short_circuits_before_database_query():
    result = visible_gap_counts_by_topic(
        _NoQuerySession(),
        organization_id=uuid4(),
        knowledge_object_ids=[],
        user_id=uuid4(),
    )

    assert result == {}


def test_visible_gap_counts_by_topic_returns_empty_mapping_when_no_gaps_match(db_session):
    result = visible_gap_counts_by_topic(
        db_session,
        organization_id=uuid4(),
        knowledge_object_ids=[uuid4(), uuid4()],
        user_id=uuid4(),
    )

    assert result == {}
