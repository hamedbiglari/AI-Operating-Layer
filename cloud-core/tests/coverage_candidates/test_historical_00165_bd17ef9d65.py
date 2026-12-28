from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from app.models.knowledge_graph_version import KnowledgeGraphVersion
from app.services.knowledge_graph_version_service import compare_versions
from tests.test_knowledge_schema import _topic


def _add_version(session, organization_id, knowledge_object_id, version, changes):
    session.add(KnowledgeGraphVersion(
        organization_id=organization_id, knowledge_object_id=knowledge_object_id,
        version=version, changes=changes, change_summary=f"Editing session {version}",
    ))


@pytest.mark.parametrize(
    "params",
    [
        {"from_version": -1, "to_version": 0},
        {"from_version": 0, "to_version": -1},
        {"from_version": 2, "to_version": 1},
    ],
)
def test_compare_versions_endpoint_rejects_invalid_ranges(client, register_org, params):
    org = register_org()
    ko = client.post(
        "/api/v1/knowledge",
        headers=org["headers"],
        json={"canonical_name": "Version comparison topic", "object_type": "plant"},
    ).json()

    response = client.get(
        f"/api/v1/knowledge/{ko['id']}/graph-versions/compare",
        headers=org["headers"],
        params=params,
    )

    assert response.status_code == 422


def test_compare_versions_rejects_invalid_ranges(db_session):
    organization_id = uuid4()
    knowledge_object_id = uuid4()

    for from_version, to_version in [(-1, 0), (0, -1), (2, 1)]:
        with pytest.raises(HTTPException) as exc:
            compare_versions(
                db_session,
                organization_id=organization_id,
                knowledge_object_id=knowledge_object_id,
                from_version=from_version,
                to_version=to_version,
            )

        assert exc.value.status_code == 422
        assert "non-negative" in exc.value.detail
        assert "from_version <= to_version" in exc.value.detail


def test_compare_versions_returns_404_when_to_version_exceeds_latest(db_session):
    organization_id = uuid4()
    knowledge_object_id = uuid4()

    with pytest.raises(HTTPException) as exc:
        compare_versions(
            db_session,
            organization_id=organization_id,
            knowledge_object_id=knowledge_object_id,
            from_version=0,
            to_version=1,
        )

    assert exc.value.status_code == 404
    assert exc.value.detail == "Graph version not found"


def test_compare_versions_reduces_repeated_changes_and_omits_noops(db_session, client, register_org):
    org = register_org()
    organization_id = UUID(org["organization"]["id"])
    knowledge_object_id = UUID(_topic(client, org, "Graph revisions")["id"])

    _add_version(
        db_session,
        organization_id,
        knowledge_object_id,
        1,
        [
            {"kind": "entity", "record_id": "e1", "before": None, "after": {"name": "A"}},
            {"kind": "entity", "record_id": "e2", "before": {"name": "X"}, "after": {"name": "Y"}},
            {"kind": "claim", "record_id": "c1", "before": {"status": "candidate"}, "after": {"status": "candidate"}},
        ],
    )
    _add_version(
        db_session,
        organization_id,
        knowledge_object_id,
        2,
        [
            {"kind": "entity", "record_id": "e1", "before": {"name": "A"}, "after": {"name": "B"}},
            {"kind": "entity", "record_id": "e2", "before": {"name": "Y"}, "after": {"name": "X"}},
            {
                "kind": "relationship",
                "record_id": "r1",
                "before": {"status": "candidate", "validation_status": "candidate"},
                "after": {"status": "approved", "validation_status": "evidence_review_required"},
            },
        ],
    )
    db_session.commit()

    result = compare_versions(
        db_session,
        organization_id=organization_id,
        knowledge_object_id=knowledge_object_id,
        from_version=0,
        to_version=2,
    )

    assert result["knowledge_object_id"] == str(knowledge_object_id)
    assert result["from_version"] == 0
    assert result["to_version"] == 2
    assert [(item["kind"], item["record_id"]) for item in result["changes"]] == [
        ("entity", "e1"),
        ("relationship", "r1"),
    ]

    entity = result["changes"][0]
    assert entity["before"] is None
    assert entity["after"] == {"name": "B"}
    assert entity["operation"] == "created"

    relationship = result["changes"][1]
    assert relationship["before"] == {
        "status": "candidate",
        "validation_status": "candidate",
    }
    assert relationship["after"] == {
        "status": "approved",
        "validation_status": "evidence_review_required",
    }
    assert relationship["operation"] == "updated"

    assert result["relationship_status_transitions"] == [
        {
            "relationship_id": "r1",
            "field": "status",
            "from": "candidate",
            "to": "approved",
        },
        {
            "relationship_id": "r1",
            "field": "validation_status",
            "from": "candidate",
            "to": "evidence_review_required",
        },
    ]
