import json
from uuid import UUID

from app.models.enums import IntentType
from app.models.intent import Intent
from app.models.query import Query
from app.services.query_service import list_queries


def _import_queries(client, headers: dict, texts: list[str]) -> list[dict]:
    response = client.post(
        "/api/v1/queries/import",
        data={"source": "manual", "rows_json": json.dumps([{"query": text} for text in texts])},
        headers=headers,
    )
    assert response.status_code in (200, 201), response.text
    return response.json()["items"]


def _add_intent(db_session, query: Query, intent_type: IntentType) -> None:
    values = {"query_id": query.id, "intent_type": intent_type}
    if "organization_id" in Intent.__table__.columns:
        values["organization_id"] = query.organization_id
    db_session.add(Intent(**values))


def test_list_queries_filters_by_intent_type(client, register_org, db_session) -> None:
    org = register_org()
    imported = _import_queries(
        client,
        org["headers"],
        ["قیمت ترنجبین اصل", "اصالت ترنجبین اصل"],
    )

    price_query = db_session.get(Query, UUID(imported[0]["query_id"]))
    authenticity_query = db_session.get(Query, UUID(imported[1]["query_id"]))
    assert price_query is not None
    assert authenticity_query is not None

    _add_intent(db_session, price_query, IntentType.PRICE)
    _add_intent(db_session, authenticity_query, IntentType.AUTHENTICITY)
    db_session.commit()

    rows, total = list_queries(
        db_session,
        organization_id=price_query.organization_id,
        status_filter=None,
        source=None,
        intent_type=IntentType.PRICE,
        sort=None,
        limit=10,
        offset=0,
    )

    assert total == 1
    assert [row.id for row in rows] == [price_query.id]
