"""Regression tests for visibility_service.list_observations filtering."""

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import inspect, select

from app.models.enums import SignalPresence, VisibilityPlatform
from app.models.product import Product
from app.models.query import Query
from app.models.visibility import VisibilityTest
from app.services import visibility_service


def _now():
    return datetime.now(timezone.utc)


def _column_value(column):
    ctype = column.type
    name = column.name.lower()
    enum_class = getattr(ctype, "enum_class", None)
    if enum_class is not None:
        members = list(enum_class)
        return members[0] if members else "unknown"
    type_name = ctype.__class__.__name__.upper()
    if "UUID" in type_name:
        return uuid.uuid4()
    if "BOOL" in type_name:
        return False
    if "INT" in type_name:
        return 1
    if "FLOAT" in type_name or "NUMERIC" in type_name or "DECIMAL" in type_name:
        return 1.0
    if "DATETIME" in type_name or "TIMESTAMP" in type_name:
        return _now()
    if "DATE" in type_name:
        return _now().date()
    if "JSON" in type_name:
        return {}
    token = f"v-{uuid.uuid4().hex[:10]}"
    if "email" in name:
        return f"{token}@example.test"
    if "url" in name or "domain" in name:
        return f"https://{token}.example.test"
    length = getattr(ctype, "length", None)
    if length and len(token) > length:
        return token[:length]
    return token


def _create_model(db_session, model, **overrides):
    mapper = inspect(model)
    columns = {column.key: column for column in mapper.columns}
    values = {key: value for key, value in overrides.items() if key in columns}
    for key, column in columns.items():
        if key in values:
            continue
        if column.primary_key:
            if column.default is None and column.server_default is None:
                values[key] = _column_value(column)
            continue
        if column.nullable or column.default is not None or column.server_default is not None:
            continue
        values[key] = _column_value(column)
    obj = model(**values)
    db_session.add(obj)
    db_session.flush()
    return obj


def _organization_id(org, client, db_session):
    for key in ("organization_id", "org_id"):
        if org.get(key):
            return uuid.UUID(str(org[key]))
    org_data = org.get("organization")
    if isinstance(org_data, dict) and org_data.get("id"):
        return uuid.UUID(str(org_data["id"]))
    if org_data is not None and getattr(org_data, "id", None):
        return uuid.UUID(str(org_data.id))

    prompt = f"seed-{uuid.uuid4().hex}"
    response = client.post(
        "/api/v1/visibility/observations",
        json={
            "platform": "chatgpt",
            "test_type": "brand_query",
            "prompt": prompt,
            "tested_at": _now().isoformat(),
        },
        headers=org["headers"],
    )
    assert response.status_code in (200, 201)
    seed = db_session.execute(
        select(VisibilityTest).where(VisibilityTest.prompt == prompt)
    ).scalar_one()
    organization_id = seed.organization_id
    db_session.delete(seed)
    db_session.flush()
    return organization_id


def _visibility_row(db_session, *, organization_id, platform, query_id, product_id, tested_at, prompt):
    return _create_model(
        db_session,
        VisibilityTest,
        organization_id=organization_id,
        platform=platform,
        query_id=query_id,
        product_id=product_id,
        test_type="brand_query",
        prompt=prompt,
        tested_at=tested_at,
        mentioned=SignalPresence.NOT_CHECKED,
        cited=SignalPresence.NOT_CHECKED,
        recommended=SignalPresence.NOT_CHECKED,
        product_present=SignalPresence.NOT_CHECKED,
        url_present=SignalPresence.NOT_CHECKED,
    )


