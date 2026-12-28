"""Regression tests for demand_service.connect.

These tests exercise the real service/database integration while isolating OAuth
configuration via monkeypatch.
"""
import uuid

import pytest
from fastapi import HTTPException, status
from sqlalchemy import select

from app.core.config import settings
from app.models.demand import DemandConnection
from app.services.demand_service import connect


def _org_id(org):
    return uuid.UUID(str(org["organization"]["id"]))


def test_connect_with_oauth_credentials_creates_row_and_marks_authorisation_pending(
    db_session, register_org, monkeypatch
):
    org = register_org()
    org_id = _org_id(org)
    monkeypatch.setattr(settings, "GSC_OAUTH_CLIENT_ID", "test-gsc-client-id")
    monkeypatch.setattr(settings, "GSC_OAUTH_CLIENT_SECRET", "test-gsc-client-secret")

    conn = connect(
        db_session,
        organization_id=org_id,
        source="gsc",
        property_ref="sc-domain:example.com",
    )

    assert conn.organization_id == org_id
    assert conn.source_type == "gsc"
    assert conn.property_ref == "sc-domain:example.com"
    assert conn.status == "NOT_CONNECTED"
    assert conn.last_error == "OAuth client configured; owner authorisation not completed."
    assert conn.imported_rows == 0
    assert conn.last_sync_at is None


def test_connect_with_oauth_credentials_updates_existing_row_without_duplicating(
    db_session, register_org, monkeypatch
):
    org = register_org()
    org_id = _org_id(org)
    monkeypatch.setattr(settings, "GSC_OAUTH_CLIENT_ID", "test-gsc-client-id")
    monkeypatch.setattr(settings, "GSC_OAUTH_CLIENT_SECRET", "test-gsc-client-secret")

    first = connect(
        db_session,
        organization_id=org_id,
        source="gsc",
        property_ref="sc-domain:first.example",
    )
    first_id = first.id

    second = connect(
        db_session,
        organization_id=org_id,
        source="gsc",
        property_ref="sc-domain:second.example",
    )

    assert second.id == first_id
    assert second.property_ref == "sc-domain:second.example"
    assert second.status == "NOT_CONNECTED"
    assert second.last_error == "OAuth client configured; owner authorisation not completed."

    rows = db_session.execute(
        select(DemandConnection).where(
            DemandConnection.organization_id == org_id,
            DemandConnection.source_type == "gsc",
        )
    ).scalars().all()
    assert len(rows) == 1


def test_connect_without_oauth_credentials_reports_blocked_external_dependency(
    db_session, register_org, monkeypatch
):
    org = register_org()
    org_id = _org_id(org)
    monkeypatch.setattr(settings, "GSC_OAUTH_CLIENT_ID", None)
    monkeypatch.setattr(settings, "GSC_OAUTH_CLIENT_SECRET", None)

    conn = connect(
        db_session,
        organization_id=org_id,
        source="gsc",
        property_ref="sc-domain:example.com",
    )

    assert conn.status == "BLOCKED_EXTERNAL_DEPENDENCY"
    assert "OAuth" in conn.last_error
    assert conn.imported_rows == 0
    assert conn.last_sync_at is None


def test_connect_rejects_unknown_source(db_session, register_org):
    org = register_org()

    with pytest.raises(HTTPException) as exc_info:
        connect(
            db_session,
            organization_id=_org_id(org),
            source="semrush",
            property_ref=None,
        )

    assert exc_info.value.status_code == status.HTTP_404_NOT_FOUND
    assert exc_info.value.detail == "Unknown connector."
