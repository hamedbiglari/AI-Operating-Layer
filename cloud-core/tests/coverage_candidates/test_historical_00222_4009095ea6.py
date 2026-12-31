"""Regression tests for recommendation_service.list_recommendations filters."""

import base64
import json
from datetime import date, datetime, time, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import inspect

from app.models.customer_context import CustomerContext
from app.models.enums import RecommendationStatus
from app.models.recommendation import Recommendation
from app.services.recommendation_service import list_recommendations


@pytest.fixture
def _db_session(request):
    for fixture_name in ("db_session", "session", "db", "database_session"):
        try:
            return request.getfixturevalue(fixture_name)
        except pytest.FixtureLookupError:
            continue
    raise pytest.UsageError("No database session fixture is available")


def _value_for_column(column):
    col_type = column.type
    enums = getattr(col_type, "enums", None)
    if enums:
        enum_cls = getattr(col_type, "enum_class", None)
        if enum_cls is not None:
            return list(enum_cls)[0]
        return enums[0]

    try:
        py_type = col_type.python_type
    except Exception:
        py_type = None

    if py_type is not None:
        if hasattr(py_type, "__members__"):
            return list(py_type)[0]
        type_name = getattr(py_type, "__name__", "")
        if type_name == "UUID":
            return uuid4()
        if py_type is datetime:
            return datetime.now(timezone.utc)
        if py_type is date:
            return date.today()
        if py_type is time:
            return time(0, 0)
        if py_type is bool:
            return False
        if py_type is int:
            return 1
        if type_name in ("float", "Decimal"):
            return 0.5
        if py_type is dict:
            return {}
        if py_type is list:
            return []
        if py_type is bytes:
            return b""
        if py_type is str:
            return "test"
    return "test"


def _fk_value(table_name, foreign_values):
    lowered = table_name.lower()
    for key, value in foreign_values.items():
        if key in lowered or lowered in key:
            return value
    return None


def _create_row(db, model, *, foreign_values=None, **overrides):
    foreign_values = foreign_values or {}
    mapper = inspect(model)
    values = {}

    for column in mapper.columns:
        name = column.key
        if name in overrides:
            values[name] = overrides[name]
            continue
        if column.primary_key:
            if column.default is None and column.server_default is None:
                values[name] = _value_for_column(column)
            continue
        if column.default is not None or column.server_default is not None:
            continue
        if column.nullable:
            continue
        if column.foreign_keys:
            fk = next(iter(column.foreign_keys))
            value = _fk_value(fk.column.table.name, foreign_values)
            if value is None:
                raise AssertionError(
                    f"Unhandled required foreign key {column.key} -> {fk.column.table.name}"
                )
            values[name] = value
            continue
        values[name] = _value_for_column(column)

    obj = model(**values)
    db.add(obj)
    db.flush()
    return obj


def _create_recommendation(
    db,
    *,
    organization_id,
    product_id,
    customer_context_id=None,
    status=None,
):
    overrides = {
        "organization_id": organization_id,
        "product_id": product_id,
        "customer_context_id": customer_context_id,
    }
    if status is not None:
        overrides["status"] = status

    foreign_values = {
        "organization": organization_id,
        "product": product_id,
    }
    if customer_context_id is not None:
        foreign_values["customer_context"] = customer_context_id

    return _create_row(
        db,
        Recommendation,
        foreign_values=foreign_values,
        **overrides,
    )


def _extract_org_id(org):
    if isinstance(org, dict):
        for key in ("organization_id", "org_id", "id"):
            if org.get(key):
                return UUID(str(org[key]))
        for key in ("organization", "org"):
            value = org.get(key)
            if isinstance(value, dict):
                for nested_key in ("id", "organization_id"):
                    if value.get(nested_key):
                        return UUID(str(value[nested_key]))
        headers = org.get("headers") or {}
        auth = headers.get("Authorization") or headers.get("authorization")
        if auth:
            token = auth.split()[-1]
            parts = token.split(".")
            if len(parts) >= 2:
                padded = parts[1] + "=" * (-len(parts[1]) % 4)
                payload = json.loads(base64.urlsafe_b64decode(padded).decode())
                for key in ("organization_id", "org_id", "org"):
                    if payload.get(key):
                        return UUID(str(payload[key]))
    raise AssertionError("Could not determine organization id from register_org fixture")


def _create_product(client, headers, prefix):
    slug = f"{prefix}-{uuid4().hex[:10]}"
    response = client.post(
        "/api/v1/products",
        json={"name": f"Product {slug}", "slug": slug},
        headers=headers,
    )
    assert response.status_code in (200, 201), response.text
    return UUID(response.json()["id"])


def test_list_recommendations_filters_by_customer_context(
    client, register_org, _db_session
):
    org = register_org()
    org_id = _extract_org_id(org)
    headers = org["headers"]
    product_id = _create_product(client, headers, "ctx-filter")

    context_a = _create_row(
        _db_session,
        CustomerContext,
        foreign_values={"organization": org_id},
        organization_id=org_id,
    )
    context_b = _create_row(
        _db_session,
        CustomerContext,
        foreign_values={"organization": org_id},
        organization_id=org_id,
    )

    recommendation_a = _create_recommendation(
        _db_session,
        organization_id=org_id,
        product_id=product_id,
        customer_context_id=context_a.id,
    )
    _create_recommendation(
        _db_session,
        organization_id=org_id,
        product_id=product_id,
        customer_context_id=context_b.id,
    )

    rows, total = list_recommendations(
        _db_session,
        organization_id=org_id,
        customer_context_id=context_a.id,
        product_id=None,
        status=None,
        sort=None,
        limit=50,
        offset=0,
    )

    assert total == 1
    assert [row.id for row in rows] == [recommendation_a.id]
    assert rows[0].customer_context_id == context_a.id


def test_list_recommendations_filters_by_product(client, register_org, _db_session):
    org = register_org()
    org_id = _extract_org_id(org)
    headers = org["headers"]
    product_a = _create_product(client, headers, "product-filter-a")
    product_b = _create_product(client, headers, "product-filter-b")

    recommendation_a = _create_recommendation(
        _db_session,
        organization_id=org_id,
        product_id=product_a,
        customer_context_id=None,
    )
    _create_recommendation(
        _db_session,
        organization_id=org_id,
        product_id=product_b,
        customer_context_id=None,
    )

    rows, total = list_recommendations(
        _db_session,
        organization_id=org_id,
        customer_context_id=None,
        product_id=product_a,
        status=None,
        sort=None,
        limit=50,
        offset=0,
    )

    assert total == 1
    assert [row.id for row in rows] == [recommendation_a.id]
    assert rows[0].product_id == product_a


def test_list_recommendations_filters_by_status(client, register_org, _db_session):
    org = register_org()
    org_id = _extract_org_id(org)
    headers = org["headers"]
    product_id = _create_product(client, headers, "status-filter")

    statuses = list(RecommendationStatus)
    assert len(statuses) >= 2
    status_a = statuses[0]
    status_b = statuses[1]

    recommendation_a = _create_recommendation(
        _db_session,
        organization_id=org_id,
        product_id=product_id,
        customer_context_id=None,
        status=status_a,
    )
    _create_recommendation(
        _db_session,
        organization_id=org_id,
        product_id=product_id,
        customer_context_id=None,
        status=status_b,
    )

    rows, total = list_recommendations(
        _db_session,
        organization_id=org_id,
        customer_context_id=None,
        product_id=None,
        status=status_a,
        sort=None,
        limit=50,
        offset=0,
    )

    assert total == 1
    assert [row.id for row in rows] == [recommendation_a.id]
    assert rows[0].status == status_a
