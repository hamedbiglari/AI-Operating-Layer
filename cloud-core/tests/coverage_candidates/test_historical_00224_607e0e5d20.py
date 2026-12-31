from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from sqlalchemy import Enum as SAEnum, inspect

from app.models.enums import ActorType, SearchDemandSource
from app.models.query import Query
from app.models.search_demand_event import SearchDemandEvent
from app.services.search_demand_service import list_demand


def _org_id(org):
    return UUID(org["organization"]["id"])


def _unique_text():
    return f"demand-{uuid4().hex}"


def _value_for_column(column, key, org_id, query_id):
    if key == "organization_id":
        return org_id
    if key == "query_id" and query_id is not None:
        return query_id
    if key == "result_count":
        return 0
    if key == "occurred_at":
        return datetime.now(timezone.utc)
    if isinstance(column.type, SAEnum):
        enum_cls = getattr(column.type, "enum_class", None)
        if enum_cls is not None:
            return list(enum_cls)[0]
        return column.type.enums[0]
    type_name = column.type.__class__.__name__.lower()
    if "bool" in type_name:
        return False
    if "int" in type_name:
        return 0
    if "float" in type_name or "numeric" in type_name or "decimal" in type_name:
        return 0
    if "datetime" in type_name or "date" in type_name:
        return datetime.now(timezone.utc)
    if "json" in type_name:
        return {}
    if "uuid" in type_name:
        return uuid4()
    return _unique_text()


def _fill_required(model, values, *, org_id, query_id=None):
    for attr in inspect(model).column_attrs:
        key = attr.key
        if key in values:
            continue
        column = attr.columns[0]
        if column.primary_key:
            continue
        if column.nullable or column.default is not None or column.server_default is not None:
            continue
        values[key] = _value_for_column(column, key, org_id, query_id)


def _requires_column(model, key):
    for attr in inspect(model).column_attrs:
        if attr.key == key:
            column = attr.columns[0]
            return (
                not column.nullable
                and column.default is None
                and column.server_default is None
            )
    return False


def _create_query(db_session, org_id):
    values = {"organization_id": org_id}
    _fill_required(Query, values, org_id=org_id)
    query = Query(**values)
    db_session.add(query)
    db_session.flush()
    return query


def _make_event(
    db_session,
    org_id,
    *,
    actor_type,
    demand_source,
    result_count,
    occurred_at,
    query_cache,
):
    query_id = None
    if _requires_column(SearchDemandEvent, "query_id"):
        query = query_cache.get(org_id)
        if query is None:
            query = _create_query(db_session, org_id)
            query_cache[org_id] = query
        query_id = query.id

    values = {
        "organization_id": org_id,
        "event_key": _unique_text(),
        "actor_type": actor_type,
        "demand_source": demand_source,
        "result_count": result_count,
        "occurred_at": occurred_at,
    }
    _fill_required(SearchDemandEvent, values, org_id=org_id, query_id=query_id)
    event = SearchDemandEvent(**values)
    db_session.add(event)
    db_session.flush()
    return event


def test_list_demand_filters_by_actor_source_and_zero_results(db_session, register_org):
    org = register_org()
    other_org = register_org()
    org_id = _org_id(org)
    other_org_id = _org_id(other_org)

    actor_values = list(ActorType)
    source_values = list(SearchDemandSource)
    assert len(actor_values) >= 2
    assert len(source_values) >= 2
    actor_a, actor_b = actor_values[0], actor_values[1]
    source_a, source_b = source_values[0], source_values[1]

    base = datetime.now(timezone.utc)
    query_cache = {}
    matching = _make_event(
        db_session,
        org_id,
        actor_type=actor_a,
        demand_source=source_a,
        result_count=0,
        occurred_at=base,
        query_cache=query_cache,
    )
    _make_event(
        db_session,
        org_id,
        actor_type=actor_b,
        demand_source=source_a,
        result_count=0,
        occurred_at=base + timedelta(seconds=1),
        query_cache=query_cache,
    )
    _make_event(
        db_session,
        org_id,
        actor_type=actor_a,
        demand_source=source_b,
        result_count=0,
        occurred_at=base + timedelta(seconds=2),
        query_cache=query_cache,
    )
    _make_event(
        db_session,
        org_id,
        actor_type=actor_a,
        demand_source=source_a,
        result_count=5,
        occurred_at=base + timedelta(seconds=3),
        query_cache=query_cache,
    )
    _make_event(
        db_session,
        org_id,
        actor_type=actor_a,
        demand_source=source_a,
        result_count=None,
        occurred_at=base + timedelta(seconds=4),
        query_cache=query_cache,
    )
    _make_event(
        db_session,
        other_org_id,
        actor_type=actor_a,
        demand_source=source_a,
        result_count=0,
        occurred_at=base + timedelta(seconds=5),
        query_cache=query_cache,
    )

    rows, total = list_demand(
        db_session,
        organization_id=org_id,
        actor_type=actor_a,
        demand_source=source_a,
        zero_results_only=True,
    )

    assert total == 1
    assert [row.id for row in rows] == [matching.id]
    assert rows[0].organization_id == org_id
    assert rows[0].actor_type == actor_a
    assert rows[0].demand_source == source_a
    assert rows[0].result_count == 0


def test_list_demand_scopes_to_organization_and_applies_pagination(db_session, register_org):
    org = register_org()
    other_org = register_org()
    org_id = _org_id(org)
    other_org_id = _org_id(other_org)

    actor = list(ActorType)[0]
    source = list(SearchDemandSource)[0]
    base = datetime.now(timezone.utc)
    query_cache = {}
    events = []
    for index in range(3):
        events.append(
            _make_event(
                db_session,
                org_id,
                actor_type=actor,
                demand_source=source,
                result_count=index,
                occurred_at=base + timedelta(seconds=index),
                query_cache=query_cache,
            )
        )
    _make_event(
        db_session,
        other_org_id,
        actor_type=actor,
        demand_source=source,
        result_count=0,
        occurred_at=base + timedelta(seconds=10),
        query_cache=query_cache,
    )

    rows, total = list_demand(db_session, organization_id=org_id, limit=2, offset=1)

    assert total == 3
    assert len(rows) == 2
    assert {row.id for row in rows}.issubset({event.id for event in events})
    assert all(row.organization_id == org_id for row in rows)
