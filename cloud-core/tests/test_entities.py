"""
Integration tests for Entities.
"""

import json

from fastapi.testclient import TestClient


def _create_ko(client: TestClient, headers: dict, name: str = "Taranjabin") -> dict:
    response = client.post(
        "/api/v1/knowledge",
        json={"canonical_name": name, "object_type": "plant"},
        headers=headers,
    )
    assert response.status_code == 201
    return response.json()


def test_create_entity_under_knowledge_object(client: TestClient, register_org) -> None:
    org = register_org()
    ko = _create_ko(client, org["headers"])

    response = client.post(
        "/api/v1/entities",
        json={
            "knowledge_object_id": ko["id"],
            "entity_type": "plant",
            "canonical_name": "Taranjabin",
            "aliases": ["Persian Manna"],
            "external_ids": {"wikidata": "Q123456"},
            "language": "fa",
        },
        headers=org["headers"],
    )
    assert response.status_code == 201
    body = response.json()
    assert body["knowledge_object_id"] == ko["id"]
    assert body["aliases"] == ["Persian Manna"]
    assert body["external_ids"] == {"wikidata": "Q123456"}


def test_entity_names_and_aliases_are_unicode_normalized_and_deduplicated(client: TestClient, register_org) -> None:
    org = register_org()
    ko = _create_ko(client, org["headers"])
    response = client.post(
        "/api/v1/entities",
        json={
            "knowledge_object_id": ko["id"],
            "entity_type": "plant",
            "canonical_name": "  Cafe\u0301  ",
            "aliases": ["Café", "  Nettle  ", "nettle", "   "],
        },
        headers=org["headers"],
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["canonical_name"] == "Café"
    assert body["aliases"] == ["Nettle"]

    updated = client.patch(
        f"/api/v1/entities/{body['id']}",
        json={"canonical_name": "New Name", "aliases": [" new name ", "Alt", "alt"]},
        headers=org["headers"],
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["aliases"] == ["Alt"]


def test_alias_history_preserves_editor_and_merge_provenance(client: TestClient, register_org) -> None:
    org = register_org()
    headers = org["headers"]
    ko = _create_ko(client, headers)
    target = client.post("/api/v1/entities", headers=headers, json={
        "knowledge_object_id": ko["id"], "entity_type": "plant", "canonical_name": "Current name",
    }).json()
    source = client.post("/api/v1/entities", headers=headers, json={
        "knowledge_object_id": ko["id"], "entity_type": "plant", "canonical_name": "Legacy name",
        "aliases": ["Old alias"],
    }).json()

    edited = client.patch(f"/api/v1/entities/{source['id']}", headers=headers,
                          json={"aliases": ["Replacement alias"]})
    assert edited.status_code == 200, edited.text
    history = client.get(f"/api/v1/entities/{source['id']}/alias-history", headers=headers).json()["items"]
    assert {(event["event_type"], event["alias_label"], event["origin"]) for event in history} >= {
        ("added", "Old alias", "editor"),
        ("removed", "Old alias", "editor"),
        ("added", "Replacement alias", "editor"),
    }

    preview = client.get(f"/api/v1/entities/{source['id']}/merge-preview", headers=headers,
                         params={"target_entity_id": target["id"]})
    assert preview.status_code == 200 and preview.json()["mergeable"] is True
    merge = client.post(f"/api/v1/entities/{source['id']}/merge", headers=headers, json={
        "target_entity_id": target["id"], "preview_token": preview.json()["preview_token"],
        "confirm_merge": True, "notes": "Reviewed as the same Entity.",
    })
    assert merge.status_code == 201, merge.text
    target_history = client.get(f"/api/v1/entities/{target['id']}/alias-history", headers=headers).json()["items"]
    inherited = next(event for event in target_history
                     if event["event_type"] == "inherited" and event["alias_label"] == "Replacement alias")
    assert inherited["origin"] == "entity_merge"
    assert inherited["source_entity_id"] == source["id"]
    assert inherited["merge_event_id"] == merge.json()["id"]


def test_create_entity_under_nonexistent_knowledge_object_returns_404(
    client: TestClient, register_org
) -> None:
    org = register_org()
    response = client.post(
        "/api/v1/entities",
        json={
            "knowledge_object_id": "00000000-0000-0000-0000-000000000000",
            "entity_type": "plant",
            "canonical_name": "Ghost",
        },
        headers=org["headers"],
    )
    assert response.status_code == 404


def test_list_entities_filtered_by_knowledge_object(client: TestClient, register_org) -> None:
    org = register_org()
    ko_a = _create_ko(client, org["headers"], "Object A")
    ko_b = _create_ko(client, org["headers"], "Object B")

    client.post(
        "/api/v1/entities",
        json={"knowledge_object_id": ko_a["id"], "entity_type": "plant", "canonical_name": "Entity A"},
        headers=org["headers"],
    )
    client.post(
        "/api/v1/entities",
        json={"knowledge_object_id": ko_b["id"], "entity_type": "plant", "canonical_name": "Entity B"},
        headers=org["headers"],
    )

    response = client.get(
        f"/api/v1/entities?knowledge_object_id={ko_a['id']}", headers=org["headers"]
    )
    names = [item["canonical_name"] for item in response.json()["items"]]
    assert names == ["Entity A"]

    via_nested_route = client.get(
        f"/api/v1/knowledge/{ko_a['id']}/entities", headers=org["headers"]
    )
    assert [i["canonical_name"] for i in via_nested_route.json()["items"]] == ["Entity A"]


def test_update_entity(client: TestClient, register_org) -> None:
    org = register_org()
    ko = _create_ko(client, org["headers"])
    entity = client.post(
        "/api/v1/entities",
        json={"knowledge_object_id": ko["id"], "entity_type": "plant", "canonical_name": "Old Name"},
        headers=org["headers"],
    ).json()

    response = client.patch(
        f"/api/v1/entities/{entity['id']}",
        json={"canonical_name": "New Name", "aliases": ["alt1"]},
        headers=org["headers"],
    )
    assert response.status_code == 200
    body = response.json()
    assert body["canonical_name"] == "New Name"
    assert body["aliases"] == ["alt1"]


def test_viewer_cannot_create_entity(client: TestClient, register_org) -> None:
    org = register_org()
    ko = _create_ko(client, org["headers"])
    client.post(
        "/api/v1/users",
        json={
            "email": "entity-viewer@example.dev",
            "name": "Viewer",
            "password": "supersecret123",
            "role": "viewer",
        },
        headers=org["headers"],
    )
    login = client.post(
        "/api/v1/auth/login",
        data={"username": "entity-viewer@example.dev", "password": "supersecret123"},
    )
    viewer_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    response = client.post(
        "/api/v1/entities",
        json={"knowledge_object_id": ko["id"], "entity_type": "plant", "canonical_name": "Nope"},
        headers=viewer_headers,
    )
    assert response.status_code == 403


def test_get_unknown_entity_returns_404(client: TestClient, register_org) -> None:
    org = register_org()
    response = client.get(
        "/api/v1/entities/00000000-0000-0000-0000-000000000000", headers=org["headers"]
    )
    assert response.status_code == 404


def test_entity_merge_preview_blocks_external_identifier_conflicts(client: TestClient, register_org) -> None:
    org = register_org()
    ko = _create_ko(client, org["headers"])
    source = client.post("/api/v1/entities", headers=org["headers"], json={
        "knowledge_object_id": ko["id"], "entity_type": "plant", "canonical_name": "Old label",
        "external_ids": {"wikidata": "Q-OLD"},
    }).json()
    target = client.post("/api/v1/entities", headers=org["headers"], json={
        "knowledge_object_id": ko["id"], "entity_type": "plant", "canonical_name": "Current label",
        "external_ids": {"wikidata": "Q-CURRENT"},
    }).json()

    preview = client.get(
        f"/api/v1/entities/{source['id']}/merge-preview",
        params={"target_entity_id": target["id"]}, headers=org["headers"],
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["mergeable"] is False
    assert body["blocking_conflicts"] == [{
        "kind": "external_id_conflict", "namespace": "wikidata",
        "source_value": "Q-OLD", "target_value": "Q-CURRENT",
    }]

    merge = client.post(f"/api/v1/entities/{source['id']}/merge", headers=org["headers"], json={
        "target_entity_id": target["id"], "preview_token": body["preview_token"],
        "confirm_merge": True, "notes": "The conflicting identifiers need human resolution first.",
    })
    assert merge.status_code == 409
    assert client.get(f"/api/v1/entities/{source['id']}", headers=org["headers"]).status_code == 200


def test_approved_entity_merge_preserves_graph_references_and_resolves_immutable_intents(
    client: TestClient, register_org,
) -> None:
    org = register_org()
    headers = org["headers"]
    ko = _create_ko(client, headers)

    def make_entity(name: str, kind: str, aliases: list[str] | None = None) -> dict:
        response = client.post("/api/v1/entities", headers=headers, json={
            "knowledge_object_id": ko["id"], "entity_type": kind, "canonical_name": name,
            "aliases": aliases or [],
        })
        assert response.status_code == 201, response.text
        return response.json()

    source = make_entity("Old Taranjabin label", "plant", ["Legacy Taranjabin"])
    target = make_entity("Taranjabin", "plant", ["Preferred label"])
    compound = make_entity("Mannitol", "compound")
    claim_response = client.post("/api/v1/claims", headers=headers, json={
        "knowledge_object_id": ko["id"], "subject_entity_id": source["id"],
        "predicate": "contains", "object_entity_id": compound["id"],
    })
    assert claim_response.status_code == 201, claim_response.text
    claim_id = claim_response.json()["id"]
    old_edge = client.get("/api/v1/relationships", headers=headers, params={"source_claim_id": claim_id})
    assert old_edge.status_code == 200 and old_edge.json()["total"] == 1
    edge_id = old_edge.json()["items"][0]["id"]

    evidence_source = client.post("/api/v1/sources", headers=headers, json={
        "source_type": "scientific_paper", "title": "Merge provenance source",
    }).json()
    evidence = client.post("/api/v1/evidence", headers=headers, json={
        "source_id": evidence_source["id"], "summary": "Evidence retained through the Entity merge.",
    })
    assert evidence.status_code == 201, evidence.text
    evidence_link = client.post("/api/v1/claim-evidence", headers=headers, json={
        "claim_id": claim_id, "evidence_id": evidence.json()["id"], "relation": "supports",
    })
    assert evidence_link.status_code == 201, evidence_link.text

    group_response = client.post("/api/v1/query-groups", headers=headers, json={
        "name": "Taranjabin prices", "primary_intent": "price", "target_entity_id": source["id"],
    })
    assert group_response.status_code == 201, group_response.text
    group_id = group_response.json()["id"]

    imported = client.post("/api/v1/queries/import", headers=headers, data={
        "source": "manual", "rows_json": json.dumps([{"query": "price of old Taranjabin label"}]),
    })
    assert imported.status_code == 201, imported.text
    query_id = imported.json()["items"][0]["query_id"]
    intent = client.post(f"/api/v1/queries/{query_id}/intents", headers=headers, json={
        "intent_type": "price", "entity_id": source["id"], "is_primary": True,
        "reason": "The query names the old Entity label.",
    })
    assert intent.status_code == 201, intent.text

    preview_path = f"/api/v1/entities/{source['id']}/merge-preview"
    preview = client.get(preview_path, headers=headers, params={"target_entity_id": target["id"]})
    assert preview.status_code == 200, preview.text
    assert preview.json()["mergeable"] is True
    assert preview.json()["impact"]["claims_subject"] == 1
    assert preview.json()["impact"]["claim_evidence_links_preserved"] == 1
    assert preview.json()["impact"]["query_groups_retargeted"] == 1
    assert preview.json()["impact"]["immutable_intents_redirected_at_read_time"] == 1

    changed_target = client.patch(f"/api/v1/entities/{target['id']}", headers=headers, json={
        "aliases": ["Preferred label", "Fresh label"],
    })
    assert changed_target.status_code == 200, changed_target.text
    stale_merge = client.post(f"/api/v1/entities/{source['id']}/merge", headers=headers, json={
        "target_entity_id": target["id"], "preview_token": preview.json()["preview_token"],
        "confirm_merge": True, "notes": "A stale preview must not authorize changed data.",
    })
    assert stale_merge.status_code == 409

    current_preview = client.get(preview_path, headers=headers, params={"target_entity_id": target["id"]})
    assert current_preview.status_code == 200 and current_preview.json()["mergeable"] is True
    merged = client.post(f"/api/v1/entities/{source['id']}/merge", headers=headers, json={
        "target_entity_id": target["id"], "preview_token": current_preview.json()["preview_token"],
        "confirm_merge": True, "notes": "Reviewed duplicate labels and consolidated the Entity.",
    })
    assert merged.status_code == 201, merged.text
    assert merged.json()["source_entity_id"] == source["id"]
    assert merged.json()["target_entity_id"] == target["id"]
    assert merged.json()["source_snapshot"]["canonical_name"] == source["canonical_name"]

    redirected = client.get(f"/api/v1/entities/{source['id']}", headers=headers)
    assert redirected.status_code == 409
    assert redirected.json()["error"]["reason"] == "entity_merged"
    assert redirected.json()["error"]["merged_into_entity_id"] == target["id"]
    target_after = client.get(f"/api/v1/entities/{target['id']}", headers=headers).json()
    assert "Old Taranjabin label" in target_after["aliases"]
    assert "Legacy Taranjabin" in target_after["aliases"]

    current_claim = client.get(f"/api/v1/claims/{claim_id}", headers=headers)
    assert current_claim.status_code == 200
    assert current_claim.json()["subject_entity_id"] == target["id"]
    current_edges = client.get("/api/v1/relationships", headers=headers, params={"source_claim_id": claim_id})
    assert current_edges.status_code == 200 and current_edges.json()["total"] == 1
    assert current_edges.json()["items"][0]["id"] == edge_id
    assert current_edges.json()["items"][0]["subject_id"] == target["id"]
    retained_links = client.get("/api/v1/claim-evidence", headers=headers, params={"claim_id": claim_id})
    assert retained_links.status_code == 200 and retained_links.json()["total"] == 1

    current_group = client.get(f"/api/v1/query-groups/{group_id}", headers=headers)
    assert current_group.status_code == 200
    assert current_group.json()["target_entity_id"] == target["id"]
    current_intents = client.get(f"/api/v1/queries/{query_id}/intents", headers=headers)
    assert current_intents.status_code == 200
    assert current_intents.json()["items"][0]["entity_id"] == source["id"]
    assert current_intents.json()["items"][0]["resolved_entity_id"] == target["id"]
    history = client.get(f"/api/v1/entities/{source['id']}/merge-history", headers=headers)
    assert history.status_code == 200 and history.json()["total"] == 1
