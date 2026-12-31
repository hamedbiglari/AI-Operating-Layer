from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import insert, select

from app.models.knowledge_web_search import KnowledgeWebSearchResult, KnowledgeWebSearchRun
from app.services import knowledge_restore_service as restore
from app.services import knowledge_web_search_service as search


def test_bulk_selection_crosses_page_boundaries(client, register_org, db_session):
    account = register_org()
    response = client.post("/api/v1/knowledge", headers=account["headers"],
                           json={"canonical_name": "زعفران", "object_type": "ingredient"})
    assert response.status_code == 201
    run = KnowledgeWebSearchRun(
        organization_id=UUID(account["organization"]["id"]), owner_user_id=UUID(account["user"]["id"]),
        knowledge_object_id=UUID(response.json()["id"]), mode="manual_update", result_count=1007,
    )
    db_session.add(run)
    db_session.flush()
    rows = []
    for position in range(1007, 0, -1):
        url = f"https://example.org/source/{position}"
        rows.append(dict(run_id=run.id, organization_id=run.organization_id, position=position,
                         url=url, normalized_url=url, url_hash=search.url_hash(url)))
    db_session.execute(insert(KnowledgeWebSearchResult), rows)
    for count in (100, 120, 1000, 1007, 100):
        result = search.set_selection(
            db_session, run=run, result_ids=[], selected=None,
            select_all=True if count == 1007 else None, select_top_n=None if count == 1007 else count,
        )
        assert result["selected_count"] == count and result["total"] == 1007
        assert len(result["items"]) == 1
        positions = db_session.scalars(select(KnowledgeWebSearchResult.position).where(
            KnowledgeWebSearchResult.run_id == run.id, KnowledgeWebSearchResult.selected.is_(True),
        ).order_by(KnowledgeWebSearchResult.position)).all()
        assert positions == list(range(1, count + 1))
    with pytest.raises(HTTPException) as exc:
        search.set_selection(db_session, run=run, result_ids=[uuid4()], selected=True, select_all=None)
    assert exc.value.status_code == 404
    tail = search.list_results(db_session, run=run, limit=100, offset=1000)
    assert len(tail["items"]) == 7 and tail["selected_count"] == 100

    search.set_selection(
        db_session, run=run, result_ids=[], selected=None,
        select_all=False, select_top_n=None,
    )
    manual_ids = db_session.scalars(select(KnowledgeWebSearchResult.id).where(
        KnowledgeWebSearchResult.run_id == run.id,
        KnowledgeWebSearchResult.position.in_([1, 501, 1007]),
    )).all()
    manual = search.set_selection(
        db_session, run=run, result_ids=manual_ids, selected=True,
        select_all=None, select_top_n=None,
    )
    assert manual["selected_count"] == 3
    selected_positions = db_session.scalars(select(KnowledgeWebSearchResult.position).where(
        KnowledgeWebSearchResult.run_id == run.id,
        KnowledgeWebSearchResult.selected.is_(True),
    ).order_by(KnowledgeWebSearchResult.position)).all()
    assert selected_positions == [1, 501, 1007]


def test_select_all_is_server_side_above_fifty_thousand(client, register_org, db_session):
    account = register_org()
    response = client.post("/api/v1/knowledge", headers=account["headers"],
                           json={"canonical_name": "کنجد", "object_type": "ingredient"})
    assert response.status_code == 201
    run = KnowledgeWebSearchRun(
        organization_id=UUID(account["organization"]["id"]), owner_user_id=UUID(account["user"]["id"]),
        knowledge_object_id=UUID(response.json()["id"]), mode="manual_update", result_count=50051,
    )
    db_session.add(run)
    db_session.flush()
    for start in range(0, 50051, 5000):
        rows = []
        for position in range(start, min(start + 5000, 50051)):
            url = f"https://example.org/large/{position}"
            rows.append(dict(run_id=run.id, organization_id=run.organization_id, position=position,
                             url=url, normalized_url=url, url_hash=search.url_hash(url)))
        db_session.execute(insert(KnowledgeWebSearchResult), rows)
    result = search.set_selection(
        db_session, run=run, result_ids=[], selected=None, select_all=True, select_top_n=None,
    )
    assert result["total"] == result["selected_count"] == 50051
    assert len(result["items"]) == 1


def test_history_reconstructs_first_prior_state_without_replaying_alias_events():
    revisions = [
        SimpleNamespace(version=1, changes=[
            dict(kind="entity", record_id="a", before=None, after={"name": "اول"}),
            dict(kind="entity_alias_event", record_id="alias"),
        ]),
        SimpleNamespace(version=3, changes=[
            dict(kind="entity", record_id="a", before={"name": "اول"}, after=None),
            dict(kind="claim", record_id="b", before={"value": 1}, after={"value": 2}),
        ]),
    ]
    assert restore._target_graph_state(revisions, 2) == {
        ("entity", "a"): {"name": "اول"}, ("claim", "b"): {"value": 1},
    }
    assert restore._target_graph_state(revisions, 3) == {
        ("entity", "a"): None, ("claim", "b"): {"value": 2},
    }
    revisions.append(SimpleNamespace(version=4, changes=[dict(kind="unknown")]))
    for target in (1, 4):
        with pytest.raises(HTTPException) as exc:
            restore._target_graph_state(revisions, target)
        assert exc.value.status_code == 409
