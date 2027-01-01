"""Section 15: task-based model discovery, comparison and selection."""
import uuid

import pytest
from sqlalchemy import select

from app.models.ai_center import AIProvider
from app.services import model_selection_service as sel

B = "/api/v1/ai-center"


@pytest.fixture()
def org(funded_register_org):
    return funded_register_org()


def _provider(client, h, name=None, adapter_key="openai"):
    r = client.post(f"{B}/providers", headers=h,
                    json={"name": name or f"P-{uuid.uuid4().hex[:6]}", "adapter_key": adapter_key,
                          "official_url": "https://example.com"})
    assert r.status_code == 201, r.text
    return r.json()


def _model(client, h, provider_id, **kw):
    body = {"provider_id": provider_id, "name": f"m-{uuid.uuid4().hex[:6]}", **kw}
    r = client.post(f"{B}/models", headers=h, json=body)
    assert r.status_code == 201, r.text
    return r.json()


# ---------------- analysis: Persian and English ----------------
def test_analyze_english_scientific_task():
    req = sel.analyze_task("Write a comprehensive scientific review with citations and evidence from peer review")
    assert req.language == "en"
    assert req.task_type == "scientific_research"
    assert req.scientific_accuracy == "high"
    assert req.reasoning == "high"
    assert "citations" in req.output_requirements
    assert req.complexity in ("medium", "high")


def test_analyze_persian_knowledge_generation_task():
    req = sel.analyze_task("تولید دانش و ساخت دانشنامه درباره مکانیزم داروها با استناد به منابع علمی")
    assert req.language == "fa"
    assert req.task_type == "knowledge_generation"
    assert req.scientific_accuracy == "high"
    assert "citations" in req.output_requirements


def test_analyze_coding_structured_tools():
    req = sel.analyze_task("Write a Python script that calls an API and returns JSON; use tools and a database")
    assert req.task_type == "coding"
    assert "structured_output" in req.output_requirements
    assert "tools" in req.tool_requirements
    assert "code" in req.output_requirements


def test_analyze_modalities_privacy_latency():
    req = sel.analyze_task("متن محرمانه را سریع پردازش کن: تصویر و صدا را تحلیل کن و خروجی JSON بده")
    assert req.privacy_requirement == "high"
    assert req.latency_sensitivity == "high"
    assert "image" in req.input_modalities and "audio" in req.input_modalities
    assert "structured_output" in req.output_requirements


def test_analyze_media_generation_task():
    req = sel.analyze_task("Generate an image illustration for a report")
    assert req.task_type == "media_generation"
    assert "image" in req.output_modalities


def test_analyze_empty_is_unknown():
    req = sel.analyze_task("")
    assert req.task_type == "unknown"


def test_classify_evidence_classes():
    assert sel.classify_evidence("official benchmark: MMLU 2026") == "official_benchmark"
    assert sel.classify_evidence("independent evaluation: LMSYS") == "independent_evaluation"
    assert sel.classify_evidence("aiol measured: 42 runs") == "aiol_measured"
    assert sel.classify_evidence("operator estimate") == "estimated_suitability"
    assert sel.classify_evidence(None) == "estimated_suitability"


