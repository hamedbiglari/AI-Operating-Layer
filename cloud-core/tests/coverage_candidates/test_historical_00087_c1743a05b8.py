"""Regression tests for create_url_ingestion_job idempotency branches."""

import hashlib
from uuid import UUID, uuid4

import pytest

from app.models.enums import SyncJobStatus, SyncJobType
from app.models.sync_job import SyncJob
from app.services.url_ingestion_service import create_url_ingestion_job, normalize_url


def _as_uuid(value):
    return value if isinstance(value, UUID) else UUID(str(value))


def _lookup(obj, name):
    if isinstance(obj, dict):
        return obj.get(name)
    return getattr(obj, name, None)


def _first_uuid(obj, names):
    for name in names:
        value = _lookup(obj, name)
        if value:
            try:
                return _as_uuid(value)
            except (TypeError, ValueError):
                continue
    return None


def _identity(org):
    org_id = _first_uuid(
        org, ("organization_id", "org_id", "organizationId", "orgId")
    )
    owner_id = _first_uuid(
        org, ("owner_user_id", "user_id", "owner_id", "userId", "ownerId")
    )
    if org_id is None:
        for container in ("organization", "org", "tenant"):
            nested = _lookup(org, container)
            if nested is not None:
                org_id = _first_uuid(nested, ("id", "organization_id", "org_id"))
                if org_id is not None:
                    break
    if owner_id is None:
        for container in ("user", "owner", "account"):
            nested = _lookup(org, container)
            if nested is not None:
                owner_id = _first_uuid(nested, ("id", "user_id", "owner_user_id"))
                if owner_id is not None:
                    break
    if org_id is None:
        org_id = _first_uuid(org, ("id",))
    assert org_id is not None, "register_org fixture must expose an organization id"
    assert owner_id is not None, "register_org fixture must expose an owner user id"
    return org_id, owner_id


def _context(client, register_org):
    org = register_org()
    organization_id, owner_user_id = _identity(org)
    response = client.post(
        "/api/v1/sources",
        json={"source_type": "web_page", "title": "Web"},
        headers=org["headers"],
    )
    assert response.status_code in (200, 201), response.text
    source_id = _as_uuid(response.json()["id"])
    return org, organization_id, owner_user_id, source_id


def _exact_key(owner_user_id, source_id, key_material):
    digest = hashlib.sha256(
        f"{owner_user_id}:{source_id}:{key_material}".encode()
    ).hexdigest()
    return f"url:{digest}"


def _legacy_key(organization_id, source_id, normalized_url):
    return hashlib.sha256(
        f"url:{organization_id}:{source_id}:{normalized_url}".encode()
    ).hexdigest()[:64]


def _add_existing_job(
    db_session,
    *,
    organization_id,
    owner_user_id,
    idempotency_key,
    payload,
):
    job = SyncJob(
        organization_id=organization_id,
        owner_user_id=owner_user_id,
        site_id=None,
        job_type=SyncJobType.DOCUMENT_INGESTION,
        status=SyncJobStatus.QUEUED,
        idempotency_key=idempotency_key,
        payload=payload,
    )
    db_session.add(job)
    db_session.flush()
    return job


def _create_job(
    db_session,
    *,
    organization_id,
    source_id,
    owner_user_id,
    url,
    idempotency_key=None,
):
    return create_url_ingestion_job(
        db_session,
        organization_id=organization_id,
        source_id=source_id,
        owner_user_id=owner_user_id,
        url=url,
        title="Article",
        language="en",
        idempotency_key=idempotency_key,
    )


def test_exact_key_existing_job_with_different_url_is_rejected(
    client, register_org, db_session
):
    _, organization_id, owner_user_id, source_id = _context(client, register_org)
    idempotency_key = "client-key"
    url = "https://example.com/article"
    existing_key = _exact_key(owner_user_id, source_id, idempotency_key)

    existing = _add_existing_job(
        db_session,
        organization_id=organization_id,
        owner_user_id=owner_user_id,
        idempotency_key=existing_key,
        payload={
            "source_id": str(source_id),
            "normalized_url": normalize_url("https://example.com/other"),
        },
    )

    with pytest.raises(ValueError, match="different URL"):
        _create_job(
            db_session,
            organization_id=organization_id,
            source_id=source_id,
            owner_user_id=owner_user_id,
            url=url,
            idempotency_key=idempotency_key,
        )

    assert existing.idempotency_key == existing_key


