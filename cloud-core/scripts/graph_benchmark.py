"""Measure graph reads and verify tenant isolation against disposable PostgreSQL."""

import asyncio
import math
import re
import statistics
from dataclasses import dataclass
from time import perf_counter
from uuid import UUID, uuid4

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import insert, select, text

from app.core.config import settings
from app.db.session import SessionLocal, engine
from app.main import app
from app.models.entity import Entity
from app.models.organization import Organization
from app.models.relationship import Relationship
from app.models.relationship_evidence import RelationshipEvidence


ROOT = "/api/v1/relationships"
HUB_LINKS = 510


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def verify_disposable_database():
    url = engine.url
    require(
        settings.APP_ENV == "test" and url.host == "127.0.0.1" and url.username == "aiol_test"
        and bool(re.fullmatch(r"aiol_graph_scale_[0-9a-f]{32}", url.database or "")),
        "Use scripts/test-relationship-isolated.ps1 -GraphScale to create a disposable database.",
    )
    with SessionLocal() as db:
        db.execute(text("SET TRANSACTION READ ONLY"))
        version = db.scalar(text("SELECT current_setting('server_version')"))
        require(db.scalar(select(Organization.id).limit(1)) is None, "Benchmark database must be empty.")
    return version


def created(response):
    require(response.status_code == 201, f"Fixture creation failed: HTTP {response.status_code}")
    return response.json()


@dataclass
class Graph:
    headers: dict
    organization: UUID
    nodes: list[UUID]
    relationships: set[UUID]
    view: str
    evidence: str
    first_edge: UUID


def seed(client, label, size):
    account = created(client.post("/api/v1/auth/register-organization", json={
        "organization_name": f"Graph benchmark {label}",
        "owner_email": f"{label}@graph-benchmark.example.dev",
        "owner_name": "Synthetic owner",
        "owner_password": uuid4().hex,
    }))
    headers = {"Authorization": f"Bearer {account['token']['access_token']}"}
    organization = UUID(account["organization"]["id"])
    owner = UUID(account["user"]["id"])
    topic = created(client.post("/api/v1/knowledge", headers=headers, json={
        "canonical_name": "Synthetic graph", "object_type": "topic",
    }))
    source = created(client.post("/api/v1/sources", headers=headers, json={
        "source_type": "scientific_paper", "title": f"Synthetic fixture {label}",
    }))
    evidence = created(client.post("/api/v1/evidence", headers=headers, json={
        "source_id": source["id"], "summary": f"Synthetic fixture {label}",
    }))
    view = created(client.post(ROOT + "/views", headers=headers, json={
        "name": f"Synthetic view {label}", "query": "Bench compound", "node_type": "entity",
    }))
    nodes, edges, evidence_links = [uuid4() for _ in range(size)], [], []

    def add_edge(left, right, linked=False):
        edge = uuid4()
        edges.append({
            "id": edge, "organization_id": organization, "owner_user_id": owner, "subject_type": "entity",
            "subject_id": nodes[left], "predicate": "related_to", "object_type": "entity",
            "object_id": nodes[right], "source_id": UUID(source["id"]) if linked else None,
        })
        if linked:
            evidence_links.append({"organization_id": organization, "relationship_id": edge,
                                   "evidence_id": UUID(evidence["id"]), "relation": "supports"})

    for i in range(size):
        for step in (1, 2, 3):
            add_edge(i, (i + step) % size, linked=step == 1)
    for i in range(10, 10 + HUB_LINKS):
        add_edge(0, i)

    with SessionLocal.begin() as db:
        db.execute(insert(Entity), [
            {"id": node, "organization_id": organization, "knowledge_object_id": UUID(topic["id"]),
             "entity_type": "compound", "canonical_name": f"Bench compound {i:06d}"}
            for i, node in enumerate(nodes)
        ])
        for i in range(0, len(edges), 5000):
            db.execute(insert(Relationship), edges[i:i + 5000])
        db.execute(insert(RelationshipEvidence), evidence_links)

    return Graph(headers, organization, nodes, {edge["id"] for edge in edges},
                 view["id"], evidence["id"], edges[0]["id"])


