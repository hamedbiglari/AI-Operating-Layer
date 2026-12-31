"""Regression coverage for knowledge-object filtering in evidence-completion task listing."""
import uuid

CT = "/api/v1/evidence-completion-tasks"


def _create_knowledge_object(client, org):
    response = client.post(
        "/api/v1/knowledge",
        headers=org["headers"],
        json={
            "canonical_name": f"KO-{uuid.uuid4().hex[:8]}",
            "object_type": "ingredient",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _create_completion_task(client, org, knowledge_object_id, missing):
    response = client.post(
        CT,
        headers=org["headers"],
        json={
            "knowledge_object_id": knowledge_object_id,
            "what_is_missing": missing,
            "required_route": "direct_subject",
            "required_directness": "direct",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_list_tasks_filters_by_knowledge_object_id(client, register_org):
    org = register_org()
    first_ko = _create_knowledge_object(client, org)
    second_ko = _create_knowledge_object(client, org)

    first_task = _create_completion_task(
        client, org, first_ko["id"], "first knowledge object needs direct evidence"
    )
    _create_completion_task(
        client, org, second_ko["id"], "second knowledge object needs direct evidence"
    )

    all_tasks = client.get(CT, headers=org["headers"])
    assert all_tasks.status_code == 200, all_tasks.text
    assert all_tasks.json()["total"] == 2

    filtered = client.get(
        CT,
        headers=org["headers"],
        params={"knowledge_object_id": first_ko["id"]},
    )
    assert filtered.status_code == 200, filtered.text
    body = filtered.json()
    assert body["total"] == 1
    assert [item["id"] for item in body["items"]] == [first_task["id"]]

    unmatched = client.get(
        CT,
        headers=org["headers"],
        params={"knowledge_object_id": str(uuid.uuid4())},
    )
    assert unmatched.status_code == 200, unmatched.text
    assert unmatched.json()["total"] == 0
    assert unmatched.json()["items"] == []
