"""Regression tests for deleting website posts (ADR-118)."""
import uuid

from fastapi.testclient import TestClient

W = "/api/v1/website"


def _create_post(client: TestClient, org, **overrides):
    body = {
        "lang": "en",
        "slug": f"delete-me-{uuid.uuid4().hex[:8]}",
        "title": "A post that will be deleted",
        "body": "Body text for deletion test.",
        "author_name": "AIOL team",
    }
    body.update(overrides)
    response = client.post(f"{W}/posts", headers=org["headers"], json=body)
    assert response.status_code == 201, response.text
    return response.json()


def test_delete_post_returns_204_and_removes_the_post(client: TestClient, register_org) -> None:
    org = register_org()
    post = _create_post(client, org)

    response = client.delete(f"{W}/posts/{post['id']}", headers=org["headers"])

    assert response.status_code == 204
    assert response.content == b""
    # The post is gone from admin reads and cannot be deleted twice.
    assert client.get(f"{W}/posts/{post['id']}/revisions", headers=org["headers"]).status_code == 404
    assert client.delete(f"{W}/posts/{post['id']}", headers=org["headers"]).status_code == 404


def test_deleting_a_published_post_removes_it_from_the_public_site(client: TestClient, register_org) -> None:
    org = register_org()
    post = _create_post(client, org)
    publish = client.post(f"{W}/posts/{post['id']}/publish", headers=org["headers"])
    assert publish.status_code == 200, publish.text

    slug = org["organization"]["slug"]
    public_url = f"/api/v1/public/website/{slug}/posts/{post['slug']}"
    assert client.get(public_url).status_code == 200

    deleted = client.delete(f"{W}/posts/{post['id']}", headers=org["headers"])

    assert deleted.status_code == 204
    assert client.get(public_url).status_code == 404


def test_delete_post_is_scoped_to_the_owners_organization(client: TestClient, register_org) -> None:
    owner = register_org()
    intruder = register_org()
    post = _create_post(client, owner)

    response = client.delete(f"{W}/posts/{post['id']}", headers=intruder["headers"])

    assert response.status_code == 404
    # The owner still has the post after the cross-tenant attempt.
    assert client.get(f"{W}/posts/{post['id']}/revisions", headers=owner["headers"]).status_code == 200


def test_delete_missing_post_returns_404(client: TestClient, register_org) -> None:
    org = register_org()

    response = client.delete(f"{W}/posts/{uuid.uuid4()}", headers=org["headers"])

    assert response.status_code == 404


def test_delete_post_requires_authentication(client: TestClient, register_org) -> None:
    org = register_org()
    post = _create_post(client, org)

    response = client.delete(f"{W}/posts/{post['id']}")

    assert response.status_code in (401, 403)
    # The post survives an unauthenticated delete attempt.
    assert client.get(f"{W}/posts/{post['id']}/revisions", headers=org["headers"]).status_code == 200
