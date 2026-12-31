"""Regression tests for ProductService.update_product reference validation and conflict handling."""

import inspect
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.product import Product
from app.services.product_service import update_product


def _create_product(client: TestClient, headers: dict, **overrides):
    payload = {"name": "Taranjabin 500g", "slug": "taranjabin-500g"}
    payload.update(overrides)
    return client.post("/api/v1/products", json=payload, headers=headers)


def _create_knowledge_object(client: TestClient, headers: dict, name: str = "Taranjabin") -> dict:
    response = client.post(
        "/api/v1/knowledge",
        json={"canonical_name": name, "object_type": "plant"},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture
def client_db_session(client: TestClient):
    """Resolve the real test database Session used by the FastAPI app."""
    overrides = getattr(client.app, "dependency_overrides", {})
    for override in overrides.values():
        try:
            signature = inspect.signature(override)
        except (TypeError, ValueError):
            signature = None

        if signature is not None:
            required = [
                parameter
                for parameter in signature.parameters.values()
                if parameter.default is inspect.Parameter.empty
                and parameter.kind
                in (
                    inspect.Parameter.POSITIONAL_ONLY,
                    inspect.Parameter.POSITIONAL_OR_KEYWORD,
                    inspect.Parameter.KEYWORD_ONLY,
                )
            ]
            if required:
                continue

        try:
            result = override()
        except Exception:
            continue

        if isinstance(result, Session):
            yield result
            return

        if inspect.isgenerator(result):
            try:
                session = next(result)
            except StopIteration:
                continue

            if isinstance(session, Session):
                try:
                    yield session
                finally:
                    result.close()
                return

            result.close()

    pytest.fail("No database Session dependency override is available on the test client.")


def test_update_product_links_to_own_knowledge_object(client: TestClient, register_org) -> None:
    org = register_org()
    created = _create_product(client, org["headers"])
    assert created.status_code == 201, created.text
    product = created.json()
    knowledge_object = _create_knowledge_object(client, org["headers"])

    response = client.patch(
        f"/api/v1/products/{product['id']}",
        json={"knowledge_object_id": knowledge_object["id"]},
        headers=org["headers"],
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == product["id"]
    assert body["knowledge_object_id"] == knowledge_object["id"]


def test_update_product_rejects_another_orgs_knowledge_object(
    client: TestClient, register_org
) -> None:
    org_a = register_org()
    org_b = register_org()
    created = _create_product(client, org_a["headers"])
    assert created.status_code == 201, created.text
    product = created.json()
    foreign_knowledge_object = _create_knowledge_object(client, org_b["headers"], "Foreign plant")

    response = client.patch(
        f"/api/v1/products/{product['id']}",
        json={"knowledge_object_id": foreign_knowledge_object["id"]},
        headers=org_a["headers"],
    )

    assert response.status_code == 404, response.text


@pytest.mark.parametrize(
    ("first_overrides", "second_overrides", "patch_payload", "expected_original"),
    [
        (
            {"slug": "first-product", "sku": "SKU-1"},
            {"slug": "second-product", "sku": "SKU-2"},
            {"sku": "SKU-1"},
            {"sku": "SKU-2", "slug": "second-product"},
        ),
        (
            {"slug": "first-product", "sku": "SKU-1"},
            {"slug": "second-product", "sku": "SKU-2"},
            {"slug": "first-product"},
            {"sku": "SKU-2", "slug": "second-product"},
        ),
    ],
)
def test_update_product_duplicate_identity_returns_conflict(
    client: TestClient,
    register_org,
    client_db_session: Session,
    first_overrides: dict,
    second_overrides: dict,
    patch_payload: dict,
    expected_original: dict,
) -> None:
    org = register_org()
    first = _create_product(client, org["headers"], **first_overrides)
    second = _create_product(client, org["headers"], **second_overrides)
    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text

    product_id = UUID(second.json()["id"])
    product = client_db_session.get(Product, product_id)
    assert product is not None

    with pytest.raises(HTTPException) as exc_info:
        update_product(
            client_db_session,
            product=product,
            actor_user_id=uuid4(),
            **patch_payload,
        )

    assert exc_info.value.status_code == 409
    assert exc_info.value.detail == (
        "This update conflicts with an existing product (duplicate sku or slug)."
    )

    client_db_session.expire_all()
    reloaded = client_db_session.get(Product, product_id)
    assert reloaded is not None
    assert reloaded.sku == expected_original["sku"]
    assert reloaded.slug == expected_original["slug"]
