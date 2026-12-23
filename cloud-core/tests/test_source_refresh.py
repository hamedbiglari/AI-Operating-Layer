from hashlib import sha256
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.services import source_refresh as refresh
from app.services import knowledge_web_search_service as web


def digest(value):
    return sha256(value.encode()).hexdigest()


@pytest.mark.parametrize("middle", ["کشت آزمایشی", "عدد ۴۲", "", "یک بند\nیک بند"])
def test_middle_edits_are_not_hidden_by_matching_edges(middle):
    before = "آغاز\nمقدار ۴۱\nپایان"
    after = "آغاز\n" + middle + "\nپایان"
    assert refresh.compare({"text": digest(before)}, after, None)["state"] == "text_changed"


@pytest.mark.parametrize("previous, text, raw, expected", [
    ({}, "new", "a", "unverified"),
    ({"text": digest("a"), "raw": "b"}, "a", "b", "unchanged"),
    ({"text": digest("a"), "raw": "b"}, "a", "c", "raw_changed"),
    ({"text": digest("a")}, "a", None, "text_equal_only"),
    ({"text": digest("a")}, " ", "b", "unreadable"),
])
def test_comparison_states(previous, text, raw, expected):
    assert refresh.compare(previous, text, raw)["state"] == expected


def test_every_page_is_checked_including_1979_and_2020():
    original = "first\ncommon\nlast"
    previous = {"text": digest(original), "raw": digest(original)}
    changed = []
    for n in range(1, 2021):
        page = original.replace("common", str(n)) if n in (1979, 2020) else original
        if refresh.compare(previous, page, digest(page))["state"] != "unchanged":
            changed.append(n)
    assert changed == [1979, 2020]


def test_component_diff_keeps_unique_near_duplicate_sentence_and_middle_change():
    before = "First paragraph.\n\nCommon paragraph.\n\nLast paragraph."
    after = "First paragraph.\n\nCommon paragraph with unique sentence 42 kg.\n\nLast paragraph."
    result = refresh.compare({"text": digest(before), "raw": "bytes-a",
                              "normalized_text_hash": digest(refresh.normalize_content(before))},
                             after, "bytes-b", previous_text=before)
    assert result["state"] == "text_changed"
    paragraph_changes = result["text_components"]["paragraph"]
    assert any("unique sentence 42 kg" in item["after"]["text"] for item in paragraph_changes["modified"])
    sentence_changes = result["text_components"]["sentence"]
    assert any("42 kg" in item["after"]["text"] for item in sentence_changes["modified"])
    assert result["semantic_review_required"] is True


@pytest.mark.parametrize(("before", "after", "required"), [
    ("Use 20 mg daily.", "Use 25 mg daily.", ("20 mg", "25 mg")),
    ("Use 20 mg daily.", "Use 20 mcg daily.", ("20 mg", "20 mcg")),
    ("The result may occur.", "The result must occur.", ("may", "must")),
    ("The result is safe.", "The result is not safe.", ("not",)),
    ("Valid on 2026-12-15.", "Valid on 2027-12-15.", ("2026-12-15", "2027-12-15")),
])
def test_changed_claim_tokens_remain_visible_for_review(before, after, required):
    result = refresh.compare(
        {"text": digest(before), "raw": "before-bytes",
         "normalized_text_hash": digest(refresh.normalize_content(before))},
        after, "after-bytes", previous_text=before,
    )

    sentence_diff = result["text_components"]["sentence"]["modified"][0]
    tokens = set(sentence_diff["before"]["critical_tokens"] + sentence_diff["after"]["critical_tokens"])
    assert set(required) <= tokens
    assert result["semantic_review_required"] is True


def test_text_equal_but_changed_image_or_table_is_not_reported_unchanged():
    text = "Same visible text"
    result = refresh.compare({"text": digest(text), "raw": "old"}, text, "new",
                             previous_text=text,
                             before_artifacts={"asset": ["old-image"], "table": ["old-table"]},
                             after_artifacts={"asset": ["new-image"], "table": ["new-table"]})
    assert result["state"] == "non_text_changed"
    assert result["artifact_components"]["asset"]["modified"][0]["after"]["hash"] == "new-image"
    assert result["artifact_components"]["table"]["modified"][0]["after"]["hash"] == "new-table"


def test_http_validation_policy_forces_full_reads_when_unreliable_stale_periodic_or_strict(monkeypatch):
    from datetime import datetime, timezone
    now = datetime(2026, 12, 15, tzinfo=timezone.utc)
    monkeypatch.setenv("AIOL_REFRESH_FULL_FETCH_EVERY", "3")
    monkeypatch.setenv("AIOL_REFRESH_VALIDATOR_MAX_AGE_HOURS", "168")
    recent = {"etag": '"strong"', "last_modified": "Mon, 14 Dec 2026 10:00:00 GMT",
              "retrieved_at": now.isoformat(), "validation_count": 0}
    conditional = refresh.validation_request(recent, strict_exhaustive=False, now=now)
    assert conditional["force_unconditional"] is False
    assert conditional["etag"] == '"strong"' and conditional["last_modified"]
    missing = refresh.validation_request({}, strict_exhaustive=False, now=now)
    assert missing["force_unconditional"] is True
    assert missing["reason"] == "missing_or_weak_validators"
    assert refresh.validation_request({"etag": 'W/"weak"', "retrieved_at": now.isoformat()},
                                      strict_exhaustive=False, now=now)["force_unconditional"] is True
    assert refresh.validation_request({**recent, "retrieved_at": "2026-01-01T00:00:00+00:00"},
                                      strict_exhaustive=False, now=now)["reason"] == "stale_validators"
    assert refresh.validation_request({**recent, "validation_count": 2},
                                      strict_exhaustive=False, now=now)["reason"] == "periodic_full_verification"
    assert refresh.validation_request(recent, strict_exhaustive=True, now=now)["reason"] == "strict_exhaustive"


