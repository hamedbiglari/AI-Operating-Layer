from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.services.ingestion_service import create_reprocess_conversion


def test_create_reprocess_conversion_rejects_document_without_retained_original(
    db_session,
) -> None:
    organization_id = uuid4()
    document_id = uuid4()

    with pytest.raises(HTTPException) as exc_info:
        create_reprocess_conversion(
            db_session,
            organization_id=organization_id,
            document_id=document_id,
            actor_user_id=None,
        )

    assert exc_info.value.status_code == 409
    assert exc_info.value.detail == (
        "No retained original exists for this document; it cannot be reprocessed."
    )
