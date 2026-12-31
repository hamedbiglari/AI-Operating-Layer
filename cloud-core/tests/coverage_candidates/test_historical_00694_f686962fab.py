from types import SimpleNamespace
from uuid import uuid4



def test_list_knowledge_updates_returns_service_result_with_request_scope(
    monkeypatch, db_session
):
    from app.api.v1 import knowledge as knowledge_api
    from app.schemas.common import PaginationParams

    object_id = uuid4()
    organization_id = uuid4()
    user_id = uuid4()
    current_user = SimpleNamespace(
        organization_id=organization_id,
        id=user_id,
    )
    pagination = PaginationParams(limit=7, offset=11)
    expected = {
        "items": [{"id": str(uuid4())}],
        "total": 1,
        "limit": pagination.limit,
        "offset": pagination.offset,
    }
    captured = {}

    def fake_list_updates(db, **kwargs):
        captured["db"] = db
        captured.update(kwargs)
        return expected

    monkeypatch.setattr(
        knowledge_api.knowledge_update_service,
        "list_updates",
        fake_list_updates,
    )

    result = knowledge_api.list_knowledge_updates(
        object_id=object_id,
        pagination=pagination,
        current_user=current_user,
        db=db_session,
    )

    assert result is expected
    assert captured["db"] is db_session
    assert captured["organization_id"] == organization_id
    assert captured["user_id"] == user_id
    assert captured["knowledge_object_id"] == object_id
    assert captured["limit"] == pagination.limit
    assert captured["offset"] == pagination.offset
    assert set(captured) == {
        "db",
        "organization_id",
        "user_id",
        "knowledge_object_id",
        "limit",
        "offset",
    }