def graph_cases(graph):
    nodes = set(map(str, graph.nodes))
    edges = set(map(str, graph.relationships))
    search = {"q": "Bench compound", "node_type": "entity", "limit": 25}

    def search_ok(body):
        return (body["total"] == len(nodes) and len(body["items"]) == 25
                and all(row["node_id"] in nodes for row in body["items"]))

    def neighborhood_ok(body):
        return (body["total"] == HUB_LINKS + 6 and len(body["relationships"]) == 50
                and body["root"]["node_id"] == str(graph.nodes[0])
                and all(node["node_id"] in nodes for node in body["nodes"])
                and all(row["id"] in edges and row["organization_id"] == str(graph.organization)
                        for row in body["relationships"]))

    def path_ok(body):
        return (len(body) == 1 and body[0]["length"] == 2
                and body[0]["nodes"][0]["node_id"] == str(graph.nodes[600])
                and body[0]["nodes"][-1]["node_id"] == str(graph.nodes[604])
                and all(step["relationship_id"] in edges for step in body[0]["steps"]))

    def audit_ok(body):
        return (body["total_relationships"] == len(edges)
                and body["supporting_evidence_links"] == len(nodes)
                and body["relationships_with_evidence"] == len(nodes)
                and body["relationships_without_evidence"] == len(edges) - len(nodes)
                and body["without_source_reference"] == len(edges) - len(nodes))

    return {
        "search": ("/nodes/search", search, search_ok),
        "saved_view": (f"/views/{graph.view}/nodes", {"limit": 25}, search_ok),
        "neighborhood": (f"/nodes/entity/{graph.nodes[0]}/neighborhood", {"limit": 50}, neighborhood_ok),
        "path": ("/paths", {
            "source_type": "entity", "source_id": str(graph.nodes[600]),
            "target_type": "entity", "target_id": str(graph.nodes[604]), "max_depth": 2, "max_paths": 1,
        }, path_ok),
        "audit": ("/audit/summary", {}, audit_ok),
        "evidence": (f"/{graph.first_edge}/evidence", {}, lambda body: (
            body["total"] == 1 and len(body["items"]) == 1 and body["items"][0]["evidence_id"] == graph.evidence
        )),
    }


async def measure(client, name, case, headers, concurrency, samples):
    path, params, check = case
    limiter = asyncio.Semaphore(concurrency)

    async def request():
        async with limiter:
            start = perf_counter()
            response = await client.get(ROOT + path, params=params, headers=headers)
            elapsed = (perf_counter() - start) * 1000
            require(response.status_code == 200 and check(response.json()),
                    f"{name}: incorrect response under load (HTTP {response.status_code})")
            return elapsed

    await request()  # warm request outside the measured sample
    start = perf_counter()
    latencies = sorted(await asyncio.gather(*(request() for _ in range(samples))))
    seconds = perf_counter() - start
    p95 = latencies[math.ceil(samples * .95) - 1]
    print(f"{name:28} {concurrency:>2} {samples:>4} {statistics.median(latencies):>8.1f} "
          f"{p95:>8.1f} {latencies[-1]:>8.1f} {samples / seconds:>8.1f}", flush=True)


