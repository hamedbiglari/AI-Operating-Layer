"""
Integration tests for Relationships (graph edges), including the
polymorphic subject/object node resolution.
"""

from uuid import UUID

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.models.entity import Entity
from app.models.enums import GraphNodeType
from app.services.knowledge_graph_version_service import evidence_is_in_topic
from app.services.relationship_service import create_relationship


def _setup_two_entities(client: TestClient, headers: dict) -> dict:
    ko = client.post(
        "/api/v1/knowledge",
        json={"canonical_name": "Taranjabin", "object_type": "plant"},
        headers=headers,
    ).json()
    e1 = client.post(
        "/api/v1/entities",
        json={"knowledge_object_id": ko["id"], "entity_type": "plant", "canonical_name": "Taranjabin"},
        headers=headers,
    ).json()
    e2 = client.post(
        "/api/v1/entities",
        json={"knowledge_object_id": ko["id"], "entity_type": "compound", "canonical_name": "Mannitol"},
        headers=headers,
    ).json()
    return {"ko": ko, "e1": e1, "e2": e2}


def test_saved_graph_view_is_private_and_resolves_current_tenant_nodes(client: TestClient, register_org) -> None:
    owner = register_org()
    foreign = register_org()
    ctx = _setup_two_entities(client, owner["headers"])
    created = client.post("/api/v1/relationships/views", headers=owner["headers"], json={
        "name": "  Compounds  ", "query": "  Mannitol  ", "node_type": "entity",
    })
    assert created.status_code == 201, created.text
    view = created.json()
    assert (view["name"], view["query"]) == ("Compounds", "Mannitol")
    path = f"/api/v1/relationships/views/{view['id']}"
    result = client.get(path + "/nodes", headers=owner["headers"])
    assert result.status_code == 200, result.text
    assert result.json()["total"] == 1
    assert result.json()["items"][0]["node_id"] == ctx["e2"]["id"]
    assert client.get("/api/v1/relationships/views", headers=owner["headers"]).json()["total"] == 1
    assert client.get("/api/v1/relationships/views", headers=foreign["headers"]).json()["total"] == 0
    assert client.get(path + "/nodes", headers=foreign["headers"]).status_code == 404
    assert client.delete(path, headers=foreign["headers"]).status_code == 404
    assert client.delete(path, headers=owner["headers"]).status_code == 204
    assert client.get(path + "/nodes", headers=owner["headers"]).status_code == 404
    assert client.post("/api/v1/relationships/views", headers=owner["headers"],
                       json={"name": "  ", "query": "Mannitol"}).status_code == 422


def test_relationship_creation_rejects_self_reference(client, db_session, register_org):
    owner = register_org()
    nodes = _setup_two_entities(client, owner["headers"])
    route = "/api/v1/relationships"
    payload = {
        "subject_type": "entity", "subject_id": nodes["e1"]["id"],
        "object_type": "entity", "object_id": nodes["e1"]["id"], "predicate": "part_of",
    }
    rejected = client.post(route, headers=owner["headers"], json=payload)
    assert rejected.status_code == 422
    assert rejected.json()["error"]["message"] == "Request validation failed"
    with pytest.raises(HTTPException) as exc_info:
        create_relationship(
            db_session, organization_id=UUID(owner["organization"]["id"]),
            actor_user_id=UUID(owner["user"]["id"]),
            subject_type=GraphNodeType.ENTITY, subject_id=UUID(nodes["e1"]["id"]),
            predicate="part_of", object_type=GraphNodeType.ENTITY, object_id=UUID(nodes["e1"]["id"]),
            confidence=None, source_id=None,
        )
    assert exc_info.value.status_code == 422
    assert exc_info.value.detail == "Predicate 'part_of' cannot connect a node to itself."
    accepted = client.post(route, headers=owner["headers"], json={**payload, "object_id": nodes["e2"]["id"]})
    assert accepted.status_code == 201


def test_relationship_predicate_registry_exposes_governance_metadata(client: TestClient, register_org) -> None:
    org = register_org()
    response = client.get("/api/v1/relationships/predicates", headers=org["headers"])
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["registry_version"] == "1.0.0"
    items = payload["items"]
    ids = [item["id"] for item in items]
    assert ids == sorted(set(ids))

    part_of = next(item for item in items if item["id"] == "part_of")
    assert part_of["label"] == "Part of"
    assert part_of["directionality"] == "directed"
    assert part_of["creation_enabled"] is True
    assert {"subject_node_type": "entity", "object_node_type": "knowledge_object"} in part_of["allowed_endpoint_pairs"]
    assert "subject_and_object_types_must_match_an_allowed_endpoint_pair" in part_of["validation_rules"]

    related = next(item for item in items if item["id"] == "related_to")
    assert related["directionality"] == "symmetric"
    assert related["causal"] is False
    assert related["inference_allowed"] is False

    causes = next(item for item in items if item["id"] == "causes")
    assert causes["causal"] is True
    assert causes["creation_enabled"] is False
    assert causes["evidence_requirement"] == "verified_supporting_evidence_and_human_review"
    assert "human review" in causes["disabled_reason"].lower()
    assert client.get("/api/v1/relationships/predicates").status_code == 401


