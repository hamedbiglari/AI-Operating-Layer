"""Pure-logic unit tests for knowledge service helpers (no database required).

These cover the non-DB branches of the knowledge services introduced by the
47-section master prompt. DB-backed paths are exercised by the integration
tests when PostgreSQL is available.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from app.models.ai_execution import AIExecution
from app.models.knowledge_internal_link import KnowledgeInternalLink
from app.services import knowledge_internal_link_service as links
from app.services import knowledge_update_service as updates


def _link(**overrides):
    values = dict(
        id=uuid.uuid4(),
        organization_id=uuid.uuid4(),
        source_knowledge_object_id=uuid.uuid4(),
        target_knowledge_object_id=uuid.uuid4(),
        surface_term="term",
        matched_alias="alias",
        language="en",
        match_method="alias",
        confidence=0.75,
        status="approved",
        proposed_new_page=False,
        proposed_page_name=None,
        reviewed_by_user_id=uuid.uuid4(),
        reviewed_at=datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc),
        rejection_reason=None,
        created_at=datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc),
        updated_at=datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc),
    )
    values.update(overrides)
    return KnowledgeInternalLink(**values)


def test_link_out_serializes_full_record():
    link = _link()
    out = links.link_out(link)
    assert out["id"] == str(link.id)
    assert out["organization_id"] == str(link.organization_id)
    assert out["source_knowledge_object_id"] == str(link.source_knowledge_object_id)
    assert out["target_knowledge_object_id"] == str(link.target_knowledge_object_id)
    assert out["reviewed_by_user_id"] == str(link.reviewed_by_user_id)
    assert out["reviewed_at"] == link.reviewed_at.isoformat()
    assert out["created_at"] == link.created_at.isoformat()
    assert out["updated_at"] == link.updated_at.isoformat()
    assert out["link_kind"] == "internal_knowledge_link"
    assert out["is_external_citation"] is False


def test_link_out_handles_optional_fields_absent():
    link = _link(
        target_knowledge_object_id=None,
        reviewed_by_user_id=None,
        reviewed_at=None,
        created_at=None,
        updated_at=None,
    )
    out = links.link_out(link)
    assert out["target_knowledge_object_id"] is None
    assert out["reviewed_by_user_id"] is None
    assert out["reviewed_at"] is None
    assert out["created_at"] is None
    assert out["updated_at"] is None


def test_contains_phrase_requires_non_empty_needle_and_word_boundaries():
    assert links._contains_phrase("alpha beta gamma", "") is False
    assert links._contains_phrase("alpha beta gamma", "beta") is True
    assert links._contains_phrase("alphabet", "alpha") is False
    assert links._contains_phrase("alpha", "alpha") is True


def test_sum_known_ignores_none_and_returns_none_when_empty():
    assert updates._sum_known([None, None]) is None
    assert updates._sum_known([1, None, 2]) == 3
    assert updates._sum_known([]) is None


def test_execution_tokens_prefers_total_then_sums_input_output():
    total = AIExecution(total_tokens=42, input_tokens=10, output_tokens=5)
    assert updates._execution_tokens(total) == 42
    split = AIExecution(total_tokens=None, input_tokens=10, output_tokens=5)
    assert updates._execution_tokens(split) == 15
    missing = AIExecution(total_tokens=None, input_tokens=10, output_tokens=None)
    assert updates._execution_tokens(missing) is None