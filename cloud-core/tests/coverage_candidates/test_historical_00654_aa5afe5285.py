"""Regression tests for updating a site's WordPress URL."""

from fastapi.testclient import TestClient


def test_update_site_persists_wordpress_url(
    client: TestClient, register_org
) -> None:
    org = register_org()
    created = client.post(
        "/api/v1/sites",
        json={"name": "WordPress Site", "domain": "wordpress-site.example.com"},
        headers=org["headers"],
    )
    assert created.status_code == 201
    site_id = created.json()["id"]

    wordpress_url = "https://wordpress-site.example.com/wp-json"
    response = client.patch(
        f"/api/v1/sites/{site_id}",
        json={"wordpress_url": wordpress_url},
        headers=org["headers"],
    )

    assert response.status_code == 200
    body = response.json()
    assert body["wordpress_url"] == wordpress_url
    assert body["name"] == "WordPress Site"

    fetched = client.get(f"/api/v1/sites/{site_id}", headers=org["headers"])
    assert fetched.status_code == 200
    assert fetched.json()["wordpress_url"] == wordpress_url


def test_partial_update_without_wordpress_url_preserves_existing_value(
    client: TestClient, register_org
) -> None:
    org = register_org()
    created = client.post(
        "/api/v1/sites",
        json={"name": "Preserve URL Site", "domain": "preserve-url.example.com"},
        headers=org["headers"],
    )
    assert created.status_code == 201
    site_id = created.json()["id"]

    wordpress_url = "https://preserve-url.example.com/wp-json"
    first_update = client.patch(
        f"/api/v1/sites/{site_id}",
        json={"wordpress_url": wordpress_url},
        headers=org["headers"],
    )
    assert first_update.status_code == 200
    assert first_update.json()["wordpress_url"] == wordpress_url

    second_update = client.patch(
        f"/api/v1/sites/{site_id}",
        json={"name": "Renamed Site"},
        headers=org["headers"],
    )

    assert second_update.status_code == 200
    body = second_update.json()
    assert body["name"] == "Renamed Site"
    assert body["wordpress_url"] == wordpress_url

    fetched = client.get(f"/api/v1/sites/{site_id}", headers=org["headers"])
    assert fetched.status_code == 200
    assert fetched.json()["wordpress_url"] == wordpress_url