def test_relationship_writes_reject_unregistered_and_causal_predicates(client: TestClient, register_org) -> None:
    org = register_org()
    ctx = _setup_two_entities(client, org["headers"])
    base = {
        "subject_type": "entity", "subject_id": ctx["e1"]["id"],
        "object_type": "entity", "object_id": ctx["e2"]["id"],
    }

    unknown = client.post("/api/v1/relationships", headers=org["headers"], json={
        **base, "predicate": "model_invented_relation",
    })
    assert unknown.status_code == 422
    assert "is not registered" in unknown.text
    assert "/api/v1/relationships/predicates" in unknown.text

    causal = client.post("/api/v1/relationships", headers=org["headers"], json={
        **base, "predicate": "causes",
    })
    assert causal.status_code == 422
    assert "Causal relationships are disabled" in causal.text
    assert client.get("/api/v1/relationships", headers=org["headers"]).json()["total"] == 0


def test_relationship_registry_enforces_endpoint_pairs_and_reflexivity(client: TestClient, register_org) -> None:
    org = register_org()
    ctx = _setup_two_entities(client, org["headers"])
    incompatible = client.post("/api/v1/relationships", headers=org["headers"], json={
        "subject_type": "knowledge_object", "subject_id": ctx["ko"]["id"],
        "predicate": "contains", "object_type": "knowledge_object", "object_id": ctx["ko"]["id"],
    })
    assert incompatible.status_code == 422
    assert "does not allow knowledge_object -> knowledge_object" in incompatible.text

    reflexive = client.post("/api/v1/relationships", headers=org["headers"], json={
        "subject_type": "entity", "subject_id": ctx["e1"]["id"],
        "predicate": "different_from", "object_type": "entity", "object_id": ctx["e1"]["id"],
    })
    assert reflexive.status_code == 422
    assert "cannot connect a node to itself" in reflexive.text


def test_knowledge_relations_do_not_include_entity_with_same_uuid(client: TestClient, register_org, db_session) -> None:
    org = register_org()
    ctx = _setup_two_entities(client, org["headers"])
    shared_id = UUID(ctx["ko"]["id"])
    db_session.add(Entity(id=shared_id, organization_id=UUID(org["organization"]["id"]),
                          knowledge_object_id=shared_id, entity_type="compound", canonical_name="Distinct entity"))
    db_session.flush()
    edge = client.post("/api/v1/relationships", headers=org["headers"], json={
        "subject_type": "entity", "subject_id": str(shared_id), "predicate": "part_of",
        "object_type": "entity", "object_id": ctx["e2"]["id"],
    })
    assert edge.status_code == 201, edge.text
    reverse_edge = client.post("/api/v1/relationships", headers=org["headers"], json={
        "subject_type": "entity", "subject_id": ctx["e1"]["id"], "predicate": "contains",
        "object_type": "entity", "object_id": str(shared_id),
    })
    assert reverse_edge.status_code == 201, reverse_edge.text
    matching_edge = client.post("/api/v1/relationships", headers=org["headers"], json={
        "subject_type": "knowledge_object", "subject_id": str(shared_id), "predicate": "related_to",
        "object_type": "entity", "object_id": ctx["e2"]["id"],
    })
    assert matching_edge.status_code == 201, matching_edge.text
    relations = client.get(f"/api/v1/knowledge/{shared_id}/relations", headers=org["headers"])
    assert relations.status_code == 200
    assert relations.json()["total"] == 1
    assert [item["id"] for item in relations.json()["items"]] == [matching_edge.json()["id"]]


def test_create_entity_to_entity_relationship(client: TestClient, register_org) -> None:
    org = register_org()
    ctx = _setup_two_entities(client, org["headers"])

    response = client.post(
        "/api/v1/relationships",
        json={
            "subject_type": "entity",
            "subject_id": ctx["e1"]["id"],
            "predicate": "contains",
            "object_type": "entity",
            "object_id": ctx["e2"]["id"],
            "confidence": 0.85,
        },
        headers=org["headers"],
    )
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "active"
    assert body["subject_type"] == "entity"


def test_relationship_source_must_belong_to_same_organization(client: TestClient, register_org) -> None:
    owner = register_org()
    other = register_org()
    ctx = _setup_two_entities(client, owner["headers"])
    source = client.post("/api/v1/sources", headers=other["headers"], json={
        "source_type": "scientific_paper", "title": "Other tenant paper",
    })
    assert source.status_code == 201, source.text
    payload = {
        "subject_type": "entity", "subject_id": ctx["e1"]["id"], "predicate": "contains",
        "object_type": "entity", "object_id": ctx["e2"]["id"], "source_id": source.json()["id"],
    }
    forbidden = client.post("/api/v1/relationships", headers=owner["headers"], json=payload)
    assert forbidden.status_code == 404
    assert client.get("/api/v1/relationships", headers=owner["headers"]).json()["total"] == 0

    own_source = client.post("/api/v1/sources", headers=owner["headers"], json={
        "source_type": "scientific_paper", "title": "Owner paper",
    })
    assert own_source.status_code == 201, own_source.text
    payload["source_id"] = own_source.json()["id"]
    created = client.post("/api/v1/relationships", headers=owner["headers"], json=payload)
    assert created.status_code == 201, created.text
    assert created.json()["source_id"] == own_source.json()["id"]


