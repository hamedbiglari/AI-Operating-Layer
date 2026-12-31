"""Regression coverage for workspace command filtering by knowledge object."""
from __future__ import annotations

import uuid

from app.models.workspace import WorkspaceCommand
from tests.test_v4_context_synthesis import _topic_with_claims


W = "/api/v1/workspace"


def test_list_commands_filters_by_knowledge_object_id(client, db_session, funded_register_org):
    org = funded_register_org()
    headers = org["headers"]

    knowledge, _ = _topic_with_claims(client, headers, db_session, n=1, contested=1)
    knowledge_id = knowledge["id"] if isinstance(knowledge, dict) else str(knowledge.id)

    associated = client.post(
        f"{W}/commands",
        headers=headers,
        json={"text": "Analyze evidence for the selected knowledge object"},
    )
    assert associated.status_code in (200, 201), associated.text
    associated_id = associated.json()["id"]

    unassociated = client.post(
        f"{W}/commands",
        headers=headers,
        json={"text": "Analyze unrelated workspace evidence"},
    )
    assert unassociated.status_code in (200, 201), unassociated.text
    unassociated_id = unassociated.json()["id"]
    assert associated_id != unassociated_id

    row = db_session.get(WorkspaceCommand, uuid.UUID(associated_id))
    assert row is not None
    row.knowledge_object_id = uuid.UUID(knowledge_id)
    db_session.flush()

    filtered = client.get(
        f"{W}/commands",
        headers=headers,
        params={"knowledge_object_id": knowledge_id},
    )
    assert filtered.status_code == 200, filtered.text
    body = filtered.json()
    assert body["total"] == 1
    assert [item["id"] for item in body["items"]] == [associated_id]

    unfiltered = client.get(f"{W}/commands", headers=headers)
    assert unfiltered.status_code == 200, unfiltered.text
    all_items = unfiltered.json()
    assert all_items["total"] == 2
    assert {item["id"] for item in all_items["items"]} == {associated_id, unassociated_id}