@pytest.fixture
def observation_data(client, register_org, db_session):
    org_a = register_org()
    org_b = register_org()
    org_a_id = _organization_id(org_a, client, db_session)
    org_b_id = _organization_id(org_b, client, db_session)

    query_one = _create_model(db_session, Query, organization_id=org_a_id)
    query_two = _create_model(db_session, Query, organization_id=org_a_id)
    product_one = _create_model(
        db_session, Product, organization_id=org_a_id,
        name=f"product-{uuid.uuid4().hex[:8]}",
    )
    product_two = _create_model(
        db_session, Product, organization_id=org_a_id,
        name=f"product-{uuid.uuid4().hex[:8]}",
    )

    other_platform = next(
        platform for platform in VisibilityPlatform if platform != VisibilityPlatform.CHATGPT
    )
    now = _now()
    chatgpt = VisibilityPlatform.CHATGPT

    rows = {
        "chatgpt_q1_p1": _visibility_row(
            db_session,
            organization_id=org_a_id,
            platform=chatgpt,
            query_id=query_one.id,
            product_id=product_one.id,
            tested_at=now,
            prompt=f"prompt-{uuid.uuid4().hex}",
        ),
        "other_q2_p2": _visibility_row(
            db_session,
            organization_id=org_a_id,
            platform=other_platform,
            query_id=query_two.id,
            product_id=product_two.id,
            tested_at=now,
            prompt=f"prompt-{uuid.uuid4().hex}",
        ),
        "chatgpt_q1_p2": _visibility_row(
            db_session,
            organization_id=org_a_id,
            platform=chatgpt,
            query_id=query_one.id,
            product_id=product_two.id,
            tested_at=now,
            prompt=f"prompt-{uuid.uuid4().hex}",
        ),
        "other_org_chatgpt": _visibility_row(
            db_session,
            organization_id=org_b_id,
            platform=chatgpt,
            query_id=None,
            product_id=None,
            tested_at=now,
            prompt=f"prompt-{uuid.uuid4().hex}",
        ),
    }
    db_session.flush()
    return {
        "organization_id": org_a_id,
        "other_organization_id": org_b_id,
        "query_one_id": query_one.id,
        "query_two_id": query_two.id,
        "product_one_id": product_one.id,
        "product_two_id": product_two.id,
        "rows": rows,
        "chatgpt": chatgpt,
        "other_platform": other_platform,
    }


def test_list_observations_is_tenant_scoped_without_filters(observation_data, db_session):
    rows, total = visibility_service.list_observations(
        db_session,
        organization_id=observation_data["organization_id"],
        platform=None,
        query_id=None,
        product_id=None,
        limit=100,
        offset=0,
    )
    assert total == 3
    assert {row.id for row in rows} == {
        observation_data["rows"]["chatgpt_q1_p1"].id,
        observation_data["rows"]["other_q2_p2"].id,
        observation_data["rows"]["chatgpt_q1_p2"].id,
    }
    assert all(row.organization_id == observation_data["organization_id"] for row in rows)


def test_list_observations_filters_by_platform(observation_data, db_session):
    rows, total = visibility_service.list_observations(
        db_session,
        organization_id=observation_data["organization_id"],
        platform=observation_data["chatgpt"],
        query_id=None,
        product_id=None,
        limit=100,
        offset=0,
    )
    assert total == 2
    assert {row.id for row in rows} == {
        observation_data["rows"]["chatgpt_q1_p1"].id,
        observation_data["rows"]["chatgpt_q1_p2"].id,
    }
    assert all(row.platform == observation_data["chatgpt"] for row in rows)


def test_list_observations_filters_by_query_id(observation_data, db_session):
    rows, total = visibility_service.list_observations(
        db_session,
        organization_id=observation_data["organization_id"],
        platform=None,
        query_id=observation_data["query_one_id"],
        product_id=None,
        limit=100,
        offset=0,
    )
    assert total == 2
    assert {row.id for row in rows} == {
        observation_data["rows"]["chatgpt_q1_p1"].id,
        observation_data["rows"]["chatgpt_q1_p2"].id,
    }
    assert all(row.query_id == observation_data["query_one_id"] for row in rows)


def test_list_observations_filters_by_product_id(observation_data, db_session):
    rows, total = visibility_service.list_observations(
        db_session,
        organization_id=observation_data["organization_id"],
        platform=None,
        query_id=None,
        product_id=observation_data["product_one_id"],
        limit=100,
        offset=0,
    )
    assert total == 1
    assert [row.id for row in rows] == [observation_data["rows"]["chatgpt_q1_p1"].id]
    assert rows[0].product_id == observation_data["product_one_id"]


def test_list_observations_combines_filters_and_respects_pagination(observation_data, db_session):
    rows, total = visibility_service.list_observations(
        db_session,
        organization_id=observation_data["organization_id"],
        platform=observation_data["chatgpt"],
        query_id=observation_data["query_one_id"],
        product_id=observation_data["product_two_id"],
        limit=1,
        offset=0,
    )
    assert total == 1
    assert [row.id for row in rows] == [observation_data["rows"]["chatgpt_q1_p2"].id]
