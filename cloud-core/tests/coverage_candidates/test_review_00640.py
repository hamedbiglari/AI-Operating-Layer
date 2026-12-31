"""
Regression tests for query_cluster_service.cluster_queries.

The targeted branch joins a query into an existing cluster after checking
multiple existing clusters, then continues processing later queries.
"""

import json

from fastapi.testclient import TestClient


def _import(client: TestClient, headers: dict, texts: list[str]) -> list[str]:
    response = client.post(
        "/api/v1/queries/import",
        data={"source": "manual", "rows_json": json.dumps([{"query": text} for text in texts])},
        headers=headers,
    )
    return [item["query_id"] for item in response.json()["items"]]


def _members(client: TestClient, headers: dict, cluster_id: str) -> dict:
    response = client.get(f"/api/v1/query-clusters/{cluster_id}/members", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_cluster_queries_joins_later_cluster_and_continues_outer_loop(
    client: TestClient, register_org
) -> None:
    org = register_org()
    texts = [
        "قیمت زعفران اصل مشهد",
        "طرز تهیه آش رشته با گوجه",
        "طرز تهیه آش رشته با گوجه فرنگی",
        "بهترین زمان کاشت درخت گردو",
    ]

    query_ids: list[str] = []
    for text in texts:
        query_ids.extend(_import(client, org["headers"], [text]))

    response = client.post("/api/v1/queries/cluster", headers=org["headers"])
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["cluster_count"] == 3
    assert body["clustered_query_count"] == 4

    clusters_response = client.get("/api/v1/query-clusters", headers=org["headers"])
    assert clusters_response.status_code == 200, clusters_response.text
    clusters = clusters_response.json()
    assert clusters["total"] == 3

    multi_member_clusters: list[tuple[dict, dict]] = []
    seen_query_ids: set[str] = set()
    for cluster in clusters["items"]:
        members = _members(client, org["headers"], cluster["id"])
        seen_query_ids.update(member["query_id"] for member in members["items"])
        if members["total"] > 1:
            multi_member_clusters.append((cluster, members))

    assert seen_query_ids == set(query_ids)
    assert len(multi_member_clusters) == 1

    multi_cluster, multi_members = multi_member_clusters[0]
    assert multi_members["total"] == 2
    assert {member["query_id"] for member in multi_members["items"]} == {
        query_ids[1],
        query_ids[2],
    }
    assert multi_cluster["label"] == texts[2]
