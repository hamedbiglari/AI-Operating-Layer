"""Regression tests for website post PATCH update_post branches."""
from fastapi.testclient import TestClient

W = "/api/v1/website"


def _create_post(client: TestClient, org: dict) -> dict:
    response = client.post(
        f"{W}/posts",
        headers=org["headers"],
        json={
            "lang": "en",
            "slug": "update-post-regression",
            "title": "Update post regression",
            "body": "Post body used to verify PATCH behavior.",
            "author_name": "AIOL team",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_patch_post_normalizes_references_and_records_revision(
    client: TestClient, register_org
) -> None:
    org = register_org()
    post = _create_post(client, org)
    references = [
        {"title": "Citing Medicine", "publisher": "NLM"},
        {"title": "Evidence Guide", "publisher": "AIOL"},
    ]

    response = client.patch(
        f"{W}/posts/{post['id']}",
        headers=org["headers"],
        json={"references": references, "note": "Add references"},
    )

    assert response.status_code == 200, response.text
    updated = response.json()
    assert updated["version"] == 2
    assert updated["references"] == references
    assert updated["title"] == post["title"]

    fetched = client.get(
        f"{W}/posts/{post['id']}", headers=org["headers"]
    )
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["references"] == references

    history = client.get(
        f"{W}/posts/{post['id']}/revisions", headers=org["headers"]
    )
    assert history.status_code == 200, history.text
    revisions = history.json()
    assert [revision["version"] for revision in revisions] == [2, 1]
    assert revisions[0]["note"] == "Add references"


def test_patch_post_with_only_note_returns_current_post_without_new_revision(
    client: TestClient, register_org
) -> None:
    org = register_org()
    post = _create_post(client, org)

    response = client.patch(
        f"{W}/posts/{post['id']}",
        headers=org["headers"],
        json={"note": "No field changes"},
    )

    assert response.status_code == 200, response.text
    unchanged = response.json()
    assert unchanged["version"] == post["version"] == 1
    assert unchanged["title"] == post["title"]
    assert unchanged["status"] == post["status"] == "draft"

    history = client.get(
        f"{W}/posts/{post['id']}/revisions", headers=org["headers"]
    )
    assert history.status_code == 200, history.text
    revisions = history.json()
    assert [revision["version"] for revision in revisions] == [1]
    assert all(revision["note"] != "No field changes" for revision in revisions)
