import uuid

import pytest
from fastapi import HTTPException

from app.services import federated_research_service as svc


def test_question_raises_404_when_missing_for_organization(db_session):
    organization_id = uuid.uuid4()
    question_id = uuid.uuid4()

    with pytest.raises(HTTPException) as exc_info:
        svc._question(db_session, organization_id, question_id)

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Research question not found."
