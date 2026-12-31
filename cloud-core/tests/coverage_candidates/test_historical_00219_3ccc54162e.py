"""Regression tests for product listing filters in app.services.product_service.list_products."""

from fastapi.testclient import TestClient


def _create_product(client: TestClient, headers: dict, *, slug: str, **overrides) -> dict:
    payload = {"name": "Taranjabin 500g", "slug": slug}
    payload.update(overrides)
    response = client.post("/api/v1/products", json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def _list_products(client: TestClient, headers: dict, **params) -> dict:
    params.setdefault("limit", 100)
    response = client.get("/api/v1/products", params=params, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _items(body) -> list:
    if isinstance(body, list):
        return body
    for key in ("items", "products", "results", "data"):
        value = body.get(key)
        if isinstance(value, list):
            return value
    raise AssertionError(f"Unexpected product list response shape: {body!r}")


def _product(item: dict) -> dict:
    nested = item.get("product")
    return nested if isinstance(nested, dict) else item


def _ids(body) -> set[str]:
    return {_product(item)["id"] for item in _items(body)}


def test_list_products_filters_by_status(client: TestClient, register_org) -> None:
    org = register_org()
    draft = _create_product(client, org["headers"], slug="draft-product")
    in_review = _create_product(client, org["headers"], slug="review-product")

    transition = client.post(
        f"/api/v1/products/{in_review['id']}/status",
        json={"status": "in_review"},
        headers=org["headers"],
    )
    assert transition.status_code == 200, transition.text

    body = _list_products(client, org["headers"], status="draft")
    items = _items(body)

    assert _ids(body) == {draft["id"]}
    assert {_product(item)["status"] for item in items} == {"draft"}


def test_list_products_filters_by_brand(client: TestClient, register_org) -> None:
    org = register_org()
    matching = _create_product(
        client, org["headers"], slug="nova-product", brand="Nova"
    )
    _create_product(client, org["headers"], slug="other-product", brand="Other")

    body = _list_products(client, org["headers"], brand="Nova")
    items = _items(body)

    assert _ids(body) == {matching["id"]}
    assert {_product(item)["brand"] for item in items} == {"Nova"}


def test_list_products_filters_by_knowledge_object(client: TestClient, register_org) -> None:
    org = register_org()
    first_ko_response = client.post(
        "/api/v1/knowledge",
        json={"canonical_name": "Plant One", "object_type": "plant"},
        headers=org["headers"],
    )
    assert first_ko_response.status_code == 201, first_ko_response.text
    first_ko = first_ko_response.json()

    second_ko_response = client.post(
        "/api/v1/knowledge",
        json={"canonical_name": "Plant Two", "object_type": "plant"},
        headers=org["headers"],
    )
    assert second_ko_response.status_code == 201, second_ko_response.text
    second_ko = second_ko_response.json()

    matching = _create_product(
        client,
        org["headers"],
        slug="linked-product",
        knowledge_object_id=first_ko["id"],
    )
    _create_product(
        client,
        org["headers"],
        slug="other-linked-product",
        knowledge_object_id=second_ko["id"],
    )

    body = _list_products(
        client, org["headers"], knowledge_object_id=first_ko["id"]
    )
    items = _items(body)

    assert _ids(body) == {matching["id"]}
    assert {
        _product(item)["knowledge_object_id"] for item in items
    } == {first_ko["id"]}
