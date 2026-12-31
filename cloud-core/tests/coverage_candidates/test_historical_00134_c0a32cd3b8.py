from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.api.v1 import knowledge


@pytest.fixture
def endpoint_context():
    organization_id = uuid4()
    user_id = uuid4()
    return SimpleNamespace(
        db=object(),
        object_id=uuid4(),
        organization_id=organization_id,
        user_id=user_id,
        pagination=SimpleNamespace(limit=25, offset=50),
        current_user=SimpleNamespace(
            organization_id=organization_id,
            id=user_id,
        ),
    )


def test_list_sources_without_search_run_forwards_pagination(
    monkeypatch, endpoint_context
):
    expected = {"items": [{"id": str(uuid4())}], "total": 1}
    list_calls = []

    def unexpected_get_run(*args, **kwargs):
        pytest.fail("get_run must not be called without search_run_id")

    def list_update_sources(db, **kwargs):
        list_calls.append((db, kwargs))
        return expected

    monkeypatch.setattr(
        knowledge.knowledge_web_search_service,
        "get_run",
        unexpected_get_run,
    )
    monkeypatch.setattr(
        knowledge.knowledge_update_service,
        "list_update_sources",
        list_update_sources,
    )

    result = knowledge.list_sources_for_knowledge_update(
        object_id=endpoint_context.object_id,
        pagination=endpoint_context.pagination,
        search_run_id=None,
        current_user=endpoint_context.current_user,
        db=endpoint_context.db,
    )

    assert result is expected
    assert list_calls == [
        (
            endpoint_context.db,
            {
                "organization_id": endpoint_context.organization_id,
                "user_id": endpoint_context.user_id,
                "knowledge_object_id": endpoint_context.object_id,
                "limit": 25,
                "offset": 50,
                "search_run_id": None,
            },
        )
    ]


def test_list_sources_accepts_search_run_for_same_knowledge_object(
    monkeypatch, endpoint_context
):
    search_run_id = uuid4()
    expected = {"items": [], "total": 0}
    get_run_calls = []
    list_calls = []

    run = SimpleNamespace(knowledge_object_id=endpoint_context.object_id)

    def get_run(db, **kwargs):
        get_run_calls.append((db, kwargs))
        return run

    def list_update_sources(db, **kwargs):
        list_calls.append((db, kwargs))
        return expected

    monkeypatch.setattr(
        knowledge.knowledge_web_search_service,
        "get_run",
        get_run,
    )
    monkeypatch.setattr(
        knowledge.knowledge_update_service,
        "list_update_sources",
        list_update_sources,
    )

    result = knowledge.list_sources_for_knowledge_update(
        object_id=endpoint_context.object_id,
        pagination=endpoint_context.pagination,
        search_run_id=search_run_id,
        current_user=endpoint_context.current_user,
        db=endpoint_context.db,
    )

    assert result is expected
    assert get_run_calls == [
        (
            endpoint_context.db,
            {
                "run_id": search_run_id,
                "organization_id": endpoint_context.organization_id,
                "user_id": endpoint_context.user_id,
            },
        )
    ]
    assert list_calls == [
        (
            endpoint_context.db,
            {
                "organization_id": endpoint_context.organization_id,
                "user_id": endpoint_context.user_id,
                "knowledge_object_id": endpoint_context.object_id,
                "limit": 25,
                "offset": 50,
                "search_run_id": search_run_id,
            },
        )
    ]


def test_list_sources_rejects_search_run_for_another_knowledge_object(
    monkeypatch, endpoint_context
):
    search_run_id = uuid4()
    get_run_calls = []

    run = SimpleNamespace(knowledge_object_id=uuid4())

    def get_run(db, **kwargs):
        get_run_calls.append((db, kwargs))
        return run

    def unexpected_list_update_sources(*args, **kwargs):
        pytest.fail("list_update_sources must not run for mismatched search session")

    monkeypatch.setattr(
        knowledge.knowledge_web_search_service,
        "get_run",
        get_run,
    )
    monkeypatch.setattr(
        knowledge.knowledge_update_service,
        "list_update_sources",
        unexpected_list_update_sources,
    )

    with pytest.raises(HTTPException) as exc_info:
        knowledge.list_sources_for_knowledge_update(
            object_id=endpoint_context.object_id,
            pagination=endpoint_context.pagination,
            search_run_id=search_run_id,
            current_user=endpoint_context.current_user,
            db=endpoint_context.db,
        )

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Search session not found"
    assert get_run_calls == [
        (
            endpoint_context.db,
            {
                "run_id": search_run_id,
                "organization_id": endpoint_context.organization_id,
                "user_id": endpoint_context.user_id,
            },
        )
    ]
