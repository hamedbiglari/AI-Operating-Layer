import pytest
from uuid import uuid4

from app.services.claim_service import create_claim


def test_create_claim_rejects_source_generated_without_relationship_origin() -> None:
    """Source-generated claims must declare an explicit trusted relationship origin."""
    with pytest.raises(
        ValueError,
        match=r"^Source-generated Claims require an explicit trusted relationship origin$",
    ):
        create_claim(
            None,
            organization_id=uuid4(),
            knowledge_object_id=uuid4(),
            subject_entity_id=uuid4(),
            predicate="contains",
            object_entity_id=None,
            object_value="sweet",
            claim_type="fact",
            confidence=0.8,
            actor_user_id=uuid4(),
            source_generated=True,
            relationship_origin=None,
        )