def test_relationship_evidence_is_independent_and_tenant_scoped(client: TestClient, db_session, register_org) -> None:
    owner = register_org()
    other = register_org()
    ctx = _setup_two_entities(client, owner["headers"])
    edge_response = client.post("/api/v1/relationships", headers=owner["headers"], json={
        "subject_type": "entity", "subject_id": ctx["e1"]["id"], "predicate": "contains",
        "object_type": "entity", "object_id": ctx["e2"]["id"],
    })
    assert edge_response.status_code == 201, edge_response.text
    edge_id = edge_response.json()["id"]
    own_source = client.post("/api/v1/sources", headers=owner["headers"], json={
        "source_type": "scientific_paper", "title": "Owner study",
    }).json()
    other_source = client.post("/api/v1/sources", headers=other["headers"], json={
        "source_type": "scientific_paper", "title": "Other study",
    }).json()
    own_evidence = client.post("/api/v1/evidence", headers=owner["headers"], json={
        "source_id": own_source["id"], "summary": "Evidence about the relationship",
    }).json()
    other_evidence = client.post("/api/v1/evidence", headers=other["headers"], json={
        "source_id": other_source["id"], "summary": "Private finding",
    }).json()
    endpoint = f"/api/v1/relationships/{edge_id}/evidence"
    assert client.get(endpoint, headers=owner["headers"]).json()["total"] == 0
    cross = client.post(endpoint, headers=owner["headers"], json={
        "evidence_id": other_evidence["id"], "relation": "supports",
    })
    assert cross.status_code == 404
    assert client.get(endpoint, headers=other["headers"]).status_code == 404
    linked = client.post(endpoint, headers=owner["headers"], json={
        "evidence_id": own_evidence["id"], "relation": "contradicts", "notes": "Needs review",
    })
    assert linked.status_code == 201, linked.text
    assert linked.json()["relation"] == "contradicts"
    other_topic = _setup_two_entities(client, other["headers"])["ko"]["id"]
    evidence_id = UUID(own_evidence["id"])
    assert evidence_is_in_topic(db_session, evidence_id=evidence_id, knowledge_object_id=UUID(ctx["ko"]["id"]))
    assert not evidence_is_in_topic(db_session, evidence_id=evidence_id, knowledge_object_id=UUID(other_topic))
    assert client.post(endpoint, headers=owner["headers"], json={
        "evidence_id": own_evidence["id"], "relation": "supports",
    }).status_code == 409
    listed = client.get(endpoint, headers=owner["headers"])
    assert listed.status_code == 200
    assert listed.json()["total"] == 1
    assert listed.json()["items"][0]["evidence_id"] == own_evidence["id"]
    # The evidence record is still draft; linking it never promotes it to verified.
    assert client.get(f"/api/v1/evidence/{own_evidence['id']}", headers=owner["headers"]).json()["status"] == "draft"

    link_url = endpoint + "/" + linked.json()["id"]
    assert client.patch(link_url, headers=other["headers"], json={"relation": "supports"}).status_code == 404
    updated = client.patch(link_url, headers=owner["headers"], json={"relation": "mixed", "notes": None})
    assert updated.status_code == 200, updated.text
    assert updated.json()["relation"] == "mixed"
    assert updated.json()["notes"] is None
    assert client.get(endpoint, headers=owner["headers"]).json()["items"][0]["relation"] == "mixed"
    assert client.get(f"/api/v1/evidence/{own_evidence['id']}", headers=owner["headers"]).json()["status"] == "draft"
    assert client.delete(link_url, headers=other["headers"]).status_code == 404
    assert client.delete(endpoint + "/00000000-0000-0000-0000-000000000000",
                         headers=owner["headers"]).status_code == 404
    assert client.delete(link_url, headers=owner["headers"]).status_code == 204
    assert client.get(endpoint, headers=owner["headers"]).json()["total"] == 0
    assert client.get(f"/api/v1/evidence/{own_evidence['id']}", headers=owner["headers"]).json()["status"] == "draft"
    assert client.delete(link_url, headers=owner["headers"]).status_code == 404
    assert client.post(endpoint, headers=owner["headers"], json={
        "evidence_id": own_evidence["id"], "relation": "supports",
    }).status_code == 201


def test_create_entity_to_knowledge_object_relationship(client: TestClient, register_org) -> None:
    """Exercises the polymorphic node resolver with mixed node types."""
    org = register_org()
    ctx = _setup_two_entities(client, org["headers"])
    other_ko = client.post(
        "/api/v1/knowledge",
        json={"canonical_name": "Related Topic", "object_type": "topic"},
        headers=org["headers"],
    ).json()

    response = client.post(
        "/api/v1/relationships",
        json={
            "subject_type": "entity",
            "subject_id": ctx["e1"]["id"],
            "predicate": "related_to",
            "object_type": "knowledge_object",
            "object_id": other_ko["id"],
        },
        headers=org["headers"],
    )
    assert response.status_code == 201


def test_relationship_to_unknown_entity_returns_404(client: TestClient, register_org) -> None:
    org = register_org()
    ctx = _setup_two_entities(client, org["headers"])

    response = client.post(
        "/api/v1/relationships",
        json={
            "subject_type": "entity",
            "subject_id": ctx["e1"]["id"],
            "predicate": "contains",
            "object_type": "entity",
            "object_id": "00000000-0000-0000-0000-000000000000",
        },
        headers=org["headers"],
    )
    assert response.status_code == 404