def test_exact_outcome_does_not_guess_the_latest_document():
    doc = uuid4()
    assert refresh.outcome_id(SimpleNamespace(payload={"result": {"document_id": str(doc)}})) == doc
    assert refresh.outcome_id(SimpleNamespace(payload={})) is None


def test_old_web_urls_are_owner_and_knowledge_scoped():
    engine = create_engine("sqlite://")
    org, user, knowledge = uuid4(), uuid4(), uuid4()
    with engine.begin() as c:
        for table, columns in {
            "sources": "id,url,title,organization_id,owner_user_id,archived_at",
            "documents": "id,source_id,organization_id",
            "ai_jobs": "id,organization_id,knowledge_object_id,output_contract",
            "ai_job_items": "document_id,job_id,organization_id",
            "knowledge_web_search_runs": "id,organization_id,knowledge_object_id,owner_user_id",
            "knowledge_web_search_results": "run_id,source_id,organization_id,ingestion_job_id",
        }.items():
            c.exec_driver_sql(f"CREATE TABLE {table} ({columns})")
        for i in range(6):
            owner = uuid4() if i == 2 else user
            target = uuid4() if i == 3 else knowledge
            tenant = uuid4() if i == 4 else org
            key = uuid4().hex
            c.exec_driver_sql("INSERT INTO sources VALUES(?,?,?,?,?,?)",
                (key, f"https://example.org/{i}", str(i), tenant.hex, owner.hex, 1 if i == 5 else None))
            if i == 0:
                c.exec_driver_sql("INSERT INTO documents VALUES(?,?,?)", (key,key,org.hex))
                c.exec_driver_sql("INSERT INTO ai_jobs VALUES(?,?,?,?)", (key,org.hex,target.hex,"ktp_v1"))
                c.exec_driver_sql("INSERT INTO ai_job_items VALUES(?,?,?)", (key,key,org.hex))
            else:
                c.exec_driver_sql("INSERT INTO knowledge_web_search_runs VALUES(?,?,?,?)",
                                  (key,tenant.hex,target.hex,owner.hex))
                c.exec_driver_sql("INSERT INTO knowledge_web_search_results VALUES(?,?,?,?)",
                                  (key,key,tenant.hex,key))
    with Session(engine) as db:
        assert {row.title for row in refresh.prior_urls(db, org, user, knowledge)} == {"0", "1"}
    engine.dispose()


def test_summary_counts_unavailable_and_unverified_separately():
    import json
    engine = create_engine("sqlite://")
    run = SimpleNamespace(organization_id=uuid4(), owner_user_id=uuid4(), id=uuid4())
    with engine.begin() as c:
        c.exec_driver_sql("CREATE TABLE sync_jobs (id,owner_user_id,organization_id,payload)")
        c.exec_driver_sql("CREATE TABLE knowledge_web_search_results (run_id,organization_id,ingestion_job_id,import_status,comparison_state,selected)")
        for i, (status, state, comparison, selected) in enumerate([
            ("succeeded", "text_changed", "changed", 1), ("succeeded", "unchanged", "previously_seen", 1),
            ("succeeded", "raw_changed", "already_saved", 0), ("rejected", "inaccessible", "already_saved", 1),
            ("queued", None, "new", 1), ("succeeded", "unchanged", "new", 1),
        ]):
            owner = run.owner_user_id if i != 5 else uuid4()
            c.exec_driver_sql("INSERT INTO sync_jobs VALUES(?,?,?,?)",
                (i, owner.hex, run.organization_id.hex, json.dumps({"refresh_check": {"state": state}})))
            c.exec_driver_sql("INSERT INTO knowledge_web_search_results VALUES(?,?,?,?,?,?)",
                (run.id.hex, run.organization_id.hex, i, status, comparison, selected))
    with Session(engine) as db:
        assert refresh.summary(db, run) == dict(
            discovered=6, unique=6, selected=5, retrieved=4, unchanged=1, changed=1, new=2,
            fully_analyzed=0, partially_analyzed=0, inaccessible=1, failed=1, used=0, pending=1, review=2,
        )
    engine.dispose()


def test_refresh_api_defaults_to_exhaustive_and_allows_explicit_incremental_mode(client, register_org):
    account = register_org()
    response = client.post("/api/v1/knowledge", headers=account["headers"],
                           json={"canonical_name": "زعفران", "object_type": "ingredient"})
    assert response.status_code == 201
    knowledge_id = response.json()["id"]
    strict = client.post(f"/api/v1/knowledge-web-search/refresh/{knowledge_id}", headers=account["headers"])
    assert strict.status_code == 200, strict.text
    assert strict.json()["refresh_options"]["strict_exhaustive"] is True
    incremental = client.post(f"/api/v1/knowledge-web-search/refresh/{knowledge_id}", headers=account["headers"],
                              json={"strict_exhaustive": False})
    assert incremental.status_code == 200, incremental.text
    assert incremental.json()["refresh_options"]["strict_exhaustive"] is False
