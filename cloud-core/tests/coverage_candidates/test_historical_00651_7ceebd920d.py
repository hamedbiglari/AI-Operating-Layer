"""Regression tests for updating research query set keyword_ids."""
import uuid

from fastapi.testclient import TestClient

from app.models.research_planning import ResearchQuerySet
from tests.test_federated_research import _ko

QS = "/api/v1/research/query-sets"


def _stored_keyword_ids(db_session, set_id: str):
    db_session.expire_all()
    row = db_session.get(ResearchQuerySet, uuid.UUID(set_id))
    assert row is not None
    return row.keyword_ids


def test_update_set_persists_replaced_and_cleared_keyword_ids(
    client: TestClient, register_org, db_session,
) -> None:
    org = register_org()
    ko, kw = _ko(client, org)
    taranjabin_id = kw["Taranjabin"]["id"]
    laxative_id = kw["laxative"]["id"]

    created = client.post(
        QS,
        headers=org["headers"],
        json={
            "knowledge_object_id": ko["id"],
            "name": f"Keyword update {uuid.uuid4().hex[:8]}",
            "keyword_ids": [taranjabin_id, laxative_id],
            "mode": "agent",
        },
    )
    assert created.status_code == 201, created.text
    set_id = created.json()["id"]
    assert created.json()["keyword_ids"] == [taranjabin_id, laxative_id]

    replaced = client.patch(
        f"{QS}/{set_id}",
        headers=org["headers"],
        json={"keyword_ids": [laxative_id]},
    )
    assert replaced.status_code == 200, replaced.text
    assert replaced.json()["keyword_ids"] == [laxative_id]
    assert _stored_keyword_ids(db_session, set_id) == [laxative_id]

    cleared = client.patch(
        f"{QS}/{set_id}",
        headers=org["headers"],
        json={"keyword_ids": []},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["keyword_ids"] == []
    assert _stored_keyword_ids(db_session, set_id) is None