async def verify_isolation(client, large, small, member_headers):
    large_cases, small_cases = graph_cases(large), graph_cases(small)
    checks = [
        ("GET", f"/nodes/entity/{large.nodes[0]}/neighborhood", small.headers, 404),
        ("GET", f"/{large.first_edge}", small.headers, 404),
        ("GET", f"/{large.first_edge}/evidence", small.headers, 404),
        ("GET", f"/{large.first_edge}/reviews", small.headers, 404),
        ("GET", f"/views/{large.view}/nodes", small.headers, 404),
        ("GET", f"/views/{large.view}/nodes", member_headers, 404),
        ("DELETE", f"/views/{large.view}", member_headers, 404),
        ("DELETE", f"/views/{large.view}", small.headers, 404),
        ("PATCH", f"/{large.first_edge}", member_headers, 403),
        ("GET", "/audit/summary", {}, 401),
    ]

    async def denied(method, path, headers, expected):
        options = {"json": {"status": "deprecated"}} if method == "PATCH" else {}
        response = await client.request(method, ROOT + path, headers=headers, **options)
        require(response.status_code == expected,
                f"Isolation: {method} {path}, got {response.status_code}, expected {expected}")

    async def owned(case, headers):
        path, params, check = case
        response = await client.get(ROOT + path, params=params, headers=headers)
        require(response.status_code == 200 and check(response.json()), f"Isolation: incorrect response for {path}")

    # The audit is owner-private even for a viewer in the same organization.
    member_audit = ("/audit/summary", {}, lambda body: all(body[key] == 0 for key in (
        "total_relationships", "supporting_evidence_links", "relationships_with_evidence",
        "relationships_without_evidence", "without_source_reference",
    )))
    for _ in range(3):
        await asyncio.gather(*(denied(*row) for row in checks),
                             owned(large_cases["search"], large.headers), owned(small_cases["search"], small.headers),
                             owned(large_cases["audit"], large.headers), owned(member_audit, member_headers),
                             owned(small_cases["audit"], small.headers),
                             owned(large_cases["saved_view"], large.headers))
    for graph, name in ((large, "dense"), (small, "foreign")):
        response = await client.get(ROOT + "/paths", headers=large.headers, params={
            "source_type": "entity", "source_id": str(large.nodes[0]),
            "target_type": "entity", "target_id": str(graph.nodes[600]),
        })
        expected = 422 if name == "dense" else 404
        require(response.status_code == expected, f"{name} path: expected HTTP {expected}, got {response.status_code}")
    print("Graph isolation, role checks and dense-node work limit passed.", flush=True)


async def run(large, small, member_headers):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
        await verify_isolation(client, large, small, member_headers)
        print(f"{'case':28} {' C':>2} {' N':>4} {'p50 ms':>8} {'p95 ms':>8} {'max ms':>8} {'req/s':>8}", flush=True)
        for label, graph in (("small", small), ("large", large)):
            cases = graph_cases(graph)
            for concurrency, samples in ((1, 20), (8, 48), (24, 72)):
                for name, case in cases.items():
                    await measure(client, f"{label}/{name}", case, graph.headers, concurrency, samples)


def main():
    version = verify_disposable_database()
    print(f"PostgreSQL {version}; real API and DB pool; in-process ASGI transport.", flush=True)
    client = TestClient(app)
    small = seed(client, "small", 2_000)
    large = seed(client, "large", 20_000)
    email, password = "viewer@graph-benchmark.example.dev", uuid4().hex
    created(client.post("/api/v1/users", headers=large.headers, json={
        "email": email, "name": "Synthetic viewer", "password": password, "role": "viewer",
    }))
    login = client.post("/api/v1/auth/login", data={"username": email, "password": password})
    require(login.status_code == 200, f"Viewer fixture login failed: HTTP {login.status_code}")
    viewer = {"Authorization": f"Bearer {login.json()['access_token']}"}
    client.close()
    with engine.begin() as db:
        db.execute(text("ANALYZE"))
    print(f"Small: {len(small.nodes):,} entities / {len(small.relationships):,} edges. "
          f"Large: {len(large.nodes):,} entities / {len(large.relationships):,} edges.", flush=True)
    asyncio.run(run(large, small, viewer))
    print("GRAPH SCALE AND ISOLATION PASSED", flush=True)


if __name__ == "__main__":
    main()
