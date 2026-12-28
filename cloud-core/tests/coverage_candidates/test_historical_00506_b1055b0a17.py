import uuid
from uuid import UUID

from sqlalchemy import Boolean, Enum as SAEnum, Integer, String

from app.contracts import commerce as commerce_contracts
from app.contracts.commerce import get_related_product_ids

Product = commerce_contracts.Product
ProductRelation = commerce_contracts.ProductRelation


def _coerce_uuid(value):
    return value if isinstance(value, UUID) else UUID(str(value))


def _product(client, headers, name, slug):
    response = client.post(
        "/api/v1/products",
        json={"name": name, "slug": slug},
        headers=headers,
    )
    assert response.status_code in (200, 201), response.text
    return response.json()


def _organization_id_for_product(db_session, product_id):
    product = db_session.get(Product, _coerce_uuid(product_id))
    assert product is not None
    return _coerce_uuid(product.organization_id)


def _add_relation(db_session, *, organization_id, product_id, related_product_id):
    values = {
        "organization_id": _coerce_uuid(organization_id),
        "product_id": _coerce_uuid(product_id),
        "related_product_id": _coerce_uuid(related_product_id),
    }

    for column in ProductRelation.__table__.columns:
        if column.name in values or column.primary_key:
            continue
        if column.nullable or column.default is not None or column.server_default is not None:
            continue
        if isinstance(column.type, SAEnum):
            enum_values = list(column.type.enums)
            values[column.name] = enum_values[0]
        elif isinstance(column.type, Boolean):
            values[column.name] = False
        elif isinstance(column.type, Integer):
            values[column.name] = 0
        elif isinstance(column.type, String):
            values[column.name] = "related"
        elif "uuid" in column.type.__class__.__name__.lower() or "guid" in column.type.__class__.__name__.lower():
            values[column.name] = uuid.uuid4()

    relation = ProductRelation(**values)
    db_session.add(relation)
    return relation


def test_get_related_product_ids_returns_only_relations_for_product_and_org(
    client, register_org, db_session
):
    org = register_org()
    other_org = register_org()

    product = _product(client, org["headers"], "Primary", "primary-00506")
    related_a = _product(client, org["headers"], "Related A", "related-a-00506")
    related_b = _product(client, org["headers"], "Related B", "related-b-00506")
    unrelated_product = _product(client, org["headers"], "Unrelated", "unrelated-00506")
    unrelated_related = _product(client, org["headers"], "Unrelated Related", "unrelated-related-00506")

    other_product = _product(client, other_org["headers"], "Other Primary", "other-primary-00506")
    other_related = _product(client, other_org["headers"], "Other Related", "other-related-00506")

    organization_id = _organization_id_for_product(db_session, product["id"])
    other_organization_id = _organization_id_for_product(db_session, other_product["id"])
    assert organization_id != other_organization_id

    _add_relation(
        db_session,
        organization_id=organization_id,
        product_id=product["id"],
        related_product_id=related_a["id"],
    )
    _add_relation(
        db_session,
        organization_id=organization_id,
        product_id=product["id"],
        related_product_id=related_b["id"],
    )
    _add_relation(
        db_session,
        organization_id=organization_id,
        product_id=unrelated_product["id"],
        related_product_id=unrelated_related["id"],
    )
    _add_relation(
        db_session,
        organization_id=other_organization_id,
        product_id=other_product["id"],
        related_product_id=other_related["id"],
    )
    db_session.flush()

    result = get_related_product_ids(
        db_session,
        product_id=_coerce_uuid(product["id"]),
        organization_id=organization_id,
    )

    assert set(result) == {
        _coerce_uuid(related_a["id"]),
        _coerce_uuid(related_b["id"]),
    }


def test_get_related_product_ids_returns_empty_list_when_no_relations_exist(
    client, register_org, db_session
):
    org = register_org()
    product = _product(client, org["headers"], "Lonely", "lonely-00506")
    organization_id = _organization_id_for_product(db_session, product["id"])

    result = get_related_product_ids(
        db_session,
        product_id=_coerce_uuid(product["id"]),
        organization_id=organization_id,
    )

    assert result == []