def test_list_relationships_filtered_by_subject(client: TestClient, register_org) -> None:
    org = register_org()
    ctx = _setup_two_entities(client, org["headers"])
    client.post(
        "/api/v1/relationships",
        json={
            "subject_type": "entity", "subject_id": ctx["e1"]["id"], "predicate": "contains",
            "object_type": "entity", "object_id": ctx["e2"]["id"],
        },
        headers=org["headers"],
    )

    response = client.get(
        f"/api/v1/relationships?subject_id={ctx['e1']['id']}", headers=org["headers"]
    )
    assert response.status_code == 200
    assert len(response.json()["items"]) == 1


def test_knowledge_object_relations_endpoint_returns_edges_from_either_side(
    client: TestClient, register_org
) -> None:
    org = register_org()
    ctx = _setup_two_entities(client, org["headers"])
    client.post(
        "/api/v1/relationships",
        json={
            "subject_type": "entity", "subject_id": ctx["e1"]["id"], "predicate": "part_of",
            "object_type": "knowledge_object", "object_id": ctx["ko"]["id"],
        },
        headers=org["headers"],
    )

    response = client.get(
        f"/api/v1/knowledge/{ctx['ko']['id']}/relations", headers=org["headers"]
    )
    assert response.status_code == 200
    assert response.json()["total"] >= 1


def test_update_relationship_status(client: TestClient, register_org) -> None:
    org = register_org()
    ctx = _setup_two_entities(client, org["headers"])
    edge = client.post(
        "/api/v1/relationships",
        json={
            "subject_type": "entity", "subject_id": ctx["e1"]["id"], "predicate": "contains",
            "object_type": "entity", "object_id": ctx["e2"]["id"],
        },
        headers=org["headers"],
    ).json()

    response = client.patch(
        f"/api/v1/relationships/{edge['id']}",
        json={"status": "disputed"},
        headers=org["headers"],
    )
    assert response.status_code == 200
    assert response.json()["status"] == "disputed"

    created = client.post("/api/v1/users", headers=org["headers"], json={
        "email": "rel-status-viewer@example.dev", "name": "Read Only",
        "password": "supersecret123", "role": "viewer",
    })
    assert created.status_code == 201, created.text
    login = client.post("/api/v1/auth/login", data={
        "username": "rel-status-viewer@example.dev", "password": "supersecret123",
    })
    viewer = {"Authorization": f"Bearer {login.json()['access_token']}"}
    denied = client.patch(f"/api/v1/relationships/{edge['id']}", headers=viewer, json={"status": "deprecated"})
    assert denied.status_code == 403
    assert client.get(f"/api/v1/relationships/{edge['id']}", headers=org["headers"]).json()["status"] == "disputed"


def test_viewer_cannot_create_relationship(client: TestClient, register_org) -> None:
    org = register_org()
    ctx = _setup_two_entities(client, org["headers"])
    client.post(
        "/api/v1/users",
        json={
            "email": "rel-viewer@example.dev", "name": "Viewer",
            "password": "supersecret123", "role": "viewer",
        },
        headers=org["headers"],
    )
    login = client.post(
        "/api/v1/auth/login",
        data={"username": "rel-viewer@example.dev", "password": "supersecret123"},
    )
    viewer_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    response = client.post(
        "/api/v1/relationships",
        json={
            "subject_type": "entity", "subject_id": ctx["e1"]["id"], "predicate": "contains",
            "object_type": "entity", "object_id": ctx["e2"]["id"],
        },
        headers=viewer_headers,
    )
    assert response.status_code == 403


def test_bounded_knowledge_paths_include_typed_edges_and_evidence_counts(client: TestClient, register_org) -> None:
    org = register_org()
    ctx = _setup_two_entities(client, org["headers"])
    first = client.post("/api/v1/relationships", headers=org["headers"], json={
        "subject_type": "entity", "subject_id": ctx["e1"]["id"], "predicate": "contains",
        "object_type": "entity", "object_id": ctx["e2"]["id"], "confidence": 0.8,
    })
    second = client.post("/api/v1/relationships", headers=org["headers"], json={
        "subject_type": "entity", "subject_id": ctx["e2"]["id"], "predicate": "belongs_to",
        "object_type": "knowledge_object", "object_id": ctx["ko"]["id"],
    })
    assert first.status_code == second.status_code == 201
    source = client.post("/api/v1/sources", headers=org["headers"], json={
        "source_type": "scientific_paper", "title": "Path evidence",
    })
    assert source.status_code == 201, source.text
    evidence = client.post("/api/v1/evidence", headers=org["headers"], json={
        "source_id": source.json()["id"], "summary": "Evidence supporting one edge",
    })
    assert evidence.status_code == 201, evidence.text
    linked = client.post(f"/api/v1/relationships/{first.json()['id']}/evidence",
                         headers=org["headers"], json={
                             "evidence_id": evidence.json()["id"], "relation": "supports",
                         })
    assert linked.status_code == 201, linked.text

    endpoint = "/api/v1/relationships/paths"
    params = {
        "source_type": "entity", "source_id": ctx["e1"]["id"],
        "target_type": "knowledge_object", "target_id": ctx["ko"]["id"],
    }
    response = client.get(endpoint, params=params, headers=org["headers"])
    assert response.status_code == 200, response.text
    paths = response.json()
    assert len(paths) == 1
    path = paths[0]
    assert path["length"] == 2
    assert [node["node_type"] for node in path["nodes"]] == ["entity", "entity", "knowledge_object"]
    assert [step["predicate"] for step in path["steps"]] == ["contains", "belongs_to"]
    assert [step["traversal_direction"] for step in path["steps"]] == ["forward", "forward"]
    assert path["steps"][0]["source"] == {"node_type": "entity", "node_id": ctx["e1"]["id"]}
    assert path["steps"][0]["relationship_id"] == first.json()["id"]
    assert path["steps"][0]["evidence_count"] == 1
    assert path["steps"][0]["supporting_count"] == 1
    assert path["steps"][0]["opposing_count"] == 0
    assert path["steps"][1]["evidence_count"] == 0
    assert client.get(endpoint, params={**params, "max_depth": 1}, headers=org["headers"]).json() == []
    reverse_params = {
        "source_type": "knowledge_object", "source_id": ctx["ko"]["id"],
        "target_type": "entity", "target_id": ctx["e1"]["id"],
    }
    reverse = client.get(endpoint, params=reverse_params, headers=org["headers"])
    assert reverse.status_code == 200, reverse.text
    assert len(reverse.json()) == 1
    assert [step["traversal_direction"] for step in reverse.json()[0]["steps"]] == ["reverse", "reverse"]
    # Reverse navigation never flips the stored predicate endpoints.
    assert reverse.json()[0]["steps"][0]["source"] == {
        "node_type": "entity", "node_id": ctx["e2"]["id"],
    }


