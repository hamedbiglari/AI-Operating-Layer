from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from app.api.v1 import knowledge as knowledge_api


@pytest.fixture
def share_scope():
    return SimpleNamespace(
        organization_id=uuid4(),
        user_id=uuid4(),
        knowledge_object_id=uuid4(),
        db=MagicMock(),
    )


def test_list_knowledge_shares_returns_owned_shares_for_current_scope(
    monkeypatch, share_scope
):
    expected = [
        {
            "id": str(uuid4()),
            "knowledge_object_id": str(share_scope.knowledge_object_id),
            "recipient_user_id": str(uuid4()),
            "permission": "read",
        }
    ]
    list_owned_shares = MagicMock(return_value=expected)
    monkeypatch.setattr(
        knowledge_api.knowledge_sharing_service,
        "list_owned_shares",
        list_owned_shares,
    )
    current_user = SimpleNamespace(
        organization_id=share_scope.organization_id,
        id=share_scope.user_id,
    )

    result = knowledge_api.list_knowledge_shares(
        object_id=share_scope.knowledge_object_id,
        current_user=current_user,
        db=share_scope.db,
    )

    assert result is expected
    list_owned_shares.assert_called_once_with(
        share_scope.db,
        organization_id=share_scope.organization_id,
        user_id=share_scope.user_id,
        knowledge_object_id=share_scope.knowledge_object_id,
    )
    share_scope.db.commit.assert_not_called()
    share_scope.db.rollback.assert_not_called()
