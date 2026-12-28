from uuid import UUID, uuid4

from app.contracts.commerce import find_candidate_products


def _organization_id(org: dict) -> UUID:
    for key in ("organization_id", "org_id", "id"):
        value = org.get(key)
        if value:
            return UUID(str(value))

    organization = org.get("organization")
    if isinstance(organization, dict):
        for key in ("organization_id", "org_id", "id"):
            value = organization.get(key)
            if value:
                return UUID(str(value))

    raise AssertionError(f"register_org did not expose an organization id: {org!r}")


def _create_product(client, headers: dict, *, name: str, slug: str, **overrides) -> dict:
    payload = {"name": name, "slug": slug}
    payload.update(overrides)
    response = client.post("/api/v1/products", json=payload, headers=headers)
    assert response.status_code in (200, 201), response.text
    return response.json()


def _publish_product(client, headers: dict, product_id: str) -> None:
    for status in ("in_review", "published"):
        response = client.post(
            f"/api/v1/products/{product_id}/status",
            json={"status": status},
            headers=headers,
        )
        assert response.status_code == 200, response.text


def _ids(products) -> set[str]:
    return {str(product.id) for product in products}


def test_find_candidate_products_defaults_to_published_and_can_include_non_recommendable(
    client, register_org, db_session
) -> None:
    org = register_org()
    organization_id = _organization_id(org)
    suffix = uuid4().hex[:8]

    draft = _create_product(
        client,
        org["headers"],
        name="Draft Product",
        slug=f"draft-{suffix}",
    )
    published = _create_product(
        client,
        org["headers"],
        name="Published Product",
        slug=f"published-{suffix}",
    )
    _publish_product(client, org["headers"], published["id"])

    other_org = register_org()
    other_published = _create_product(
        client,
        other_org["headers"],
        name="Other Tenant Product",
        slug=f"other-{suffix}",
    )
    _publish_product(client, other_org["headers"], other_published["id"])

    default_results = find_candidate_products(
        db_session,
        organization_id=organization_id,
    )
    default_ids = _ids(default_results)
    assert published["id"] in default_ids
    assert draft["id"] not in default_ids
    assert other_published["id"] not in default_ids

    expanded_results = find_candidate_products(
        db_session,
        organization_id=organization_id,
        include_non_recommendable=True,
    )
    expanded_ids = _ids(expanded_results)
    assert published["id"] in expanded_ids
    assert draft["id"] in expanded_ids
    assert other_published["id"] not in expanded_ids


def test_find_candidate_products_filters_by_brand_and_category(
    client, register_org, db_session
) -> None:
    org = register_org()
    organization_id = _organization_id(org)
    suffix = uuid4().hex[:8]

    brand_herbs = _create_product(
        client,
        org["headers"],
        name="Brand Herbs Product",
        slug=f"brand-herbs-{suffix}",
        brand="BrandX",
        category="herbs",
    )
    brand_spices = _create_product(
        client,
        org["headers"],
        name="Brand Spices Product",
        slug=f"brand-spices-{suffix}",
        brand="BrandX",
        category="spices",
    )
    other_brand = _create_product(
        client,
        org["headers"],
        name="Other Brand Product",
        slug=f"other-brand-{suffix}",
        brand="BrandY",
        category="herbs",
    )
    for product in (brand_herbs, brand_spices, other_brand):
        _publish_product(client, org["headers"], product["id"])

    brand_results = find_candidate_products(
        db_session,
        organization_id=organization_id,
        brand="BrandX",
    )
    assert _ids(brand_results) == {brand_herbs["id"], brand_spices["id"]}

    combined_results = find_candidate_products(
        db_session,
        organization_id=organization_id,
        brand="BrandX",
        category="herbs",
    )
    assert _ids(combined_results) == {brand_herbs["id"]}


def test_find_candidate_products_filters_by_knowledge_object_id(
    client, register_org, db_session
) -> None:
    org = register_org()
    organization_id = _organization_id(org)
    suffix = uuid4().hex[:8]

    knowledge_response = client.post(
        "/api/v1/knowledge",
        json={"canonical_name": f"Taranjabin {suffix}", "object_type": "plant"},
        headers=org["headers"],
    )
    assert knowledge_response.status_code in (200, 201), knowledge_response.text
    knowledge_object = knowledge_response.json()

    linked = _create_product(
        client,
        org["headers"],
        name="Linked Product",
        slug=f"linked-{suffix}",
        knowledge_object_id=knowledge_object["id"],
    )
    unlinked = _create_product(
        client,
        org["headers"],
        name="Unlinked Product",
        slug=f"unlinked-{suffix}",
    )
    for product in (linked, unlinked):
        _publish_product(client, org["headers"], product["id"])

    results = find_candidate_products(
        db_session,
        organization_id=organization_id,
        knowledge_object_id=UUID(knowledge_object["id"]),
    )
    assert _ids(results) == {linked["id"]}


def test_find_candidate_products_handles_empty_and_non_empty_product_ids(
    client, register_org, db_session
) -> None:
    org = register_org()
    organization_id = _organization_id(org)
    suffix = uuid4().hex[:8]

    product = _create_product(
        client,
        org["headers"],
        name="Candidate Product",
        slug=f"candidate-{suffix}",
    )
    _publish_product(client, org["headers"], product["id"])

    empty_results = find_candidate_products(
        db_session,
        organization_id=organization_id,
        product_ids=[],
    )
    assert empty_results == []

    selected_results = find_candidate_products(
        db_session,
        organization_id=organization_id,
        product_ids=[UUID(product["id"])],
    )
    assert _ids(selected_results) == {product["id"]}