def test_knowledge_paths_are_tenant_scoped_and_bound_depth(client: TestClient, register_org) -> None:
    owner = register_org()
    other = register_org()
    ctx = _setup_two_entities(client, owner["headers"])
    params = {
        "source_type": "entity", "source_id": ctx["e1"]["id"],
        "target_type": "knowledge_object", "target_id": ctx["ko"]["id"],
    }
    assert client.get("/api/v1/relationships/paths", params=params, headers=other["headers"]).status_code == 404
    invalid = client.get("/api/v1/relationships/paths", params={**params, "max_depth": 6},
                         headers=owner["headers"])
    assert invalid.status_code == 422


def test_graph_node_search_is_tenant_scoped_typed_and_paged(client: TestClient, register_org) -> None:
    owner = register_org()
    other = register_org()
    ctx = _setup_two_entities(client, owner["headers"])
    alias_update = client.patch(f"/api/v1/entities/{ctx['e2']['id']}", headers=owner["headers"], json={
        "aliases": ["Sugar alcohol"],
    })
    assert alias_update.status_code == 200, alias_update.text
    other_ko = client.post("/api/v1/knowledge", headers=other["headers"], json={
        "canonical_name": "Mannitol", "object_type": "compound",
    })
    assert other_ko.status_code == 201, other_ko.text

    endpoint = "/api/v1/relationships/nodes/search"
    alias_matches = client.get(endpoint, params={"q": "sugar alcohol"}, headers=owner["headers"])
    assert alias_matches.status_code == 200, alias_matches.text
    assert alias_matches.json()["total"] == 1
    assert alias_matches.json()["items"][0] == {
        "node_type": "entity",
        "node_id": ctx["e2"]["id"],
        "canonical_name": "Mannitol",
        "subtype": "compound",
        "parent_knowledge_object_id": ctx["ko"]["id"],
        "language": "en",
    }
    longer = client.post("/api/v1/entities", headers=owner["headers"], json={
        "knowledge_object_id": ctx["ko"]["id"], "entity_type": "compound", "canonical_name": "Mannitol derivative",
    })
    assert longer.status_code == 201, longer.text
    ranked = client.get(endpoint, params={"q": "mannitol"}, headers=owner["headers"])
    assert ranked.status_code == 200, ranked.text
    assert [item["node_id"] for item in ranked.json()["items"]] == [ctx["e2"]["id"], longer.json()["id"]]
    roots = client.get(endpoint, params={"q": "Taranjabin", "node_type": "knowledge_object"},
                       headers=owner["headers"])
    assert roots.status_code == 200, roots.text
    assert [item["node_id"] for item in roots.json()["items"]] == [ctx["ko"]["id"]]
    typed_entities = client.get(endpoint, params={"q": "Taranjabin", "node_type": "entity"},
                                headers=owner["headers"])
    assert typed_entities.status_code == 200, typed_entities.text
    typed_entity_ids = [item["node_id"] for item in typed_entities.json()["items"]]
    assert typed_entities.json()["total"] >= len(typed_entity_ids)
    assert typed_entity_ids
    assert all(item["node_type"] == "entity" for item in typed_entities.json()["items"])
    assert ctx["e1"]["id"] in typed_entity_ids
    page = client.get(endpoint, params={"q": "a", "limit": 1, "offset": 1}, headers=owner["headers"])
    assert page.status_code == 200, page.text
    assert page.json()["limit"] == 1 and page.json()["offset"] == 1
    assert len(page.json()["items"]) <= 1
    assert page.json()["total"] == 4
    owner_mannitol = client.get(endpoint, params={"q": "Mannitol"}, headers=owner["headers"])
    assert owner_mannitol.status_code == 200, owner_mannitol.text
    assert [item["node_id"] for item in owner_mannitol.json()["items"]] == [
        ctx["e2"]["id"], longer.json()["id"],
    ]
    other_mannitol = client.get(endpoint, params={"q": "Mannitol"}, headers=other["headers"])
    assert other_mannitol.status_code == 200, other_mannitol.text
    assert other_mannitol.json()["total"] == 1
    assert [item["node_id"] for item in other_mannitol.json()["items"]] == [other_ko.json()["id"]]
    assert client.get(endpoint, params={"q": "%"}, headers=owner["headers"]).json()["total"] == 0
    assert client.get(endpoint, params={"q": "   "}, headers=owner["headers"]).status_code == 422
    assert client.get(endpoint, params={"q": "Mannitol"}).status_code == 401