# ---------------- API ----------------
def test_scoring_method_endpoint_documents_weights_and_classes(client, org):
    r = client.get(f"{B}/model-selection/scoring-method", headers=org["headers"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["name"] == "aiol_estimated_task_suitability_v1"
    assert body["evidence_classes"] == ["official_benchmark", "independent_evaluation", "aiol_measured",
                                        "estimated_suitability"]
    assert "scientific_research" in body["weights_by_task_type"]


def test_analyze_endpoint(client, org):
    r = client.post(f"{B}/model-selection/analyze", headers=org["headers"],
                    json={"description": "یک مقاله علمی جامع با منابع بنویس"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["language"] == "fa"
    assert body["task_type"] == "scientific_research"
    assert body["evidence"]


def test_compare_prefers_model_with_matching_capability(client, org):
    h = org["headers"]
    p = _provider(client, h)
    good = _model(client, h, p["id"], capabilities=["scientific_research", "reasoning"],
                  supports_reasoning=True, context_window=200_000, supports_structured_output=True,
                  supports_tools=True, availability="available", approval_status="approved",
                  categories=["research"])
    weak = _model(client, h, p["id"], capabilities=["chat"], availability="available")
    r = client.post(f"{B}/model-selection/compare", headers=h,
                    json={"description": "Write a scientific review with citations and evidence"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["recommended_model_id"] == good["id"]
    assert body["task_requirements"]["task_type"] == "scientific_research"
    assert body["scoring_method"]["name"] == "aiol_estimated_task_suitability_v1"
    entries = {e["model_id"]: e for e in body["models"]}
    assert entries[good["id"]]["estimated_task_suitability"] > entries[weak["id"]]["estimated_task_suitability"]
    assert entries[good["id"]]["suitability_is_estimate"] is True
    dims = {d["key"]: d for d in entries[good["id"]]["dimensions"]}
    assert dims["capability"]["score"] == 1.0
    assert dims["reasoning"]["score"] == 1.0
    assert dims["context"]["score"] == 1.0


def test_compare_distinguishes_unsupported_tools_from_unregistered_capabilities(client, org):
    headers = org["headers"]
    provider = _provider(client, headers)
    supported = _model(
        client, headers, provider["id"], capabilities=["coding"],
        supports_tools=True, supports_structured_output=True,
    )
    unsupported = _model(
        client, headers, provider["id"], capabilities=["coding"],
        supports_tools=False, supports_structured_output=False,
    )
    unregistered = _model(client, headers, provider["id"], capabilities=["coding"])

    response = client.post(
        f"{B}/model-selection/compare", headers=headers,
        json={"description": "Write a Python script that calls an API and returns JSON; use tools and a database"},
    )

    assert response.status_code == 200, response.text
    models = {entry["model_id"]: entry for entry in response.json()["models"]}
    for model, score, basis in (
        (supported, 1.0, "verified_model_data"),
        (unsupported, 0.0, "verified_model_data"),
        (unregistered, None, "unknown"),
    ):
        dimensions = {item["key"]: item for item in models[model["id"]]["dimensions"]}
        for key in ("tools", "structured_output"):
            assert dimensions[key]["score"] == score
            assert dimensions[key]["basis"] == basis


def test_compare_reports_evidence_class_and_unverified_price(client, org):
    h = org["headers"]
    p = _provider(client, h)
    bench = _model(client, h, p["id"], performance_score="80", performance_source="official benchmark: MMLU",
                   input_price_per_million="1.00", price_verified_at="2026-12-01T00:00:00Z", price_currency="USD",
                   price_source="https://example.com/pricing")
    unverified = _model(client, h, p["id"], performance_score="90", performance_source="independent evaluation: LMSYS",
                        input_price_per_million="0.01")
    r = client.post(f"{B}/model-selection/compare", headers=h,
                    json={"description": "Summarize this long document"})
    assert r.status_code == 200, r.text
    entries = {e["model_id"]: e for e in r.json()["models"]}
    assert entries[bench["id"]]["performance"]["evidence_class"] == "official_benchmark"
    assert entries[unverified["id"]]["performance"]["evidence_class"] == "independent_evaluation"
    dims_b = {d["key"]: d for d in entries[bench["id"]]["dimensions"]}
    dims_u = {d["key"]: d for d in entries[unverified["id"]]["dimensions"]}
    assert dims_b["price"]["basis"] == "verified_published_price"
    assert dims_u["price"]["score"] is None and dims_u["price"]["basis"] == "unknown"
    assert entries[bench["id"]]["pricing"]["currency"] == "USD"
    assert entries[bench["id"]]["pricing"]["source"] == "https://example.com/pricing"
    assert entries[bench["id"]]["pricing"]["verified_at"].startswith("2026-12-01")


@pytest.mark.parametrize(
    "url, expected",
    [
        ("http://localhost:11434", True),
        ("http://127.0.0.1:11434", True),
        ("http://0.0.0.0:11434", True),
        ("http://[::1]:11434", True),
        ("https://example.invalid/provider/localhost", False),
        ("https://localhost.example.invalid/v1", False),
        ("http://[::1", False),
        (None, False),
    ],
)
def test_private_model_selection_requires_an_actual_local_endpoint(url, expected):
    provider = AIProvider(api_base_url=url)
    assert sel._is_local_provider(provider) is expected


def test_compare_privacy_restricts_to_local_endpoint(client, org, db_session):
    h = org["headers"]
    remote_p = _provider(client, h, name="Remote")
    local_p = _provider(client, h, name="Local")
    remote_m = _model(client, h, remote_p["id"], capabilities=["scientific_research"])
    local_m = _model(client, h, local_p["id"], capabilities=["scientific_research"])
    endpoints = {
        uuid.UUID(local_p["id"]): "http://localhost:11434",
        uuid.UUID(remote_p["id"]): "https://example.invalid/provider/localhost",
    }
    for provider in db_session.scalars(select(AIProvider).where(AIProvider.id.in_(endpoints))):
        provider.api_base_url = endpoints[provider.id]
    db_session.flush()
    r = client.post(f"{B}/model-selection/compare", headers=h,
                    json={"description": "Analyze this confidential internal document"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["task_requirements"]["privacy_requirement"] == "high"
    entries = {e["model_id"]: e for e in body["models"]}
    assert entries[local_m["id"]]["eligible"] is True
    assert entries[remote_m["id"]]["eligible"] is False
    assert body["recommended_model_id"] == local_m["id"]


def test_select_auto_and_manual(client, org):
    h = org["headers"]
    p = _provider(client, h)
    m1 = _model(client, h, p["id"], capabilities=["scientific_research"], supports_reasoning=True)
    m2 = _model(client, h, p["id"], capabilities=["chat"])

    auto = client.post(f"{B}/model-selection/select", headers=h,
                       json={"description": "Write a scientific review with citations", "mode": "auto"})
    assert auto.status_code == 200, auto.text
    assert auto.json()["mode"] == "auto"
    assert auto.json()["chosen_model_id"] == m1["id"]
    assert "estimate" in auto.json()["reason"]

    manual = client.post(f"{B}/model-selection/select", headers=h,
                         json={"description": "Write a scientific review", "mode": "manual", "model_id": m2["id"]})
    assert manual.status_code == 200, manual.text
    assert manual.json()["chosen_model_id"] == m2["id"]
    assert manual.json()["comparison"] is None

    missing = client.post(f"{B}/model-selection/select", headers=h,
                          json={"description": "x", "mode": "manual", "model_id": str(uuid.uuid4())})
    assert missing.status_code == 404
    bad = client.post(f"{B}/model-selection/select", headers=h,
                      json={"description": "x", "mode": "manual"})
    assert bad.status_code == 422


def test_compare_is_tenant_scoped(client, org, funded_register_org):
    h = org["headers"]
    p = _provider(client, h)
    mine = _model(client, h, p["id"], capabilities=["scientific_research"])
    other = funded_register_org()
    r = client.post(f"{B}/model-selection/compare", headers=other["headers"],
                    json={"description": "Write a scientific review with citations"})
    assert r.status_code == 200
    assert all(e["model_id"] != mine["id"] for e in r.json()["models"])
    r2 = client.post(f"{B}/model-selection/compare", headers=h,
                     json={"description": "Write a scientific review with citations"})
    assert any(e["model_id"] == mine["id"] for e in r2.json()["models"])



@pytest.mark.parametrize(
    ("description", "task_type", "complexity", "accuracy", "evidence"),
    [
        ("Investigate regional harvest practices", "deep_research", "high", "high", "deep_research"),
        ("Calculate statistics for the harvest dataset", "data_analysis", "medium", "medium", "data_analysis"),
        ("Translate the harvest notes", "translation", "low", "medium", "translation"),
    ],
)
def test_analyze_distinguishes_task_intent_from_domain(description, task_type, complexity, accuracy, evidence):
    requirements = sel.analyze_task(description)

    assert requirements.task_type == task_type
    assert requirements.complexity == complexity
    assert requirements.scientific_accuracy == accuracy
    assert requirements.evidence[evidence]
    assert ("citations" in requirements.output_requirements) == (task_type == "deep_research")


def test_analyze_combined_media_and_table_requirements():
    requirements = sel.analyze_task("Generate audio and create video using the source video, with a table")

    assert requirements.task_type == "media_generation"
    assert requirements.input_modalities == ["text", "audio", "video"]
    assert requirements.output_modalities == ["text", "audio", "video"]
    assert requirements.output_requirements == ["structured_output", "table"]


@pytest.mark.parametrize(("context", "score"), [
    (None, None), (31_999, 0.2), (32_000, 0.6), (sel.registry.LONG_CONTEXT_MIN_TOKENS, 1.0),
])
def test_deep_research_context_boundaries(context, score):
    from app.models.ai_center import AIModel

    task = sel.analyze_task("Investigate regional harvest practices")
    dimension = sel._score_dimension("context", AIModel(context_window=context), task,
                                     health=None, max_price=None, max_perf=None, local=False)
    assert dimension["score"] == score
    assert dimension["basis"] == ("unknown" if context is None else "verified_model_data")


@pytest.mark.parametrize(("availability", "health", "score"), [
    ("available", "healthy", 1.0),
    ("available", "unknown", 0.6),
    ("limited", "healthy", 0.5),
    ("limited", "degraded", 0.4),
    ("available", "auth_failed", 0.1),
    ("unavailable", "healthy", 0.0),
])
def test_availability_score_reflects_weaker_signal(availability, health, score):
    from app.models.ai_center import AIModel

    dimension = sel._score_dimension(
        "availability", AIModel(availability=availability), sel.analyze_task("Translate this letter"),
        health=health, max_price=None, max_perf=None, local=False,
    )
    assert dimension["score"] == score
    assert dimension["basis"] == "verified_model_data"


def test_media_scoring_keeps_unknown_support_distinct_from_partial_support():
    from app.models.ai_center import AIModel

    task = sel.analyze_task("Generate audio and create video using the source video, with a table")
    model = AIModel(modalities=["text", "audio", "video"])

    def score(key):
        return sel._score_dimension(key, model, task, health=None, max_price=None, max_perf=None, local=False)

    assert score("modality")["score"] is None
    assert score("structured_output")["score"] is None
    model.output_modalities = ["text", "audio"]
    model.supports_structured_output = False
    assert score("modality")["score"] == 0.75
    assert score("structured_output")["score"] == 0
    model.output_modalities.append("video")
    model.supports_structured_output = True
    assert score("modality")["score"] == 1
    assert score("structured_output")["score"] == 1


def test_selection_with_only_ineligible_models_returns_no_choice(client, org):
    headers = org["headers"]
    provider = _provider(client, headers)
    unavailable = _model(client, headers, provider["id"], capabilities=["chat"], availability="unavailable")
    response = client.post(f"{B}/model-selection/select", headers=headers,
                           json={"description": "Chat with me", "mode": "auto"})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["chosen_model_id"] is None and result["chosen_model_name"] is None
    match = next(item for item in result["comparison"]["models"] if item["model_id"] == unavailable["id"])
    assert match["eligible"] is False
