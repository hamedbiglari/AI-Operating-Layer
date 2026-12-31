"""Regression tests for knowledge schema section key validation."""

from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.services.knowledge_schema_service import _ensure_section


@pytest.mark.parametrize("section_key", [None, ""])
def test_ensure_section_requires_a_key_without_a_definition(db_session, section_key):
    organization_id = uuid4()
    topic_id = uuid4()

    with pytest.raises(HTTPException) as exc_info:
        _ensure_section(
            db_session,
            organization_id=organization_id,
            topic_id=topic_id,
            definition=None,
            section_key=section_key,
        )

    assert exc_info.value.status_code == 422
    assert exc_info.value.detail == "A section needs a key."
