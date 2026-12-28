"""Regression tests for website post unpublishing (ADR-118)."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

W = "/api/v1/website"


def _slug(org):
    return org["organization"]["slug"]


def _post(client, org, **kw):
    body = {
        "lang": "en",
        "slug": "why-indirect-stays-indirect",
        "title": "Why indirect stays indirect",
        "body": "A study of a compound is evidence about that compound.",
        "author_name": "AIOL team",
    }
    body.update(kw)
    response = client.post(f"{W}/posts", headers=org["headers"], json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _publish(client, org, post):
    response = client.post(
        f"{W}/posts/{post['id']}/publish", headers=org["headers"]
    )
    assert response.status_code == 200, response.text
    published = response.json()
    assert published["status"] == "published"
    assert published["published_at"]
    return published


def test_unpublish_post_returns_draft_and_removes_it_from_public_site(
    client: TestClient, register_org, db_session
) -> None:
    org = register_org()
    post = _post(client, org)
    published = _publish(client, org, post)

    response = client.post(
        f"{W}/posts/{post['id']}/unpublish", headers=org["headers"]
    )

    assert response.status_code == 200, response.text
    unpublished = response.json()
    assert unpublished["id"] == post["id"]
    assert unpublished["status"] == "draft"
    assert unpublished["version"] == published["version"]

    listed = client.get(
        f"/api/v1/public/website/{_slug(org)}/posts?lang=en"
    )
    assert listed.status_code == 200
    assert listed.json() == []

    detail = client.get(
        f"/api/v1/public/website/{_slug(org)}/posts/{post['slug']}"
    )
    assert detail.status_code == 404

    db_session.expire_all()
    persisted_status = db_session.execute(
        text("SELECT status FROM site_posts WHERE id = :post_id"),
        {"post_id": post["id"]},
    ).scalar_one()
    assert persisted_status == "draft"


def test_unpublish_post_is_scoped_to_the_posts_organization(
    client: TestClient, register_org, db_session
) -> None:
    owner = register_org()
    other_org = register_org()
    post = _post(client, owner)
    _publish(client, owner, post)

    response = client.post(
        f"{W}/posts/{post['id']}/unpublish", headers=other_org["headers"]
    )

    assert response.status_code == 404, response.text

    listed = client.get(
        f"/api/v1/public/website/{_slug(owner)}/posts?lang=en"
    )
    assert listed.status_code == 200
    assert [item["slug"] for item in listed.json()] == [post["slug"]]

    db_session.expire_all()
    persisted_status = db_session.execute(
        text("SELECT status FROM site_posts WHERE id = :post_id"),
        {"post_id": post["id"]},
    ).scalar_one()
    assert persisted_status == "published"
