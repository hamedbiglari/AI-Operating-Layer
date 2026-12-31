from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest

from app.models.ai_center import AIDiscoveryEntry


DISCOVERY_PATH = "/api/v1/ai-center/discovery"
URL_FIELDS = {
    "official_url": "https://catalog.example.invalid",
    "api_url": "https://api.example.invalid",
    "documentation_url": "https://docs.example.invalid",
}
EVIDENCE_FIELDS = ("status", "verification_notes", "last_verified_at", *URL_FIELDS)


@pytest.fixture
def discovery_entry(db_session, register_org):
    owner = register_org()
    entry = AIDiscoveryEntry(
        organization_id=UUID(owner["organization"]["id"]),
        name="Example Provider",
        canonical_name="example provider",
        proposed_types=["PROVIDER"],
        classification_basis="Manual regression fixture",
        discovery_source="Regression fixture",
        status="discovered",
        official_url="https://original.example.invalid",
        documentation_url="https://original.example.invalid/docs",
        verification_notes="Initial discovery evidence",
    )
    db_session.add(entry)
    db_session.commit()
    return owner, entry


def _evidence(entry):
    return {field: getattr(entry, field) for field in EVIDENCE_FIELDS}


def _assert_error(response, status, code, message):
    assert response.status_code == status, response.text
    body = response.json()
    assert body["error"] == {"code": code, "message": message}
    assert isinstance(body["request_id"], str) and body["request_id"]


def test_verify_discovery_persists_evidence(client, db_session, discovery_entry):
    owner, entry = discovery_entry
    payload = {
        "status": "official_source_verified",
        "verification_notes": "Reviewed the provider's published documentation",
        **URL_FIELDS,
    }
    started_at = datetime.now(timezone.utc)
    response = client.patch(
        f"{DISCOVERY_PATH}/{entry.id}", headers=owner["headers"], json=payload
    )
    finished_at = datetime.now(timezone.utc)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == str(entry.id)
    assert body["name"] == "Example Provider"
    assert body["proposed_types"] == ["PROVIDER"]
    assert {field: body[field] for field in payload} == payload
    verified_at = datetime.fromisoformat(body["last_verified_at"].replace("Z", "+00:00"))
    assert started_at <= verified_at <= finished_at
    db_session.refresh(entry)
    assert _evidence(entry) == {**payload, "last_verified_at": verified_at}


def test_verify_discovery_distinguishes_omitted_urls_from_explicit_null(
    client, db_session, discovery_entry
):
    owner, entry = discovery_entry
    original_official_url = entry.official_url
    assert entry.documentation_url is not None
    response = client.patch(
        f"{DISCOVERY_PATH}/{entry.id}",
        headers=owner["headers"],
        json={
            "status": "identified",
            "verification_notes": "Identified the provider and removed an outdated documentation link",
            "documentation_url": None,
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["official_url"] == original_official_url
    assert body["documentation_url"] is None
    db_session.refresh(entry)
    assert entry.official_url == original_official_url
    assert entry.documentation_url is None
    assert entry.status == "identified"


@pytest.mark.parametrize(
    ("field", "invalid_value", "message"),
    [
        ("status", "unsupported", "Unknown discovery status"),
        ("official_url", "http://catalog.example.invalid", "Provider URLs must be https://"),
        ("api_url", "http://api.example.invalid", "Provider URLs must be https://"),
        ("documentation_url", "http://docs.example.invalid", "Provider URLs must be https://"),
    ],
)
def test_verify_discovery_rejects_bad_evidence_without_mutation(
    client, db_session, discovery_entry, field, invalid_value, message
):
    owner, entry = discovery_entry
    before = _evidence(entry)
    payload = {
        "status": "official_source_verified",
        "verification_notes": "Attempted to replace existing evidence",
        **URL_FIELDS,
        field: invalid_value,
    }
    response = client.patch(
        f"{DISCOVERY_PATH}/{entry.id}", headers=owner["headers"], json=payload
    )

    if field != "status":
        message += " (they are stored, never fetched by this call)"
    _assert_error(response, 422, "VALIDATION_ERROR", message)
    db_session.refresh(entry)
    assert _evidence(entry) == before


def test_verify_discovery_hides_foreign_and_missing_entries(
    client, db_session, discovery_entry, register_org
):
    _, entry = discovery_entry
    other_owner = register_org()
    before = _evidence(entry)
    payload = {
        "status": "identified",
        "verification_notes": "Attempted verification from another organization",
    }

    for entry_id in (entry.id, uuid4()):
        response = client.patch(
            f"{DISCOVERY_PATH}/{entry_id}", headers=other_owner["headers"], json=payload
        )
        _assert_error(response, 404, "NOT_FOUND", "AIDiscoveryEntry not found")

    db_session.refresh(entry)
    assert _evidence(entry) == before