def test_graph_neighborhood_is_bounded_typed_and_tenant_scoped(client: TestClient, register_org) -> None:
    owner = register_org()
    foreign = register_org()
    ctx = _setup_two_entities(client, owner["headers"])
    edges = []
    for target_type, target_id, predicate in (
        ("entity", ctx["e2"]["id"], "contains"),
        ("knowledge_object", ctx["ko"]["id"], "related_to"),
    ):
        response = client.post("/api/v1/relationships", headers=owner["headers"], json={
            "subject_type": "entity", "subject_id": ctx["e1"]["id"],
            "predicate": predicate, "object_type": target_type, "object_id": target_id,
        })
        assert response.status_code == 201, response.text
        edges.append(response.json())

    endpoint = f"/api/v1/relationships/nodes/entity/{ctx['e1']['id']}/neighborhood"
    first = client.get(endpoint, params={"limit": 1, "offset": 0}, headers=owner["headers"])
    second = client.get(endpoint, params={"limit": 1, "offset": 1}, headers=owner["headers"])
    assert first.status_code == second.status_code == 200
    assert first.json()["root"]["node_id"] == ctx["e1"]["id"]
    assert first.json()["root"]["node_type"] == "entity"
    assert first.json()["total"] == second.json()["total"] == 2
    assert len(first.json()["relationships"]) == len(second.json()["relationships"]) == 1
    assert first.json()["relationships"][0]["id"] != second.json()["relationships"][0]["id"]
    assert first.json()["relationships"][0]["organization_id"] == owner["organization"]["id"]
    assert all(node["node_id"] != ctx["e1"]["id"] for node in first.json()["nodes"])
    assert first.json()["nodes"][0]["node_type"] in {"entity", "knowledge_object"}
    foreign_lookup = client.get(
        f"/api/v1/relationships/nodes/entity/{ctx['e1']['id']}/neighborhood", headers=foreign["headers"]
    )
    assert foreign_lookup.status_code == 404
    assert client.get(endpoint).status_code == 401
    assert client.get(endpoint, params={"limit": 101}, headers=owner["headers"]).status_code == 422


def test_graph_audit_summary_counts_tenant_edges_and_provenance_without_scoring(client: TestClient, register_org) -> None:
    owner = register_org()
    other = register_org()
    ctx = _setup_two_entities(client, owner["headers"])
    edge = client.post("/api/v1/relationships", headers=owner["headers"], json={
        "subject_type": "entity", "subject_id": ctx["e1"]["id"], "predicate": "contains",
        "object_type": "entity", "object_id": ctx["e2"]["id"], "source_id": None,
    })
    assert edge.status_code == 201, edge.text
    assert client.patch(f"/api/v1/relationships/{edge.json()['id']}", headers=owner["headers"],
                        json={"status": "disputed"}).status_code == 200
    source = client.post("/api/v1/sources", headers=owner["headers"], json={
        "source_type": "scientific_paper", "title": "Audit summary source",
    }).json()
    second = client.post("/api/v1/relationships", headers=owner["headers"], json={
        "subject_type": "entity", "subject_id": ctx["e2"]["id"], "predicate": "part_of",
        "object_type": "knowledge_object", "object_id": ctx["ko"]["id"], "source_id": source["id"],
    })
    assert second.status_code == 201, second.text
    evidence = client.post("/api/v1/evidence", headers=owner["headers"], json={
        "source_id": source["id"], "summary": "A linked finding",
    }).json()
    linked = client.post(f"/api/v1/relationships/{second.json()['id']}/evidence",
                         headers=owner["headers"], json={"evidence_id": evidence["id"], "relation": "supports"})
    assert linked.status_code == 201, linked.text

    summary = client.get("/api/v1/relationships/audit/summary", headers=owner["headers"])
    assert summary.status_code == 200, summary.text
    assert summary.json() == {
        "total_relationships": 2, "recorded_relationships": 1, "disputed_relationships": 1,
        "superseded_relationships": 0, "without_source_reference": 1,
        "relationships_with_evidence": 1, "relationships_without_evidence": 1,
        "supporting_evidence_links": 1, "contradicting_evidence_links": 0,
        "mixed_evidence_links": 0, "neutral_evidence_links": 0,
    }
    foreign_summary = client.get("/api/v1/relationships/audit/summary", headers=other["headers"])
    assert foreign_summary.status_code == 200
    assert foreign_summary.json()["total_relationships"] == 0
    assert client.get("/api/v1/relationships/audit/summary").status_code == 401


# --- Regression tests for the Phase 2 review's MUST FIX #3 -----------------


