"""Regression tests for website newsletter subscriber listing filters."""
from fastapi.testclient import TestClient

W = "/api/v1/website"


def _slug(org):
    return org["organization"]["slug"]


def _subscribe(client, org, email):
    response = client.post(
        f"/api/v1/public/website/{_slug(org)}/subscribe",
        json={
            "email": email,
            "consent": True,
            "consent_text": "I agree to receive the monthly newsletter.",
            "source": "/",
        },
    )
    assert response.status_code in (200, 201, 202), response.text


def test_list_subscribers_filters_and_is_organization_scoped(
    client: TestClient, register_org
) -> None:
    org = register_org()
    other_org = register_org()
    _subscribe(client, org, "alpha.reader@example.com")
    _subscribe(client, org, "beta.reader@example.com")
    _subscribe(client, other_org, "other.org.reader@example.com")

    all_response = client.get(f"{W}/subscribers", headers=org["headers"])
    assert all_response.status_code == 200, all_response.text
    all_page = all_response.json()
    assert all_page["total"] == 2
    assert {item["email"] for item in all_page["items"]} == {
        "alpha.reader@example.com",
        "beta.reader@example.com",
    }
    assert "other.org.reader@example.com" not in {
        item["email"] for item in all_page["items"]
    }

    status = next(
        item["status"]
        for item in all_page["items"]
        if item["email"] == "alpha.reader@example.com"
    )
    status_response = client.get(
        f"{W}/subscribers",
        headers=org["headers"],
        params={"status": status},
    )
    assert status_response.status_code == 200, status_response.text
    status_page = status_response.json()
    assert status_page["items"]
    assert all(item["status"] == status for item in status_page["items"])
    assert "alpha.reader@example.com" in {
        item["email"] for item in status_page["items"]
    }

    query_response = client.get(
        f"{W}/subscribers",
        headers=org["headers"],
        params={"q": "  ALPHA.READER  "},
    )
    assert query_response.status_code == 200, query_response.text
    query_page = query_response.json()
    assert query_page["total"] == 1
    assert [item["email"] for item in query_page["items"]] == [
        "alpha.reader@example.com"
    ]
