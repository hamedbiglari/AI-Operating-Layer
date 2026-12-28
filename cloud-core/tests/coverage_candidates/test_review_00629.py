"""Regression coverage for knowledge representation loading of absent objects."""

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient


@pytest.mark.parametrize("representation", ["markdown", "representation", "jsonld"])
def test_representation_endpoints_return_404_for_missing_knowledge_object(
    client: TestClient, register_org, representation: str
) -> None:
    """An absent Knowledge Object must make _load return no representation data."""
    org = register_org()
    missing_knowledge_object_id = uuid4()

    response = client.get(
        f"/api/v1/knowledge/{missing_knowledge_object_id}/{representation}",
        headers=org["headers"],
    )

    assert response.status_code == 404
    assert str(missing_knowledge_object_id) not in response.text