def test_relations_endpoint_total_counts_self_loop_edge_exactly_once(
    client: TestClient, register_org
) -> None:
    """MUST FIX #3: the previous implementation computed
    `total = subject_total + object_total` from two separate queries,
    which double-counts an edge where the same Knowledge Object is both
    the subject AND the object. A single OR query must count it once."""
    org = register_org()
    ko = client.post(
        "/api/v1/knowledge",
        json={"canonical_name": "Self-Referential Topic", "object_type": "topic"},
        headers=org["headers"],
    ).json()
    other_ko = client.post(
        "/api/v1/knowledge",
        json={"canonical_name": "Other Topic", "object_type": "topic"},
        headers=org["headers"],
    ).json()
    entity = client.post(
        "/api/v1/entities",
        json={"knowledge_object_id": ko["id"], "entity_type": "topic", "canonical_name": "E"},
        headers=org["headers"],
    ).json()

    # A self-loop: `ko` is both endpoints of this edge, resolved via the
    # entity as subject and `ko` itself as object, then a second edge
    # with `ko` explicitly as subject and `other_ko` as object.
    client.post(
        "/api/v1/relationships",
        json={
            "subject_type": "knowledge_object", "subject_id": ko["id"], "predicate": "related_to",
            "object_type": "knowledge_object", "object_id": ko["id"],
        },
        headers=org["headers"],
    )
    client.post(
        "/api/v1/relationships",
        json={
            "subject_type": "knowledge_object", "subject_id": ko["id"], "predicate": "related_to",
            "object_type": "knowledge_object", "object_id": other_ko["id"],
        },
        headers=org["headers"],
    )
    client.post(
        "/api/v1/relationships",
        json={
            "subject_type": "entity", "subject_id": entity["id"], "predicate": "part_of",
            "object_type": "knowledge_object", "object_id": ko["id"],
        },
        headers=org["headers"],
    )

    response = client.get(f"/api/v1/knowledge/{ko['id']}/relations", headers=org["headers"])
    assert response.status_code == 200
    body = response.json()
    # Exactly 3 distinct edges touch `ko`: the self-loop (once, not
    # twice), the edge to other_ko, and the edge from entity.
    assert body["total"] == 3
    assert len(body["items"]) == 3
    ids = [item["id"] for item in body["items"]]
    assert len(ids) == len(set(ids))  # no duplicates


def test_relations_endpoint_pagination_applies_to_combined_set(
    client: TestClient, register_org
) -> None:
    """MUST FIX #3: limit/offset must apply to the true combined
    (subject-side + object-side) result set, not to each side
    independently before merging. With 5 total edges and limit=2, we
    must get exactly 2 items per page and be able to page through all 5
    without gaps or repeats."""
    org = register_org()
    ko = client.post(
        "/api/v1/knowledge",
        json={"canonical_name": "Hub", "object_type": "topic"},
        headers=org["headers"],
    ).json()
    entities = [
        client.post(
            "/api/v1/entities",
            json={"knowledge_object_id": ko["id"], "entity_type": "topic", "canonical_name": f"E{i}"},
            headers=org["headers"],
        ).json()
        for i in range(5)
    ]
    # 5 edges, each connecting a distinct entity to the hub KO — all
    # touch `ko` from the "object" side.
    for entity in entities:
        client.post(
            "/api/v1/relationships",
            json={
                "subject_type": "entity", "subject_id": entity["id"], "predicate": "part_of",
                "object_type": "knowledge_object", "object_id": ko["id"],
            },
            headers=org["headers"],
        )

    seen_ids: set[str] = set()
    for offset in (0, 2, 4):
        page = client.get(
            f"/api/v1/knowledge/{ko['id']}/relations?limit=2&offset={offset}",
            headers=org["headers"],
        ).json()
        assert page["total"] == 5
        seen_ids.update(item["id"] for item in page["items"])

    assert len(seen_ids) == 5  # every edge was reachable exactly once across pages


