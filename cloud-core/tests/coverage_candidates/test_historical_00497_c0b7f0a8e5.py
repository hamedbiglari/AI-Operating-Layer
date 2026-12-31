"""Regression tests for publishing website posts (ADR-118).

Covers the guard in app/api/v1/website.py::publish_post that rejects a post
whose body is empty or whitespace-only (missing line 172 / branch [171, 172]).
"""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

W = "/api/v1/website"


def _slug(org):
    return org["organization"]["slug"]


def _post(client, org, **kw):
    body = {
        "lang": "en",
        "slug": "publish-needs-a-body",
        "title": "Publish needs a body",
        "body": "A study of a compound is evidence about that compound.",
        "author_name": "AIOL team",
    }
    body.update(kw)
    r = client.post(f"{W}/posts", headers=org["headers"], json=body)
    assert r.status_code == 201, r.text
    return r.json()


@pytest.mark.parametrize("blank_body", ["", "   ", "\n\t "])
def test_publish_rejects_a_post_with_no_body(
    client: TestClient, register_org, db_session, blank_body: str
) -> None:
    org = register_org()
    p = _post(client, org)
    assert p["status"] == "draft"

    # Force the post body to be blank while keeping the author set, so the
    # publish endpoint reaches the body guard rather than the author guard.
    db_session.execute(
        text("UPDATE site_posts SET body = :body WHERE id = :post_id"),
        {"body": blank_body, "post_id": p["id"]},
    )
    db_session.flush()
    db_session.expire_all()

    r = client.post(f"{W}/posts/{p['id']}/publish", headers=org["headers"])
    assert r.status_code == 422, r.text
    assert "body" in r.text.lower()

    # A rejected publish must not leak the draft to the public site.
    listed = client.get(f"/api/v1/public/website/{_slug(org)}/posts?lang=en").json()
    assert listed == []

    db_session.rollback()
