"""Regression tests for website post listing filters (ADR-118)."""
from fastapi.testclient import TestClient

W = "/api/v1/website"


def _create_post(client: TestClient, org, *, slug: str, lang: str = "en", title=None) -> dict:
    body = {
        "lang": lang,
        "slug": slug,
        "title": title or slug.replace("-", " ").title(),
        "body": f"Body for {slug}.",
        "author_name": "AIOL team",
    }
    response = client.post(f"{W}/posts", headers=org["headers"], json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _get_posts(client: TestClient, org, **params) -> dict:
    response = client.get(f"{W}/posts", headers=org["headers"], params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_list_posts_filters_by_language_status_and_combines_filters(
    client: TestClient, register_org
) -> None:
    org = register_org()
    _create_post(client, org, slug="english-draft", lang="en")
    _create_post(client, org, slug="persian-draft", lang="fa", title="Persian draft")
    published = _create_post(client, org, slug="english-published", lang="en")

    publish_response = client.post(
        f"{W}/posts/{published['id']}/publish",
        headers=org["headers"],
    )
    assert publish_response.status_code == 200, publish_response.text
    assert publish_response.json()["status"] == "published"

    by_language = _get_posts(client, org, lang="fa")
    assert by_language["total"] == 1
    assert [item["slug"] for item in by_language["items"]] == ["persian-draft"]
    assert all(item["lang"] == "fa" for item in by_language["items"])

    by_status = _get_posts(client, org, status="published")
    assert by_status["total"] == 1
    assert [item["slug"] for item in by_status["items"]] == ["english-published"]
    assert all(item["status"] == "published" for item in by_status["items"])

    combined = _get_posts(client, org, lang="en", status="draft")
    assert combined["total"] == 1
    assert [item["slug"] for item in combined["items"]] == ["english-draft"]
    assert combined["items"][0]["lang"] == "en"
    assert combined["items"][0]["status"] == "draft"

    unfiltered = _get_posts(client, org)
    assert unfiltered["total"] == 3
    assert {item["slug"] for item in unfiltered["items"]} == {
        "english-draft",
        "persian-draft",
        "english-published",
    }