def test_exact_key_existing_job_with_same_url_returns_existing(
    client, register_org, db_session
):
    _, organization_id, owner_user_id, source_id = _context(client, register_org)
    idempotency_key = "client-key-same"
    url = "https://example.com/article"
    normalized_url = normalize_url(url)

    existing = _add_existing_job(
        db_session,
        organization_id=organization_id,
        owner_user_id=owner_user_id,
        idempotency_key=_exact_key(owner_user_id, source_id, idempotency_key),
        payload={
            "source_id": str(source_id),
            "normalized_url": normalized_url,
        },
    )

    returned, created = _create_job(
        db_session,
        organization_id=organization_id,
        source_id=source_id,
        owner_user_id=owner_user_id,
        url=url,
        idempotency_key=idempotency_key,
    )

    assert returned is existing
    assert created is False


def test_legacy_key_for_different_source_is_rejected(
    client, register_org, db_session
):
    _, organization_id, owner_user_id, source_id = _context(client, register_org)
    url = "https://example.com/article"
    normalized_url = normalize_url(url)

    _add_existing_job(
        db_session,
        organization_id=organization_id,
        owner_user_id=owner_user_id,
        idempotency_key=_legacy_key(organization_id, source_id, normalized_url),
        payload={
            "source_id": str(uuid4()),
            "normalized_url": normalized_url,
        },
    )

    with pytest.raises(ValueError, match="different source"):
        _create_job(
            db_session,
            organization_id=organization_id,
            source_id=source_id,
            owner_user_id=owner_user_id,
            url=url,
        )


def test_legacy_key_for_same_source_but_different_url_with_custom_key_is_rejected(
    client, register_org, db_session
):
    _, organization_id, owner_user_id, source_id = _context(client, register_org)
    idempotency_key = "client-key-legacy"
    url = "https://example.com/article"
    normalized_url = normalize_url(url)

    _add_existing_job(
        db_session,
        organization_id=organization_id,
        owner_user_id=owner_user_id,
        idempotency_key=idempotency_key,
        payload={
            "source_id": str(source_id),
            "normalized_url": normalize_url("https://example.com/other"),
        },
    )

    with pytest.raises(ValueError, match="different URL"):
        _create_job(
            db_session,
            organization_id=organization_id,
            source_id=source_id,
            owner_user_id=owner_user_id,
            url=url,
            idempotency_key=idempotency_key,
        )

    assert normalized_url == normalize_url(url)


def test_legacy_key_for_same_source_returns_existing_without_custom_key(
    client, register_org, db_session
):
    _, organization_id, owner_user_id, source_id = _context(client, register_org)
    url = "https://example.com/article"
    normalized_url = normalize_url(url)

    existing = _add_existing_job(
        db_session,
        organization_id=organization_id,
        owner_user_id=owner_user_id,
        idempotency_key=_legacy_key(organization_id, source_id, normalized_url),
        payload={
            "source_id": str(source_id),
            "normalized_url": normalized_url,
        },
    )

    returned, created = _create_job(
        db_session,
        organization_id=organization_id,
        source_id=source_id,
        owner_user_id=owner_user_id,
        url=url,
    )

    assert returned is existing
    assert created is False


def test_legacy_key_with_missing_source_and_url_metadata_returns_existing(
    client, register_org, db_session
):
    _, organization_id, owner_user_id, source_id = _context(client, register_org)
    idempotency_key = "client-key-metadata-free"
    url = "https://example.com/article"

    existing = _add_existing_job(
        db_session,
        organization_id=organization_id,
        owner_user_id=owner_user_id,
        idempotency_key=idempotency_key,
        payload={},
    )

    returned, created = _create_job(
        db_session,
        organization_id=organization_id,
        source_id=source_id,
        owner_user_id=owner_user_id,
        url=url,
        idempotency_key=idempotency_key,
    )

    assert returned is existing
    assert created is False
