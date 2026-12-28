"""Regression tests for claim graph topic resolution."""

from unittest.mock import MagicMock
from uuid import uuid4

from app.services.knowledge_graph_version_service import claim_graph_topic_ids


def test_claim_graph_topic_ids_returns_empty_set_when_claim_is_missing() -> None:
    db = MagicMock()
    db.scalar.return_value = None
    claim_id = uuid4()

    topics = claim_graph_topic_ids(db, claim_id=claim_id)

    assert topics == set()
    assert isinstance(topics, set)
    db.scalar.assert_called_once()
    db.scalars.assert_not_called()
