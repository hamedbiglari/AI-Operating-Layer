from fastapi.testclient import TestClient


def _observe_serp(client: TestClient, headers: dict, query: str = "taranjabin", **kw):
    body = {"query": query, "provider_name": "fixture_serp", "depth": 10}
    body.update(kw)
    return client.post("/api/v1/visibility/search/serp/observe", json=body, headers=headers)


def test_serp_reobservation_counts_duplicates_without_adding_rows(
    client: TestClient, register_org
) -> None:
    """Repeating the same fixture SERP observation must hit the duplicate path,
    roll back each conflicting insert, and leave the append-only table unchanged."""
    org = register_org()

    first_response = _observe_serp(client, org["headers"])
    assert first_response.status_code < 400
    first = first_response.json()
    assert first["outcome"] == "success"
    assert first["data_retrieved"] is True
    assert first["imported"] > 0
    assert first["duplicates"] == 0

    total_before = client.get(
        "/api/v1/visibility/search/observations", headers=org["headers"]
    ).json()["total"]
    assert total_before == first["imported"]

    second_response = _observe_serp(client, org["headers"])
    assert second_response.status_code < 400
    second = second_response.json()
    assert second["outcome"] == "success"
    assert second["data_retrieved"] is True
    assert second["imported"] == 0
    assert second["duplicates"] == first["imported"]
    assert second["provider"] == "fixture_serp"
    assert second["is_fixture"] is True

    total_after = client.get(
        "/api/v1/visibility/search/observations", headers=org["headers"]
    ).json()["total"]
    assert total_after == total_before
