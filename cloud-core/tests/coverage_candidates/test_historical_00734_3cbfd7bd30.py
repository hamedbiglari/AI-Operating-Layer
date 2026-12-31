"""Regression tests for canonical_source_id (V2-TASK-00734)."""
from datetime import datetime, timezone
from uuid import UUID, uuid4

from app.models.source import Source
from app.services.citation_resolver import canonical_source_id

SOURCES = "/api/v1/sources"


def _create_source(client, org, title, **metadata):
    body = {"title": title, "source_type": "scientific_paper"}
    body.update(metadata)
    response = client.post(SOURCES, headers=org["headers"], json=body)
    assert response.status_code in (200, 201), response.text
    return response.json()


def _load_sources(db_session, *source_payloads):
    db_session.expire_all()
    rows = []
    for payload in source_payloads:
        row = db_session.get(Source, UUID(payload["id"]))
        assert row is not None
        rows.append(row)
    return rows


def _set_created_at(db_session, row, timestamp):
    row.created_at = timestamp
    db_session.flush()


def test_canonical_source_id_returns_earliest_doi_match(
    client, register_org, db_session
) -> None:
    org = register_org()
    first_payload = _create_source(client, org, "First DOI", doi="10.1000/duplicate")
    second_payload = _create_source(client, org, "Second DOI", doi="10.1000/duplicate")
    first, second = _load_sources(db_session, first_payload, second_payload)

    _set_created_at(db_session, first, datetime(2024, 1, 1, tzinfo=timezone.utc))
    _set_created_at(db_session, second, datetime(2024, 1, 2, tzinfo=timezone.utc))

    assert canonical_source_id(db_session, first.organization_id, second) == first.id


def test_canonical_source_id_prefers_doi_over_pmid_and_url(
    client, register_org, db_session
) -> None:
    org = register_org()
    doi_payload = _create_source(client, org, "DOI match", doi="10.1000/preferred")
    pmid_payload = _create_source(client, org, "PMID match", pmid="PMID-100")
    url_payload = _create_source(
        client, org, "URL match", url="https://example.test/preferred"
    )
    candidate_payload = _create_source(
        client,
        org,
        "Candidate",
        doi="10.1000/preferred",
        pmid="PMID-100",
        url="https://example.test/preferred",
    )
    doi_match, pmid_match, url_match, candidate = _load_sources(
        db_session, doi_payload, pmid_payload, url_payload, candidate_payload
    )

    _set_created_at(db_session, doi_match, datetime(2024, 1, 1, tzinfo=timezone.utc))
    _set_created_at(db_session, pmid_match, datetime(2024, 1, 2, tzinfo=timezone.utc))
    _set_created_at(db_session, url_match, datetime(2024, 1, 3, tzinfo=timezone.utc))
    _set_created_at(db_session, candidate, datetime(2024, 1, 4, tzinfo=timezone.utc))

    assert canonical_source_id(db_session, candidate.organization_id, candidate) == doi_match.id


def test_canonical_source_id_falls_through_missing_doi_to_pmid(
    client, register_org, db_session
) -> None:
    org = register_org()
    pmid_payload = _create_source(client, org, "PMID canonical", pmid="PMID-200")
    probe_payload = _create_source(client, org, "Probe")
    pmid_match, probe = _load_sources(db_session, pmid_payload, probe_payload)

    db_session.expunge(probe)
    probe.doi = f"10.9999/{uuid4()}"
    probe.pmid = pmid_match.pmid
    probe.url = f"https://example.test/{uuid4()}"

    assert canonical_source_id(db_session, pmid_match.organization_id, probe) == pmid_match.id


def test_canonical_source_id_prefers_pmid_over_url_when_doi_is_absent(
    client, register_org, db_session
) -> None:
    org = register_org()
    pmid_payload = _create_source(client, org, "PMID preferred", pmid="PMID-300")
    url_payload = _create_source(
        client, org, "URL fallback", url="https://example.test/url-fallback"
    )
    probe_payload = _create_source(client, org, "Probe")
    pmid_match, url_match, probe = _load_sources(
        db_session, pmid_payload, url_payload, probe_payload
    )

    db_session.expunge(probe)
    probe.doi = f"10.9999/{uuid4()}"
    probe.pmid = pmid_match.pmid
    probe.url = url_match.url

    assert canonical_source_id(db_session, pmid_match.organization_id, probe) == pmid_match.id


def test_canonical_source_id_falls_through_missing_doi_and_pmid_to_url(
    client, register_org, db_session
) -> None:
    org = register_org()
    url_payload = _create_source(
        client, org, "URL canonical", url="https://example.test/canonical-url"
    )
    probe_payload = _create_source(client, org, "Probe")
    url_match, probe = _load_sources(db_session, url_payload, probe_payload)

    db_session.expunge(probe)
    probe.doi = f"10.9999/{uuid4()}"
    probe.pmid = f"PMID-{uuid4()}"
    probe.url = url_match.url

    assert canonical_source_id(db_session, url_match.organization_id, probe) == url_match.id


def test_canonical_source_id_returns_source_id_when_no_identifiers_exist(
    client, register_org, db_session
) -> None:
    org = register_org()
    source_payload = _create_source(client, org, "No identifiers")
    source = _load_sources(db_session, source_payload)[0]

    assert canonical_source_id(db_session, source.organization_id, source) == source.id


def test_canonical_source_id_returns_source_id_when_all_identifiers_are_unmatched(
    client, register_org, db_session
) -> None:
    org = register_org()
    probe_payload = _create_source(client, org, "Unmatched probe")
    probe = _load_sources(db_session, probe_payload)[0]

    db_session.expunge(probe)
    probe.doi = f"10.9999/{uuid4()}"
    probe.pmid = f"PMID-{uuid4()}"
    probe.url = f"https://example.test/{uuid4()}"

    assert canonical_source_id(db_session, probe.organization_id, probe) == probe.id


def test_canonical_source_id_is_scoped_to_organization(
    client, register_org, db_session
) -> None:
    org_a = register_org()
    org_b = register_org()
    source_a_payload = _create_source(
        client, org_a, "Org A source", doi="10.1000/shared-org-doi"
    )
    source_b_payload = _create_source(
        client, org_b, "Org B source", doi="10.1000/shared-org-doi"
    )
    source_a, source_b = _load_sources(db_session, source_a_payload, source_b_payload)

    _set_created_at(db_session, source_a, datetime(2024, 1, 1, tzinfo=timezone.utc))
    _set_created_at(db_session, source_b, datetime(2024, 1, 2, tzinfo=timezone.utc))

    assert canonical_source_id(db_session, source_a.organization_id, source_a) == source_a.id
    assert canonical_source_id(db_session, source_b.organization_id, source_b) == source_b.id
