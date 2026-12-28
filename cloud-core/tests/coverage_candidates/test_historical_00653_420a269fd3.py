from datetime import date, timedelta

from fastapi.testclient import TestClient


def _import(client: TestClient, headers: dict, property_url: str = "sc-domain:merchant.example", **kw):
    body = {
        "property_url": property_url,
        "start_date": str(date.today() - timedelta(days=3)),
        "end_date": str(date.today()),
        "provider_name": "fixture_search_console",
    }
    body.update(kw)
    return client.post("/api/v1/visibility/search/console/import", json=body, headers=headers)


def _serp(client: TestClient, headers: dict, query: str = "taranjabin", **kw):
    body = {"query": query, "provider_name": "fixture_serp", "depth": 10}
    body.update(kw)
    return client.post("/api/v1/visibility/search/serp/observe", json=body, headers=headers)


def _observations(client: TestClient, headers: dict) -> list[dict]:
    response = client.get("/api/v1/visibility/search/observations", headers=headers)
    assert response.status_code == 200
    return response.json()["items"]


def _summary_path(client: TestClient) -> str:
    response = client.get("/openapi.json")
    assert response.status_code == 200
    candidates: list[str] = []
    fallback: list[str] = []
    for path, operations in response.json()["paths"].items():
        if "visibility/search" not in path or "summar" not in path.lower():
            continue
        operation = operations.get("get")
        if not operation:
            continue
        names = {param.get("name") for param in operation.get("parameters", [])}
        if "data_source" in names:
            candidates.append(path)
        else:
            fallback.append(path)
    assert candidates or fallback, "search summary endpoint was not registered"
    return (candidates or fallback)[0]


def _summary_payload(response) -> dict:
    assert response.status_code == 200
    body = response.json()
    if isinstance(body, dict) and isinstance(body.get("data"), dict) and "observation_count" not in body:
        return body["data"]
    return body


def _expected_summary(rows: list[dict]) -> dict:
    positions = [row["position"] for row in rows if row.get("position") is not None]
    impressions = [row["impressions"] for row in rows if row.get("impressions") is not None]
    clicks = [row["clicks"] for row in rows if row.get("clicks") is not None]
    return {
        "observation_count": len(rows),
        "position_denominator": len(positions),
        "average_position": round(sum(positions) / len(positions), 2) if positions else None,
        "top3_presence": sum(position <= 3 for position in positions) if positions else None,
        "top10_presence": sum(position <= 10 for position in positions) if positions else None,
        "total_impressions": int(sum(impressions)) if impressions else None,
        "total_clicks": int(sum(clicks)) if clicks else None,
    }


def test_summarise_filters_by_data_source_and_preserves_null_metrics(
    client: TestClient, register_org
) -> None:
    org = register_org()

    imported = _import(client, org["headers"])
    assert imported.status_code == 200
    assert imported.json()["outcome"] == "success"

    serp = _serp(client, org["headers"])
    assert serp.status_code == 200

    rows = _observations(client, org["headers"])
    sources = {row["data_source"] for row in rows if row.get("data_source")}
    assert len(sources) >= 2, "import and SERP observation should produce distinct data sources"

    sparse_rows = [row for row in rows if row.get("impressions") == 210]
    assert sparse_rows, "fixture row with missing dimensions was not imported"
    assert sparse_rows[0]["clicks"] is None

    source = sparse_rows[0]["data_source"]
    selected = [row for row in rows if row.get("data_source") == source]
    excluded = [row for row in rows if row.get("data_source") != source]
    assert selected
    assert excluded

    path = _summary_path(client)
    filtered = _summary_payload(
        client.get(path, headers=org["headers"], params={"data_source": source})
    )
    expected = _expected_summary(selected)
    for key, value in expected.items():
        assert filtered[key] == value
    assert filtered["observation_count"] == len(selected)
    assert filtered["observation_count"] < len(rows)

    unfiltered = _summary_payload(client.get(path, headers=org["headers"]))
    assert unfiltered["observation_count"] == len(rows)
