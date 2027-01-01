"""Global AI model registry (master prompt section 14): categories, capability filters, labels, sorting."""
import uuid

import pytest

B = "/api/v1/ai-center"


@pytest.fixture()
def org(funded_register_org):
    return funded_register_org()


def _provider(client, h):
    r = client.post(f"{B}/providers", headers=h,
                    json={"name": f"P-{uuid.uuid4().hex[:6]}", "adapter_key": "openai",
                          "official_url": "https://example.com"})
    assert r.status_code == 201, r.text
    return r.json()


def _model(client, h, provider_id, **kw):
    body = {"provider_id": provider_id, "name": f"m-{uuid.uuid4().hex[:6]}", **kw}
    r = client.post(f"{B}/models", headers=h, json=body)
    assert r.status_code == 201, r.text
    return r.json()


def test_registry_labels_are_bilingual(client, org):
    r = client.get(f"{B}/models/registry-labels", headers=org["headers"])
    assert r.status_code == 200, r.text
    body = r.json()
    cats = {c["key"]: c for c in body["categories"]}
    assert {"all", "chat", "research", "coding", "image", "video", "music", "audio",
            "presentation", "reasoning"} <= set(cats)
    for c in cats.values():
        assert c["fa"] and c["en"]
    filters = {f["key"]: f for f in body["capability_filters"]}
    assert {"deep_research", "scientific_research", "knowledge_generation", "advanced_reasoning",
            "long_context", "embeddings", "multimodal_processing", "tool_calling",
            "structured_outputs"} <= set(filters)
    for f in filters.values():
        assert f["fa"] and f["en"]
    assert body["sort_keys"] == ["verified_price", "capability", "performance", "availability", "popularity"]
    assert body["approval_statuses"] == ["pending", "approved", "rejected"]


def test_registry_fields_roundtrip_with_price_provenance(client, org):
    h = org["headers"]
    p = _provider(client, h)
    m = _model(client, h, p["id"], model_identifier="gpt-x-2026", release_date="2026-01-15",
               release_info="GA", output_modalities=["text"], supports_reasoning=True,
               categories=["chat", "reasoning"], input_price_per_million="1.25",
               output_price_per_million="10.00", price_currency="USD",
               price_source="https://openai.com/api/pricing", price_verified_at="2026-12-01T00:00:00Z",
               availability="available", official_source_url="https://openai.com/models/gpt-x",
               approval_status="approved", performance_score="72.500", performance_source="independent",
               popularity_score="1000", popularity_source="operator")
    assert m["model_identifier"] == "gpt-x-2026"
    assert m["release_date"] == "2026-01-15"
    assert m["supports_reasoning"] is True
    assert m["categories"] == ["chat", "reasoning"]
    assert m["price_currency"] == "USD"
    assert m["price_source"].startswith("https://")
    assert m["price_verified_at"].startswith("2026-12-01")
    assert m["approval_status"] == "approved"
    assert m["availability"] == "available"
    got = client.get(f"{B}/models?provider_id={p['id']}", headers=h).json()
    assert got["total"] == 1
    assert got["items"][0]["output_modalities"] == ["text"]
    assert got["items"][0]["input_price_per_million"] in ("1.250000", "1.25")


def test_default_approval_status_is_pending_and_invalid_is_rejected(client, org):
    h = org["headers"]
    p = _provider(client, h)
    m = _model(client, h, p["id"])
    assert m["approval_status"] == "pending"
    bad = client.post(f"{B}/models", headers=h,
                      json={"provider_id": p["id"], "name": "bad", "approval_status": "blessed"})
    assert bad.status_code == 422
    bad_patch = client.patch(f"{B}/models/{m['id']}", headers=h, json={"approval_status": "blessed"})
    assert bad_patch.status_code == 422
    ok = client.patch(f"{B}/models/{m['id']}", headers=h, json={"approval_status": "approved"})
    assert ok.status_code == 200 and ok.json()["approval_status"] == "approved"


def test_category_filter(client, org):
    h = org["headers"]
    p = _provider(client, h)
    coding = _model(client, h, p["id"], categories=["coding"])
    image = _model(client, h, p["id"], categories=["image"], output_modalities=["image"])
    _model(client, h, p["id"], categories=["chat"])
    r = client.get(f"{B}/models?provider_id={p['id']}&category=coding", headers=h).json()
    assert [i["id"] for i in r["items"]] == [coding["id"]]
    r = client.get(f"{B}/models?provider_id={p['id']}&category=image", headers=h).json()
    assert [i["id"] for i in r["items"]] == [image["id"]]
    r = client.get(f"{B}/models?provider_id={p['id']}&category=all", headers=h).json()
    assert r["total"] == 3
    assert client.get(f"{B}/models?category=nonsense", headers=h).status_code == 422


def test_capability_filters(client, org):
    h = org["headers"]
    p = _provider(client, h)
    long_ctx = _model(client, h, p["id"], context_window=200_000)
    tools = _model(client, h, p["id"], supports_tools=True, supports_structured_output=True,
                   supports_reasoning=True)
    multimodal = _model(client, h, p["id"], modalities=["text", "image"])
    _model(client, h, p["id"], context_window=8_000)

    def ids(flt):
        r = client.get(f"{B}/models?provider_id={p['id']}&capability_filter={flt}", headers=h)
        assert r.status_code == 200, r.text
        return {i["id"] for i in r.json()["items"]}

    assert ids("long_context") == {long_ctx["id"]}
    assert ids("tool_calling") == {tools["id"]}
    assert ids("structured_outputs") == {tools["id"]}
    assert ids("advanced_reasoning") == {tools["id"]}
    assert ids("multimodal_processing") == {multimodal["id"]}
    assert client.get(f"{B}/models?capability_filter=bogus", headers=h).status_code == 422


