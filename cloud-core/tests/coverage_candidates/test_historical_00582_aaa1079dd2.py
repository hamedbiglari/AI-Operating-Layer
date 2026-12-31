"""Regression tests for coverage_audit_service.last_data_update."""

import uuid

from app.services import coverage_audit_service as svc


def test_last_data_update_returns_none_when_topic_ids_is_empty(db_session) -> None:
    """An empty topic scope has no auditable data and must return None."""
    organization_id = uuid.uuid4()

    result = svc.last_data_update(db_session, organization_id, [])

    assert result is None
