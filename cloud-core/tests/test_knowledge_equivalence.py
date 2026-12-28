"""DB-backed tests: multilingual concept equivalence (master prompt section 21).

A concept that already exists under another language or an alias must be detected,
and a redundant knowledge page must be refused when the caller asks for that.
"""
from app.services import knowledge_equivalence_service as eq

BASE = "/api/v1/knowledge"


def test_normalize_concept_name_folds_arabic_persian_and_latin():
    assert eq.normalize_concept_name("Saffron") == eq.normalize_concept_name("  saffron ")
    # Arabic yeh vs Persian yeh, kaf, diacritics and tatweel must not split one concept
    assert eq.normalize_concept_name("\u0627\u064a\u0631\u0627\u0646") == eq.normalize_concept_name("\u0627\u06cc\u0631\u0627\u0646")  # arabic yeh == persian yeh
    assert eq.normalize_concept_name("كتاب") == eq.normalize_concept_name("کتاب")    # arabic kaf == persian kaf
    assert eq.normalize_concept_name("زعفران") == eq.normalize_concept_name("زَعْفَرَان")
    assert eq.normalize_concept_name("زعفران") == eq.normalize_concept_name("زعـفران")
    assert eq.normalize_concept_name("") == ""


def _create(client, headers, name, language="en"):
    r = client.post(BASE, headers=headers, json={
        "canonical_name": name, "object_type": "plant", "language": language})
    assert r.status_code == 201, r.text
    return r.json()


def test_equivalents_endpoint_matches_name_and_slug(client, register_org):
    org = register_org()
    h = org["headers"]
    created = _create(client, h, "Saffron", "en")

    r = client.get(f"{BASE}/equivalents", headers=h, params={"name": "  SAFFRON "})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["equivalent_count"] == 1
    assert body["equivalents"][0]["knowledge_object_id"] == created["id"]
    assert body["equivalents"][0]["matched_on"] in ("canonical_name", "slug")

    none = client.get(f"{BASE}/equivalents", headers=h, params={"name": "Cinnamon"})
    assert none.json()["equivalent_count"] == 0


def test_reject_equivalent_blocks_duplicate_page_across_languages(client, register_org):
    org = register_org()
    h = org["headers"]
    first = _create(client, h, "Saffron", "en")

    r = client.post(f"{BASE}?reject_equivalent=true", headers=h, json={
        "canonical_name": "saffron", "object_type": "plant", "language": "fa"})
    assert r.status_code == 409, r.text
    err = r.json()["error"]
    assert err["reason"] == "equivalent_knowledge_object_exists"
    assert err["equivalents"][0]["knowledge_object_id"] == first["id"]

    # without the flag the existing behaviour (create with a unique slug) is unchanged
    ok = client.post(BASE, headers=h, json={"canonical_name": "saffron", "object_type": "plant"})
    assert ok.status_code == 201, ok.text


def test_entity_alias_makes_concept_equivalent(client, register_org):
    org = register_org()
    h = org["headers"]
    created = _create(client, h, "Saffron", "en")
    ent = client.post("/api/v1/entities", headers=h, json={
        "knowledge_object_id": created["id"], "entity_type": "plant",
        "canonical_name": "Saffron", "aliases": ["زعفران"]})
    assert ent.status_code == 201, ent.text

    r = client.get(f"{BASE}/equivalents", headers=h, params={"name": "زَعْفَران"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["equivalent_count"] == 1
    assert body["equivalents"][0]["matched_on"] == "entity_alias"
    assert body["equivalents"][0]["knowledge_object_id"] == created["id"]


def test_knowledge_object_equivalents_excludes_self(client, register_org):
    org = register_org()
    h = org["headers"]
    created = _create(client, h, "Saffron", "en")
    r = client.get(f"{BASE}/{created['id']}/equivalents", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["equivalent_count"] == 0