def test_sort_by_verified_price_puts_unverified_last(client, org):
    h = org["headers"]
    p = _provider(client, h)
    cheap = _model(client, h, p["id"], input_price_per_million="0.10", price_verified_at="2026-12-01T00:00:00Z")
    pricey = _model(client, h, p["id"], input_price_per_million="9.00", price_verified_at="2026-12-01T00:00:00Z")
    unverified = _model(client, h, p["id"], input_price_per_million="0.01")
    r = client.get(f"{B}/models?provider_id={p['id']}&sort_by=verified_price&sort_dir=asc", headers=h)
    assert r.status_code == 200, r.text
    order = [i["id"] for i in r.json()["items"]]
    assert order == [cheap["id"], pricey["id"], unverified["id"]]
    r = client.get(f"{B}/models?provider_id={p['id']}&sort_by=verified_price&sort_dir=desc", headers=h)
    order = [i["id"] for i in r.json()["items"]]
    assert order[0] == pricey["id"] and order[-1] == unverified["id"]
    assert client.get(f"{B}/models?sort_by=unknown_key", headers=h).status_code == 422


def test_sort_by_capability_and_availability(client, org):
    h = org["headers"]
    p = _provider(client, h)
    few = _model(client, h, p["id"], capabilities=["chat"])
    many = _model(client, h, p["id"], capabilities=["chat", "tools", "reasoning"],
                  availability="available")
    r = client.get(f"{B}/models?provider_id={p['id']}&sort_by=capability&sort_dir=desc", headers=h).json()
    assert [i["id"] for i in r["items"]] == [many["id"], few["id"]]
    r = client.get(f"{B}/models?provider_id={p['id']}&sort_by=availability&sort_dir=asc", headers=h).json()
    assert r["items"][0]["id"] == many["id"]


def test_approval_status_and_availability_filters(client, org):
    h = org["headers"]
    p = _provider(client, h)
    approved = _model(client, h, p["id"], approval_status="approved", availability="available")
    _model(client, h, p["id"], approval_status="pending")
    r = client.get(f"{B}/models?provider_id={p['id']}&approval_status=approved", headers=h).json()
    assert [i["id"] for i in r["items"]] == [approved["id"]]
    r = client.get(f"{B}/models?provider_id={p['id']}&availability=available", headers=h).json()
    assert [i["id"] for i in r["items"]] == [approved["id"]]


def test_registry_list_is_tenant_scoped(client, funded_register_org, org):
    h = org["headers"]
    p = _provider(client, h)
    _model(client, h, p["id"], categories=["coding"])
    other_org = funded_register_org()
    other = client.get(f"{B}/models", headers=other_org["headers"]).json()
    mine = client.get(f"{B}/models", headers=h).json()
    assert mine["total"] >= 1
    assert all(i["id"] not in {m["id"] for m in mine["items"]} for i in other["items"])


def test_model_list_reports_provider_health(client, org):
    h = org["headers"]
    p = _provider(client, h)
    _model(client, h, p["id"])
    r = client.post(f"{B}/accounts", headers=h, json={"provider_id": p["id"], "label": "a1"})
    assert r.status_code == 201, r.text
    got = client.get(f"{B}/models?provider_id={p['id']}", headers=h).json()
    assert got["items"][0]["provider_health"] == "unknown"


def test_registry_specialized_capabilities_and_categories(client, org):
    headers = org["headers"]
    provider = _provider(client, headers)["id"]
    research = _model(client, headers, provider, capabilities=["deep_research", "scientific_research"])
    creator = _model(client, headers, provider, capabilities=["knowledge_generation", "presentation"])
    embeddings = _model(client, headers, provider, capabilities=["embeddings"])
    for field, label, expected in (
        ("category", "research", research),
        ("capability_filter", "deep_research", research),
        ("capability_filter", "scientific_research", research),
        ("category", "presentation", creator),
        ("capability_filter", "knowledge_generation", creator),
        ("capability_filter", "embeddings", embeddings),
    ):
        response = client.get(f"{B}/models", headers=headers, params={"provider_id": provider, field: label})
        assert response.status_code == 200, response.text
        assert [row["id"] for row in response.json()["items"]] == [expected["id"]]


def test_registry_orders_measured_scores_before_missing_values(client, org):
    headers = org["headers"]
    provider = _provider(client, headers)["id"]
    a = _model(client, headers, provider, performance_score="3", performance_source="independent",
               popularity_score="50", popularity_source="operator")
    b = _model(client, headers, provider, performance_score="8", performance_source="independent",
               popularity_score="10", popularity_source="operator")
    unknown = _model(client, headers, provider)
    for metric, first, second in (("performance", b, a), ("popularity", a, b)):
        response = client.get(f"{B}/models", headers=headers, params={
            "provider_id": provider, "sort_by": metric, "sort_dir": "desc",
        })
        assert response.status_code == 200, response.text
        assert [row["id"] for row in response.json()["items"]] == [first["id"], second["id"], unknown["id"]]