def test_relationship_review_requires_verified_human_reviewed_support_and_scopes_history(
    client: TestClient, register_org,
) -> None:
    owner = register_org()
    other = register_org()
    ctx = _setup_two_entities(client, owner["headers"])
    edge = client.post("/api/v1/relationships", headers=owner["headers"], json={
        "subject_type": "entity", "subject_id": ctx["e1"]["id"], "predicate": "contains",
        "object_type": "entity", "object_id": ctx["e2"]["id"],
    })
    assert edge.status_code == 201, edge.text
    relationship_id = edge.json()["id"]
    assert edge.json()["origin"] == "user_asserted"
    assert edge.json()["validation_status"] == "evidence_review_required"
    review_url = f"/api/v1/relationships/{relationship_id}/reviews"

    initial = client.get(review_url, headers=owner["headers"])
    assert initial.status_code == 200
    assert initial.json()["total"] == 0
    assert client.get(review_url, headers=other["headers"]).status_code == 404
    assert client.post(review_url, headers=owner["headers"], json={
        "to_status": "validated", "notes": "No evidence attached yet",
    }).status_code == 422

    source = client.post("/api/v1/sources", headers=owner["headers"], json={
        "source_type": "scientific_paper", "title": "Relationship review source",
    }).json()
    evidence = client.post("/api/v1/evidence", headers=owner["headers"], json={
        "source_id": source["id"], "summary": "A finding that may support the relationship",
    })
    assert evidence.status_code == 201, evidence.text
    evidence_id = evidence.json()["id"]
    link = client.post(f"/api/v1/relationships/{relationship_id}/evidence", headers=owner["headers"], json={
        "evidence_id": evidence_id, "relation": "supports",
    })
    assert link.status_code == 201, link.text
    # A supporting link is insufficient until the Evidence is itself reviewed.
    assert client.post(review_url, headers=owner["headers"], json={
        "to_status": "validated", "notes": "The linked evidence is still draft",
    }).status_code == 422
    reviewed = client.post(f"/api/v1/evidence/{evidence_id}/review", headers=owner["headers"], json={
        "status": "verified", "note": "Reviewed against the cited source",
    })
    assert reviewed.status_code == 200, reviewed.text
    assert reviewed.json()["human_reviewed"] is True
    assert client.post(review_url, headers=owner["headers"], json={
        "to_status": "validated", "notes": "   ",
    }).status_code == 422  # whitespace-only review notes normalize to missing
    validated = client.post(review_url, headers=owner["headers"], json={
        "to_status": "validated", "notes": "Verified supporting source reviewed",
    })
    assert validated.status_code == 201, validated.text
    assert validated.json()["from_status"] == "evidence_review_required"
    assert validated.json()["to_status"] == "validated"
    current = client.get(f"/api/v1/relationships/{relationship_id}", headers=owner["headers"]).json()
    assert current["origin"] == "user_asserted"  # review never rewrites origin
    assert current["validation_status"] == "validated"

    viewer = client.post("/api/v1/users", headers=owner["headers"], json={
        "email": "rel-review-viewer@example.dev", "name": "Read Only",
        "password": "supersecret123", "role": "viewer",
    })
    assert viewer.status_code == 201, viewer.text
    login = client.post("/api/v1/auth/login", data={
        "username": "rel-review-viewer@example.dev", "password": "supersecret123",
    })
    viewer_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    assert client.get(review_url, headers=viewer_headers).status_code == 404
    assert client.post(review_url, headers=viewer_headers, json={
        "to_status": "rejected", "notes": "Viewer cannot decide this",
    }).status_code == 403
    page = client.get(review_url + "?limit=1&offset=0", headers=owner["headers"])
    assert page.status_code == 200
    assert page.json()["total"] == 1 and len(page.json()["items"]) == 1


def test_reviewed_relationship_reopens_when_linked_evidence_or_link_changes(
    client: TestClient, register_org,
) -> None:
    owner = register_org()
    ctx = _setup_two_entities(client, owner["headers"])
    edge = client.post("/api/v1/relationships", headers=owner["headers"], json={
        "subject_type": "entity", "subject_id": ctx["e1"]["id"], "predicate": "contains",
        "object_type": "entity", "object_id": ctx["e2"]["id"],
    }).json()
    source = client.post("/api/v1/sources", headers=owner["headers"], json={
        "source_type": "scientific_paper", "title": "Evidence mutation source",
    }).json()
    evidence = client.post("/api/v1/evidence", headers=owner["headers"], json={
        "source_id": source["id"], "summary": "Original finding",
    }).json()
    link = client.post(f"/api/v1/relationships/{edge['id']}/evidence", headers=owner["headers"], json={
        "evidence_id": evidence["id"], "relation": "supports",
    }).json()
    reviewed = client.post(f"/api/v1/evidence/{evidence['id']}/review", headers=owner["headers"], json={
        "status": "verified", "note": "Source checked",
    })
    assert reviewed.status_code == 200, reviewed.text
    review_url = f"/api/v1/relationships/{edge['id']}/reviews"
    assert client.post(review_url, headers=owner["headers"], json={
        "to_status": "validated", "notes": "Initial validation",
    }).status_code == 201

    changed_evidence = client.patch(f"/api/v1/evidence/{evidence['id']}", headers=owner["headers"], json={
        "summary": "Corrected finding after source recheck",
    })
    assert changed_evidence.status_code == 200, changed_evidence.text
    current = client.get(f"/api/v1/relationships/{edge['id']}", headers=owner["headers"]).json()
    assert current["validation_status"] == "evidence_review_required"
    events = client.get(review_url + "?limit=25&offset=0", headers=owner["headers"]).json()
    assert events["total"] == 2
    assert events["items"][0]["from_status"] == "validated"
    assert events["items"][0]["to_status"] == "evidence_review_required"
    assert "content or provenance changed" in events["items"][0]["notes"]

    revalidated = client.post(review_url, headers=owner["headers"], json={
        "to_status": "validated", "notes": "Corrected finding rechecked",
    })
    assert revalidated.status_code == 201, revalidated.text
    changed_link = client.patch(
        f"/api/v1/relationships/{edge['id']}/evidence/{link['id']}",
        headers=owner["headers"], json={"relation": "contradicts"},
    )
    assert changed_link.status_code == 200, changed_link.text
    current = client.get(f"/api/v1/relationships/{edge['id']}", headers=owner["headers"]).json()
    assert current["validation_status"] == "evidence_review_required"
    history = client.get(review_url + "?limit=25&offset=0", headers=owner["headers"]).json()
    assert history["total"] == 4
    assert history["items"][0]["from_status"] == "validated"
    assert history["items"][0]["to_status"] == "evidence_review_required"
    assert "evidence link changed" in history["items"][0]["notes"]
